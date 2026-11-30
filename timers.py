"""Pauseable countdown and Pomodoro timers driven by a monotonic clock."""
from math import ceil
from time import monotonic


DEFAULT_TIMER_SETTINGS = {
    "countdown_seconds": 300,
    "focus_seconds": 1500,
    "short_break_seconds": 300,
    "long_break_seconds": 900,
    "long_break_every": 4,
}


def format_time(seconds):
    """Format remaining seconds, keeping a partial second visible."""
    minutes, seconds = divmod(max(0, ceil(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


class Timer:
    """Track a timer independently of how often its display is refreshed."""

    def __init__(self, kind, settings=None, *, clock=monotonic):
        if kind not in ("countdown", "pomodoro"):
            raise ValueError(f"Unknown timer kind: {kind}")

        self.kind = kind
        self.phase = "countdown" if kind == "countdown" else "focus"
        self.completed_focus = 0
        self._clock = clock
        self._settings = DEFAULT_TIMER_SETTINGS.copy()
        self.reset()
        if settings is not None:
            self.configure(settings)

    @property
    def running(self):
        return self._deadline is not None

    @property
    def seconds_left(self):
        return ceil(self._time_left())

    def _time_left(self):
        if self.running:
            return max(0, self._deadline - self._clock())
        return self._remaining

    def _duration(self):
        return self._settings[f"{self.phase}_seconds"]

    def start(self):
        """Resume or start a fresh countdown after completion."""
        if self.running or (self._active and self._remaining == 0):
            return False
        if self._remaining == 0:
            self._remaining = self._duration()
        self._active = True
        self._deadline = self._clock() + self._remaining
        return True

    def pause(self):
        if not self.running:
            return False
        self._remaining = self._time_left()
        self._deadline = None
        return True

    def toggle(self):
        return self.pause() if self.running else self.start()

    def reset(self):
        """Pause and restore the current phase without discarding the focus count."""
        self._deadline = None
        self._remaining = self._duration()
        self._active = False

    def configure(self, settings):
        """Update settings while preserving a phase that has already started."""
        previous_duration = self._duration()
        updated = self._settings.copy()
        for name in updated:
            value = settings.get(name, updated[name])
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
            updated[name] = value
        self._settings = updated
        if not self._active and self._remaining == previous_duration:
            self._remaining = self._duration()

    def tick(self):
        """Return the completed phase once and leave the next phase ready to start."""
        if not self._active or self._time_left() > 0:
            return None

        completed = self.phase
        if self.kind == "countdown":
            self._deadline = None
            self._remaining = 0
            self._active = False
            return completed

        if completed == "focus":
            self.completed_focus += 1
            every = self._settings["long_break_every"]
            self.phase = "short_break" if self.completed_focus % every else "long_break"
        else:
            self.phase = "focus"
        self.reset()
        return completed
