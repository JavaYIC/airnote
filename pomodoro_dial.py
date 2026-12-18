"""Interactive minute dials for the native NotePop Pomodoro editor."""
import tkinter as tk
from functools import lru_cache
from math import atan2, ceil, cos, degrees, hypot, radians, sin

from PIL import Image, ImageDraw, ImageFilter, ImageTk

from themes import FONT_SMALL, mix_color
from timers import MAX_TIMER_SECONDS

DIAL_SIZE = 168
CENTER = DIAL_SIZE / 2
SPAN = 288
MAX_MINUTES = MAX_TIMER_SECONDS // 60
AA = 4


def dial_limit(minutes: int) -> int:
    """Each turn spans one hour, or enough whole hours for a custom duration."""
    return max(60, min(MAX_MINUTES, 60 * ceil(minutes / 60)))


def dial_minutes(x: float, y: float, limit: int, previous: int) -> int:
    """Read the clockwise sweep. The gap below the dial sticks to the nearest stop."""
    dx, dy = x - CENTER, y - CENTER
    if hypot(dx, dy) < 12:
        return previous
    angle = degrees(atan2(dx, -dy))
    if abs(angle) > SPAN / 2:
        if abs(angle) > 172:
            return limit if previous > limit / 2 else 1
        return limit if angle > 0 else 1
    return max(1, min(limit, int((angle / SPAN + .5) * limit + .5)))


def _box(x, y, radius):
    return tuple(round(v * AA) for v in (x - radius, y - radius, x + radius, y + radius))


def _point(angle, length):
    rad = radians(angle)
    return CENTER + sin(rad) * length, CENTER - cos(rad) * length


@lru_cache(maxsize=8)
def _dial_base(surface, track, core, light):
    """Prepare the recessed arc and soft contact shadow once per palette."""
    size = DIAL_SIZE * AA
    ring = Image.new("RGB", (size, size), surface)
    mask = Image.new("L", ring.size)
    ImageDraw.Draw(mask).ellipse(_box(CENTER, CENTER + 3, 55), 28 if light else 55)
    ring.paste("#261d12" if light else "#000000", mask=mask.filter(ImageFilter.GaussianBlur(4 * AA)))
    draw = ImageDraw.Draw(ring)
    draw.arc(_box(CENTER, CENTER, 79), -90 - SPAN / 2, -90 + SPAN / 2, fill=track, width=3 * AA)
    # Keep the field under the actual ttk.Entry completely flat.
    draw.ellipse(_box(CENTER, CENTER, 55), fill=core)
    draw.arc(_box(CENTER, CENTER, 55), 165, 310,
             fill=mix_color(core, "#ffffff", .12), width=AA)
    return ring


@lru_cache(maxsize=48)
def _dial_image(surface, track, core, tick, accent, light, fraction, highlight):
    ring = _dial_base(surface, track, core, light).copy()
    draw = ImageDraw.Draw(ring)
    angle = (fraction - .5) * SPAN
    draw.arc(_box(CENTER, CENTER, 79), -90 - SPAN / 2, angle - 90, fill=accent, width=3 * AA)
    for index in range(61):
        a = (index / 60 - .5) * SPAN
        major = index % 5 == 0
        start = _point(a, 70)
        end = _point(a, 61 if major else 65.5)
        color = accent if index / 60 <= fraction else tick
        draw.line(tuple(round(v * AA) for v in (*start, *end)), fill=color, width=7 if major else 5)
    x, y = _point(angle, 77.5)
    if highlight:
        draw.ellipse(_box(x, y, 10), fill=mix_color(surface, accent, .2))
    draw.ellipse(_box(x, y, 8), fill=surface)
    draw.ellipse(_box(x, y, 5), fill=accent)
    return ring.resize((DIAL_SIZE, DIAL_SIZE), Image.Resampling.LANCZOS)


