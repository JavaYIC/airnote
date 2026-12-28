"""Exercise playback limits and cleanup without touching the system's audio output."""
import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import ringtone


class LocalAlarm(unittest.TestCase):
    def test_busy_decoder_keeps_only_latest_request_and_drops_stale_failure(self):
        entered, release = threading.Event(), threading.Event()
        player = ringtone.RingtonePlayer()
        played = []

        def decode(path, cancel, preview):
            played.append((path, preview))
            if path == "first":
                entered.set()
                release.wait(3)
                raise OSError("old request")

        with patch("ringtone._play", side_effect=decode):
            try:
                player.play("first", preview=True)
                self.assertTrue(entered.wait(2))
                worker = player._worker
                if worker is None:
                    self.fail("Playback didn't create a worker")
                for i in range(25):
                    player.play(str(i))
                    self.assertIs(player._worker, worker)
                self.assertTrue(player.active)
                self.assertIsNone(player.poll())
                release.set()
                worker.join(2)
                self.assertFalse(worker.is_alive())
                self.assertEqual(played, [("first", True), ("24", False)])
                self.assertEqual(player.poll(), (False, False))
                self.assertIsNone(player.poll())
            finally:
                release.set()
                player.close()

    def test_stop_cancels_an_undelivered_request_and_close_joins_the_decoder(self):
        player = ringtone.RingtonePlayer()
        entered, release = threading.Event(), threading.Event()

        def decode(path, cancel, preview):
            entered.set()
            release.wait(3)

        with patch("ringtone._play", side_effect=decode) as play:
            try:
                player.play("first")
                self.assertTrue(entered.wait(2))
                worker = player._worker
                if worker is None:
                    self.fail("Playback didn't create a worker")
                player.play("second")
                player.stop()
                self.assertFalse(player.active)
                self.assertIsNone(player.poll())
            finally:
                release.set()
                player.close()
            self.assertFalse(worker.is_alive())
            play.assert_called_once()

    def test_thread_start_failure_is_reported_once_for_the_active_request(self):
        player = ringtone.RingtonePlayer()
        with patch("threading.Thread.start", side_effect=RuntimeError("no thread available")):
            player.play("sound")
        self.assertEqual(player.poll(), (False, True))
        self.assertIsNone(player.poll())
        self.assertFalse(player.active)

    def test_aligned_system_chimes_are_independent_and_can_be_silenced(self):
        clock, chime = Mock(return_value=0), Mock()
        alarms = ringtone.AlarmManager(ringtone.RingtonePlayer(), chime, clock=clock)
        alarms.update("countdown", "focus", None)
        alarms.update(None, None, None)
        chime.assert_called_once()
        clock.return_value = 1
        alarms.update(None, None, None)
        alarms.update(None, None, None)
        self.assertEqual(chime.call_count, 2)
        alarms.update("countdown", "long_break", None)
        alarms.stop()
        clock.return_value = 2
        alarms.update(None, None, None)
        self.assertEqual(chime.call_count, 3)
        self.assertFalse(alarms.active)

    def test_tag_offset_checks_size_version_and_footer(self):
        for header in (b"", b"ID3", b"ID3\x03\0\0\0\0\0\x80", b"ID3\x04\0\0\0\0\x01\0"):
            self.assertEqual(ringtone._audio_start(io.BytesIO(header + b"123")), 0)
        tag = b"ID3\x04\0\x10\0\0\x01\x03" + bytes(131) + bytes(10)
        self.assertEqual(ringtone._audio_start(io.BytesIO(tag + b"music")), len(tag))

    def test_artwork_open_failure_retries_only_audio_then_cleans_up(self):
        audio = b"\xff\xfb" + bytes(200)
        original = b"ID3\x03\0\0\0\x3f\x71\x05" + bytes(1046661) + audio
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "自定义 铃声.mp3"
            source.write_bytes(original)
            for fail_again in (False, True):
                copies: list[Path] = []

                def play(file, cancel, preview, *, copies=copies, fail_again=fail_again):
                    if Path(file) == source:
                        raise ringtone._OpenError(277, "MCI")
                    copies.append(Path(file))
                    self.assertEqual(Path(file).read_bytes(), audio)
                    self.assertTrue(preview)
                    if fail_again:
                        raise OSError("decoder unavailable")

                with patch("ringtone._play_mci", side_effect=play):
                    if fail_again:
                        with self.assertRaises(OSError):
                            ringtone._play(str(source), threading.Event(), True)
                    else:
                        ringtone._play(str(source), threading.Event(), True)
                self.assertEqual(len(copies), 1)
                self.assertFalse(copies[0].exists())
                self.assertEqual(source.read_bytes(), original)

    def test_untagged_or_cancelled_mp3_does_not_retry(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("ringtone._play_mci", side_effect=ringtone._OpenError(277, "MCI")) as play:
            path = Path(tmp) / "tone.mp3"
            path.write_bytes(b"untagged music")
            cancel = threading.Event()
            with self.assertRaises(ringtone._OpenError):
                ringtone._play(str(path), cancel, False)
            play.assert_called_once()
            play.reset_mock()
            path.write_bytes(b"ID3\x03\0\0\0\0\0\x01Xmusic")
            cancel.set()
            ringtone._play(str(path), cancel, True)
            play.assert_called_once()

    def test_only_absolute_local_mp3_names(self):
        self.assertTrue(ringtone.local_mp3(r"D:\音乐\午后 02.MP3"))
        for path in (None, ["a.mp3"], "", "song.mp3", "https://example.com/a.mp3", r"\\server\a.mp3",
                     r"C:\notes.txt", 'C:/a"b.mp3', "C:/bad\nfile.mp3"):
            self.assertFalse(ringtone.local_mp3(path))

    def test_preview_stops_even_if_decoder_keeps_playing(self):
        cancel = Mock()
        cancel.wait.side_effect = [False, False, True]
        cancel.is_set.return_value = False
        calls = []

        def send(text, result, size, hwnd):
            calls.append(text.split()[0])
            if text.endswith(" length"):
                result.value = "18000"
            elif text.endswith(" mode"):
                result.value = "playing"
            return 0

        with patch("ringtone.os.path.isfile", return_value=True), patch("ringtone.ctypes.WinDLL") as dll, \
                patch("ringtone.monotonic", side_effect=[0, 9, 10.1]):
            dll.return_value.mciSendStringW.side_effect = send
            ringtone._play(r"D:\音效\休息.mp3", cancel, True)
        self.assertEqual(calls, ["open", "set", "status", "play", "status", "status", "close"])
        self.assertEqual(cancel.wait.call_count, 2)

    def test_open_device_released_on_error(self):
        with patch("ringtone.os.path.isfile", return_value=True), patch("ringtone.ctypes.WinDLL") as dll:
            send = dll.return_value.mciSendStringW
            send.side_effect = [0, 1, 0]
            with self.assertRaises(OSError):
                ringtone._play(r"D:\音效\休息.mp3", threading.Event(), False)
            self.assertTrue(send.call_args.args[0].startswith("close "))
