"""Render the note itself as a field of tiny typewriter symbols."""

from functools import lru_cache
from math import ceil, cos, exp, hypot, sin, tau
from random import Random
from time import monotonic
import tkinter.font as tkfont
from typing import NamedTuple

from ascii_palette import ascii_palette, sparkle_palette
from glyph_bitmap import text_mask
from text_effects import _wrapped_rows
from themes import mix_color


FRAME_MS = 34
LIGHT_BANDS = 16
WAVE_SECONDS = 1.65
WAVE_LIFT = 6
WAVE_DRIFT = 2
CELLS_PER_STRIP = 6
CELL_SYMBOLS = " .:;=+"
ALTERNATE_SYMBOLS = str.maketrans(CELL_SYMBOLS[1:], "',:=x")
HOVER_SYMBOLS = tuple(str.maketrans(CELL_SYMBOLS[1:], symbols) for symbols in ("';i=*", "-:t+%", ",~:x#"))
HOVER_HZ = 14
HOVER_DECAY_SECONDS = .113
HOVER_TAIL = .055
SPARK_INTERVAL = .055
SPARK_LIMIT = 48
MAX_SAMPLE_PIXELS = 1_800_000
MAX_ANIMATED_STRIPS = 1400


class SymbolStrip(NamedTuple):
    item: int
    band: int
    x: float
    y: float
    left: int
    frames: tuple[str, ...]


class Spark(NamedTuple):
    item: int
    band: int
    x: int
    y: float
    born: float
    duration: float
    color: str
    core: tuple[int, int] | None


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
            symbols.append(CELL_SYMBOLS[min(5, int((density + 16) / 45))])
        rows.append("".join(symbols))
    return tuple(rows)


def _light_level(band, phase):
    distance = abs(band - phase) % LIGHT_BANDS
    distance = min(distance, LIGHT_BANDS - distance)
    return max(3, 5 - round(distance * 1.4))


