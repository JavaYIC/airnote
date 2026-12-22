"""Transparent, fixed-advance specimens for the standalone NotePop clock study."""

import math
from functools import lru_cache
from typing import NamedTuple

from gum import gum_clock
from PIL import Image, ImageColor, ImageDraw
from sprint import sprint_clock

from mountain_clock import DAY, NIGHT, finish_frame, mask_for, mountain, row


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
    Face("远山", "山脊藏在数字里，专注时是夕照，休息时换成青山。", DAY, NIGHT),
)
BERRY = ("#612044", "#BD2656", "#633AB4")
BERRY_NIGHT = ("#FFE3F0", "#FF86AE", "#C8AEFF")


def tint(mask, color):
    image = Image.new("RGBA", mask.size, color)
    image.putalpha(mask)
    return image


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
        out.paste(raw.crop(raw.getbbox()).resize((37, 37), Image.Resampling.LANCZOS), (x, 0))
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
    return finish_frame(raw, scale, dark, desktop)
