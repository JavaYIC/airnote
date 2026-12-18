import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from model import (
    DEFAULT_TEXT,
    LEGACY_FALLBACKS,
    binding_key,
    initial_config,
    load_config,
    new_text_block,
    read_config,
    resolve,
    save_config,
)


class ConfigTests(unittest.TestCase):
    def test_pomodoro_options_roundtrip_without_accepting_numeric_or_string_flags(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            data = initial_config()
            data["timers"].update(auto_start_break=False, long_break_enabled=True)
            save_config(path, data)
            self.assertEqual(load_config(path), data)
            for field, invalid in (("auto_start_break", "false"), ("long_break_enabled", 1)):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    save_config(path, {**data, "timers": {**data["timers"], field: invalid}})
                self.assertEqual(load_config(path), data)

    def test_failed_replacement_and_stale_writes_leave_original_and_no_drafts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            data, missing = read_config(path)
            self.assertIsNone(missing)
            revision = save_config(path, data, expected_revision=missing)
            self.assertEqual(revision, read_config(path)[1])
            original = path.read_bytes()
            for action in ("os.fsync", "os.replace"):
                with self.subTest(action=action), patch(f"model.{action}", side_effect=OSError("写入失败")):
                    with self.assertRaises(OSError):
                        save_config(path, {**data, "fallback": "编辑中的内容"}, expected_revision=revision)
                    self.assertEqual(path.read_bytes(), original)
                    self.assertEqual(list(path.parent.iterdir()), [path])
            save_config(path, {**data, "fallback": "别处的更改"})
            for stale in (missing, revision):
                with self.assertRaisesRegex(ValueError, "其他地方"):
                    save_config(path, data, expected_revision=stale)
                self.assertEqual(load_config(path)["fallback"], "别处的更改")
                self.assertEqual(list(path.parent.iterdir()), [path])

    def test_invalid_unicode_types_and_duplicate_fields_never_reach_tk(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            for changes in ({"fallback": "\ud800"}, {"profiles": {"": {"text": "", "name": "空键"}}},
                            {"opacity": True}, {"version": True}, {"position": [2**32, 0]},
                            {"text_blocks": {"key": {"text": "a\0b"}}}):
                raw = json.dumps({**initial_config(), **changes}).encode("utf-8")
                path.write_bytes(raw)
                with self.subTest(keys=list(changes)), self.assertRaises(ValueError):
                    load_config(path)
                self.assertEqual(path.read_bytes(), raw)
            path.write_bytes(b'{"version":1,"fallback":"A","fallback":"B","profiles":{}}')
            with self.assertRaisesRegex(ValueError, "重复"):
                load_config(path)
            path.write_text(json.dumps(initial_config()), encoding="utf-8-sig")
            self.assertEqual(load_config(path), initial_config())

    def test_binding_only_accepts_process_or_absolute_windows_paths(self):
        self.assertEqual(binding_key(' "C:/Anki/Anki.EXE" '), r"c:\anki\anki.exe")
        self.assertEqual(binding_key("Editor.Exe"), "editor.exe")
        self.assertEqual(binding_key(r"\\server\Apps\笔记.EXE"), r"\\server\apps\笔记.exe")
        for raw in (" ", ".exe", "a.bat", "*.exe", "bad\n.exe", "C:foo.exe", "foo/bar.exe",
                    "tool.exe /arg", r"C:\foo\.exe", "foo.exe:bar.exe", r"1:\demo.exe",
                    r"\\.\Share\demo.exe", '"unclosed.exe', 'extra.exe"'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                binding_key(raw)

    def test_legacy_case_preserves_original_binding_and_path_priority(self):
        data = {**initial_config(), "profiles": {"Note.EXE": {"name": "全局", "text": "A"},
                                               "C:/Apps/Note.exe": {"name": "限定路径", "text": "B"}}}
        self.assertEqual(resolve(data, "note.exe")[1], "A")
        self.assertEqual(resolve(data, "note.exe", r"c:\apps\note.exe")[1], "B")
        self.assertEqual(list(data["profiles"]), ["Note.EXE", "C:/Apps/Note.exe"])

    def test_identical_snapshot_avoids_a_second_write_and_errors_locate_bad_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            revision = save_config(path, initial_config())
            with patch("model.os.replace") as replace:
                self.assertEqual(save_config(path, initial_config(), expected_revision=revision), revision)
                replace.assert_not_called()
            for raw, message in ((b'{\n"abc": ]}', "第 2 行"), (b"\xff", "UTF-8")):
                path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, message):
                    read_config(path)
                self.assertEqual(path.read_bytes(), raw)

    def test_only_exact_shipped_copy_is_migrated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            data = initial_config()
            data.pop("mode")
            data["fallback"] = LEGACY_FALLBACKS[0]
            save_config(path, data)
            self.assertEqual(load_config(path)["fallback"], DEFAULT_TEXT)
            custom = "我的提示 · 自定内容\n" + LEGACY_FALLBACKS[0]
            data["fallback"] = custom
            save_config(path, data)
            self.assertEqual(load_config(path)["fallback"], custom)
            data.update(mode="fixed", fallback=LEGACY_FALLBACKS[0])
            save_config(path, data)
            self.assertEqual(load_config(path)["fallback"], LEGACY_FALLBACKS[0])

    def test_process_matching_and_fallback(self):
        data = initial_config()
        self.assertEqual(resolve(data, "ANKI.EXE")[0], "Anki")
        self.assertTrue(resolve(data, "anki.exe")[2])
        self.assertEqual(resolve(data, "unknown.exe"), ("通用提示", data["fallback"], False))
        data["profiles"]["anki.exe"]["text"] = ""
        self.assertEqual(resolve(data, "anki.exe")[1], "")
        data["profiles"][r"c:\anki\pythonw.exe"] = {"name": "Anki 独立绑定", "text": "只匹配这个路径"}
        self.assertEqual(resolve(data, "pythonw.exe", "C:/Anki/pythonw.exe")[0], "Anki 独立绑定")
        self.assertFalse(resolve(data, "pythonw.exe", "C:/Other/pythonw.exe")[2])

    def test_unicode_round_trip_and_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings" / "config.json"
            data = load_config(path)
            data["profiles"]["test.exe"] = {"name": "测试", "text": "Ctrl + A\n一段中文"}
            data["position"] = [-300, 50]
            data["text_effect"] = "jelly"
            data["text_color"] = "#ab42ef"
            save_config(path, data)
            self.assertEqual(load_config(path), data)
            data["profiles"].pop("test.exe")
            save_config(path, data)
            self.assertNotIn("test.exe", load_config(path)["profiles"])
            data.pop("text_effect")
            data.pop("text_color")
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(load_config(path)["text_effect"], "plain")
            self.assertIsNone(load_config(path)["text_color"])

    def test_corrupt_config_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text("broken", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(path)
            self.assertEqual(path.read_text(encoding="utf-8"), "broken")
            path.write_text(json.dumps({"version": 1, "fallback": "", "profiles": [], "opacity": .9}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(path)

    def test_legacy_config_preserves_primary_settings_when_blocks_are_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            legacy = initial_config()
            legacy.pop("text_blocks")
            legacy.update(fallback="旧便签，保留原文", text_color="#bc2349", text_effect="tech",
                          position=[-300, 30], widget="pomodoro", widget_scale=1.4, mode="application")
            legacy["profiles"]["anki.exe"]["text"] = "原来的应用提示"
            raw = json.dumps(legacy, ensure_ascii=False)
            path.write_text(raw, encoding="utf-8")
            expected = {**legacy, "text_blocks": {}}
            self.assertEqual(load_config(path), expected)
            self.assertEqual(path.read_text(encoding="utf-8"), raw)
            save_config(path, legacy)
            self.assertEqual(load_config(path), expected)

    def test_text_blocks_round_trip_independently(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            data = initial_config()
            first = {**new_text_block("自定义文字\n  保留空格  "), "font_family": "等线", "text_effect": "jelly",
                     "text_color": "  #Ab42eF ", "position": [-260, 20], "widget_scale": 1.65,
                     "topmost": False, "opacity": .7}
            data["text_blocks"] = {"first": first, "second": {"text": ""}}
            save_config(path, data)
            saved = load_config(path)
            self.assertEqual(saved["text_blocks"], {
                "first": {**first, "font_family": "DengXian", "text_color": "#ab42ef"},
                "second": new_text_block(""),
            })
            saved["text_blocks"]["second"].update(text=LEGACY_FALLBACKS[0], position=[700, 520],
                                                  text_color="#fedcba", text_effect="wave")
            save_config(path, saved)
            self.assertEqual(load_config(path), saved)
            self.assertEqual(saved["text_blocks"]["first"]["position"], [-260, 20])
            self.assertEqual(saved["fallback"], data["fallback"])

    def test_invalid_text_block_does_not_replace_existing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            data = initial_config()
            save_config(path, data)
            before = path.read_bytes()
            for changes in ({"text": 2}, {"position": [True, 10]}, {"widget_scale": .5},
                            {"topmost": 1}, {"opacity": 1.2}):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    save_config(path, {**data, "text_blocks": {"first": {**new_text_block(), **changes}}})
            with self.assertRaises(ValueError):
                save_config(path, {**data, "text_blocks": {"": new_text_block()}})
            self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
