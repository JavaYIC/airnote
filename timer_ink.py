"""Antialiased timer text, independent of Tk's transparent color key."""

import ctypes
from ctypes import wintypes
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

from glyph_bitmap import text_mask
from themes import TIMER_FAMILY, get_theme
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


def compact_clock(clock, *, scale, ink, paused):
    """Reserve space for a pause mark to keep digits still on successive clicks."""
    digits = timer_line(clock, TIMER_FAMILY, round(38 * scale), ink, True)
    bar = max(2, round(3 * scale))
    frame = Image.new("RGBA", (digits.width + 5 * bar, digits.height))
    frame.alpha_composite(digits)
    if paused:
        draw = ImageDraw.Draw(frame)
        for offset in (1, 3):
            x = digits.width + bar * offset
            draw.rounded_rectangle((x, frame.height // 3, x + bar - 1, frame.height * 2 // 3),
                                   radius=bar // 2, fill=ink)
    return frame


def countdown_ink(palette, light_backdrop):
    return palette.primary if palette else get_theme("paper" if light_backdrop else "slate")["text"]
