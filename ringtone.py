"""Local MP3 playback through Windows multimedia. Never run MCI on the Tk thread."""
import ctypes
import ntpath
import os
import tempfile
import threading
from ctypes import wintypes
from time import monotonic


def local_mp3(path):
    if not isinstance(path, str) or '"' in path or any(ord(c) < 32 for c in path):
        return False
    drive, tail = ntpath.splitdrive(path)
    return (len(drive) == 2 and drive[0].isascii() and drive[0].isalpha()
            and tail.startswith(("/", "\\")) and ":" not in tail and tail.lower().endswith(".mp3"))


def _audio_start(source):
    """Return the offset after a bounded ID3v2 tag, or zero if it cannot be skipped."""
    header = source.read(10)
    if len(header) != 10 or header[:3] != b"ID3" or header[3] not in (2, 3, 4):
        return 0
    # ID3 encodes the length as four seven-bit bytes, excluding the header.
    size = 0
    for byte in header[6:]:
        if byte & 0x80:
            return 0
        size = (size << 7) | byte
    footer = 10 if header[3] == 4 and header[5] & 0x10 else 0
    offset = 10 + size + footer
    return offset if offset < source.seek(0, os.SEEK_END) else 0


def _play(path, cancel, preview):
    if not local_mp3(path) or not os.path.isfile(path):
        raise OSError("Local MP3 unavailable")
    try:
        _play_mci(path, cancel, preview)
    except _OpenError:
        # Windows MCI can reject a valid MP3 with embedded album artwork (277).
        # Only retry an open failure, never replay a track that already started.
        with open(path, "rb") as source:
            offset = _audio_start(source)
            if not offset:
                raise
            source.seek(offset)
            with tempfile.TemporaryDirectory(prefix="NotePop-") as folder:
                audio = os.path.join(folder, "ring.mp3")
                with open(audio, "xb") as target:
                    while not cancel.is_set():
                        chunk = source.read(512 * 1024)
                        if not chunk:
                            break
                        target.write(chunk)
                if not cancel.is_set():
                    _play_mci(audio, cancel, preview)


class _OpenError(OSError):
    """The device could not open the file. No audio has been played."""


def _play_mci(path, cancel, preview):
    send = ctypes.WinDLL("winmm").mciSendStringW
    send.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.UINT, wintypes.HWND)
    send.restype = wintypes.DWORD

    def command(text):
        result = ctypes.create_unicode_buffer(128)
        error = send(text, result, len(result), None)
        if error:
            raise OSError(error, "MP3 playback failed")
        return result.value

    alias = f"notepop{id(cancel)}"
    try:
        command(f'open "{path}" type mpegvideo alias {alias}')
    except OSError as error:
        raise _OpenError(*error.args) from error
    try:
        command(f"set {alias} time format milliseconds")
        duration = int(command(f"status {alias} length"))
        if duration <= 0:
            raise OSError("Empty recording")
        if not cancel.is_set():
            # Some MCI decoders ignore the "to" position on variable-rate MP3s.
            command(f"play {alias} from 0")
            started = monotonic()
            while not cancel.wait(.08) and command(f"status {alias} mode") == "playing":
                if preview and monotonic() - started >= 10:
                    break
    finally:
        command(f"close {alias}")


class RingtonePlayer:
    """Run at most one decoder with one replaceable request waiting for it."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cancel: threading.Event | None = None
        self._worker: threading.Thread | None = None
        self._pending: tuple[str, threading.Event, bool, threading.Event] | None = None
        self._failed = threading.Event()
        self.preview = False

    @property
    def active(self):
        return self._cancel is not None

    def play(self, path, *, preview=False):
        with self._lock:
            self._stop_locked()
            self._cancel = threading.Event()
            self._failed = threading.Event()
            self.preview = preview
            self._pending = (path, self._cancel, preview, self._failed)
            if self._worker is None:
                self._worker = threading.Thread(target=self._run, name="NotePop MP3", daemon=True)
                try:
                    self._worker.start()
                except RuntimeError:
                    self._worker = self._pending = None
                    self._failed.set()

    def _run(self):
        while True:
            with self._lock:
                if self._pending is None:
                    self._worker = None
                    return
                path, cancel, preview, failed = self._pending
                self._pending = None
            # Device open/close may block. Never hold the UI-facing lock here.
            if not cancel.is_set():
                try:
                    _play(path, cancel, preview)
                except (OSError, ValueError):
                    failed.set()

    def _stop_locked(self):
        if self._cancel:
            self._cancel.set()
        self._cancel = self._pending = None
        self.preview = False

    def stop(self):
        with self._lock:
            self._stop_locked()

    def close(self):
        # Let the worker release its MCI device and temporary file on normal exit.
        with self._lock:
            self._stop_locked()
            worker = self._worker
        if worker is not None:
            worker.join(timeout=.5)

    def poll(self):
        """Return (was_preview, failed) once when the current request finishes."""
        with self._lock:
            if not self.active or self._worker is not None:
                return None
            result = self.preview, self._failed.is_set()
            self._stop_locked()
            return result


class AlarmManager:
    """Deliver independent clock completions without blocking the Tk thread."""

    def __init__(self, player, chime, *, clock=monotonic):
        self.player = player
        self.chime = chime
        self.clock = clock
        self.pending = None

    @property
    def active(self):
        return self.pending is not None or self.player.active

    def stop(self):
        self.pending = None
        self.player.stop()

    def update(self, countdown_done, pomodoro_done, path):
        finished = self.player.poll()
        if finished == (False, True):
            self.chime()
        if countdown_done:
            self.chime()
        if pomodoro_done:
            self.player.stop()
            # Two MessageBeep calls in the same tick can mask one another.
            self.pending = (self.clock() + (.65 if countdown_done else 0), path)
        if self.pending and self.clock() >= self.pending[0]:
            _, path = self.pending
            self.pending = None
            if path:
                self.player.play(path)
            else:
                self.chime()
        return finished
