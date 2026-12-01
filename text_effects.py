"""Native Tk rendering for the staggered, rainbow jelly text style."""
from functools import lru_cache
from math import cos, radians, sin
from time import monotonic
import tkinter.font as tkfont
from unicodedata import bidirectional, category

MAX_EFFECT_CHARS = 2400
MAX_MOVING_GLYPHS = 240
FRAME_MS = 33
PERIOD = 1.5
PHASE_STEP = 0.13
KEYFRAMES = (
    (0.00, 0.00, 0.92),
    (0.35, -1.00, 1.08),
    (0.70, 0.00, 0.86),
    (0.85, -0.15, 1.02),
    (1.00, 0.00, 0.92),
)


def glyph_clusters(text):
    """Keep combining marks, emoji modifiers and joined emoji together."""
    cluster = ""
    for character in text:
        point = ord(character)
        joins = (
            cluster
            and (category(character) in ("Mn", "Mc", "Me") or character == "\u200d"
                 or cluster.endswith("\u200d") or 0x1F3FB <= point <= 0x1F3FF
                 or (0x1F1E6 <= point <= 0x1F1FF and len(cluster) == 1
                     and 0x1F1E6 <= ord(cluster) <= 0x1F1FF))
        )
        if joins:
            cluster += character
        else:
            if cluster:
                yield cluster
            cluster = character
    if cluster:
        yield cluster


@lru_cache(maxsize=60)
def _rainbow_color(hue):
    """Convert the demo's OKLCH colors to the opaque sRGB used by Tk."""
    lightness, chroma, angle = 0.8, 0.19, radians(hue)
    a, b = chroma * cos(angle), chroma * sin(angle)
    l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    rgb = (
        4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    )
    channels = []
    for linear in rgb:
        linear = min(1, max(0, linear))
        srgb = 12.92 * linear if linear <= 0.0031308 else 1.055 * linear ** (1 / 2.4) - 0.055
        channels.append(round(srgb * 255))
    return "#{:02x}{:02x}{:02x}".format(*channels)


def jelly_color(index):
    return _rainbow_color((index * 42) % 360)


def supports_glyph_effect(text):
    """Preserve native shaping for bidirectional text and bound renderer work."""
    return len(text) <= MAX_EFFECT_CHARS and not any(bidirectional(ch) in ("R", "AL") for ch in text)


def _wrapped_rows(text, available, advance):
    """Wrap on spaces when possible, then between glyphs in long words."""
    for paragraph in text.expandtabs(8).split("\n"):
        row, used, break_after = [], 0, 0
        for glyph in glyph_clusters(paragraph):
            width = advance(glyph)
            if row and used + width > available:
                cut = break_after or len(row)
                yield row[:cut]
                row = row[cut:]
                used = sum(cell_width for _, cell_width in row)
                break_after = 0
                if row and used + width > available:
                    yield row
                    row, used = [], 0
            row.append((glyph, width))
            used += width
            if glyph.isspace():
                break_after = len(row)
        yield row


def _pose(phase):
    for previous, following in zip(KEYFRAMES, KEYFRAMES[1:]):
        if phase <= following[0]:
            time = (phase - previous[0]) / (following[0] - previous[0])
            blend = time * time * (3 - 2 * time)
            return (previous[1] + (following[1] - previous[1]) * blend,
                    previous[2] + (following[2] - previous[2]) * blend)
    return 0, 0.92


class JellyText:
    """Own the visible animation, with geometry independent of its frames."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.glyphs = {}
        self.fonts = {}
        self.font_signature = None
        self.job = None
        self.animated = True
        self.start = monotonic()

    def stop(self):
        if self.job is not None:
            self.canvas.after_cancel(self.job)
            self.job = None

    def clear(self):
        self.stop()
        self.glyphs.clear()

    def resume(self):
        if self.job is None and self.animated and self.glyphs and self.canvas.winfo_ismapped():
            self.job = self.canvas.after(FRAME_MS, self._draw_frame)

    def _configure_fonts(self, font):
        options = font.configure()
        signature = tuple(options.items())
        if signature != self.font_signature:
            self.font_signature = signature
            self.fonts.clear()
            self.font_options = {**options, "weight": "bold"}
            self.size = abs(int(options["size"]))
            self.lift = max(3, round(self.size * 0.27))
            largest = self._font(round(self.size * 1.08))
            self.row_height = self.lift + largest.metrics("linespace") + 3
            self.widths = {}

    def _font(self, size):
        if size not in self.fonts:
            self.fonts[size] = tkfont.Font(root=self.canvas, **{**self.font_options, "size": -size})
        return self.fonts[size]

    def _advance(self, glyph):
        if glyph not in self.widths:
            largest = self._font(round(self.size * 1.08))
            self.widths[glyph] = max(1, largest.measure(glyph) + round(self.size * 0.02))
        return self.widths[glyph]

    def draw(self, text, x, y, available, font, _theme=None):
        self._configure_fonts(font)
        static_font = self._font(self.size)
        right, bottom = x, y
        for row in _wrapped_rows(text, max(1, available), self._advance):
            bottom += self.row_height
            left = x
            for glyph, width in row:
                if not glyph.isspace():
                    index = len(self.glyphs)
                    center = left + width / 2
                    item = self.canvas.create_text(center, bottom - 2, text=glyph, anchor="s",
                                                   font=static_font, fill=jelly_color(index), tags=("jelly_text",))
                    self.glyphs[item] = center, bottom - 2, index
                left += width
            right = max(right, left)
        # This invisible layout item reserves the peak bounds without drawing
        # any surface or changing the overlay's transparent hit area.
        self.canvas.create_rectangle(x, y, right + 1, bottom, fill="", outline="")
        return bottom

    def _draw_frame(self):
        self.job = None
        if not self.canvas.winfo_ismapped():
            return
        top = self.canvas.canvasy(0) - self.row_height
        bottom = top + self.canvas.winfo_height() + self.row_height * 2
        visible = self.canvas.find_overlapping(0, top, self.canvas.winfo_width(), bottom)
        elapsed = (monotonic() - self.start) % PERIOD
        count = 0
        for item in visible:
            if item not in self.glyphs:
                continue
            center, baseline, index = self.glyphs[item]
            phase = ((elapsed + index * PHASE_STEP) % PERIOD) / PERIOD
            offset, stretch = _pose(phase)
            size = max(1, round(self.size * stretch))
            self.canvas.coords(item, center, baseline + round(self.lift * offset))
            self.canvas.itemconfigure(item, font=self._font(size))
            count += 1
            if count >= MAX_MOVING_GLYPHS:
                break
        self.resume()
