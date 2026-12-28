"""Animated horizontal cuts with red and cyan fringes for transparent notes."""

import random
import tkinter.font as tkfont
from dataclasses import dataclass
from functools import lru_cache
from time import monotonic

from PIL import Image

from glyph_bitmap import text_mask
from raster_surface import RasterFrame
from text_effects import _wrapped_rows

FRAME_MS = 34
MAX_RASTER_PIXELS = 1_200_000
MAX_FRAME_PIXELS = 256_000
RED, CYAN = "#ff0000", "#00ffff"
# Normal cuts occupy only part of the line so the main text remains readable
# at the small font sizes used on the desktop.
CUTS = ((.19, .31), (.11, .23), (.34, .55), (.24, .53), (.58, .74),
        (.41, .64), (.15, .43), (.48, .63), (.66, .86), (.28, .47),
        (.51, .78), (.08, .29), (.37, .52))


@dataclass
class _Line(RasterFrame):
    base: Image.Image
    ink_top: int
    ink_height: int
    offset: int
    signature: tuple = ()


def _travel(elapsed, period, phase):
    turn = 1 - abs(1 - (elapsed / period + phase) % 2)
    point = turn * (len(CUTS) - 1)
    index = min(len(CUTS) - 2, int(point))
    fraction = point - index
    return tuple(a + (b - a) * fraction for a, b in zip(CUTS[index], CUTS[index + 1]))


def _colored(ink, mask):
    image = Image.new("RGBA", mask.size, ink)
    image.putalpha(mask)
    return image


def _strip(frame, base, top, bottom, dx, dy, ink):
    if top >= bottom:
        return
    band = base.crop((0, top, base.width, bottom))
    fringe = _colored(ink, band.getchannel("A"))
    frame.alpha_composite(fringe, (dx - round(dx / 2), top + dy))
    frame.alpha_composite(band, (dx, top + dy))


def _reassemble(base, first, second):
    """Remove both source cuts and join the displaced bands without overlap."""
    frame = base.copy()
    a_top, a_bottom, ax, ay = first
    b_top, b_bottom, bx, by = second
    for top, bottom in ((a_top, a_bottom), (b_top, b_bottom)):
        frame.paste((0, 0, 0, 0), (0, top, frame.width, bottom))

    # Red wins where the source bands intersect. Drawing both copies of that
    # strip would double the white/dark main ink and obscure the seam.
    _strip(frame, base, b_top, min(b_bottom, a_top), bx, by, CYAN)
    _strip(frame, base, max(b_top, a_bottom), b_bottom, bx, by, CYAN)
    _strip(frame, base, a_top, a_bottom, ax, ay, RED)
    return frame


