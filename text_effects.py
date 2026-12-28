"""Native rendering for the staggered wave and rainbow jelly text styles."""
import tkinter.font as tkfont
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from math import ceil, cos, radians, sin
from time import monotonic
from unicodedata import bidirectional, category

from PIL import Image, ImageFilter

from glyph_bitmap import text_mask
from raster_surface import RasterFrame
from themes import mix_color

MAX_EFFECT_CHARS = 2400
MAX_MOVING_GLYPHS = 240
FRAME_MS = 33
KEYFRAMES = (
    (0.00, 0.00, 1.04, 0.92),
    (0.35, -1.00, 0.94, 1.08),
    (0.70, 0.00, 1.10, 0.86),
    (0.85, -0.15, 0.98, 1.02),
    (1.00, 0.00, 1.04, 0.92),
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


@lru_cache(maxsize=64)
def _oklch_color(lightness, chroma, hue):
    """Convert the demo's OKLCH colors to sRGB."""
    angle = radians(hue)
    a, b = chroma * cos(angle), chroma * sin(angle)
    long = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    medium = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    short = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    rgb = (
        4.0767416621 * long - 3.3077115913 * medium + 0.2309699292 * short,
        -1.2684380046 * long + 2.6097574011 * medium - 0.3413193965 * short,
        -0.0041960863 * long - 0.7034186147 * medium + 1.7076147010 * short,
    )
    channels = []
    for linear in rgb:
        linear = min(1, max(0, linear))
        srgb = 12.92 * linear if linear <= 0.0031308 else 1.055 * linear ** (1 / 2.4) - 0.055
        channels.append(round(srgb * 255))
    return "#{:02x}{:02x}{:02x}".format(*channels)


def jelly_color(index, color=None):
    rainbow = _oklch_color(.8, .19, (index * 42) % 360)
    return mix_color(color, rainbow, .18) if color else rainbow


def wave_color(theme, color=None):
    """Use the demo's teal and a brighter teal on dark desktops."""
    if color:
        return color
    if theme and theme["mode"] == "dark":
        return _oklch_color(.79, .1, 220)
    return _oklch_color(.52, .12, 220)


def supports_glyph_effect(text):
    """Preserve native shaping for bidirectional text and bound renderer work."""
    return len(text) <= MAX_EFFECT_CHARS and not any(bidirectional(ch) in ("R", "AL") for ch in text)


def _wrapped_rows(text, available, advance):
    """Wrap on spaces when possible, then between glyphs in long words."""
    for paragraph in text.expandtabs(8).split("\n"):
        row: list[tuple[str, int]] = []
        used, break_after = 0, 0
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


def _ease(amount):
    return amount * amount * (3 - 2 * amount)


@lru_cache(maxsize=256)
def _sprite(text, family, size, weight, ink, shadow):
    if any(ord(char) > 0xffff or char == "\u200d" for char in text):
        return None
    try:
        mask = text_mask(text, family, size, weight=weight)
    except OSError:
        return None
    alpha = Image.frombytes("L", (mask.width, mask.height), mask.pixels)
    if not alpha.getbbox():
        return None
    glyph = Image.new("RGBA", alpha.size, ink)
    glyph.putalpha(alpha)
    if not shadow:
        return glyph
    drop = max(1, round(size * .07))
    layer = Image.new("RGBA", (glyph.width + 2 * shadow, glyph.height + 2 * shadow))
    silhouette = Image.new("L", layer.size)
    silhouette.paste(alpha, (shadow, shadow + drop))
    layer.putalpha(silhouette.filter(ImageFilter.GaussianBlur(shadow / 2)).point(lambda v: round(v * .35)))
    layer.alpha_composite(glyph, (shadow, shadow))
    return layer


@dataclass
class _Glyph:
    center: float
    baseline: int
    sprite: Image.Image | None
    tile: RasterFrame | None
    item: int | None


class _StaggeredText(ABC):
    """Lay out the glyphs once, reserving room for their largest pose."""

    tag: str
    period: float
    phase_step: float
    weight: int
    lift_ratio: float
    peak_width: float
    peak_height: float
    letter_spacing: float
    has_shadow: bool

    @staticmethod
    @abstractmethod
    def _color(index, theme, color): ...

    @staticmethod
    @abstractmethod
    def _pose(phase): ...

    def __init__(self, canvas):
        self.canvas = canvas
        self.glyphs = []
        self.frames = []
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
        self.frames.clear()
        self.start = monotonic()

    def resume(self):
        self.canvas.raster.present(self.frames)
        self._schedule()

    def _schedule(self):
        if self.job is None and self.animated and self.glyphs and self.canvas.winfo_ismapped():
            self.job = self.canvas.schedule_frame(FRAME_MS, self._draw_frame)

    def _configure_fonts(self, font):
        options = font.configure()
        signature = tuple(options.items())
        if signature != self.font_signature:
            self.font_signature = signature
            self.fonts.clear()
            self.font_options = {**options, "weight": "bold"}
            size = int(options["size"])
            self.size = max(1, round(self.canvas.winfo_fpixels(f"{size}p"))) if size > 0 else abs(size)
            self.family = self._font(self.size).actual("family")
            self.lift = max(3, round(self.size * self.lift_ratio))
            self.shadow = max(3, round(self.size * .18)) if self.has_shadow else 0
            self.inset = ceil((self.shadow + 2) * self.peak_width)
            self.below_baseline = ceil(self.shadow * self.peak_height) + 2
            line_space = self._font(self.size).metrics("linespace")
            self.row_height = self.lift + ceil((line_space + self.shadow) * self.peak_height) + self.below_baseline + 6
            self.widths = {}

    def _font(self, size):
        if size not in self.fonts:
            self.fonts[size] = tkfont.Font(root=self.canvas, **{**self.font_options, "size": -size})
        return self.fonts[size]

    def _advance(self, glyph):
        if glyph not in self.widths:
            width = self._font(self.size).measure(glyph)
            self.widths[glyph] = max(1, ceil(width * self.peak_width + self.size * self.letter_spacing))
        return self.widths[glyph]

    def draw(self, text, x, y, available, font, theme=None, *, color=None):
        self._configure_fonts(font)
        right, bottom = x, y
        for row in _wrapped_rows(text, max(1, available - 2 * self.inset), self._advance):
            bottom += self.row_height
            left = x + self.inset
            for glyph, width in row:
                if not glyph.isspace():
                    ink = self._color(len(self.glyphs), theme, color)
                    center = left + width / 2
                    baseline = bottom - self.below_baseline
                    sprite = _sprite(glyph, self.family, self.size, self.weight, ink, self.shadow)
                    if sprite is None:
                        item = self.canvas.create_text(center, baseline, text=glyph, anchor="s",
                                                       font=self._font(self.size), fill=ink, tags=(self.tag,))
                        self.glyphs.append(_Glyph(center, baseline, None, None, item))
                    else:
                        tile = RasterFrame(round(center - sprite.width / 2), baseline - sprite.height + self.shadow,
                                           sprite)
                        self.frames.append(tile)
                        self.glyphs.append(_Glyph(center, baseline, sprite, tile, None))
                left += width
            right = max(right, left + self.inset)
        # This invisible layout item reserves the peak bounds without drawing
        # any surface or changing the overlay's transparent hit area.
        self.canvas.create_rectangle(x, y, min(x + available, right + 1), bottom, fill="", outline="",
                                     tags=(self.tag,))
        return bottom

    def _draw_frame(self):
        self.job = None
        if not self.canvas.winfo_ismapped():
            return
        top = self.canvas.canvasy(0) - self.row_height
        bottom = top + self.canvas.winfo_height() + self.row_height * 2
        elapsed = (monotonic() - self.start) % self.period
        count = 0
        for index, glyph in enumerate(self.glyphs):
            if glyph.baseline < top or glyph.baseline > bottom:
                continue
            phase = ((elapsed + index * self.phase_step) % self.period) / self.period
            offset, stretch_x, stretch_y = self._pose(phase)
            baseline = glyph.baseline + round(self.lift * offset)
            if glyph.tile is None:
                self.canvas.coords(glyph.item, glyph.center, baseline)
                if self.peak_height != 1:
                    self.canvas.itemconfigure(glyph.item, font=self._font(max(1, round(self.size * stretch_y))))
            else:
                size = (max(1, round(glyph.sprite.width * stretch_x)), max(1, round(glyph.sprite.height * stretch_y)))
                if glyph.tile.frame.size != size:
                    glyph.tile.frame = glyph.sprite.resize(size, Image.Resampling.BICUBIC)
                glyph.tile.x = round(glyph.center - size[0] / 2)
                glyph.tile.y = baseline - size[1] + round(self.shadow * stretch_y)
            count += 1
            if count >= MAX_MOVING_GLYPHS:
                break
        if self.frames:
            self.canvas.raster.present()
        self._schedule()


class WaveText(_StaggeredText):
    tag = "wave_text"
    period = 1.6
    phase_step = .12
    weight = 600
    lift_ratio = .24
    peak_width = peak_height = 1
    letter_spacing = .01
    has_shadow = False

    @staticmethod
    def _color(_index, theme, color):
        return wave_color(theme, color)

    @staticmethod
    def _pose(phase):
        return -_ease(1 - abs(2 * phase - 1)), 1, 1


class JellyText(_StaggeredText):
    tag = "jelly_text"
    period = 1.5
    phase_step = .13
    weight = 700
    lift_ratio = .27
    peak_width = 1.1
    peak_height = 1.08
    letter_spacing = .02
    has_shadow = True

    @staticmethod
    def _color(index, _theme, color):
        return jelly_color(index, color)

    @staticmethod
    def _pose(phase):
        for previous, following in pairwise(KEYFRAMES):
            if phase <= following[0]:
                blend = _ease((phase - previous[0]) / (following[0] - previous[0]))
                return tuple(start + (end - start) * blend for start, end in zip(previous[1:], following[1:]))
        return KEYFRAMES[-1][1:]
