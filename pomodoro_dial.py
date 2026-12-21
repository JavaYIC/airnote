"""Two independent horizontal minute faders for the native Pomodoro mixer."""
import tkinter as tk
from functools import lru_cache
from math import ceil

from PIL import Image, ImageDraw, ImageFilter, ImageTk

from themes import FONT_BODY, FONT_SMALL, mix_color
from timers import MAX_TIMER_SECONDS

FADER_HEIGHT = 63
FADER_WIDTH = 338
TRACK_X, TRACK_Y = 53, 7
TRACK_HEIGHT = 48
VALUE_SPACE = 84
LED_COUNT = 36
MAX_MINUTES = MAX_TIMER_SECONDS // 60
AA = 4


def fader_limit(minutes: int, *, rest: bool = False) -> int:
    """Start at 60/15 minutes; expand in quarter hours for typed or scrolled values."""
    return max(15 if rest else 60, min(MAX_MINUTES, 15 * ceil(minutes / 15)))


def fader_minutes(x: float, limit: int, width: int = FADER_WIDTH) -> int:
    """Map the knob center (4 px padding + half of 17 px) to an inclusive minute."""
    travel = max(1, width - TRACK_X - VALUE_SPACE - 25)
    position = max(0., min(1., (x - TRACK_X - 12.5) / travel))
    return 1 + int(position * (limit - 1) + .5)


def _box(left, top, right, bottom):
    return round(left * AA), round(top * AA), round(right * AA) - 1, round(bottom * AA) - 1


@lru_cache(maxsize=16)
def _meter(width, bg, ink, rim):
    """Cache only the two endpoints. A drag clips the lit strip over the unlit one."""
    size = width + 4, TRACK_HEIGHT + 4
    base = Image.new("RGB", (size[0] * AA, size[1] * AA), bg)
    draw = ImageDraw.Draw(base)
    draw.rounded_rectangle(_box(1, 1, width + 3, 51), 9 * AA, fill=rim or mix_color(bg, "#ffffff", .1))
    draw.rounded_rectangle(_box(2, 2, width + 2, 50), 8 * AA, fill="#141612",
                           outline="#0d0f0c", width=AA)
    base = base.resize(size, Image.Resampling.LANCZOS)
    bars = Image.new("L", (size[0] * AA, size[1] * AA))
    draw = ImageDraw.Draw(bars)
    pitch = (width - 5) / LED_COUNT
    gap = min(3., pitch * .55)
    for i in range(LED_COUNT):
        x, half = 6 + i * pitch, 10.8 if i % 5 else 14.64
        draw.rounded_rectangle(_box(x, 26 - half, x + pitch - gap, 26 + half), AA, fill=255)
    bars = bars.resize(size, Image.Resampling.LANCZOS)
    dark = base.copy()
    dark.paste("#42443e", mask=bars)
    glow = bars.filter(ImageFilter.GaussianBlur(2)).point(lambda value: value * .25)
    base.paste(ink, mask=glow)
    base.paste(ink, mask=bars)
    return dark, base


@lru_cache(maxsize=3)
def _knob(state):
    """An ivory handle with a recessed center line and a short contact shadow."""
    pressed = state == "pressed"
    tile = Image.new("RGBA", (27 * AA, 48 * AA))
    box = _box(5, 6, 22, 42)
    shadow = ImageDraw.Draw(tile)
    shadow.rounded_rectangle(_box(5, 7, 22, 44), 4 * AA, fill="#000000ac")
    tile = tile.filter(ImageFilter.GaussianBlur((1 if pressed else 2) * AA))
    mask = Image.new("L", tile.size)
    ImageDraw.Draw(mask).rounded_rectangle(box, 4 * AA, fill=255)
    surface = Image.new("RGBA", tile.size)
    draw = ImageDraw.Draw(surface)
    light = "#ffffff" if state == "hover" else "#fdfdf7"
    shade = {"pressed": "#a2a59b", "hover": "#d3d5ca", "normal": "#babcb2"}[state]
    for x in range(box[0], box[2] + 1):
        draw.line((x, box[1], x, box[3]), fill=mix_color(light, shade, (x - box[0]) / (17 * AA)))
    draw.rounded_rectangle(_box(12.5, 14, 14.5, 34), AA, fill="#44483f")
    tile.paste(surface, mask=mask)
    return tile.resize((27, 48), Image.Resampling.LANCZOS)


def _fader_image(width, bg, ink, rim, minutes, limit, state):
    unlit, lit = _meter(width, bg, ink, rim)
    image = unlit.copy()
    cut = round(6 + ceil(minutes * LED_COUNT / limit) * (width - 5) / LED_COUNT - 1.5)
    image.paste(lit.crop((0, 0, cut, image.height)))
    knob = _knob(state)
    x = 1 + round((width - 25) * (minutes - 1) / (limit - 1))
    image.paste(knob, (x, 2), knob)
    return image


