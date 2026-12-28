"""A solid wordmark with a single drafting outline that follows the pointer."""

import tkinter.font as tkfont
from dataclasses import dataclass
from functools import lru_cache
from math import cos, exp, hypot, tau
from time import monotonic

from PIL import Image, ImageDraw, ImageFont

from glyph_bitmap import text_mask
from raster_surface import RasterFrame
from tech_raster import TechGlyph, build_glyph
from text_effects import _wrapped_rows, supports_glyph_effect

FRAME_MS = 24
SCAN_SECONDS = 14
REVEAL_SECONDS = .09
MAX_GLYPHS = 160
MARK_SCALE = 3


@dataclass
class Glyph(RasterFrame):
    art: TechGlyph
    text: str
    home: tuple[int, int]
    slot: tuple[int, int, int, int]
    ink: tuple[int, int, int, int]
    reveal: float = 0
    dx: float = 0
    dy: float = 0
    vx: float = 0
    vy: float = 0


@lru_cache(maxsize=16)
def _caption_font(size):
    try:
        return ImageFont.truetype("consola.ttf", size)
    except OSError:
        return ImageFont.load_default(size)


class TechText:
    """Lay out the text once and animate only the rolling selection."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.animated = True
        self.job = None
        self.font_key = None
        self.glyphs = []
        self.images = {}
        canvas.bind("<ButtonPress-1>", self._press, add="+")
        canvas.bind("<ButtonRelease-1>", self._release, add="+")
        canvas.bind("<<RasterCaptureLost>>", self._cancel_grab, add="+")
        self.clear()

    def stop(self):
        if self.job is not None:
            self.canvas.after_cancel(self.job)
            self.job = None
        self.grab = None

    def clear(self):
        self.stop()
        self.glyphs.clear()
        self.images.clear()
        self.selection = None
        self.hud = None
        self.box = None
        self.start = self.last_frame = monotonic()

    def _present(self):
        if self.hud is None:
            self.canvas.raster.present(self.glyphs)
        else:
            self.canvas.raster.present([*self.glyphs, self.hud])

    def resume(self):
        self._present()
        self._schedule()

    def _schedule(self):
        if self.job is None and self.animated and self.glyphs and self.canvas.winfo_ismapped():
            self.job = self.canvas.schedule_frame(FRAME_MS, self._frame)

    def _configure_font(self, font):
        options = font.configure()
        key = tuple(options.items())
        if self.font_key == key:
            return
        self.font_key = key
        self.font = tkfont.Font(root=self.canvas, **{**options, "weight": "bold"})
        size = int(options["size"])
        self.size = max(1, round(self.canvas.winfo_fpixels(f"{size}p"))) if size > 0 else abs(size)
        self.family = self.font.actual("family")
        self.padding = max(5, round(self.size * .20))
        self.line_height = self.font.metrics("linespace") + 2 * self.padding
        measure = lru_cache(maxsize=256)(self.font.measure)
        tracking = round(self.size * .045)

        def advance(glyph):
            width = measure(glyph)
            return width if glyph.isspace() else max(1, width - min(tracking, width // 5))

        self.advance = advance

    def _art(self, glyph, ink, stroke):
        if any(ord(character) > 0xffff or character == "\u200d" for character in glyph):
            return None
        key = glyph, ink, stroke
        if key not in self.images:
            try:
                mask = text_mask(glyph, self.family, self.size, weight=600)
                self.images[key] = build_glyph(mask, ink, stroke, font_px=self.size)
            except OSError:
                self.images[key] = None
        return self.images[key]

    def draw(self, text, x, y, width, font, theme, *, color=None):
        ink = color or (theme["text"] if theme["mode"] == "dark" else "#202020")
        stroke = ink
        self.ink = tuple(bytes.fromhex(ink[1:]))
        if not supports_glyph_effect(text):
            item = self.canvas.create_text(x, y, text=text, anchor="nw", width=max(1, width), font=font, fill=ink)
            return self.canvas.bbox(item)[3]
        self._configure_font(font)
        right, bottom = x, y
        padding = self.padding
        for row in _wrapped_rows(text, max(1, width - 2 * padding), self.advance):
            left = x + padding
            run: list[str] = []
            run_start = left
            for label, advance in row:
                eligible = not label.isspace() and len(self.glyphs) < MAX_GLYPHS
                art = self._art(label, ink, stroke) if eligible else None
                if art is None:
                    if not run:
                        run_start = left
                    run.append(label)
                else:
                    self._draw_run(run, run_start, bottom, ink)
                    frame = art.solid
                    gx = round(left + (advance - frame.width) / 2)
                    gy = round(bottom + (self.line_height - frame.height) / 2)
                    slot = (left, bottom, left + advance, bottom + self.line_height)
                    self.glyphs.append(Glyph(gx, gy, frame, art, label, (gx, gy), slot, frame.getbbox()))
                left += advance
            self._draw_run(run, run_start, bottom, ink)
            right = max(left + padding, right)
            bottom += self.line_height
        self.canvas.create_rectangle(x, y, min(x + width, right), bottom, fill="", outline="", width=0,
                                     tags=("tech_text",))
        return bottom

    def _draw_run(self, run, x, y, ink):
        text = "".join(run)
        if text.strip():
            self.canvas.create_text(x, y + self.padding, text=text, anchor="nw", font=self.font, fill=ink)
        run.clear()

    def _pick(self, x, y):
        for index, glyph in enumerate(self.glyphs):
            left, top, right, bottom = glyph.slot
            if left <= x < right and top <= y < bottom:
                return index
        return None

    def _press(self, event):
        if self.canvas.text_effect != "tech" or not self.animated:
            return
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        index = self._pick(x, y)
        if index is not None:
            self.grab = index, x, y

    def _release(self, event):
        if self.grab is None:
            return
        index, x, y = self.grab
        self.grab = None
        distance = hypot(self.canvas.canvasx(event.x) - x, self.canvas.canvasy(event.y) - y)
        if distance < 3:
            self.glyphs[index].vy -= self.size * 6
            for neighbor in self.glyphs[max(0, index - 1):index + 2]:
                if neighbor is not self.glyphs[index] and neighbor.slot[1] == self.glyphs[index].slot[1]:
                    neighbor.vy -= self.size * 2

    def _cancel_grab(self, _event):
        self.grab = None

    def _move_glyph(self, glyph, index, pointer, dt):
        if self.grab is not None and self.grab[0] == index:
            limit = self.padding
            glyph.dx = max(-limit, min(limit, pointer[0] - self.grab[1]))
            glyph.dy = max(-limit, min(limit, pointer[1] - self.grab[2]))
            glyph.vx = glyph.vy = 0
        elif abs(glyph.dx) + abs(glyph.dy) + abs(glyph.vx) + abs(glyph.vy) > .12:
            damping = exp(-12 * dt)
            glyph.vx = (glyph.vx - 165 * glyph.dx * dt) * damping
            glyph.vy = (glyph.vy - 165 * glyph.dy * dt) * damping
            glyph.dx += glyph.vx * dt
            glyph.dy += glyph.vy * dt
        else:
            glyph.dx = glyph.dy = glyph.vx = glyph.vy = 0
        glyph.x = glyph.home[0] + round(glyph.dx)
        glyph.y = glyph.home[1] + round(glyph.dy)

    def _frame(self):
        self.job = None
        if not self.canvas.winfo_ismapped() or not self.animated or not self.glyphs:
            return
        now = monotonic()
        dt = min(.055, now - self.last_frame)
        self.last_frame = now
        elapsed = now - self.start
        sx, sy = self.canvas.winfo_pointerxy()
        x, y = sx - self.canvas.winfo_rootx(), sy - self.canvas.winfo_rooty()
        pointer = self.canvas.canvasx(x), self.canvas.canvasy(y)
        viewport_top = self.canvas.canvasy(0)
        viewport_bottom = self.canvas.canvasy(self.canvas.winfo_height())
        visible = [index for index, glyph in enumerate(self.glyphs)
                   if glyph.slot[1] < viewport_bottom and glyph.slot[3] > viewport_top]
        self.selection = None
        if self.grab is not None:
            self.selection = self.grab[0]
        elif 0 <= x < self.canvas.winfo_width() and 0 <= y < self.canvas.winfo_height():
            self.selection = self._pick(*pointer)
        if self.selection is None and visible:
            phase = (1 - cos(tau * elapsed / SCAN_SECONDS)) / 2
            self.selection = visible[round(phase * (len(visible) - 1))]

        intensity = 1 - exp(-dt / REVEAL_SECONDS)
        for index, glyph in enumerate(self.glyphs):
            self._move_glyph(glyph, index, pointer, dt)
            target = float(index == self.selection)
            reveal = glyph.reveal + (target - glyph.reveal) * intensity
            if abs(target - reveal) < .007:
                reveal = target
            if reveal != glyph.reveal:
                glyph.reveal = reveal
                glyph.frame = glyph.art.frame(reveal)
        if self.selection is not None:
            self.hud = self._selection_frame(self.glyphs[self.selection], elapsed, dt)
        else:
            self.box = self.hud = None
        self._present()
        self._schedule()

    def _selection_frame(self, glyph, elapsed, dt):
        scale = MARK_SCALE
        padding = max(1, self.size * .037)
        ink_left, ink_top, ink_right, ink_bottom = glyph.ink
        target = (glyph.x + ink_left - padding, glyph.y + ink_top - padding,
                  glyph.x + ink_right + padding, glyph.y + ink_bottom + padding)
        if self.box is None:
            self.box = target
        else:
            ease = 1 - exp(-dt / .08)
            self.box = tuple(old + (new - old) * ease for old, new in zip(self.box, target))
        left, top, right, bottom = self.box
        px, py = round(left) - 3, round(top) - 8
        width = round(right) - px + 4
        height = round(bottom) - py + 4
        label = ""
        if self.size >= 30:
            label = f"{glyph.text} {ink_right - ink_left}x{ink_bottom - ink_top}"
            caption = _caption_font(max(9, round(self.size * .09 * scale)))
            width = max(width, round(caption.getlength(label) / scale) + 5)
        image = Image.new("RGBA", (width * scale, height * scale))
        draw = ImageDraw.Draw(image)
        x1, y1 = round((left - px) * scale), round((top - py) * scale)
        x2, y2 = round((right - px) * scale), round((bottom - py) * scale)
        alpha = max(.22, glyph.reveal)

        def ink(opacity):
            return (*self.ink, round(opacity * alpha))

        draw.rectangle((x1, y1, x2, y2), outline=ink(77), width=1)
        for cx, cy in ((x1, y1), (x1, y2), (x2, y1), (x2, y2)):
            draw.rectangle((cx - 1, cy - 1, cx + 1, cy + 1), fill=ink(147))
        for index in range(8):
            phase = (index / 8 + elapsed * .12) % 1
            cx = x1 + round((x2 - x1) * phase)
            cy = y1 - (index % 3 + 1) * 2 if index % 2 else y2 + (index % 3 + 1) * 2
            draw.point((cx, cy), fill=ink(125))
        if label:
            draw.text((x1, max(0, y1 - 5 * scale)), label, font=caption, fill=ink(108))
        return RasterFrame(px, py, image.resize((width, height), Image.Resampling.LANCZOS))
