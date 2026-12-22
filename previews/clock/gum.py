"""软糖 · hand-drawn, fixed-pitch figures for the transparent clock preview."""

from functools import lru_cache

from PIL import Image, ImageDraw

_HEIGHT, _DIGIT, _COLON, _GAP = 156, 112, 50, 9
_AA = 3

# A round nib follows each contour. A coordinate pair is a line, three pairs
# describe a cubic. The double-storey figures use a slightly lighter stroke
# to keep the small counters open after scaling down.
Contour = list[tuple[int, ...]]
_GLYPHS: dict[str, tuple[int, list[Contour]]] = {
    "0": (36, [
        [(56, 18), (31, 18, 18, 38, 18, 68), (18, 88), (18, 118, 31, 138, 56, 138),
         (81, 138, 94, 118, 94, 88), (94, 68), (94, 38, 81, 18, 56, 18)],
    ]),
    "1": (36, [
        [(24, 43), (59, 20), (62, 18, 64, 16, 64, 24), (64, 138)],
        [(27, 138), (89, 138)],
    ]),
    "2": (36, [
        [(20, 44), (25, 28, 36, 18, 56, 18), (78, 18, 92, 30, 92, 49),
         (92, 65, 84, 75, 69, 88), (24, 127), (17, 133, 17, 138, 26, 138), (94, 138)],
    ]),
    "3": (34, [
        [(23, 34), (30, 23, 42, 17, 57, 17), (77, 17, 90, 28, 90, 46),
         (90, 63, 76, 74, 54, 74), (77, 74, 94, 85, 94, 105),
         (94, 125, 78, 139, 55, 139), (38, 139, 27, 133, 19, 122)],
    ]),
    "4": (34, [
        [(47, 17), (20, 81), (15, 93, 17, 99, 30, 99), (95, 99)],
        [(75, 56), (75, 139)],
    ]),
    "5": (34, [
        [(88, 17), (33, 17), (25, 74), (33, 70, 42, 67, 55, 67),
         (80, 67, 94, 81, 94, 103), (94, 124, 79, 139, 56, 139),
         (39, 139, 28, 134, 18, 122)],
    ]),
    "6": (34, [
        [(83, 25), (75, 19, 68, 17, 57, 17), (30, 17, 17, 39, 17, 75),
         (17, 91), (17, 121, 33, 139, 56, 139), (80, 139, 95, 123, 95, 100),
         (95, 78, 80, 62, 58, 62), (36, 62, 19, 77, 18, 99)],
    ]),
    "7": (36, [
        [(18, 18), (87, 18), (95, 18, 96, 22, 91, 31), (69, 68, 51, 100, 48, 138)],
    ]),
    "8": (34, [
        [(56, 17), (35, 17, 22, 30, 22, 46), (22, 62, 36, 74, 56, 74),
         (76, 74, 90, 62, 90, 46), (90, 30, 77, 17, 56, 17)],
        [(56, 74), (33, 74, 17, 87, 17, 106), (17, 125, 33, 139, 56, 139),
         (79, 139, 95, 125, 95, 106), (95, 87, 79, 74, 56, 74)],
    ]),
}


def _path(contour: Contour):
    x, y = contour[0]
    yield x * _AA, y * _AA
    for segment in contour[1:]:
        if len(segment) == 2:
            x, y = segment
            yield x * _AA, y * _AA
            continue
        a, b, c, d, end_x, end_y = segment
        for i in range(1, 25):
            t = i / 24
            u = 1 - t
            yield (
                round(_AA * (u**3*x + 3*u*u*t*a + 3*u*t*t*c + t**3*end_x)),
                round(_AA * (u**3*y + 3*u*u*t*b + 3*u*t*t*d + t**3*end_y)),
            )
        x, y = end_x, end_y


@lru_cache(maxsize=11)
def _mask(char: str) -> Image.Image:
    if char == "9":
        return _mask("6").transpose(Image.Transpose.ROTATE_180)
    width = _COLON if char == ":" else _DIGIT
    mask = Image.new("L", (width * _AA, _HEIGHT * _AA))
    pen = ImageDraw.Draw(mask)

    def dot(x, y, r):
        pen.ellipse((x - r, y - r, x + r - 1, y + r - 1), fill=255)

    if char == ":":
        for y in (56, 113):
            dot(25 * _AA, y * _AA, 18 * _AA)
        # A small leaf over the first berry.
        leaf: Contour = [(24, 32), (24, 19, 34, 10, 48, 10), (48, 23, 39, 32, 24, 32)]
        pen.polygon(list(_path(leaf)), fill=255)
    else:
        stroke, contours = _GLYPHS[char]
        for contour in contours:
            points = list(_path(contour))
            pen.line(points, fill=255, width=stroke * _AA)
            for x, y in points:
                dot(x, y, stroke * _AA // 2)
    return mask.resize((width, _HEIGHT), Image.Resampling.LANCZOS)


def gum_clock(value: str, ink: str, accent: str) -> Image.Image:
    """Render MM:SS or H:MM:SS at 4× with a stable slot for every figure."""
    masks = [_mask(char) for char in value]
    width = sum(mask.width for mask in masks) + _GAP * (len(masks) - 1)
    frame = Image.new("RGBA", (width, _HEIGHT))
    x = 0
    for char, mask in zip(value, masks):
        cell = Image.new("RGBA", mask.size, accent if char == ":" else ink)
        cell.putalpha(mask)
        frame.paste(cell, (x, 0))
        x += mask.width + _GAP
    return frame