class MinuteFader(tk.Canvas):
    """A meter and a native text entry sharing the host's validated minute value."""

    def __init__(self, parent, caption, role, entry_factory, field, minutes):
        super().__init__(parent, width=FADER_WIDTH, height=FADER_HEIGHT, borderwidth=0,
                         highlightthickness=0, takefocus=False)
        self.role = role
        self.rest = field == "short_break_seconds"
        self.minutes = minutes
        self.drag_limit = None
        self.wheel_remainder = 0
        self.hover = False
        self.palette = None
        self.last_key = None
        self.photo = None
        self.width = 0
        self.background = self.create_image(TRACK_X - 2, TRACK_Y - 2, anchor="nw")
        self.caption = self.create_text(1, 31, anchor="w", text=caption, font=FONT_BODY)
        self.unit = self.create_text(0, 37, anchor="e", text="分", font=FONT_SMALL)
        self.entry, self.value = entry_factory(self, field, minutes)
        self.entry.configure(justify="right")
        self.reset_input()
        self.set_width(FADER_WIDTH)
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

    def reset_input(self):
        self.drag_limit = None
        self.wheel_remainder = 0
        self.hover = False
        self.configure(cursor="")
        self.entry.configure(style="Minute.TEntry" if self.rest else "Ready.Minute.TEntry")

    def set_width(self, width):
        width = max(TRACK_X + VALUE_SPACE + 36, width)
        if self.width != width:
            self.width = width
            self.configure(width=width)
            self.coords(self.unit, width - 1, 37)
            self.entry.place(x=width - 76, y=12, width=60, height=40)
            self.redraw()

    def set_palette(self, palette):
        self.palette = palette
        self.configure(bg=palette["bg"])
        self.itemconfigure(self.caption, fill=palette["text"])
        self.itemconfigure(self.unit, fill=palette["muted"])
        self.redraw()

    def redraw(self):
        if self.palette is None:
            return
        t = self.palette
        raw = self.value.get().strip()
        if raw.isdecimal() and len(raw) <= 8 and 1 <= int(raw) <= MAX_MINUTES:
            self.minutes = int(raw)
        font_size = 33 if len(raw) < 3 else 27 if len(raw) == 3 else 23
        if font_size != self._font_size:
            self._font_size = font_size
            self.entry.configure(font=("Bahnschrift", -font_size))
        invalid = self.entry.instate(["invalid"])
        focus = self.entry.instate(["focus"]) and self.entry.cget("style") == "Minute.TEntry"
        rim = t["danger"] if invalid else t["focus"] if focus else None
        ink = t["danger"] if invalid else t[self.role]
        limit = self.drag_limit or fader_limit(self.minutes, rest=self.rest)
        state = "pressed" if self.drag_limit else "hover" if self.hover else "normal"
        key = (self.width - TRACK_X - VALUE_SPACE, t["bg"], ink, rim, min(self.minutes, limit), limit, state)
        if key != self.last_key:
            frame = _fader_image(*key)
            if self.photo is None or self.photo.width() != frame.width:
                self.photo = ImageTk.PhotoImage(frame, master=self)
                self.itemconfigure(self.background, image=self.photo)
            else:
                self.photo.paste(frame)
            self.last_key = key

    def _focus(self, _event):
        self.redraw()

    def _begin_input(self, _event=None):
        if self.entry.cget("style") != "Minute.TEntry":
            self.entry.configure(style="Minute.TEntry")
            self.redraw()

    def _edit_number(self, _event):
        # First click selects the number for replacement. Subsequent clicks
        # retain the normal caret, range selection and clipboard bindings.
        if not self.entry.instate(["focus"]) or self.entry.cget("style") == "Ready.Minute.TEntry":
            self._begin_input()
            self.entry.focus_set()
            self.entry.selection_range(0, "end")
            return "break"

    def _on_track(self, x):
        return TRACK_X <= x < self.width - VALUE_SPACE

    def _motion(self, event):
        hover = self._on_track(event.x)
        if hover != self.hover:
            self.hover = hover
            self.configure(cursor="sb_h_double_arrow" if hover else "")
            self.redraw()

    def _leave(self, event):
        if self.hover:
            self.configure(cursor="")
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
        if not self._on_track(event.x):
            self.entry.selection_range(0, "end")
            return
        self.entry.selection_clear()
        self.drag_limit = fader_limit(self.minutes, rest=self.rest)
        self._drag(event)
        self.redraw()

    def _drag(self, event):
        if self.drag_limit:
            self._set(fader_minutes(event.x, self.drag_limit, self.width))

    def _release(self, event):
        if self.drag_limit:
            self._drag(event)
            self.drag_limit = None
            self.redraw()
