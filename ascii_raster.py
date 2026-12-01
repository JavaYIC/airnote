"""Render a fixed grid of translucent characters with shifting color at the contour."""

from functools import lru_cache
from math import sin

import numpy as np
from PIL import Image

from glyph_bitmap import text_mask


CELL_WIDTH, CELL_HEIGHT = 5, 8
SYMBOLS = " .:',;!-rv+=*o%#&@"
PAPER_MATERIAL = np.asarray(((213, 225, 227), (224, 233, 216), (105, 146, 151)), dtype=np.float32) / 255
SLATE_MATERIAL = np.asarray(((110, 140, 154), (121, 153, 136), (211, 241, 232)), dtype=np.float32) / 255
SPECTRUM = np.asarray(((67, 244, 102), (240, 241, 35), (255, 113, 66), (236, 66, 225),
                       (116, 99, 248), (47, 210, 250)), dtype=np.float32) / 255


def blend(first, second, amount):
    return first + (second - first) * amount[..., None]


@lru_cache(maxsize=32)
def _material(light, color):
    if not color:
        return PAPER_MATERIAL if light else SLATE_MATERIAL
    base = np.asarray(tuple(bytes.fromhex(color[1:])), dtype=np.float32) / 255
    # Keep the symbols legible while the blocks and spectral edges shift.
    contrast = float(base @ (.2126, .7152, .0722) < .52)
    return base, base * .83 + contrast * .17, base * .42 + contrast * .58


@lru_cache(maxsize=8)
def glyph_atlas(width, height):
    """Scale the font advance and baseline together so small symbols stay small."""
    tiles = np.zeros((len(SYMBOLS), height, width), dtype=np.float32)
    for index, character in enumerate(SYMBOLS[1:], start=1):
        mask = text_mask(character, "Consolas", 40)
        glyph = Image.frombytes("L", (mask.width, mask.height), mask.pixels)
        glyph = glyph.crop((2, 2, mask.width - 2, mask.height - 2))
        glyph = glyph.resize((max(1, width - 1), height), Image.Resampling.LANCZOS)
        tiles[index, :, :glyph.width] = np.asarray(glyph, dtype=np.float32) / 255
    return tiles


