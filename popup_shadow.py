"""Soft, click-through shadows for the tray menu and floating editor."""
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter

import win_api

SHADOW_MARGIN = 20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
SWP_SHOWWINDOW = 0x0040


@lru_cache(maxsize=12)
def _shadow_pixels(width, height, radius, dark):
    """Blur a rounded silhouette at two scales, keeping its interior clear."""
    margin = SHADOW_MARGIN
    size = (width + 2 * margin, height + 2 * margin)
    shape = Image.new("L", size)
    bounds = (margin, margin, margin + width - 1, margin + height - 1)
    ImageDraw.Draw(shape).rounded_rectangle(bounds, radius, fill=255)
    ambient, contact = (52, 68) if dark else (36, 48)
    blur = shape.filter(ImageFilter.GaussianBlur(7)).point(lambda a: round(a * ambient / 255))
    drop = ImageChops.offset(shape, 0, 3).filter(ImageFilter.GaussianBlur(3))
    alpha = ImageChops.add(blur, drop.point(lambda a: round(a * contact / 255)))
    image = Image.new("RGBA", size)
    image.putalpha(ImageChops.subtract(alpha, shape))
    return image.tobytes()


class PopupShadow:
    """A separate native surface behind the color-keyed Tk window."""

    def __init__(self, menu, x, y, width, height, radius, *, dark=False):
        self.menu = menu
        self.binding = None
        self.hwnd = win_api.user32.CreateWindowExW(
            win_api.WS_EX_LAYERED | win_api.WS_EX_NOACTIVATE | win_api.WS_EX_TOOLWINDOW
            | WS_EX_TOPMOST | WS_EX_TRANSPARENT,
            "STATIC", "", win_api.WS_POPUP, 0, 0, 0, 0, None, None, None, None,
        )
        if not self.hwnd:
            return
        margin = SHADOW_MARGIN
        size = width + 2 * margin, height + 2 * margin
        if not win_api.paint_layered(
            self.hwnd, x - margin, y - margin, size, _shadow_pixels(width, height, radius, dark),
        ):
            self.close()
            return
        if not win_api.user32.SetWindowPos(
            self.hwnd, win_api._window_handle(menu), 0, 0, 0, 0,
            win_api.SWP_NOSIZE | win_api.SWP_NOMOVE | win_api.SWP_NOACTIVATE | SWP_SHOWWINDOW,
        ):
            self.close()
            return
        self.binding = menu.bind("<Destroy>", self._on_destroy, add="+")

    def move(self, x, y):
        """Follow a dragged editing panel without rebuilding the blurred bitmap."""
        if self.hwnd:
            win_api.user32.SetWindowPos(
                self.hwnd, win_api._window_handle(self.menu), x - SHADOW_MARGIN, y - SHADOW_MARGIN,
                0, 0, win_api.SWP_NOSIZE | win_api.SWP_NOACTIVATE,
            )

    def _on_destroy(self, event):
        if event.widget is self.menu:
            self.binding = None
            self.close()

    def close(self):
        if self.binding is not None:
            self.menu.unbind("<Destroy>", self.binding)
            self.binding = None
        if self.hwnd:
            win_api.user32.DestroyWindow(self.hwnd)
            self.hwnd = None
