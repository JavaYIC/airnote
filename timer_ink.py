"""Antialiased timer text, independent of Tk's transparent color key."""

import ctypes
from ctypes import wintypes
from functools import lru_cache

from PIL import Image, ImageFilter

from glyph_bitmap import text_mask
from win_api import gdi32, user32

user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
gdi32.GetPixel.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.GetPixel.restype = wintypes.COLORREF


def light_background(x, y, width, previous):
    """Sample three points in the empty top margin. Never capture a screen image."""
    dc = user32.GetDC(None)
    if not dc:
        return previous
    try:
        values = [gdi32.GetPixel(dc, x + width * i // 4, y) for i in (1, 2, 3)]
    finally:
        user32.ReleaseDC(None, dc)
    if 0xffffffff in values:
        return previous
    brightness = sorted(.2126 * (v & 255) + .7152 * ((v >> 8) & 255) + .0722 * (v >> 16)
                        for v in values)[1]
    # Hysteresis avoids flicker over slowly changing backgrounds.
    return brightness >= (112 if previous else 136)


@lru_cache(maxsize=32)
def timer_line(text, family, size, ink, strong):
    """Keep the solid fill intact, with a thin opposite edge on mixed backgrounds."""
    raw = text_mask(text, family, size, weight=600 if strong else 400)
    mask = Image.frombytes("L", (raw.width, raw.height), raw.pixels)
    red, green, blue = bytes.fromhex(ink[1:])
    light = .2126 * red + .7152 * green + .0722 * blue > 127
    outline = Image.new("RGBA", mask.size, "#111319" if light else "#ffffff")
    outline.putalpha(mask.filter(ImageFilter.MaxFilter(5 if size >= 52 else 3)).point(
        lambda coverage: round(coverage * .76)))
    fill = Image.new("RGBA", mask.size, ink)
    fill.putalpha(mask)
    outline.alpha_composite(fill)
    return outline