class MinuteDial(tk.Canvas):
    """A ring around a real editable field. The host owns the value and validation."""

    def __init__(self, parent, caption, role, entry_factory, field, minutes):
        super().__init__(parent, width=DIAL_SIZE, height=DIAL_SIZE, borderwidth=0,
                         highlightthickness=0, takefocus=False)
        self.role = role
        self.minutes = minutes
        self.drag_limit = None
        self.wheel_remainder = 0
        self.hover = False
        self.palette = None
        self.last_key = None
        self.photo = None
        self.background = self.create_image(0, 0, anchor="nw")
        self.caption = self.create_text(CENTER, 53, text=caption, font=FONT_SMALL)
        self.unit = self.create_text(CENTER, 115, text="分钟", font=(FONT_SMALL[0], -11))
        self.entry, self.value = entry_factory(self, field, minutes)
        self.entry.configure(style="Ready.Minute.TEntry" if role == "amber" else "Minute.TEntry",
                             justify="center")
        self.entry.place(x=45, y=60, width=78, height=48)
        self.entry.bind("<Up>", lambda e: self._step(5 if e.state & 1 else 1))
        self.entry.bind("<Down>", lambda e: self._step(-5 if e.state & 1 else -1))
        self.entry.bind("<Prior>", lambda e: self._step(5))
        self.entry.bind("<Next>", lambda e: self._step(-5))
        self.entry.bind("<FocusIn>", self._focus, add="+")
        self.entry.bind("<FocusOut>", self._focus, add="+")
        self.entry.bind("<ButtonPress-1>", self._edit_number)
        for sequence in ("<KeyPress>", "<FocusOut>"):
            self.entry.bind(sequence, self._begin_input, add="+")
        for widget in (self, self.entry):
            widget.bind("<MouseWheel>", self._wheel)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Unmap>", self._leave)
        self._font_size = 0

    def set_palette(self, palette):
        self.palette = palette
        self.configure(bg=palette["bg"])
        self.itemconfigure(self.caption, fill=palette[self.role])
        self.itemconfigure(self.unit, fill=palette["muted"])
        self.redraw()

    def redraw(self):
        if self.palette is None:
            return
        t = self.palette
        raw = self.value.get().strip()
        if raw.isdecimal() and len(raw) <= 8 and 1 <= int(raw) <= MAX_MINUTES:
            self.minutes = int(raw)
        font_size = 36 if len(raw) < 3 else 32 if len(raw) == 3 else 26
        if font_size != self._font_size:
            self._font_size = font_size
            self.entry.configure(font=("Segoe UI Semibold", -font_size))
        fraction = self.minutes / (self.drag_limit or dial_limit(self.minutes))
        accent = t["danger"] if self.entry.instate(["invalid"]) else t[self.role]
        key = (t["bg"], t["border"], t["core"], t["tick"], accent, t["mode"] == "light",
               fraction, bool(self.hover or self.drag_limit or self.entry.instate(["focus"])))
        if key != self.last_key:
            self.photo = ImageTk.PhotoImage(_dial_image(*key), master=self)
            self.itemconfigure(self.background, image=self.photo)
            self.last_key = key

    def _focus(self, _event):
        self.redraw()

    def _begin_input(self, _event=None):
        if self.entry.cget("style") != "Minute.TEntry":
            self.entry.configure(style="Minute.TEntry")

    def _edit_number(self, _event):
        # First click selects the number for replacement. Subsequent clicks
        # retain the normal caret, range selection and clipboard bindings.
        if not self.entry.instate(["focus"]) or self.entry.cget("style") == "Ready.Minute.TEntry":
            self._begin_input()
            self.entry.focus_set()
            self.entry.selection_range(0, "end")
            return "break"

    def _motion(self, event):
        on_ring = hypot(event.x - CENTER, event.y - CENTER) >= 55
        if on_ring != self.hover:
            self.hover = on_ring
            self.configure(cursor="hand2" if on_ring else "xterm")
            self.redraw()

    def _leave(self, event):
        self.hover = False
        if event.type == tk.EventType.Unmap:
            self.drag_limit = None
        self.redraw()

    def _set(self, minutes):
        minutes = max(1, min(MAX_MINUTES, minutes))
        if self.value.get() != str(minutes):
            self.value.set(str(minutes))

    def _nudge(self, delta):
        raw = self.value.get().strip()
        start = int(raw) if raw.isdecimal() and len(raw) <= 8 else self.minutes
        self._set(start + delta)

    def _step(self, delta):
        self._begin_input()
        self._nudge(delta)
        self.entry.selection_range(0, "end")
        return "break"

    def _wheel(self, event):
        if event.state & 4:
            return None
        self.wheel_remainder += event.delta
        steps = int(self.wheel_remainder / 120)
        if steps:
            self.wheel_remainder -= steps * 120
            self._nudge(steps)
        return "break"

    def _press(self, event):
        self._begin_input()
        self.entry.focus_set()
        if hypot(event.x - CENTER, event.y - CENTER) < 55:
            self.entry.selection_range(0, "end")
            return
        self.entry.selection_clear()
        self.drag_limit = dial_limit(self.minutes)
        self._drag(event)

    def _drag(self, event):
        if self.drag_limit:
            self._set(dial_minutes(event.x, event.y, self.drag_limit, self.minutes))

    def _release(self, event):
        if self.drag_limit:
            self._drag(event)
            self.drag_limit = None
            self.redraw()
