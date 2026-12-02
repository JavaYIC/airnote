import json
from pathlib import Path
import tempfile
import unittest

from model import (DEFAULT_TEXT, LEGACY_FALLBACKS, initial_config, load_config, new_text_block,
                   resolve, save_config)


class ConfigTests(unittest.TestCase):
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
