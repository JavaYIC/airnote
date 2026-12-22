"""竞速 · a cut-corner, tabular racing face, drawn at 4× for the preview."""

from PIL import Image, ImageColor, ImageDraw

# All outlines share a 108 × 136 cell. Keep counters open at small desktop sizes.
_WIDTH, _HEIGHT, _SLANT, _GAP = 108, 136, 34, 14
_ZERO = (
    (22, 0), (85, 0), (107, 22), (107, 113),
    (85, 135), (22, 135), (0, 113), (0, 22),
)
_SIX = (
    (22, 0), (103, 0), (103, 26), (39, 26), (32, 33), (32, 54),
    (88, 54), (107, 73), (107, 114), (86, 135), (21, 135), (0, 114), (0, 22),
)
_OUTLINES = {
    "0": _ZERO,
    "1": (
        (7, 30), (48, 0), (76, 0), (76, 109), (99, 109), (99, 135),
        (7, 135), (7, 109), (43, 109), (43, 43), (37, 43), (7, 63),
    ),
    "2": (
        (21, 0), (86, 0), (107, 21), (107, 60), (32, 104), (32, 109),
        (107, 109), (107, 135), (0, 135), (0, 87), (75, 43), (75, 33),
        (68, 26), (39, 26), (32, 33), (32, 44), (0, 44), (0, 21),
    ),
    "3": (
        (2, 0), (86, 0), (107, 21), (107, 52), (93, 66), (107, 80),
        (107, 114), (86, 135), (0, 135), (0, 109), (68, 109), (75, 102),
        (75, 87), (68, 80), (31, 80), (31, 54), (68, 54), (75, 47),
        (75, 33), (68, 26), (2, 26),
    ),
    "4": (
        (47, 0), (81, 0), (34, 79), (61, 79), (61, 53), (93, 53),
        (93, 79), (107, 79), (107, 105), (93, 105), (93, 135), (61, 135),
        (61, 105), (0, 105), (0, 79),
    ),
    "5": (
        (0, 0), (105, 0), (105, 26), (32, 26), (32, 54), (87, 54),
        (107, 74), (107, 114), (86, 135), (0, 135), (0, 109), (68, 109),
        (75, 102), (75, 87), (68, 80), (0, 80),
    ),
    "6": _SIX,
    "7": ((0, 0), (107, 0), (107, 27), (54, 135), (17, 135), (71, 27), (0, 27)),
    "8": (
        (21, 0), (86, 0), (107, 21), (107, 53), (94, 66), (107, 79),
        (107, 114), (86, 135), (21, 135), (0, 114), (0, 79), (13, 66),
        (0, 53), (0, 21),
    ),
    "9": tuple((107 - x, 135 - y) for x, y in _SIX),
}
_HOLES = {"0": ((27, 108),), "6": ((80, 109),), "8": ((26, 54), (80, 109)), "9": ((26, 55),)}


def _gauge(draw, width, ink, accent, remaining):
    # Eight banks of five marks for MM:SS, extended proportionally for hours.
    banks = round((width - _SLANT) / 64.5)
    pitch = (width - _SLANT + 5) / banks
    active = min(1.0, max(0.0, remaining)) * banks * 5
    dim = (*ImageColor.getrgb(ink)[:3], 73)
    for bank in range(banks):
        for step in range(5):
            x = round(bank * pitch + step * (pitch - 5) / 5)
            height = 17 if step == 0 else 11
            slant = round(height * 0.35)
            length = 8 if step == 0 else 6
            fill = accent if bank * 5 + step < active else dim
            draw.polygon(
                ((x, 165), (x + slant, 166 - height),
                 (x + slant + length, 166 - height), (x + length, 165)),
                fill,
            )


def sprint_clock(value: str, ink: str, accent: str, remaining: float) -> Image.Image:
    """Draw MM:SS or H:MM:SS with a slanted gauge for the fraction still left."""
    advances = [28 if ch == ":" else _WIDTH for ch in value]
    width = sum(advances) + (len(value) - 1) * _GAP + _SLANT
    face = Image.new("RGBA", (width, 166))
    draw = ImageDraw.Draw(face)
    offset = 0

    def polygon(points, color):
        draw.polygon([(offset + x + round(_SLANT * (1 - y / (_HEIGHT - 1))), y)
                      for x, y in points], color)

    for digit, advance in zip(value, advances):
        if digit == ":":
            for y in (27, 81):
                polygon(((0, y + 6), (6, y), (27, y), (27, y + 21),
                         (21, y + 27), (0, y + 27)), accent)
        else:
            polygon(_OUTLINES[digit], ink)
            for a, b in _HOLES.get(digit, ()):
                polygon(((38, a), (69, a), (75, a + 6), (75, b - 6),
                         (69, b), (38, b), (32, b - 6), (32, a + 6)), (0, 0, 0, 0))
        offset += advance + _GAP
    _gauge(draw, width, ink, accent, remaining)
    return face
