"""Small monoline glyphs for the Windows notification area menu."""

import tkinter as tk
import zlib
from base64 import b64encode
from functools import lru_cache
from itertools import pairwise
from math import hypot
from struct import pack

SIZE = 16
STROKE_RADIUS = 0.68

# Each group is a continuous stroke in a 16 × 16 coordinate space.
_STROKES = {
    "opacity": (
        ((8, 1.4), (12, 6.8), (12.8, 9.1), (12.3, 11.4), (10.5, 13.3), (8, 14),
         (5.5, 13.3), (3.7, 11.4), (3.2, 9.1), (4, 6.8), (8, 1.4)),
        ((5.9, 9), (6.5, 10.7), (8.1, 11.4)),
    ),
    "remove": (
        ((2.2, 4.4), (13.8, 4.4)), ((5.8, 4.2), (6.2, 2.2), (9.8, 2.2), (10.2, 4.2)),
        ((3.6, 4.8), (4.5, 13.7), (11.5, 13.7), (12.4, 4.8)),
        ((6.6, 7.1), (6.8, 11.1)), ((9.4, 7.1), (9.2, 11.1)),
    ),
    "hourglass": (
        ((3.4, 2), (12.6, 2)), ((3.4, 14), (12.6, 14)),
        ((4.5, 2), (4.5, 5.1), (11.5, 10.9), (11.5, 14)),
        ((11.5, 2), (11.5, 5.1), (4.5, 10.9), (4.5, 14)),
    ),
    "edit": (
        ((2.8, 13.2), (3.5, 9.8), (11.1, 2.2), (13.8, 4.9), (6.2, 12.5), (2.8, 13.2)),
        ((9.6, 3.7), (12.3, 6.4)),
    ),
    "pin": (
        ((5.3, 2.2), (10.7, 2.2), (10.2, 3.6), (10.2, 6.6), (12.2, 8.7),
         (12.2, 9.7), (3.8, 9.7), (3.8, 8.7), (5.8, 6.6), (5.8, 3.6), (5.3, 2.2)),
        ((8, 9.7), (8, 14)),
    ),
    "show": (
        ((1.8, 8), (3.7, 5.9), (5.7, 4.7), (8, 4.3), (10.3, 4.7), (12.3, 5.9), (14.2, 8),
         (12.3, 10.1), (10.3, 11.3), (8, 11.7), (5.7, 11.3), (3.7, 10.1), (1.8, 8)),
        ((8, 6.3), (9.2, 6.8), (9.7, 8), (9.2, 9.2), (8, 9.7),
         (6.8, 9.2), (6.3, 8), (6.8, 6.8), (8, 6.3)),
    ),
    "hide": (
        ((2.4, 2.4), (13.6, 13.6)),
        ((1.8, 8), (3.7, 5.9), (4.5, 5.4)),
        ((1.8, 8), (3.7, 10.1), (5.7, 11.3), (8, 11.7), (9.5, 11.4)),
        ((6.8, 4.5), (8, 4.3), (10.3, 4.7), (12.3, 5.9), (14.2, 8), (12.4, 10)),
    ),
    "note": (
        ((3.5, 2), (9, 2), (12.5, 5.5), (12.5, 14), (3.5, 14), (3.5, 2)),
        ((9, 2), (9, 5.5), (12.5, 5.5)),
        ((6, 8.4), (10, 8.4)),
        ((6, 11.1), (10, 11.1)),
    ),
    "silence": (
        ((2, 6), (4.5, 6), (8, 3), (8, 13), (4.5, 10), (2, 10), (2, 6)),
        ((10.5, 6.2), (14, 9.8)),
        ((14, 6.2), (10.5, 9.8)),
    ),
    "timer": (
        ((6.1, 1.4), (9.9, 1.4)),
        ((8, 1.4), (8, 3.8)),
        ((11.8, 5.4), (13.2, 4)),
        ((8, 3.8), (10.1, 4.2), (11.8, 5.4), (13, 7.1), (13.4, 9.2),
         (13, 11.3), (11.8, 13), (10.1, 14.2), (8, 14.6), (5.9, 14.2),
         (4.2, 13), (3, 11.3), (2.6, 9.2), (3, 7.1), (4.2, 5.4), (5.9, 4.2), (8, 3.8)),
        ((8, 6.4), (8, 9.2), (10, 10.5)),
    ),
    "app": (
        ((2, 3.1), (14, 3.1), (14, 12.9), (2, 12.9), (2, 3.1)),
        ((2, 6.3), (14, 6.3)),
        ((4.3, 9.7), (8.4, 9.7)),
    ),
    "settings": (
        ((6.8, 2), (9.2, 2), (9.7, 3.5), (11, 4.2), (12.5, 3.9), (13.7, 6.1),
         (12.7, 7.3), (12.7, 8.7), (13.7, 9.9), (12.5, 12.1), (11, 11.8), (9.7, 12.5),
         (9.2, 14), (6.8, 14), (6.3, 12.5), (5, 11.8), (3.5, 12.1), (2.3, 9.9),
         (3.3, 8.7), (3.3, 7.3), (2.3, 6.1), (3.5, 3.9), (5, 4.2), (6.3, 3.5), (6.8, 2)),
        ((8, 6), (9.4, 6.6), (10, 8), (9.4, 9.4), (8, 10), (6.6, 9.4), (6, 8), (6.6, 6.6), (8, 6)),
    ),
    "exit": (
        ((8.6, 4.8), (8.6, 2.4), (2.9, 2.4), (2.9, 13.6), (8.6, 13.6), (8.6, 11.2)),
        ((6.1, 8), (14.1, 8)),
        ((11.2, 5.1), (14.1, 8), (11.2, 10.9)),
    ),
    "check": (((3.5, 8.2), (6.6, 11.1), (12.7, 4.8)),),
}


def _distance(x, y, start, end):
    x1, y1 = start
    dx = end[0] - x1
    dy = end[1] - y1
    t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
    return hypot(x - (x1 + t * dx), y - (y1 + t * dy))


@lru_cache(maxsize=len(_STROKES))
def _mask(name):
    segments = [segment for stroke in _STROKES[name] for segment in pairwise(stroke)]
    alpha = bytearray()
    for row in range(SIZE):
        for column in range(SIZE):
            distance = min(_distance(column + 0.5, row + 0.5, start, end) for start, end in segments)
            coverage = max(0.0, min(1.0, STROKE_RADIUS + 0.5 - distance))
            alpha.append(round(255 * coverage))
    return bytes(alpha)


def _chunk(kind, data):
    return pack(">I", len(data)) + kind + data + pack(">I", zlib.crc32(kind + data))


@lru_cache(maxsize=64)
def _png(name, rgb):
    alpha = _mask(name)
    rows = []
    for offset in range(0, SIZE * SIZE, SIZE):
        row = b"".join(rgb + bytes([opacity]) for opacity in alpha[offset : offset + SIZE])
        rows.append(b"\0" + row)
    header = pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + _chunk(b"IEND", b"")
    )


def menu_icon(master, name, ink):
    """Return a 16-pixel transparent glyph. The caller retains the image."""
    rgb = bytes(round(channel / 257) for channel in master.winfo_rgb(ink))
    return tk.PhotoImage(master=master, data=b64encode(_png(name, rgb)), format="png")
