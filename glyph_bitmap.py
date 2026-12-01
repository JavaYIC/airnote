"""Render native Windows glyph coverage for the desktop text effects."""

from base64 import b64encode
import ctypes
from ctypes import wintypes
from functools import lru_cache
from struct import pack
import tkinter as tk
from typing import NamedTuple
import zlib

from win_api import gdi32, user32


class Mask(NamedTuple):
    width: int
    height: int
    pixels: bytes


DT_CALCRECT = 0x0400
DT_SINGLELINE = 0x0020
DT_NOPREFIX = 0x0800
TRANSPARENT = 1
WHITE = 0xffffff
DEFAULT_CHARSET = 1
ANTIALIASED_QUALITY = 4

gdi32.CreateFontW.argtypes = (ctypes.c_int,) * 5 + (wintypes.DWORD,) * 8 + (wintypes.LPCWSTR,)
gdi32.CreateFontW.restype = wintypes.HFONT
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int,
                            ctypes.POINTER(wintypes.RECT), wintypes.UINT]
user32.DrawTextW.restype = ctypes.c_int


@lru_cache(maxsize=192)
def text_mask(text, family, size, *, bold=False, weight=None):
    """Return a padded, antialiased mask for one line in the active font."""
    size = max(1, round(size))
    if not text:
        return Mask(1, 1, b"\0")
    dc = gdi32.CreateCompatibleDC(None)
    if not dc:
        raise OSError("Could not prepare a glyph drawing surface")
    font = bitmap = previous_font = previous_bitmap = None
    try:
        if weight is None:
            weight = 700 if bold else 400
        font = gdi32.CreateFontW(-size, 0, 0, 0, weight, 0, 0, 0, DEFAULT_CHARSET,
                                 0, 0, ANTIALIASED_QUALITY, 0, family)
        if not font:
            raise OSError("Could not load the glyph font")
        previous_font = gdi32.SelectObject(dc, font)
        text_length = len(text.encode("utf-16-le", errors="surrogatepass")) // 2
        bounds = wintypes.RECT()
        flags = DT_SINGLELINE | DT_NOPREFIX
        if not user32.DrawTextW(dc, text, text_length, ctypes.byref(bounds), flags | DT_CALCRECT):
            raise OSError("Could not measure the glyphs")
        padding = 2
        width, height = max(1, bounds.right) + 2 * padding, max(1, bounds.bottom) + 2 * padding
        if width * height > 262144:
            raise OSError("Glyph bitmap exceeds the drawing budget")
        header = pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(dc, header, 0, ctypes.byref(bits), None, 0)
        if not bitmap:
            raise OSError("Could not create the glyph bitmap")
        previous_bitmap = gdi32.SelectObject(dc, bitmap)
        byte_count = width * height * 4
        ctypes.memset(bits, 0, byte_count)
        gdi32.SetBkMode(dc, TRANSPARENT)
        gdi32.SetTextColor(dc, WHITE)
        area = wintypes.RECT(padding, padding, width - padding, height - padding)
        if not user32.DrawTextW(dc, text, text_length, ctypes.byref(area), flags):
            raise OSError("Could not draw the glyphs")
        gdi32.GdiFlush()
        return Mask(width, height, ctypes.string_at(bits, byte_count)[::4])
    finally:
        if bitmap:
            gdi32.SelectObject(dc, previous_bitmap)
            gdi32.DeleteObject(bitmap)
        if font:
            gdi32.SelectObject(dc, previous_font)
            gdi32.DeleteObject(font)
        gdi32.DeleteDC(dc)


def _png_chunk(kind, data):
    return pack(">I", len(data)) + kind + data + pack(">I", zlib.crc32(kind + data))


def png_mask(width, height, ink, alpha):
    """Encode a constant-color RGBA image with the supplied coverage bytes."""
    pixel_count = width * height
    rgb = bytes.fromhex(ink.removeprefix("#"))
    if len(rgb) != 3 or len(alpha) != pixel_count:
        raise ValueError("Invalid glyph color or alpha dimensions")
    rgba = bytearray(pixel_count * 4)
    for channel, value in enumerate(rgb):
        rgba[channel::4] = bytes([value]) * pixel_count
    rgba[3::4] = alpha
    stride = width * 4
    scanlines = b"".join(b"\0" + rgba[start:start + stride] for start in range(0, len(rgba), stride))
    header = pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", header)
            + _png_chunk(b"IDAT", zlib.compress(scanlines, 3)) + _png_chunk(b"IEND", b""))


def photo_mask(master, width, height, ink, alpha):
    """Create a Tk image with transparent padding and antialiased edges."""
    return tk.PhotoImage(master=master, data=b64encode(png_mask(width, height, ink, alpha)), format="png")
