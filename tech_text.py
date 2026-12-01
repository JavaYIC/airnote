"""Native outline-and-scan treatment for the desktop's floating text."""

from functools import lru_cache
import tkinter as tk
import tkinter.font as tkfont
from time import monotonic
from typing import NamedTuple

from glyph_bitmap import photo_mask, text_mask
from text_effects import _wrapped_rows, supports_glyph_effect


FRAME_MS = 48
MAX_SPRITES = 144
SCAN_PERIOD = 4.4
SCAN_DURATION = 1.1


class Glyph(NamedTuple):
    solid: int
    outline: int
    x: float
    top: int
    bottom: int


@lru_cache(maxsize=192)
def _outline_alpha(mask):
    """Trace the glyph edge, interrupting strokes along their local direction."""
    width, height, pixels = mask
    dashes = bytearray(len(pixels))
    for y in range(1, height - 1):
        for x in range(1, width - 1):
            index = y * width + x
            coverage = pixels[index]
            if not coverage:
                continue
            horizontal = min(pixels[index - 1], pixels[index + 1])
            vertical = min(pixels[index - width], pixels[index + width])
            edge = coverage - min(horizontal, vertical)
            if edge <= 0:
                continue
            along = y + x // 3 if horizontal < vertical else x + y // 3
            if along % 5 == 4:
                edge //= 5
            dashes[index] = min(255, edge * 2)
    return bytes(dashes)


