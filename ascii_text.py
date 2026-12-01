"""Draw the animated ASCII text style in an existing Tk desktop canvas."""

from dataclasses import dataclass
from math import atan2, exp, pi, sin, tau
from time import monotonic
import tkinter.font as tkfont

from PIL import Image, ImageTk

from ascii_layer import AsciiLayer
from ascii_raster import AsciiRaster
from glyph_bitmap import text_mask
from text_effects import _wrapped_rows


FRAME_MS = 34
MAX_SAMPLE_PIXELS = 1_800_000
MAX_ANIMATED_PIXELS = 165_000


@dataclass
class Line:
    x: int
    y: int
    raster: AsciiRaster
    frame: Image.Image
    photo: ImageTk.PhotoImage | None = None


class AsciiText:
    """Keep motion in fixed transparent line images, including hover previews."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.owner = canvas.winfo_toplevel()
        self.layer = AsciiLayer(canvas)
        self.lines = []
        self.layout_fonts = {}
        self.animated = True
        self.job = None
        self.paint_job = None
        self.light = True
        self.fallback = False
        canvas.bind("<Button-1>", self._click, add="+")
        canvas.bind("<Configure>", self._request_present, add="+")
        canvas.bind("<Destroy>", self._destroy, add="+")
        canvas.configure(yscrollcommand=self._request_present)
        self.owner_binding = self.owner.bind("<Configure>", self._owner_moved, add="+")
        self.clear()

    def clear(self):
        self.stop()
        # HintList deletes the items immediately after clearing the renderer.
        self.lines.clear()
        self.fallback = False
        self.ripples = []
        self.pointer = None
        self.pitch = self.yaw = self.hue = self.hover = 0.0
        self.sample_budget = MAX_SAMPLE_PIXELS
        self.animated_pixels = 0
        self.start = self.last_frame = monotonic()

    def stop(self):
        if self.job is not None:
            self.canvas.after_cancel(self.job)
            self.job = None
        if self.paint_job is not None:
            self.canvas.after_cancel(self.paint_job)
            self.paint_job = None
        self.layer.hide()

    def resume(self):
        self._request_present()
        self._queue_frame()

    def _queue_frame(self):
        if (self.job is None and self.animated and self.lines and
                self.animated_pixels <= MAX_ANIMATED_PIXELS and self.canvas.winfo_ismapped()):
            self.job = self.canvas.after(FRAME_MS, self._draw_frame)

    def _destroy(self, _event):
        self.stop()
        self.layer.close()
        self.owner.unbind("<Configure>", self.owner_binding)

    def _owner_moved(self, event):
        if event.widget is self.owner:
            self._request_present()

    def _request_present(self, *_args):
        if self.paint_job is None and self.lines and self.canvas.winfo_ismapped():
            self.paint_job = self.canvas.after_idle(self._present)

    def _present(self):
        self.paint_job = None
        if not self.lines or not self.canvas.winfo_ismapped():
            return

        left, top = round(self.canvas.canvasx(0)), round(self.canvas.canvasy(0))
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        right, bottom = left + width, top + height
        image = Image.new("RGBA", (width, height))
        for line in self.lines:
            if (line.x < right and line.x + line.frame.width > left and
                    line.y < bottom and line.y + line.frame.height > top):
                image.alpha_composite(line.frame, (line.x - left, line.y - top))

        opacity = float(self.owner.attributes("-alpha"))
        if self.layer.paint(image, self.canvas.winfo_rootx(), self.canvas.winfo_rooty(), opacity=opacity):
            if self.fallback:
                self.canvas.delete("ascii_raster_fallback")
                for line in self.lines:
                    line.photo = None
                self.fallback = False
            return

        self.layer.hide()
        self.fallback = True
        for line in self.lines:
            if line.photo is None:
                line.photo = ImageTk.PhotoImage(line.frame, master=self.canvas)
                self.canvas.create_image(line.x, line.y, image=line.photo, anchor="nw",
                                         tags=("ascii_raster_fallback",))
            else:
                line.photo.paste(line.frame)

    def _click(self, event):
        if self.animated and self.canvas.text_effect == "ascii" and self.lines:
            x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
            self.ripples = [*self.ripples[-3:], (x, y, monotonic())]

    def _pointer_frame(self, seconds, delta):
        screen_x, screen_y = self.canvas.winfo_pointerxy()
        x = screen_x - self.canvas.winfo_rootx()
        y = screen_y - self.canvas.winfo_rooty()
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        following = 0 <= x < width and 0 <= y < height
        ease = 1 - exp(-delta / .23)
        self.hover += (float(following) - self.hover) * ease
        if following:
            self.pointer = self.canvas.canvasx(x), self.canvas.canvasy(y)
            nx, ny = 2 * x / width - 1, 2 * y / height - 1
            pitch, yaw, hue = .15 * ny, .18 * nx, atan2(ny, nx)
        else:
            pitch, yaw, hue = .045 * sin(seconds * .55), .065 * sin(seconds * .4 + 1.3), 0
        self.pitch += (pitch - self.pitch) * ease
        self.yaw += (yaw - self.yaw) * ease
        # Advance over the shortest arc when the cursor crosses the angle seam.
        self.hue += ((hue - self.hue + pi) % tau - pi) * ease

    def _draw_frame(self):
        self.job = None
        if not self.canvas.winfo_ismapped() or not self.animated:
            return
        now = monotonic()
        seconds = now - self.start
        self._pointer_frame(seconds, min(.12, now - self.last_frame))
        self.last_frame = now
        self.ripples = [(x, y, began) for x, y, began in self.ripples if now - began < 1.2]
        span = max(self.canvas.winfo_width(), self.canvas.winfo_height())
        for line in self.lines:
            center_x = line.x + line.raster.width / 2
            center_y = line.y + line.raster.height / 2
            pointer = None if self.pointer is None else (self.pointer[0] - center_x, self.pointer[1] - center_y)
            ripples = [(x - center_x, y - center_y, now - began, span) for x, y, began in self.ripples]
            line.frame = line.raster.render(seconds, light=self.light, pointer=pointer, hover=self.hover,
                                            tilt=(self.pitch, self.yaw), hue=self.hue,
                                            intro=max(0, 1 - seconds / .75), ripples=ripples)
        self._request_present()
        self._queue_frame()

    def _layout_font(self, font):
        size = int(font.cget("size"))
        pixels = -size if size < 0 else self.canvas.winfo_fpixels(f"{size}p")
        size = max(32, round(pixels * 2.1))
        family = font.actual("family")
        key = family, size
        if key not in self.layout_fonts:
            if len(self.layout_fonts) >= 24:
                self.layout_fonts.clear()
            self.layout_fonts[key] = tkfont.Font(root=self.canvas, family=family, size=-size, weight="bold")
        return family, size, self.layout_fonts[key]

    def _plain(self, text, x, y, width, font, color):
        item = self.canvas.create_text(x, y, text=text, width=width, font=font, fill=color, anchor="nw",
                                       tags=("ascii_text", "ascii_fallback"))
        return self.canvas.bbox(item)[3]

    def draw(self, text, x, y, width, font, theme):
        """Wrap the native font while keeping the surrounding canvas transparent."""
        width = max(1, int(width))
        family, size, layout_font = self._layout_font(font)
        self.light = theme["mode"] == "light"
        estimate = len(text) * size * size
        padding = max(8, round(size * .21))
        available = width - 2 * padding
        if estimate > self.sample_budget or available < 5:
            return self._plain(text, x, y, width, font, theme["text"])
        self.sample_budget -= estimate
        line_height = layout_font.metrics("linespace") + 2 * padding
        for row in _wrapped_rows(text, available, layout_font.measure):
            value = "".join(part for part, _ in row).rstrip()
            height = line_height
            if value:
                try:
                    mask = text_mask(value, family, size, bold=True)
                    height = max(line_height, mask.height + 2 * padding)
                    raster = AsciiRaster(mask, min(width, mask.width + 2 * padding), height)
                    frame = raster.render(0, light=self.light)
                except OSError:
                    height = max(height, self._plain(value, x, y, width, font, theme["text"]) - y)
                else:
                    # The invisible rectangle preserves layout while the native window paints the raster.
                    self.canvas.create_rectangle(x, y, x + raster.width, y + raster.height,
                                                 fill="", outline="", width=0, tags=("ascii_text",))
                    self.lines.append(Line(x, y, raster, frame))
                    self.animated_pixels += raster.width * raster.height
            y += height
        return y
