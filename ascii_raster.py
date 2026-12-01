"""Rasterize an RGB-shifted ASCII grid into a transparent desktop image."""

from functools import lru_cache
from math import cos, sin

import numpy as np
from PIL import Image

from glyph_bitmap import text_mask


CELL_WIDTH, CELL_HEIGHT = 4, 6
CHARACTERS = " .'`^\",:;Il!i~+_-?][}{1)(|/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$"
PINK, CORAL, GOLD = np.float32(((255, 97, 136), (252, 152, 103), (255, 216, 102))) / 255
RGB_AXIS = np.float32((1 / 3**.5,) * 3)
# The supplied preview was captured mid-hue shift, with mint in the letter
# bodies and blue-violet at the fringe. Start near that pose on the desktop.
MINT_HUE = 1.65
SPARKLE = np.float32(((.21, .99, .67), (.33, .87, 1), (.67, .43, 1),
                      (1, .47, .67), (1, .80, .36)))


def smoothstep(low, high, values):
    fraction = np.clip((values - low) / (high - low), 0, 1)
    return fraction * fraction * (3 - 2 * fraction)


def hash_grid(x, y):
    return np.remainder(np.sin(x * 12.9898 + y * 78.233) * 43758.5453, 1)


@lru_cache(maxsize=1)
def glyph_atlas():
    tiles = []
    for character in CHARACTERS:
        tile = Image.new("L", (CELL_WIDTH, CELL_HEIGHT))
        if character != " ":
            glyph = text_mask(character, "Consolas", 28)
            image = Image.frombytes("L", (glyph.width, glyph.height), glyph.pixels)
            image = image.crop((2, 2, glyph.width - 2, glyph.height - 2))
            image = image.resize((CELL_WIDTH, CELL_HEIGHT), Image.Resampling.LANCZOS)
            tile.paste(image)
        tiles.append(np.asarray(tile))
    return np.float32(tiles) / 255


