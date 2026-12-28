"""NotePop's 远山 clock. Render the landscape once, then mask it to the current figures."""

import math
from functools import lru_cache
from itertools import pairwise

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageOps

from book_clock import ClockPalette
from glyph_bitmap import text_mask

DAY = ("#3A254A", "#CC4730", "#008072")
NIGHT = ("#C5B9FF", "#FFAB7C", "#79E2B1")
LANCZOS = Image.Resampling.LANCZOS


def mask_for(value, family, size, weight):
    im = text_mask(value, family, size, weight=weight)
    return Image.frombytes("L", (im.width, im.height), im.pixels)


@lru_cache(maxsize=12)
def typecase(family, weight, width, height):
    """Fit the widest digit once. Preserve overshoot and baseline across changes."""
    masks = [mask_for(str(i), family, 255, weight) for i in range(10)]
    bounds = [m.getbbox() for m in masks]
    if not all(bounds):
        raise OSError("Missing clock digit")
    top, bottom = min(b[1] for b in bounds), max(b[3] for b in bounds)
    ratio = width / max(b[2] - b[0] for b in bounds)
    cells = {}
    for char, raw, (left, _, right, _) in zip("0123456789", masks, bounds):
        glyph = raw.crop((left, top, right, bottom)).resize((round((right - left) * ratio), height), LANCZOS)
        cell = Image.new("L", (width, height))
        cell.paste(glyph, ((width - glyph.width) // 2, 0))
        cells[char] = cell
    diameter = round(height * 0.135)
    colon = Image.new("L", (diameter + 10, height))
    for y in (round(height * 0.32), round(height * 0.68)):
        y -= diameter // 2
        ImageDraw.Draw(colon).ellipse((5, y, 4 + diameter, y + diameter - 1), 255)
    cells[":"] = colon
    # A paused timer uses the same advance as the final colon.
    pause = Image.new("L", colon.size)
    draw = ImageDraw.Draw(pause)
    for x in (2, pause.width - 13):
        draw.rounded_rectangle((x, height // 4, x + 10, 3 * height // 4), radius=3, fill=255)
    cells["|"] = pause
    return cells


def row(value, family, weight, width, height, gap):
    cells = typecase(family, weight, width, height)
    line = sum(cells[c].width + gap for c in value) - gap
    result = Image.new("L", (line, height))
    x = 0
    for c in value:
        result.paste(cells[c], (x, 0))
        x += cells[c].width + gap
    return result


def mix(a, b, fraction):
    return tuple(round(i + (j - i) * fraction) for i, j in zip(a, b))


@lru_cache(maxsize=16)
def ranges(width, height, ink, accent, night):
    """A continuous ridgeline printed through the entire run of type."""
    sky, base = ImageColor.getrgb(accent), ImageColor.getrgb(ink)
    light = (255, 244, 235) if night else (255, 235, 211)
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = min(1, y / (height * .65))
        draw.line((0, y, width, y), fill=mix(sky, light, (.52 if night else .27) * t))
    # Uneven peak spacing and several scales of detail keep the ridges organic.
    layers = [
        (.28, [(0, .47), (.13, .32), (.24, .52), (.42, .37), (.51, .45),
               (.63, .22), (.72, .39), (.83, .28), (.97, .49), (1, .46)]),
        (.55, [(0, .38), (.15, .60), (.28, .45), (.38, .62), (.52, .48),
               (.59, .56), (.77, .38), (.85, .50), (1, .34)]),
        (.80, [(0, .58), (.08, .63), (.23, .54), (.37, .73), (.46, .67),
               (.61, .71), (.71, .56), (.81, .62), (.95, .48), (1, .51)]),
        (1., [(0, .66), (.18, .81), (.28, .69), (.42, .80), (.54, .76),
              (.64, .86), (.83, .71), (.91, .76), (1, .68)]),
    ]
    for depth, points in layers:
        edge = []
        for (x0, y0), (x1, y1) in pairwise(points):
            for x in range(round(x0 * width), round(x1 * width)):
                ridge_y = y0 + (y1 - y0) * (x / width - x0) / (x1 - x0)
                ridge_y += sum(a * math.sin(x * f + depth * 15) for a, f in ((.018,.15),(.008,.44),(.005,1.58)))
                edge.append((x, round(ridge_y * height)))
        draw.polygon([(0, height), *edge, (width - 1, height)], fill=mix(sky, base, depth))
    return image


def mountain(value, ink, accent, night):
    stencil = row(value, "Impact", 400, 113, 170, 11)
    image = ranges(*stencil.size, ink, accent, night).copy()
    image.putalpha(stencil)
    return image


def finish_frame(raw, scale, dark, desktop):
    frame = ImageOps.expand(raw, 4)
    frame = frame.resize(tuple(max(1, round(n * scale / 4)) for n in frame.size), LANCZOS)
    if not desktop:
        return frame
    radius = max(.7, .85 * scale)
    frame = ImageOps.expand(frame, round(radius * 4 + 1))
    shade = frame.getchannel("A").filter(ImageFilter.GaussianBlur(radius))
    shade = ImageChops.offset(shade, 0, max(1, round(scale * .55)))
    shadow = Image.new("RGBA", frame.size, "#000000" if dark else "#FFFFFF")
    shadow.putalpha(shade.point(lambda v: round(v * .34)))
    return Image.alpha_composite(shadow, frame)


def mountain_clock(clock: str, phase: str, *, dark: bool, scale: float, paused: bool = False,
                   desktop: bool = True, palette: ClockPalette | None = None) -> Image.Image:
    """Use the same 4× glyphs, palette and antialiasing on the desktop and in settings."""
    if palette:
        ink, accent, dark = palette.primary, palette.accent(phase), palette.light_ink
    else:
        ink, focus, rest = NIGHT if dark else DAY
        accent = focus if phase == "focus" else rest
    if paused:
        clock = "|".join(clock.rsplit(":", 1))
    return finish_frame(mountain(clock, ink, accent, dark), scale, dark, desktop)
