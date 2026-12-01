"""Render the note itself as a field of tiny typewriter symbols."""

from functools import lru_cache
from math import ceil
from time import monotonic
import tkinter.font as tkfont

from glyph_bitmap import text_mask
from text_effects import _wrapped_rows
from themes import mix_color


FRAME_MS = 85
LIGHT_BANDS = 16
SWEEP_SECONDS = 4.6
CELLS_PER_STRIP = 7
MAX_SAMPLE_PIXELS = 1_800_000
MAX_ANIMATED_STRIPS = 1400
INK = {
    "light": ("#963e4c", "#a9662f"),
    "dark": ("#ee8d91", "#ffd195"),
}
PALETTES = {mode: tuple(mix_color(start, end, level / 5) for level in range(6))
            for mode, (start, end) in INK.items()}


@lru_cache(maxsize=192)
def _symbol_rows(text, family, size, columns, column_pitch, row_pitch):
    mask = text_mask(text, family, size, bold=True)
    # Ignore the two horizontal padding pixels on each side of the GDI mask.
    span = max(1, mask.width - 4)
    count = min(columns, ceil(span / column_pitch))
    edges = [2 + round(index * span / count) for index in range(count + 1)]
    rows = []
    for top in range(0, mask.height, row_pitch):
        source = [row * mask.width for row in range(top, min(top + row_pitch, mask.height))]
        symbols = []
        for left, right in zip(edges, edges[1:]):
            coverage = sum(sum(mask.pixels[base + left:base + right]) for base in source)
            density = coverage / ((right - left) * len(source))
            symbols.append(" .:+x#"[min(5, int((density + 20) / 43))])
        rows.append("".join(symbols))
    return tuple(rows)


def _light_level(band, phase):
    distance = abs(band - phase) % LIGHT_BANDS
    distance = min(distance, LIGHT_BANDS - distance)
    return max(0, 5 - round(distance * 1.4))


class AsciiText:
    """Keep layout fixed while a soft highlight travels along the glyphs."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.symbol_font = tkfont.Font(root=canvas, family="Consolas", size=-6, weight="bold")
        self.column_pitch = max(1, self.symbol_font.measure("#"))
        self.row_pitch = 4
        self.layout_fonts = {}
        self.bands = {}
        self.strip_count = 0
        self.sample_budget = MAX_SAMPLE_PIXELS
        self.palette = ()
        self.animated = True
        self.job = None
        self.start = monotonic()

    def clear(self):
        self.stop()
        self.bands.clear()
        self.sample_budget = MAX_SAMPLE_PIXELS
        self.strip_count = 0

    def stop(self):
        if self.job is not None:
            self.canvas.after_cancel(self.job)
            self.job = None

    def resume(self):
        if (self.job is None and self.animated and self.bands
                and self.strip_count <= MAX_ANIMATED_STRIPS and self.canvas.winfo_ismapped()):
            self.job = self.canvas.after(FRAME_MS, self._draw_frame)

    def _phase(self):
        if not self.animated:
            return 0
        return (monotonic() - self.start) % SWEEP_SECONDS * LIGHT_BANDS / SWEEP_SECONDS

    def _draw_frame(self):
        self.job = None
        if not self.canvas.winfo_ismapped() or not self.animated:
            return
        phase = self._phase()
        for band, last_level in self.bands.items():
            level = _light_level(band, phase)
            if level != last_level:
                self.canvas.itemconfigure(f"ascii_band_{band}", fill=self.palette[level])
                self.bands[band] = level
        self.resume()

    def set_theme(self, theme):
        palette = PALETTES[theme["mode"]]
        if palette != self.palette:
            self.palette = palette
            for band, level in self.bands.items():
                self.canvas.itemconfigure(f"ascii_band_{band}", fill=palette[level])
        self.canvas.itemconfigure("ascii_fallback", fill=theme["text"])

    def _layout_font(self, font):
        size = int(font.cget("size"))
        pixels = -size if size < 0 else self.canvas.winfo_fpixels(f"{size}p")
        # At the normal note size, the symbols need more space than solid ink.
        size = max(32, round(pixels * 2.05))
        family = font.actual("family")
        key = family, size
        if key not in self.layout_fonts:
            if len(self.layout_fonts) >= 24:
                self.layout_fonts.clear()
            self.layout_fonts[key] = tkfont.Font(root=self.canvas, family=family, size=-size, weight="bold")
        return family, size, self.layout_fonts[key]

    def _draw_symbols(self, rows, x, y, phase):
        for row_index, row in enumerate(rows):
            top = y + row_index * self.row_pitch
            for start in range(0, len(row), CELLS_PER_STRIP):
                strip = row[start:start + CELLS_PER_STRIP].rstrip()
                if strip:
                    band = (start // CELLS_PER_STRIP + int(top // 18)) % LIGHT_BANDS
                    level = self.bands.setdefault(band, _light_level(band, phase))
                    self.canvas.create_text(x + start * self.column_pitch, top, text=strip,
                                            font=self.symbol_font, fill=self.palette[level], anchor="nw",
                                            tags=("ascii_text", f"ascii_band_{band}"))
                    self.strip_count += 1

    def _plain(self, text, x, y, width, font, color):
        item = self.canvas.create_text(x, y, text=text, width=width, font=font, fill=color, anchor="nw",
                                       tags=("ascii_text", "ascii_fallback"))
        return self.canvas.bbox(item)[3]

    def draw(self, text, x, y, width, font, theme):
        """Wrap to the note width and return the bottom of the last line."""
        width = max(1, int(width))
        family, size, layout_font = self._layout_font(font)
        estimate = len(text) * size * size
        columns = (width - 2) // self.column_pitch
        if estimate > self.sample_budget or columns < 1:
            return self._plain(text, x, y, width, font, theme["text"])
        self.sample_budget -= estimate
        self.set_theme(theme)
        phase = self._phase()
        line_height = layout_font.metrics("linespace") + 4
        for row in _wrapped_rows(text, width - 2, layout_font.measure):
            value = "".join(part for part, _ in row).rstrip()
            next_y = y + line_height
            if value:
                try:
                    symbols = _symbol_rows(value, family, size, columns, self.column_pitch, self.row_pitch)
                except OSError:
                    next_y = max(next_y, self._plain(value, x, y, width, layout_font, theme["text"]))
                else:
                    self._draw_symbols(symbols, x, y, phase)
                    next_y = max(next_y, y + len(symbols) * self.row_pitch + 4)
            y = next_y
        return y