class AsciiRaster:
    def __init__(self, mask, width, height):
        self.width = width
        self.height = height
        self.mask = np.pad(np.frombuffer(mask.pixels, dtype=np.uint8).reshape(mask.height, mask.width), 1)
        self.center_x = (mask.width + 1) / 2
        self.center_y = (mask.height + 1) / 2
        self.rows = (height + CELL_HEIGHT - 1) // CELL_HEIGHT
        self.columns = (width + CELL_WIDTH - 1) // CELL_WIDTH
        self.row, self.column = np.indices((self.rows, self.columns), dtype=np.float32)
        self.x = (self.column + .5) * CELL_WIDTH - width / 2
        self.y = (self.row + .5) * CELL_HEIGHT - height / 2
        self.spread = np.hypot(self.x / max(1, mask.width / 2), self.y / max(1, mask.height / 2)) * .82
        ember = smoothstep(0, .64, self.spread)[..., None]
        rim = smoothstep(.45, 1.15, self.spread)[..., None]
        self.tint = (PINK + (CORAL - PINK) * ember) * (1 - rim) + GOLD * rim

    def _coverage(self, x, y):
        ix = np.clip(x + self.center_x, 0, self.mask.shape[1] - 1.001)
        iy = np.clip(y + self.center_y, 0, self.mask.shape[0] - 1.001)
        left = ix.astype(np.intp)
        top = iy.astype(np.intp)
        dx, dy = ix - left, iy - top
        above = self.mask[top, left] * (1 - dx) + self.mask[top, left + 1] * dx
        below = self.mask[top + 1, left] * (1 - dx) + self.mask[top + 1, left + 1] * dx
        return np.float32((above * (1 - dy) + below * dy) / 255)

    def render(self, seconds, *, light, pointer=None, hover=0, tilt=(0, 0), hue=0, intro=0, ripples=()):
        # Project the plane onto a stationary character grid. The projected ink
        # moves between cells, so the note never has to resize as the wave travels.
        pitch, yaw = tilt
        depth = 1 + (self.x * sin(yaw) + self.y * sin(pitch)) / max(3.4 * self.height, 2 * self.width)
        x = self.x * depth / cos(yaw)
        y = self.y * depth / cos(pitch)
        wave = 5 * sin(seconds)
        x = x - np.sin(wave - y * .11) * (self.height * .032)
        scale = 1 + np.sin(wave + x * .085) * .033
        x, y = x / scale, (y - cos(wave) * self.height * .011) / scale

        ring = np.zeros_like(x)
        for center_x, center_y, age, span in ripples:
            dx, dy = self.x - center_x, self.y - center_y
            distance = np.hypot(dx, dy)
            band = (1 - smoothstep(0, 18, np.abs(distance - age * span * .75))) * (1 - age / 1.2)
            ring = np.maximum(ring, band)
            push = band * 7 / np.maximum(1, distance)
            x, y = x - dx * push, y - dy * push

        coverage = self._coverage(x, y)
        split = 1.4 + .9 * sin(seconds * 1.7)
        warm = self._coverage(x + split, y + 1.2)
        cool = self._coverage(x - split, y - .8)
        intensity = .3 * warm + .6 * coverage + .1 * cool
        texture = hash_grid(self.column * .49 + 3.6, self.row * 1.1 + 9.2)
        density = np.clip(np.floor(intensity * (len(CHARACTERS) - 1) * (.56 + texture * .44) + .5),
                          1, len(CHARACTERS) - 1)
        tick = int(seconds * 18)
        random = 1 + np.floor(hash_grid(self.column * 1.7 + tick * .37,
                                       self.row * 1.7 + tick * .37) * (len(CHARACTERS) - 1))
        decoding = hash_grid(self.column * .37 + 2.1, self.row * .37 + 2.1) < intro
        scrambled = decoding.copy()
        local_hover = 0
        if pointer is not None and hover > 0:
            reach = max(24, self.height * .82)
            distance = np.hypot(self.x - pointer[0], self.y - pointer[1])
            local_hover = hover * (1 - smoothstep(reach * .35, reach, distance))
            scrambled |= hash_grid(self.column + tick * 7.13, self.row + tick * 7.13) < .58 * local_hover

        content = coverage > .09
        in_ripple = hash_grid(self.column + tick * 3.1, self.row + tick * 3.1) < ring
        indices = np.where(in_ripple | (content & scrambled), random, np.where(content, density, 0))
        glyph = glyph_atlas()[indices.astype(np.intp)]
        glyph = glyph * np.maximum(content * (1 - .35 * decoding), ring * .75)[..., None, None]
        glyph = glyph.transpose(0, 2, 1, 3).reshape(self.rows * CELL_HEIGHT, self.columns * CELL_WIDTH)
        glyph = glyph[:self.height, :self.width]

        # Adjacent RGB samples provide the split edges without adding backdrop ink.
        fringing = np.stack((warm - coverage, -.35 * (warm - cool), cool - coverage), axis=-1)
        tint = self.tint + fringing * .35
        hue += MINT_HUE
        tint = tint * cos(hue) + np.cross(RGB_AXIS, tint) * sin(hue) + tint.mean(axis=-1, keepdims=True) * (1 - cos(hue))
        tint = np.clip(tint, 0, 1)
        phase = hash_grid(self.column + 12.7, self.row - 4.1)
        flash = np.maximum(0, np.sin(seconds * (4 + phase * 8) + phase * 23)) ** 8
        flash *= (phase > .72) * (.7 + .26 * local_hover)
        glint = SPARKLE[(phase * 19).astype(np.intp) % len(SPARKLE)]
        tint = tint * (1 - flash[..., None]) + glint * flash[..., None]
        ink = tint * .70 + np.float32((.07, .05, .11)) if light else tint * .76 + .22
        blocks = tint * .85 + .12 if light else tint * .33 + .06

        def pixels(cells):
            return cells.repeat(CELL_HEIGHT, axis=0).repeat(CELL_WIDTH, axis=1)[:self.height, :self.width]

        fringe_coverage = np.maximum(warm, cool) * (1 - coverage) * .30
        blocks_alpha = np.maximum(coverage * (.14 if light else .25), fringe_coverage)
        block = pixels(blocks_alpha * (1 - intro * .72))
        alpha = glyph + block * (1 - glyph)
        rgb = pixels(ink) * glyph[..., None] + pixels(blocks) * (block * (1 - glyph))[..., None]
        rgb /= np.maximum(alpha[..., None], .0001)
        output = np.concatenate((rgb, alpha[..., None]), axis=-1)
        return Image.fromarray(np.uint8(np.clip(output, 0, 1) * 255 + .5))
