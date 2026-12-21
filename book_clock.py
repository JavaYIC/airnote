"""NotePop's 书页 Pomodoro face, with tabular figures and a raised seconds column."""
from functools import lru_cache
from typing import NamedTuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from glyph_bitmap import text_mask

# Draw at four times the reference size and resample once. Prime marks and
# narrow serifs need the same antialiasing as the figures on a clear desktop.
SCALE = 4
RESAMPLE = Image.Resampling.LANCZOS


class ClockPalette(NamedTuple):
    name: str
    primary: str
    focus: str
    rest: str
    light_ink: bool

    def accent(self, phase):
        return self.focus if phase == "focus" else self.rest


# Three inks per face. The wallpaper, not the application's theme, determines
# whether a light or a dark set of digits will be easiest to read.
CLOCK_PALETTES = {
    "espresso": ClockPalette("焦糖", "#41271F", "#B34218", "#10715F", False),
    "tide": ClockPalette("海盐", "#183D6D", "#006F86", "#974372", False),
    "berry": ClockPalette("莓果", "#612044", "#BD2656", "#633AB4", False),
    "pine": ClockPalette("松针", "#124536", "#007358", "#9A5117", False),
    "apricot": ClockPalette("杏糖", "#FFF1D5", "#FFAE76", "#92E4CB", True),
    "lagoon": ClockPalette("极光", "#A3F5E4", "#80C9FF", "#FFE09B", True),
    "lilac": ClockPalette("暮紫", "#DFCAFF", "#FFACD6", "#99E4FF", True),
    "peach": ClockPalette("蜜桃", "#FFB9AC", "#FFE299", "#B4DEFF", True),
}


def clock_palette(value):
    return CLOCK_PALETTES.get(value) if isinstance(value, str) else None


def _mask(text: str, family: str, size: int, weight: int) -> Image.Image:
    raw = text_mask(text, family, size, weight=weight)
    return Image.frombytes("L", (raw.width, raw.height), raw.pixels)


def _bounds(mask: Image.Image) -> tuple[int, int, int, int]:
    box = mask.getbbox()
    if not box:
        raise OSError("Could not render a clock glyph")
    return box


@lru_cache(maxsize=2)
def _figures(height: int) -> dict[str, Image.Image]:
    """Share a baseline and a fixed advance so changing seconds cannot shift the window."""
    glyphs = [_mask(str(i), "Cambria", 220, 400) for i in range(10)]
    bounds = [_bounds(glyph) for glyph in glyphs]
    top = min(box[1] for box in bounds)
    bottom = max(box[3] for box in bounds)
    ratio = height / (bottom - top)
    width = max(round((box[2] - box[0]) * ratio) for box in bounds)
    cells = {}
    for i, (glyph, (left, _, right, _)) in enumerate(zip(glyphs, bounds)):
        ink = glyph.crop((left, top, right, bottom)).resize((round((right - left) * ratio), height), RESAMPLE)
        cell = Image.new("L", (width, height))
        cell.paste(ink, ((width - ink.width) // 2, 0))
        cells[str(i)] = cell

    diameter = max(4, round(height * .15))
    colon = Image.new("L", (diameter + 2 * SCALE, height))
    for position in (.33, .76):
        y = round(height * position) - diameter // 2
        ImageDraw.Draw(colon).ellipse((SCALE, y, SCALE + diameter - 1, y + diameter - 1), fill=255)
    cells[":"] = colon
    return cells


def _ink(mask: Image.Image, color: str) -> Image.Image:
    # RasterSurface premultiplies at presentation time. Keep straight RGB here.
    result = Image.new("RGBA", mask.size, color)
    result.putalpha(mask)
    return result


def _row(value: str, height: int, gap: int, color: str) -> Image.Image:
    cells = _figures(height * SCALE)
    width = sum(cells[c].width for c in value) + gap * (len(value) - 1)
    result = Image.new("RGBA", (width, height * SCALE))
    x = 0
    for c in value:
        glyph = cells[c]
        result.paste(_ink(glyph, color), (x, 0))
        x += glyph.width + gap
    return result


@lru_cache(maxsize=4)
def _caption(text: str) -> Image.Image:
    mask = _mask(text, "Microsoft YaHei UI", 94, 500)
    mask = mask.crop(_bounds(mask))
    height = 9 * SCALE
    return mask.resize((round(height * mask.width / mask.height), height), RESAMPLE)


def book_clock(clock: str, phase: str, *, dark: bool, scale: float, paused: bool = False,
               desktop: bool = True, palette: ClockPalette | None = None) -> Image.Image:
    """Paint MM′ SS″ or H:MM′ SS″ using only the caller's real timer state."""
    rest = phase != "focus"
    primary = "#FFF2DC" if dark else "#30251C"
    accent = ("#9EDBC1" if dark else "#11654F") if rest else ("#EBC58E" if dark else "#935724")
    if palette:
        primary, accent, dark = palette.primary, palette.accent(phase), palette.light_ink
    label = {"focus": "专注", "short_break": "休息", "long_break": "长休"}[phase]
    caption = _ink(_caption("暂停" if paused else label), primary)
    leading, seconds = clock.rsplit(":", 1)
    minutes = _row(leading, 43, 9, primary)
    small = _row(seconds, 21, 6, accent)
    x = minutes.width + 14 * SCALE
    face = Image.new("RGBA", (x + small.width + 10 * SCALE, minutes.height + SCALE))
    face.alpha_composite(minutes)
    face.alpha_composite(small, (x, SCALE))
    face.alpha_composite(caption, (x + SCALE, minutes.height - caption.height - SCALE))
    draw = ImageDraw.Draw(face)
    for offset, length, color in (
        (minutes.width + 4 * SCALE, 10, primary),
        (x + small.width + 3 * SCALE, 6, accent),
        (x + small.width + 6 * SCALE, 6, accent),
    ):
        draw.polygon(((offset, SCALE), (offset + 2*SCALE, SCALE),
                      (offset - SCALE, length*SCALE), (offset - 2*SCALE, length*SCALE)), fill=color)

    face = ImageOps.expand(face, SCALE)
    target = (round(face.width * scale / SCALE), round(face.height * scale / SCALE))
    face = face.resize(target, RESAMPLE)
    if not desktop:
        return face

    radius = max(.7, .85 * scale)
    face = ImageOps.expand(face, round(radius * 4 + 1))
    shade = face.getchannel("A").filter(ImageFilter.GaussianBlur(radius))
    shade = ImageChops.offset(shade, 0, max(1, round(scale * .55)))
    strength = .28 if dark else .36
    shadow = _ink(shade.point(lambda v: round(v * strength)), "#000000" if dark else "#FFFFFF")
    return Image.alpha_composite(shadow, face)