class TechText:
    """Keep glyph geometry fixed while exchanging the filled and outlined images."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.animated = True
        self.job = None
        self.start = monotonic()
        self.glyphs = []
        self.images = {}
        self.active = set()
        self.marks = ()
        self.mark_center = None
        self.font_key = None

    def stop(self):
        if self.job is not None:
            self.canvas.after_cancel(self.job)
            self.job = None

    def clear(self):
        self.stop()
        self.glyphs.clear()
        self.images.clear()
        self.active.clear()
        self.marks = ()
        self.mark_center = None
        self.start = monotonic()

    def resume(self):
        if self.job is None and self.animated and self.glyphs and self.canvas.winfo_ismapped():
            self.job = self.canvas.after(FRAME_MS, self._frame)

    def _configure_font(self, font):
        options = font.configure()
        key = tuple(options.items())
        if self.font_key != key:
            self.font_key = key
            self.font = tkfont.Font(root=self.canvas, **{**options, "weight": "bold"})
            size = int(options["size"])
            self.size = max(1, round(self.canvas.winfo_fpixels(f"{size}p"))) if size > 0 else abs(size)
            self.family = self.font.actual("family")
            self.line_height = self.font.metrics("linespace") + 6
            self.advance = lru_cache(maxsize=256)(self.font.measure)

    def _sprite(self, glyph, ink, accent):
        if any(ord(character) > 0xffff or character == "\u200d" for character in glyph):
            return None
        key = glyph, self.font_key, ink, accent
        if key not in self.images:
            try:
                mask = text_mask(glyph, self.family, self.size, bold=True)
                outline = _outline_alpha(mask)
                if any(outline):
                    self.images[key] = (
                        photo_mask(self.canvas, mask.width, mask.height, ink, mask.pixels),
                        photo_mask(self.canvas, mask.width, mask.height, accent, outline),
                    )
                else:
                    self.images[key] = None
            except (OSError, tk.TclError):
                self.images[key] = None
        return self.images[key]

    def _add_glyph(self, sprite, x, y):
        solid, outline = sprite
        center = y + self.line_height / 2
        solid_item = self.canvas.create_image(x, center, image=solid)
        outline_item = self.canvas.create_image(x, center, image=outline, state="hidden")
        self.glyphs.append(Glyph(solid_item, outline_item, x, y, y + self.line_height))

    def draw(self, text, x, y, width, font, theme):
        ink, accent = theme["text"], theme["accent_ink"]
        if not supports_glyph_effect(text):
            item = self.canvas.create_text(x, y, text=text, anchor="nw", width=max(1, width), font=font, fill=ink)
            return self.canvas.bbox(item)[3]
        self._configure_font(font)
        right, bottom = x, y
        for row in _wrapped_rows(text, max(1, width), self.advance):
            left = x
            run, run_start = [], x
            for glyph, advance in row:
                eligible = not glyph.isspace() and len(self.glyphs) < MAX_SPRITES
                sprite = self._sprite(glyph, ink, accent) if eligible else None
                if sprite is None:
                    if not run:
                        run_start = left
                    run.append(glyph)
                else:
                    self._draw_run(run, run_start, bottom, ink)
                    self._add_glyph(sprite, left + advance / 2, bottom)
                left += advance
            self._draw_run(run, run_start, bottom, ink)
            right = max(left, right)
            bottom += self.line_height
        self.canvas.create_rectangle(x, y, right + 1, bottom, fill="", outline="")
        if self.glyphs and not self.marks:
            self.marks = tuple(self.canvas.create_line(0, 0, 0, 0, fill=accent, state="hidden") for _ in range(3))
        if self.glyphs and not self.animated:
            self._highlight({0}, None)
        return bottom

    def _draw_run(self, run, x, y, ink):
        text = "".join(run)
        if text.strip():
            self.canvas.create_text(x, y + 3, text=text, anchor="nw", font=self.font, fill=ink)
        run.clear()

    def _frame(self):
        self.job = None
        if not self.canvas.winfo_ismapped() or not self.animated:
            return
        pointer_x, pointer_y = self.canvas.winfo_pointerxy()
        local_x = pointer_x - self.canvas.winfo_rootx()
        local_y = pointer_y - self.canvas.winfo_rooty()
        shown_top = self.canvas.canvasy(0)
        shown_bottom = self.canvas.canvasy(self.canvas.winfo_height())
        visible = [index for index, glyph in enumerate(self.glyphs)
                   if shown_top < glyph.bottom and glyph.top < shown_bottom]
        hovered = {}
        if 0 <= local_x < self.canvas.winfo_width() and 0 <= local_y < self.canvas.winfo_height():
            x, y = self.canvas.canvasx(local_x), self.canvas.canvasy(local_y)
            for index in visible:
                glyph = self.glyphs[index]
                distance = abs(glyph.x - x)
                if glyph.top <= y < glyph.bottom and distance <= self.size * 1.25:
                    hovered[index] = distance
        if hovered:
            self._highlight(set(hovered), min(hovered, key=hovered.get))
        else:
            self._scan(visible)
        self.resume()

    def _scan(self, visible):
        elapsed = (monotonic() - self.start) % SCAN_PERIOD
        if not visible or elapsed >= SCAN_DURATION:
            self._highlight(set(), None)
            return
        center = min(len(visible) - 1, round(elapsed / SCAN_DURATION * len(visible)))
        self._highlight(set(visible[max(0, center - 1):center + 2]), visible[center])

    def _highlight(self, active, center):
        for index in self.active - active:
            glyph = self.glyphs[index]
            self.canvas.itemconfigure(glyph.solid, state="normal")
            self.canvas.itemconfigure(glyph.outline, state="hidden")
        for index in active - self.active:
            glyph = self.glyphs[index]
            self.canvas.itemconfigure(glyph.solid, state="hidden")
            self.canvas.itemconfigure(glyph.outline, state="normal")
        self.active = active
        if center == self.mark_center:
            return
        self.mark_center = center
        if center is None:
            for item in self.marks:
                self.canvas.itemconfigure(item, state="hidden")
            return
        glyph = self.glyphs[center]
        x, y = round(glyph.x), glyph.top + 2
        positions = ((x - 2, y, x + 2, y), (x, y - 2, x, y + 2),
                     (x + 1, glyph.bottom - 3, x + 4, glyph.bottom - 3))
        for item, coordinates in zip(self.marks, positions):
            self.canvas.coords(item, *coordinates)
            self.canvas.itemconfigure(item, state="normal")
