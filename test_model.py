import json
from pathlib import Path
import tempfile
import unittest

from model import initial_config, resolve, load_config, save_config, LEGACY_FALLBACKS, DEFAULT_TEXT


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


if __name__ == "__main__":
    unittest.main()