class GlitchText:
    """Keep the canvas bounds fixed while repainting the visible text bands."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.lines = []
        self.fonts = {}
        self.animated = True
        self.job = None
        self.random = random.Random()
        self.clear()

    def clear(self):
        self.stop()
        self.lines.clear()
        self.sample_budget = MAX_RASTER_PIXELS
        self.elapsed = 0.0
        self.next_burst = self.random.uniform(.7, 1.1)
        self.burst = None

    def stop(self):
        if self.job is not None:
            self.canvas.after_cancel(self.job)
            self.job = None

    def resume(self):
        self.canvas.raster.present(self.lines)
        if self.job is None and self.animated and self.lines and self.canvas.winfo_ismapped():
            self.last_frame = monotonic()
            self._schedule()

    def _schedule(self):
        self.job = self.canvas.schedule_frame(FRAME_MS, self._frame)

    def _font(self, font):
        size = int(font.cget("size"))
        size = max(1, round(self.canvas.winfo_fpixels(f"{size}p"))) if size > 0 else max(1, -size)
        family = font.actual("family")
        key = family, size
        if key not in self.fonts:
            if len(self.fonts) >= 24:
                self.fonts.clear()
            layout = tkfont.Font(root=self.canvas, family=family, size=-size, weight="bold")
            self.fonts[key] = layout, lru_cache(maxsize=256)(layout.measure)
        return family, size, *self.fonts[key]

    def _plain(self, text, x, y, width, font, color):
        # Let Tk preserve complex glyphs and give very long notes a cheap fallback.
        item = self.canvas.create_text(x, y, text=text, width=width, font=font, fill=color,
                                       anchor="nw", tags=("glitch_text", "glitch_fallback"))
        return self.canvas.bbox(item)[3]

    def draw(self, text, x, y, available, font, theme, *, color=None):
        width = max(1, int(available))
        family, size, layout, measure = self._font(font)
        ink = color or theme["text"]
        offset = max(2, round(size * .20))
        pad_x = 2 * offset + 3
        pad_y = 3
        inner = width - 2 * pad_x - 4
        row_height = layout.metrics("linespace") + 2 * pad_y + 4
        if inner < size or not self.sample_budget:
            return self._plain(text, x, y, width, layout, ink)

        for row in _wrapped_rows(text, inner, measure):
            value = "".join(glyph for glyph, _ in row).rstrip()
            height = row_height
            if value:
                line = self._line(value, x, y, width, row_height, pad_x, pad_y, family, size, offset, ink)
                if line is None:
                    height = max(height, self._plain(value, x + pad_x, y + pad_y, width - 2 * pad_x,
                                                     layout, ink) - y + pad_y)
                else:
                    self.lines.append(line)
                    height = line.frame.height
                    # Reserve the greatest displacement in all frames. Zero
                    # alpha padding remains click-through in the native layer.
                    self.canvas.create_rectangle(x, y, x + line.frame.width, y + height,
                                                 fill="", outline="", width=0, tags=("glitch_text",))
            y += height
        return y

    def _line(self, text, x, y, width, row_height, pad_x, pad_y, family, size, offset, ink):
        if (self.sample_budget < row_height * min(width, len(text) * size // 2)
                or any(ord(character) > 0xffff or character == "\u200d" for character in text)):
            return None
        try:
            mask = text_mask(text, family, size, weight=900)
        except OSError:
            return None
        frame_size = mask.width + 2 * pad_x, max(row_height, mask.height + 2 * pad_y)
        pixels = frame_size[0] * frame_size[1]
        if frame_size[0] > width or pixels > self.sample_budget:
            return None
        glyphs = Image.frombytes("L", (mask.width, mask.height), mask.pixels)
        bounds = glyphs.getbbox()
        if not bounds:
            return None
        coverage = Image.new("L", frame_size)
        cover_y = (frame_size[1] - mask.height) // 2
        coverage.paste(glyphs, (pad_x, cover_y))
        base = _colored(ink, coverage)
        self.sample_budget -= pixels
        return _Line(x, y, base, base, bounds[1] + cover_y, bounds[3] - bounds[1], offset)

    def _burst_band(self, sign):
        top = self.random.uniform(.07, .72)
        return top, top + self.random.uniform(.09, .22), sign * self.random.uniform(1.6, 2), self.random.choice((-1, 0, 1))

    def _cut_plan(self):
        if self.elapsed >= self.next_burst:
            self.burst = (self.elapsed + self.random.uniform(.09, .20), self._burst_band(1), self._burst_band(-1))
            self.next_burst = self.elapsed + self.random.uniform(.8, 1.45)
        if self.burst is not None and self.elapsed < self.burst[0]:
            return self.burst[1:]
        return (*_travel(self.elapsed, 1.5, .18), 1, 0), (*_travel(self.elapsed, 1.0, .93), -1, 0)

    @staticmethod
    def _pixel_band(line, band):
        top, bottom, dx, dy = band
        start = line.ink_top + min(line.ink_height - 1, round(top * line.ink_height))
        end = max(start + 1, line.ink_top + round(bottom * line.ink_height))
        return start, end, round(dx * line.offset), dy

    def _frame(self):
        self.job = None
        if not self.canvas.winfo_ismapped() or not self.animated:
            return
        now = monotonic()
        self.elapsed += min(.12, now - self.last_frame)
        self.last_frame = now
        plans = self._cut_plan()
        top = self.canvas.canvasy(0)
        bottom = top + self.canvas.winfo_height()
        budget = MAX_FRAME_PIXELS
        changed = False
        for line in self.lines:
            if line.y >= bottom or line.y + line.base.height <= top:
                continue
            budget -= line.base.width * line.base.height
            if budget < 0:
                break
            cuts = tuple(self._pixel_band(line, plan) for plan in plans)
            if cuts != line.signature:
                line.frame = _reassemble(line.base, *cuts)
                line.signature = cuts
                changed = True
        if changed:
            self.canvas.raster.present()
        self._schedule()
