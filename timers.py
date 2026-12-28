"""Pauseable countdown and Pomodoro timers driven by a monotonic clock."""
from copy import copy
from math import ceil
from time import monotonic

MAX_TIMER_SECONDS = 86400
MAX_FOCUS_ROUNDS = 99

DEFAULT_TIMER_SETTINGS = {
    "countdown_seconds": 300,
    "focus_seconds": 1500,
    "short_break_seconds": 300,
    "long_break_seconds": 900,
    "long_break_every": 4,
}
POMODORO_OPTIONS = {"auto_start_break": True, "long_break_enabled": False}


def timer_preferences(saved):
    """New clocks use a focus/rest pair. Preserve the schedule of older clocks."""
    values = DEFAULT_TIMER_SETTINGS.copy()
    if not (values.keys() - {"countdown_seconds"}).intersection(saved):
        values.update(POMODORO_OPTIONS)
    values.update(saved)
    return values


class TimerInputError(ValueError):
    """The field to focus and the correction to show in the timer editor."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def parse_timer_fields(kind: str, fields: dict[str, str], *, long_break_enabled=True) -> dict[str, int]:
    def number(key: str, label: str, minimum: int, maximum: int) -> int:
        raw = fields[key].strip()
        if not raw.isdecimal() or len(raw) > 8:
            raise TimerInputError(key, f"请为{label}填写整数")
        value = int(raw)
        if not minimum <= value <= maximum:
            raise TimerInputError(key, f"{label}范围为 {minimum}–{maximum}")
        return value

    if kind == "countdown":
        minutes = number("minutes", "分钟", 0, MAX_TIMER_SECONDS // 60)
        seconds = number("seconds", "秒数", 0, 59)
        total = minutes * 60 + seconds
        if not 1 <= total <= MAX_TIMER_SECONDS:
            raise TimerInputError("seconds", "倒计时至少 1 秒，最多 24 小时")
        return {"countdown_seconds": total}
    if kind != "pomodoro":
        raise ValueError("未知计时类型")
    values = {key: 60 * number(key, label, 1, MAX_TIMER_SECONDS // 60)
              for key, label in (("focus_seconds", "专注分钟数"), ("short_break_seconds", "休息分钟数"))}
    if long_break_enabled:
        values["long_break_seconds"] = 60 * number("long_break_seconds", "长休分钟数", 1, MAX_TIMER_SECONDS // 60)
        values["long_break_every"] = number("long_break_every", "长休间隔轮数", 1, MAX_FOCUS_ROUNDS)
    return values


def format_time(seconds):
    """Format remaining seconds, keeping a partial second visible."""
    minutes, seconds = divmod(max(0, ceil(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


class Timer:
    """Track a timer independently of how often its display is refreshed."""

    _deadline: float | None
    _remaining: float
    _active: bool

    def __init__(self, kind, settings=None, *, clock=monotonic):
        if kind not in ("countdown", "pomodoro"):
            raise ValueError(f"Unknown timer kind: {kind}")

        self.kind = kind
        self.phase = "countdown" if kind == "countdown" else "focus"
        self.completed_focus = 0
        # A legacy clock waited between phases and took a long break every N rounds.
        self.auto_start_break = False
        self.long_break_enabled = True
        self._clock = clock
        self._settings = DEFAULT_TIMER_SETTINGS.copy()
        self.reset()
        if settings is not None:
            self.configure(settings)

    @property
    def running(self):
        return self._deadline is not None

    @property
    def started(self):
        """Includes a paused phase with progress to preserve."""
        return self._active

    @property
    def seconds_left(self):
        return ceil(self._time_left())

    def _time_left(self):
        if self._deadline is not None:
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

    def checkpoint(self, *, closing=False):
        """Persist progress only. A monotonic deadline cannot cross a reboot."""
        if not self._active and not self.completed_focus and self._remaining == self._duration():
            return None
        return {"phase": self.phase, "rounds": self.completed_focus, "active": self.started,
                "running": self.running and not closing, "remaining": self._time_left()}

    def restore(self, state, elapsed):
        """Settle missed deadlines silently, then wait for an explicit resume."""
        if not isinstance(state, dict):
            raise TypeError("计时进度格式错误")
        phase, count = state.get("phase"), state.get("rounds")
        seconds = state.get("remaining")
        active, running = state.get("active"), state.get("running")
        allowed = ("countdown",) if self.kind == "countdown" else ("focus", "short_break", "long_break")
        if (not isinstance(phase, str) or phase not in allowed
                or type(count) is not int or not 0 <= count < 2**31
                or (self.kind == "countdown" and count != 0)
                or not isinstance(seconds, (int, float)) or isinstance(seconds, bool)
                or not 0 <= seconds <= MAX_TIMER_SECONDS
                or type(active) is not bool or type(running) is not bool or (running and not active)):
            raise ValueError("计时进度值无效")
        self.phase = phase
        self.completed_focus = count
        self.reset()
        if not active:
            if phase == "countdown" and seconds == 0:
                self._remaining = 0
            return
        self._active = True
        self._remaining = seconds
        if running:
            self._deadline = self._clock() + seconds - elapsed
        self.tick()
        self.pause()

    def configure(self, settings):
        """Update settings while preserving a phase that has already started."""
        previous_duration = self._duration()
        updated = self._settings.copy()
        for name in updated:
            value = settings.get(name, updated[name])
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
            updated[name] = value
        auto_start = settings.get("auto_start_break", self.auto_start_break)
        long_break = settings.get("long_break_enabled", self.long_break_enabled)
        if type(auto_start) is not bool or type(long_break) is not bool:
            raise ValueError("Pomodoro options must be booleans")
        self._settings = updated
        self.auto_start_break = auto_start
        self.long_break_enabled = long_break
        if not self._active and self._remaining == previous_duration:
            self._remaining = self._duration()

    def tick(self):
        """Signal completion once. Only breaks can start automatically."""
        if not self._active:
            return None
        deadline = self._deadline
        now = self._clock() if deadline is not None else 0
        remaining = deadline - now if deadline is not None else self._remaining
        if remaining > 0:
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
            take_long_break = self.long_break_enabled and self.completed_focus % every == 0
            self.phase = "long_break" if take_long_break else "short_break"
            if self.auto_start_break and deadline is not None:
                # Anchor rest to the actual focus deadline, even after delayed
                # UI ticks. Waking after both phases must not invent more work.
                self._remaining = self._duration()
                self._deadline = deadline + self._remaining
                if now < self._deadline:
                    return completed
                self.phase = "focus"
        else:
            self.phase = "focus"
        self.reset()
        return completed


class TimerService:
    """Settle both clocks before applying a command, independent of the UI loop."""

    def __init__(self, saved, *, clock=monotonic):
        preferences = timer_preferences(saved)
        self.clocks = {kind: Timer(kind, preferences, clock=clock) for kind in ("countdown", "pomodoro")}

    def checkpoint(self, *, closing=False):
        return {key: state for key, timer in self.clocks.items()
                if (state := timer.checkpoint(closing=closing)) is not None}

    def restore(self, states, elapsed):
        if not isinstance(states, dict) or states.keys() - self.clocks.keys():
            raise ValueError("无法识别的计时器")
        # Don't partially restore the first clock if the second is malformed.
        restored = {}
        for key, state in states.items():
            timer = copy(self.clocks[key])
            timer.restore(state, max(0, elapsed))
            restored[key] = timer
        self.clocks.update(restored)

    def advance(self, kind=None, action=None, settings=None):
        if action not in (None, "toggle", "pause", "configure", "reset", "restart"):
            raise ValueError("Unknown timer command")
        if action and kind not in self.clocks:
            raise ValueError("Missing timer")
        ended = {name: phase for name, timer in self.clocks.items() if (phase := timer.tick())}
        if not action:
            return ended
        timer = self.clocks[kind]
        if action == "pause":
            timer.pause()
        elif action == "toggle":
            # A click on the last displayed second acknowledges the old phase.
            # Never pause an automatic break which the user hasn't seen yet.
            if kind not in ended:
                timer.toggle()
                if phase := timer.tick():
                    ended[kind] = phase
        else:
            if settings is not None:
                timer.configure(settings)
            if action in ("reset", "restart"):
                timer.reset()
            if action == "restart":
                timer.start()
        return ended
