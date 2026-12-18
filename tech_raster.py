"""Rasterize fine, length-spaced dashes along the contours of native glyphs."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property, lru_cache
from itertools import pairwise
from math import dist

from PIL import Image, ImageColor, ImageDraw

from glyph_bitmap import Mask


@dataclass(frozen=True)
class TechGlyph:
    solid: Image.Image
    mask: Mask
    stroke: str
    font_px: int

    @cached_property
    def outline(self):
        # Previews and reduced-motion notes often never reveal the outline.
        # Only the active letters pay for contour tracing and supersampling.
        paths = _contours(self.mask)
        if not paths:
            return self.solid
        return _dashed_outline(self.mask, paths, self.stroke, self.font_px)

    def frame(self, reveal):
        if reveal <= 0:
            return self.solid
        if reveal >= 1:
            return self.outline
        # The outline has two inks, so blend their premultiplied coverage.
        return Image.blend(self.solid.convert("RGBa"), self.outline.convert("RGBa"), reveal).convert("RGBA")


@lru_cache(maxsize=192)
def _contours(mask):
    width, height, pixels = mask
    peak = max(pixels, default=0)
    if width < 3 or height < 3 or not peak:
        return ()
    level = min(127.5, peak // 2 + .5)
    points, neighbors = {}, defaultdict(list)
    for y in range(height - 1):
        for x in range(width - 1):
            start = y * width + x
            nw, ne = pixels[start:start + 2]
            sw, se = pixels[start + width:start + width + 2]
            if max(nw, ne, sw, se) < level or min(nw, ne, sw, se) > level:
                continue
            sides = ((x, y, True, nw, ne), (x + 1, y, False, ne, se),
                     (x, y + 1, True, sw, se), (x, y, False, nw, sw))
            crossings = []
            for sx, sy, horizontal, near, far in sides:
                if (near > level) == (far > level):
                    continue
                key = sx, sy, horizontal
                if key not in points:
                    fraction = (level - near) / (far - near)
                    points[key] = (sx + fraction, sy) if horizontal else (sx, sy + fraction)
                crossings.append(key)
            if len(crossings) == 4 and ((nw > level) != ((nw + ne + sw + se) / 4 > level)):
                crossings = crossings[1:] + crossings[:1]
            for first, second in zip(crossings[::2], crossings[1::2]):
                neighbors[first].append(second)
                neighbors[second].append(first)

    paths = []
    available = set(points)
    while available:
        first = min(available)
        node: tuple[int, int, bool] | None = first
        previous, path = None, []
        while node is not None and node in available:
            available.remove(node)
            path.append(points[node])
            previous, node = node, next((step for step in neighbors[node] if step != previous), None)
        if node == first and len(path) > 2:
            path.append(path[0])
            paths.append(tuple(path))
    return tuple(paths)


def _dashes(path, pitch):
    lengths = [0.0]
    for start, end in pairwise(path):
        lengths.append(lengths[-1] + dist(start, end))
    total = lengths[-1]
    count = max(1, round(total / pitch))
    period = total / count

    def at(distance):
        index = bisect_right(lengths, distance) - 1
        fraction = (distance - lengths[index]) / (lengths[index + 1] - lengths[index])
        x, y = path[index]
        next_x, next_y = path[index + 1]
        return x + (next_x - x) * fraction, y + (next_y - y) * fraction

    for run in range(count):
        start, end = run * period, (run + .57) * period
        yield (at(start), *path[bisect_right(lengths, start):bisect_left(lengths, end)], at(end))


def _dashed_outline(mask, paths, stroke, font_px):
    samples = 8
    size = mask.width, mask.height
    sample_size = (size[0] * samples, size[1] * samples)
    core, edge = (Image.new("L", sample_size) for _ in range(2))
    draw_core, draw_edge = ImageDraw.Draw(core), ImageDraw.Draw(edge)
    pitch = max(3.5, min(9, font_px * .10))
    thickness = max(.86, min(1.6, font_px * .022))
    core_width = round(thickness * samples)
    edge_width = round((thickness + .9) * samples)
    for path in paths:
        for dash in _dashes(path, pitch):
            points = [((x + .5) * samples - .5, (y + .5) * samples - .5) for x, y in dash]
            draw_edge.line(points, fill=255, width=edge_width, joint="curve")
            draw_core.line(points, fill=255, width=core_width, joint="curve")

    colors = ImageColor.getrgb(stroke) if isinstance(stroke, str) else stroke
    red, green, blue = colors[:3]
    light_ink = red * .2126 + green * .7152 + blue * .0722 > 128
    edge_color, edge_opacity = ("#14202b", .62) if light_ink else ("#f4f8fc", .48)
    # Confine contrast to each dash so the spaces between them expose the desktop.
    outline = Image.new("RGBA", size, edge_color)
    outline.putalpha(edge.resize(size, Image.Resampling.LANCZOS).point(
        lambda coverage: round(max(0, coverage - 12) * edge_opacity)
    ))
    foreground = Image.new("RGBA", size, stroke)
    foreground.putalpha(core.resize(size, Image.Resampling.LANCZOS).point(
        lambda coverage: min(255, round(max(0, coverage - 12) * 1.55))
    ))
    return Image.alpha_composite(outline, foreground)


@lru_cache(maxsize=256)
def build_glyph(mask, ink, stroke, *, font_px):
    """Build true-RGBA solid and dashed poses of identical size from a glyph mask."""
    size = mask.width, mask.height
    coverage = Image.frombytes("L", size, mask.pixels)
    if not coverage.getbbox():
        return None
    solid = Image.new("RGBA", size, ink)
    solid.putalpha(coverage)
    return TechGlyph(solid, mask, stroke, font_px)
