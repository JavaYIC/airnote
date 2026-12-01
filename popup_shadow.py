"""Soft, click-through shadows for the tray menu."""
from functools import lru_cache
from math import exp, hypot

import win_api

SHADOW_MARGIN = 20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
SWP_SHOWWINDOW = 0x0040


@lru_cache(maxsize=12)
def _shadow_pixels(width, height, radius, dark):
    """Rasterize a diffuse outer shadow with a slightly lower contact edge."""
    margin = SHADOW_MARGIN
    layer_width, layer_height = width + 2 * margin, height + 2 * margin
    pixels = bytearray(layer_width * layer_height * 4)
    ambient, contact = (25, 39) if dark else (17, 28)
    radius = min(radius, width / 2, height / 2)
    center_x, center_y = margin + width / 2, margin + height / 2
    straight_x, straight_y = width / 2 - radius, height / 2 - radius
    columns = [
        (abs(x + .5 - center_x) - straight_x, x * 4 + 3)
        for x in range(layer_width)
    ]
    for y in range(layer_height):
        dy = abs(y + .5 - center_y) - straight_y
        contact_y = abs(y + .5 - center_y - 3) - straight_y
        row = y * layer_width * 4
        for dx, column in columns:
            if dx <= 0 and dy <= 0:
                continue
            outer = hypot(max(0, dx), max(0, dy)) - radius
            if outer <= 0:
                continue
            near = max(0, hypot(max(0, dx), max(0, contact_y)) - radius)
            opacity = ambient * exp(-(outer / 9) ** 2) + contact * exp(-(near / 4) ** 2)
            # Leave the surface itself clear, including when the menu fades in.
            pixels[row + column] = round(opacity * min(1, outer))
    return bytes(pixels)


class PopupShadow:
    """A separate native surface behind the color-keyed Tk window."""

    def __init__(self, menu, x, y, width, height, radius, *, dark=False):
        self.menu = menu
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
        menu.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event):
        if event.widget is self.menu:
            self.close()

    def close(self):
        if self.hwnd:
            win_api.user32.DestroyWindow(self.hwnd)
            self.hwnd = None