class AsciiText:
    """Send a wave of motion and changing symbols through a fixed layout."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.symbol_font = tkfont.Font(root=canvas, family="Consolas", size=-6)
        self.spark_font = tkfont.Font(root=canvas, family="Consolas", size=-6, weight="bold")
        self.column_pitch = max(1, self.symbol_font.measure("#"))
        self.row_pitch = 4
        self.layout_fonts = {}
        self.bands = {}
        self.strips = {}
        self.scrambled_band = None
        self.hovered = {}
        self.hover_radius = 32
        self.random = Random()
        self.sparkles = []
        self.next_spark = 0
        self.spark_colors = ()
        self.strip_count = 0
        self.sample_budget = MAX_SAMPLE_PIXELS
        self.palette = ()
        self.animated = True
        self.job = None
        self.start = monotonic()
        self.last_frame = 0

    def clear(self):
        self.stop()
        self.bands.clear()
        self.strips.clear()
        self.scrambled_band = None
        self.hovered.clear()
        self.hover_radius = 32
        self.sparkles.clear()
        self.next_spark = 0
        self.sample_budget = MAX_SAMPLE_PIXELS
        self.strip_count = 0
        self.start = monotonic()
        self.last_frame = 0

    def stop(self):
        if self.job is not None:
            self.canvas.after_cancel(self.job)
            self.job = None

    def resume(self):
        if (self.job is None and self.animated and self.bands
                and self.strip_count <= MAX_ANIMATED_STRIPS and self.canvas.winfo_ismapped()):
            self.job = self.canvas.after(FRAME_MS, self._draw_frame)

    def _scramble(self, band):
        if band == self.scrambled_band:
            return
        for previous, frame in ((self.scrambled_band, 0), (band, 1)):
            for strip in self.strips.get(previous, ()):
                if strip not in self.hovered:
                    self.canvas.itemconfigure(strip.item, text=strip.frames[frame])
        self.scrambled_band = band

    def _ink(self, band, level):
        return self.palette[(2 * band) % LIGHT_BANDS][level]

    def _near_cursor(self):
        # The transparent canvas can miss motion events between characters.
        pointer_x, pointer_y = self.canvas.winfo_pointerxy()
        local_x = pointer_x - self.canvas.winfo_rootx()
        local_y = pointer_y - self.canvas.winfo_rooty()
        if not (0 <= local_x < self.canvas.winfo_width() and 0 <= local_y < self.canvas.winfo_height()):
            return {}
        x, y = self.canvas.canvasx(local_x), self.canvas.canvasy(local_y)
        radius = self.hover_radius
        near = {}
        for band, (_level, offset_x, offset_y) in self.bands.items():
            for strip in self.strips[band]:
                dx, dy = strip.x + offset_x - x, strip.y + offset_y - y
                if abs(dx) < radius and abs(dy) < radius:
                    falloff = 1 - hypot(dx, dy) / radius
                    if falloff > 0:
                        near[strip] = falloff * falloff * (3 - 2 * falloff)
        return near

    def _pointer_frame(self, elapsed, frame_time):
        near = self._near_cursor()
        tick = int(elapsed * HOVER_HZ)
        decay = exp(-frame_time / HOVER_DECAY_SECONDS)
        for strip, (previous, _level, _frame) in self.hovered.items():
            amount = max(near.get(strip, 0), previous * decay)
            if amount >= HOVER_TAIL:
                near[strip] = amount
            else:
                self.canvas.dtag(strip.item, "ascii_hover")
                idle = int(strip.band == self.scrambled_band)
                level = self.bands[strip.band][0]
                self.canvas.itemconfigure(strip.item, text=strip.frames[idle], fill=self._ink(strip.band, level))

        next_hovered = {}
        for strip, amount in near.items():
            if amount < HOVER_TAIL:
                continue
            base = self.bands[strip.band][0]
            level = base + round((8 - base) * amount)
            idle = int(strip.band == self.scrambled_band)
            frame = 2 + (tick + strip.item) % len(HOVER_SYMBOLS) if amount >= .25 else idle
            previous = self.hovered.get(strip)
            if previous is None:
                self.canvas.addtag_withtag("ascii_hover", strip.item)
            if previous is None or previous[1:] != (level, frame):
                self.canvas.itemconfigure(strip.item, text=strip.frames[frame], fill=self._ink(strip.band, level))
            next_hovered[strip] = amount, level, frame
        self.hovered = next_hovered

    def _spark_frame(self, elapsed):
        alive = []
        for spark in self.sparkles:
            progress = (elapsed - spark.born) / spark.duration
            if progress >= 1:
                self.canvas.delete(spark.item)
                continue
            level, dx, dy = self.bands[spark.band]
            strength = min(1, progress / .18, (1 - progress) / .42)
            ink = mix_color(self._ink(spark.band, level), spark.color, strength)
            x, y = spark.x + dx, spark.y + dy
            if spark.core:
                width, height = spark.core
                self.canvas.coords(spark.item, x, y, x + width, y + height)
            else:
                self.canvas.coords(spark.item, x, y)
            self.canvas.itemconfigure(spark.item, fill=ink)
            alive.append(spark)
        self.sparkles = alive
        if elapsed < self.next_spark:
            return

        self.next_spark = elapsed + SPARK_INTERVAL
        top = self.canvas.canvasy(0)
        bottom = self.canvas.canvasy(self.canvas.winfo_height())
        visible = [strip for strips in self.strips.values() for strip in strips if top <= strip.y < bottom]
        if not visible:
            return
        nearby = [strip for strip in self.hovered if self.hovered[strip][0] > .32 and top <= strip.y < bottom]
        # A sparse resting glint, with a short trail of extra flashes under the mouse.
        count = min(6, 2 + len(visible) // 42)
        candidates = self.random.choices(visible, k=count)
        if nearby:
            candidates += self.random.choices(nearby, k=min(5, 1 + len(nearby) // 6))
        for strip in candidates[:SPARK_LIMIT - len(self.sparkles)]:
            symbols = strip.frames[0]
            column = self.random.choice([index for index, symbol in enumerate(symbols) if symbol != " "])
            x, y = strip.left + column * self.column_pitch, strip.y - 2
            level, dx, dy = self.bands[strip.band]
            color = self._ink(strip.band, level)
            core = None
            if self.random.random() < .6:
                # A small solid core keeps the accent vivid at six-pixel type sizes.
                x, y = x + 1, y + 1
                core = (2, self.random.choice((2, 3)))
                item = self.canvas.create_rectangle(x + dx, y + dy, x + dx + core[0], y + dy + core[1],
                                                    outline="", fill=color, tags=("ascii_sparkle",))
            else:
                mark = self.random.choice((symbols[column], "+", ":"))
                item = self.canvas.create_text(x + dx, y + dy, anchor="nw", font=self.spark_font,
                                               text=mark, fill=color, tags=("ascii_sparkle",))
            self.sparkles.append(Spark(item, strip.band, x, y, elapsed, self.random.uniform(.15, .28),
                                       self.random.choice(self.spark_colors), core))

    def _draw_frame(self):
        self.job = None
        if not self.canvas.winfo_ismapped() or not self.animated:
            return
        elapsed = monotonic() - self.start
        frame_time = elapsed - self.last_frame
        self.last_frame = elapsed
        phase = (elapsed % WAVE_SECONDS) * LIGHT_BANDS / WAVE_SECONDS
        strength = min(1, elapsed / .18)
        for band, (last_level, last_x, last_y) in self.bands.items():
            angle = (phase - band) * tau / LIGHT_BANDS
            x = round(WAVE_DRIFT * cos(angle) * strength)
            y = round(-WAVE_LIFT * sin(angle) * strength)
            level = _light_level(band, phase)
            tag = f"ascii_band_{band}"
            if (x, y) != (last_x, last_y):
                self.canvas.move(tag, x - last_x, y - last_y)
            if level != last_level:
                self.canvas.itemconfigure(f"{tag}&&!ascii_hover", fill=self._ink(band, level))
            self.bands[band] = (level, x, y)
        self._scramble(int(phase))
        self._pointer_frame(elapsed, frame_time)
        self._spark_frame(elapsed)
        self.resume()

    def set_theme(self, theme):
        palette = ascii_palette(theme["mode"])
        if palette != self.palette:
            self.palette = palette
            self.spark_colors = sparkle_palette(theme["mode"])
            for band, (level, _x, _y) in self.bands.items():
                self.canvas.itemconfigure(f"ascii_band_{band}&&!ascii_hover", fill=self._ink(band, level))
            for strip, (_strength, level, _frame) in self.hovered.items():
                self.canvas.itemconfigure(strip.item, fill=self._ink(strip.band, level))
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

    def _draw_symbols(self, rows, x, y):
        right = x
        for row_index, row in enumerate(rows):
            top = y + row_index * self.row_pitch
            for start in range(0, len(row), CELLS_PER_STRIP):
                strip = row[start:start + CELLS_PER_STRIP].rstrip()
                if strip:
                    left = x + start * self.column_pitch
                    band = (left // (self.column_pitch * CELLS_PER_STRIP) + top // 20) % LIGHT_BANDS
                    level, _dx, _dy = self.bands.setdefault(band, (_light_level(band, 0), 0, 0))
                    item = self.canvas.create_text(left, top, text=strip, font=self.symbol_font,
                                                   fill=self._ink(band, level), anchor="nw",
                                                   tags=("ascii_text", f"ascii_band_{band}"))
                    frames = (strip, strip.translate(ALTERNATE_SYMBOLS),
                              *(strip.translate(chars) for chars in HOVER_SYMBOLS))
                    first_column = len(strip) - len(strip.lstrip())
                    center = left + (first_column + len(strip)) * self.column_pitch / 2
                    self.strips.setdefault(band, []).append(SymbolStrip(item, band, center, top + 2, left, frames))
                    self.strip_count += 1
                    right = max(right, left + len(strip) * self.column_pitch)
        return right

    def _plain(self, text, x, y, width, font, color):
        item = self.canvas.create_text(x, y, text=text, width=width, font=font, fill=color, anchor="nw",
                                       tags=("ascii_text", "ascii_fallback"))
        return self.canvas.bbox(item)[3]

    def draw(self, text, x, y, width, font, theme):
        """Wrap to the note width and return the bottom of the last line."""
        width = max(1, int(width))
        family, size, layout_font = self._layout_font(font)
        estimate = len(text) * size * size
        available = width - 2 * WAVE_DRIFT - 2
        columns = available // self.column_pitch
        if estimate > self.sample_budget or columns < 1:
            return self._plain(text, x, y, width, font, theme["text"])
        self.sample_budget -= estimate
        self.set_theme(theme)
        self.hover_radius = max(self.hover_radius, min(58, round(size * .85)))
        top, right = y, x
        symbol_x = x + WAVE_DRIFT
        line_height = layout_font.metrics("linespace") + 4 + 2 * WAVE_LIFT
        for row in _wrapped_rows(text, available, layout_font.measure):
            value = "".join(part for part, _ in row).rstrip()
            next_y = y + line_height
            if value:
                try:
                    symbols = _symbol_rows(value, family, size, columns, self.column_pitch, self.row_pitch)
                except OSError:
                    next_y = max(next_y, self._plain(value, x, y, width, layout_font, theme["text"]))
                else:
                    right = max(right, self._draw_symbols(symbols, symbol_x, y + WAVE_LIFT))
                    next_y = max(next_y, y + len(symbols) * self.row_pitch + 4 + 2 * WAVE_LIFT)
            y = next_y
        if right > symbol_x:
            # Leave room for the wave without moving the window or its gear.
            self.canvas.create_rectangle(x, top, right + WAVE_DRIFT + 1, y, fill="", outline="")
        return y
