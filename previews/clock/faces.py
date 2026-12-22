"""Transparent, fixed-advance specimens for the standalone NotePop clock study."""

import math
from functools import lru_cache
from itertools import pairwise
from typing import NamedTuple

from gum import gum_clock
from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageOps
from sprint import sprint_clock

from glyph_bitmap import text_mask


class Face(NamedTuple):
    name: str
    detail: str
    light: tuple[str, str, str]
    night: tuple[str, str, str]


FACES = (
    Face("软糖", "圆头数字，冒号像两颗小果实。", ("#74243F", "#E04051", "#6750BA"),
         ("#FFE2E9", "#FF839A", "#BEACFF")),
    Face("秒轨", "大字显示分钟，右侧圆点沿着秒数倒走。", ("#163D42", "#00816B", "#B74E23"),
         ("#EBFDF7", "#63E2C4", "#FFC388")),
    Face("斜章", "斜线分开分与秒，右上角标明专注或休息。", ("#402A25", "#B14720", "#17675B"),
         ("#FBE8CE", "#FFB67E", "#87E2C3")),
    Face("竞速", "底部刻线随时间缩短，指示本轮剩余比例。", ("#262A34", "#DF3E21", "#126BBA"),
         ("#EEF2FD", "#FF7D57", "#7EC9FF")),
    Face("远山", "山脊藏在数字里，专注时是夕照，休息时换成青山。", ("#3A254A", "#CC4730", "#008072"),
         ("#C5B9FF", "#FFAB7C", "#79E2B1")),
)
BERRY = ("#612044", "#BD2656", "#633AB4")
BERRY_NIGHT = ("#FFE3F0", "#FF86AE", "#C8AEFF")
LANCZOS = Image.Resampling.LANCZOS


def mask_for(value, family, size, weight):
    im = text_mask(value, family, size, weight=weight)
    return Image.frombytes("L", (im.width, im.height), im.pixels)


@lru_cache(maxsize=12)
def typecase(family, weight, width, height):
    """Fit the widest digit once. Preserve overshoot and baseline across changes."""
    masks = [mask_for(str(i), family, 255, weight) for i in range(10)]
    bounds = [m.getbbox() for m in masks]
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


def tint(mask, color):
    image = Image.new("RGBA", mask.size, color)
    image.putalpha(mask)
    return image


def mix(a, b, fraction):
    return tuple(round(i + (j - i) * fraction) for i, j in zip(a, b))


def orbit(value, ink, accent, seconds):
    minutes, sub = value.rsplit(":", 1)
    main = row(minutes, "Bahnschrift", 600, 118, 168, 4)
    minor = row(sub, "Bahnschrift", 600, 41, 63, 4)
    cx, cy = main.width + 107, 92
    image = Image.new("RGBA", (cx + 92, 184))
    image.alpha_composite(tint(main, ink), (0, 8))
    image.alpha_composite(tint(minor, ink), (cx - minor.width // 2, cy - minor.height // 2))
    draw = ImageDraw.Draw(image)
    # The ticks are separate from the numerals, with no disk behind them.
    track = ImageColor.getrgb(ink)
    for tick in range(12):
        angle = tick * math.tau / 12
        x, y = cx + round(88 * math.sin(angle)), cy - round(88 * math.cos(angle))
        r = 3 if tick % 3 == 0 else 2
        draw.ellipse((x-r, y-r, x+r, y+r), fill=(*track, 182 if r == 3 else 118))
    rect = (cx - 78, cy - 78, cx + 78, cy + 78)
    draw.ellipse(rect, outline=(*track, 54), width=7)
    residual = ((seconds - 1) % 60 + 1) if seconds else 0
    angle = residual * 6 - 90
    if residual:
        draw.arc(rect, -90, angle, fill=accent, width=7)
        x = cx + round(75 * math.cos(math.radians(angle)))
        y = cy + round(75 * math.sin(math.radians(angle)))
        draw.ellipse((x - 8, y - 8, x + 8, y + 8), fill=accent)
    return image


@lru_cache(maxsize=2)
def caption(rest):
    out = Image.new("L", (110, 37))
    for x, text in zip((0, 71), "休息" if rest else "专注"):
        raw = mask_for(text, "Microsoft YaHei UI", 100, 600)
        out.paste(raw.crop(raw.getbbox()).resize((37, 37), LANCZOS), (x, 0))
    return out


def folio(value, ink, accent, rest):
    minutes, seconds = value.rsplit(":", 1)
    # Tall contrasted figures and a single forward slash, with a common baseline.
    main = row(minutes, "Times New Roman", 400, 113, 163, 5)
    small = row(seconds, "Times New Roman", 400, 71, 103, 5)
    x = main.width + 96
    img = Image.new("RGBA", (x + small.width, 184))
    img.alpha_composite(tint(main, ink), (0, 10))
    img.alpha_composite(tint(small, ink), (x, 70))
    img.alpha_composite(tint(caption(rest), accent), (x + (small.width - 110) // 2, 15))
    draw = ImageDraw.Draw(img)
    draw.polygon([(x - 17, 0), (x - 10, 0), (x - 80, 183), (x - 87, 183)], fill=accent)
    return img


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
                y = y0 + (y1 - y0) * (x / width - x0) / (x1 - x0)
                y += sum(a * math.sin(x * f + depth * 15) for a, f in ((.018,.15),(.008,.44),(.005,1.58)))
                edge.append((x, round(y * height)))
        draw.polygon([(0, height), *edge, (width - 1, height)], fill=mix(sky, base, depth))
    return image


def mountain(value, ink, accent, night):
    stencil = row(value, "Impact", 400, 113, 170, 11)
    image = ranges(*stencil.size, ink, accent, night).copy()
    image.putalpha(stencil)
    return image


@lru_cache(maxsize=28)
def specimen(face, seconds, duration, rest, dark, berry):
    item = FACES[face]
    day, night = (BERRY, BERRY_NIGHT) if berry else (item.light, item.night)
    ink, focus, pause = night if dark else day
    accent = pause if rest else focus
    mins, sub = divmod(seconds, 60)
    lead = f"{mins:02d}" if mins < 60 else f"{mins // 60}:{mins % 60:02d}"
    value = f"{lead}:{sub:02d}"
    if face == 0:
        return gum_clock(value, ink, accent)
    if face == 1:
        return orbit(value, ink, accent, seconds)
    if face == 2:
        return folio(value, ink, accent, rest)
    if face == 3:
        return sprint_clock(value, ink, accent, seconds / duration)
    return mountain(value, ink, accent, dark)


def clock_frame(face, seconds, duration, *, scale=1.0, dark=False, rest=False, desktop=False, berry=False):
    """Produce straight-alpha pixels for either Tk or the real layered surface."""
    duration = max(1, int(duration))
    seconds = max(0, min(int(seconds), duration))
    raw = specimen(face, seconds, duration, rest, dark, berry)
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
