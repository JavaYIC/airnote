import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from model import (
    ConfigConflict,
    ConfigError,
    initial_config,
    load_config,
    read_config,
    save_config,
)
from recovery import history_dir, read_or_recover, save_conflict, save_previous


class ConfigHistory(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.json"
        self.history = history_dir(self.path)
        self.revision = save_config(self.path, initial_config())

    def save(self, text):
        data = {**initial_config(), "fallback": text}
        self.revision = save_config(self.path, data, expected_revision=self.revision, before_replace=save_previous)

    def test_read_and_write_reject_unserializable_extension_fields_at_the_same_location(self):
        for field, val in (("future", [float("inf")]), ("pomodoro_mp3", "D:/\ud800.mp3"),
                           ("timers", {"unused": float("nan")}), ("nested", {"\udfff": ""})):
            data = {**initial_config(), field: val}
            raw = json.dumps(data).replace("Infinity", "1e400").encode()
            self.path.write_bytes(raw)
            with self.subTest(field=field):
                with self.assertRaisesRegex(ConfigError, field):
                    read_config(self.path)
                with self.assertRaisesRegex(ConfigError, field):
                    save_config(self.path, data)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_rotation_and_recovery_skip_invalid_snapshots_and_keep_original(self):
        draft = save_conflict(self.path, {**initial_config(), "fallback": "草稿"})
        custom = self.history / "my-copy.json"
        custom.write_bytes(b"custom")
        for i in range(8):
            self.save(str(i))
        self.save("7")
        copies = sorted(self.history.glob("auto-*.json"))
        self.assertEqual([load_config(p)["fallback"] for p in copies], list("23456"))
        self.assertEqual(load_config(draft)["fallback"], "草稿")
        self.assertEqual(custom.read_bytes(), b"custom")
        copies[-1].write_bytes(b"tampered")
        self.path.write_bytes(b"broken")
        self.assertIsNone(read_or_recover(self.path, lambda *_: False))
        self.assertEqual(self.path.read_bytes(), b"broken")
        data, revision = read_or_recover(self.path, lambda *_: True)
        self.assertEqual((data, revision), read_config(self.path))
        self.assertEqual(data["fallback"], "5")
        self.assertEqual(next(self.history.glob("damaged-*.bin")).read_bytes(), b"broken")

    def test_external_change_during_backup_cannot_be_overwritten(self):
        def change_on_backup(path, previous):
            save_config(path, {**initial_config(), "fallback": "外部"})
        with self.assertRaises(ConfigConflict):
            save_config(self.path, {**initial_config(), "fallback": "本地"},
                        expected_revision=self.revision, before_replace=change_on_backup)
        self.assertEqual(load_config(self.path)["fallback"], "外部")

    def test_no_rollback_of_newer_formats_or_external_corrections(self):
        self.save("new")
        self.path.write_bytes(b'{"version":2}')
        confirm = Mock(return_value=True)
        with self.assertRaises(ConfigError):
            read_or_recover(self.path, confirm)
        confirm.assert_not_called()
        self.path.write_bytes(b"broken")

        def correct(*_):
            save_config(self.path, {**initial_config(), "fallback": "fixed"})
            return True
        with self.assertRaises(ConfigConflict):
            read_or_recover(self.path, correct)
        self.assertEqual(load_config(self.path)["fallback"], "fixed")

    def test_backup_failure_preserves_last_good_document(self):
        before = self.path.read_bytes()
        with patch("recovery.atomic_write", side_effect=PermissionError("只读")), self.assertRaises(OSError):
            self.save("new")
        self.assertEqual(self.path.read_bytes(), before)