class AsciiRaster:
    def __init__(self, mask, width, height):
        self.width = width
        self.height = height
        pixels = np.frombuffer(mask.pixels, dtype=np.uint8).reshape(mask.height, mask.width)
        active_rows = np.flatnonzero(np.max(pixels, axis=1) > 32)
        self.cap_height = active_rows[-1] - active_rows[0] + 1 if active_rows.size else mask.height
        # A short note still needs enough rows to distinguish the letter shapes.
        self.cell_height = min(CELL_HEIGHT, max(4, round(self.cap_height / 18)))
        self.cell_width = max(2, round(CELL_WIDTH * self.cell_height / CELL_HEIGHT))
        self.rows = (height + self.cell_height - 1) // self.cell_height
        self.columns = (width + self.cell_width - 1) // self.cell_width
        row, column = np.indices((self.rows, self.columns), dtype=np.float32)
        self.x = (column + .5) * self.cell_width - width / 2
        self.y = (row + .5) * self.cell_height - height / 2
        self.mask = np.pad(pixels.astype(np.float32) / 255, 1)
        self.center = ((mask.width + 1) / 2, (mask.height + 1) / 2)
        self.grain = np.random.default_rng(width + height * 101).random((self.rows, self.columns), dtype=np.float32)

    def _coverage(self, x, y):
        px = np.clip(x + self.center[0], 0, self.mask.shape[1] - 1.001)
        py = np.clip(y + self.center[1], 0, self.mask.shape[0] - 1.001)
        left, top = px.astype(np.intp), py.astype(np.intp)
        fx, fy = px - left.astype(np.float32), py - top.astype(np.float32)
        upper = self.mask[top, left] * (1 - fx) + self.mask[top, left + 1] * fx
        lower = self.mask[top + 1, left] * (1 - fx) + self.mask[top + 1, left + 1] * fx
        return upper * (1 - fy) + lower * fy

    def render(self, seconds, *, light, color=None, pointer=None, hover=0, tilt=(0, 0), hue=0, intro=0, ripples=()):
        pitch, yaw = tilt
        period = seconds * 2.15
        depth = 1 + (self.x * sin(yaw) + self.y * sin(pitch)) / max(self.width, self.height)
        x = self.x * depth - (.036 * self.cap_height + 1) * np.sin(self.y * .085 + period)
        y = self.y * depth + (.022 * self.cap_height + .6) * np.sin(self.x * .057 - period * .67)

        ring = np.zeros_like(x)
        for center_x, center_y, age, span in ripples:
            offset_x, offset_y = self.x - center_x, self.y - center_y
            distance = np.hypot(offset_x, offset_y)
            travel = np.clip(age / 1.2, 0, 1)
            radius = span * .72 * travel * (1.6 - .6 * travel)
            strength = np.clip(1 - np.abs(distance - radius) / (self.cell_height * 2.25), 0, 1)
            strength *= (1 - travel) ** 1.6
            ring = np.maximum(ring, strength)
            push = strength * self.cell_height / np.maximum(1, distance)
            x, y = x - offset_x * push, y - offset_y * push

        # The sharper colors follow opposite sides of the moving silhouette.
        # Sampling to either side gives neighboring cells a stable direction.
        width = self.cell_width * (.48 + .13 * sin(period * .92))
        center = self._coverage(x, y)
        ahead = self._coverage(x + width, y - width * .28)
        behind = self._coverage(x - width, y + width * .28)
        direction = ahead - behind
        edge = np.clip((np.abs(direction) - .25) * 1.85, 0, 1)
        streak = .50 + .50 * np.sin(self.y * .063 + self.x * .023 - period * .7 + hue) ** 2
        fringe = np.clip(edge * streak * 1.1, 0, 1)
        contour = np.clip((np.maximum(ahead, behind) - .08) * 1.25, 0, 1)
        visible = np.maximum(center, contour * fringe * .33)

        palette = _material(light, color)
        tone = .5 + .5 * np.sin(self.x * .017 - self.y * .012 + period * .42 + hue)
        body = blend(palette[0], palette[1], tone)
        phase = self.x * .004 + self.y * .022 + period * .48 + hue * 1.22
        band = np.floor(phase).astype(np.intp) + np.where(direction > 0, 3, 0)
        spectral = SPECTRUM[band % len(SPECTRUM)]
        color = blend(body, spectral, fringe)

        block = np.clip(visible * 1.6, 0, 1) * (.87 - .58 * intro)
        body_index = np.clip((center * 5 + self.grain * 5 + 3).astype(np.intp), 1, len(SYMBOLS) - 1)
        traces = center > .13
        opacity = traces * (.74 - intro * .27)
        if intro > 0 or ripples or (pointer is not None and hover > 0):
            rng = np.random.default_rng(int(seconds * 14) % 65536)
            noise = rng.random(self.grain.shape, dtype=np.float32)
            roll = noise < intro * .65
            if pointer is not None and hover > 0:
                reach = max(22, self.cap_height * .60)
                distance = np.hypot(self.x - pointer[0], self.y - pointer[1])
                heat = np.clip(1 - distance / reach, 0, 1)
                roll |= noise < hover * heat * .7
            in_ring = noise < ring * .69
            random_index = rng.integers(1, len(SYMBOLS), self.grain.shape)
            body_index = np.where(roll | in_ring, random_index, body_index)
            opacity = np.maximum(opacity, in_ring * ring * .54)

        glyph = glyph_atlas(self.cell_width, self.cell_height)[body_index].transpose(0, 2, 1, 3)
        foreground = glyph * opacity[:, None, :, None]
        alpha = foreground + block[:, None, :, None] * (1 - foreground)
        share = foreground / np.maximum(alpha, 1 / 255)
        ink = blend(palette[2], spectral, fringe * .65)
        rgb = color[:, None, :, None, :] + (ink - color)[:, None, :, None, :] * share[..., None]
        rgba = np.empty((self.rows, self.cell_height, self.columns, self.cell_width, 4), dtype=np.uint8)
        rgba[..., :3] = np.uint8(rgb * 255 + .5)
        rgba[..., 3] = np.uint8(alpha * 255 + .5)
        frame = rgba.reshape(self.rows * self.cell_height, self.columns * self.cell_width, 4)
        return Image.fromarray(frame[:self.height, :self.width])
