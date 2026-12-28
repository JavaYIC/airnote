"""Small, separate checkpoints. Never rewrite notes for a clock tick."""
import json
from hashlib import sha256
from pathlib import Path
from time import time

from model import atomic_write


class TimerSession:
    def __init__(self, folder, *, wall_clock=time):
        self.path = Path(folder) / "timer-session.json"
        self.wall_clock = wall_clock
        self.error = ""
        self._revision = None
        self._saved = {}
        self._invalid = None

    def load(self, service):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return
        except OSError as error:
            self.error = str(error)
            return
        self._revision = sha256(raw).digest()
        try:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
                raise ValueError("不支持的计时进度格式")
            saved_at = data.get("saved_at")
            if (not isinstance(saved_at, (int, float)) or isinstance(saved_at, bool)
                    or not 0 <= saved_at <= 253402300799):
                raise ValueError("计时进度日期无效")
            service.restore(data.get("clocks"), self.wall_clock() - saved_at)
        except (TypeError, ValueError, RecursionError) as error:
            self.error = str(error)
            self._invalid = raw
            return
        self._saved = data["clocks"]
        # Freeze a recovered running clock immediately, even on a second crash.
        self.save(service.checkpoint())

    def save(self, states):
        if states == self._saved:
            return True
        try:
            if self._invalid is not None:
                digest = sha256(self._invalid).hexdigest()[:16]
                backup = self.path.with_name(f"timer-session-{digest}.bak")
                if not backup.exists() or backup.read_bytes() != self._invalid:
                    atomic_write(backup, self._invalid, expected_revision=None)
            raw = json.dumps({"version": 1, "saved_at": self.wall_clock(), "clocks": states},
                             allow_nan=False).encode("utf-8")
            atomic_write(self.path, raw, expected_revision=self._revision)
        except (OSError, ValueError) as error:
            self.error = str(error)
            return False
        self._saved = states
        self._revision = sha256(raw).digest()
        self._invalid = None
        self.error = ""
        return True
