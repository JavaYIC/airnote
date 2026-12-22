"""Pixel and layout checks for the transparent 远山 clock."""

import unittest

from PIL import ImageChops

from book_clock import CLOCK_PALETTES
from mountain_clock import mountain_clock, ranges


class MountainClockTests(unittest.TestCase):
    def test_pause_only_changes_the_last_separator(self):
        for value in ("40:00", "1:02:03", "24:00:00"):
            for scale in (.75, 1, 1.5, 2):
                active = mountain_clock(value, "focus", dark=False, scale=scale, desktop=False)
                paused = mountain_clock(value, "focus", dark=False, scale=scale, desktop=False, paused=True)
                self.assertEqual(active.size, paused.size)
                area = ImageChops.difference(active.getchannel("A"), paused.getchannel("A")).getbbox()
                self.assertIsNotNone(area)
                if area:
                    self.assertGreater(area[0], active.width - 76 * scale)
                    self.assertLess(area[2], active.width - 58 * scale)

    def test_palette_and_phase_change_landscape_but_not_digit_coverage(self):
        options = [None, *CLOCK_PALETTES.values()]
        for dark in (False, True):
            ink = set()
            masks = set()
            for palette in options:
                work, rest, long_rest = (
                    mountain_clock("23:48", phase, dark=dark, scale=2, desktop=False, palette=palette)
                    for phase in ("focus", "short_break", "long_break")
                )
                self.assertNotEqual(work.tobytes(), rest.tobytes())
                self.assertEqual(rest.tobytes(), long_rest.tobytes())
                self.assertEqual(work.size, (268, 89))
                ink.add(work.tobytes())
                for frame in (work, rest):
                    alpha = frame.getchannel("A")
                    self.assertEqual(alpha.getextrema(), (0, 255))
                    self.assertGreater(alpha.histogram()[0], frame.width * frame.height // 5)
                    masks.add(alpha.tobytes())
            self.assertEqual(len(ink), len(options))
            self.assertEqual(len(masks), 1)

    def test_cached_ridges_stay_fixed_between_ticks_and_resizes(self):
        ranges.cache_clear()
        initial = mountain_clock("40:00", "focus", dark=False, scale=2)
        original = initial.tobytes()
        next_tick = mountain_clock("39:59", "focus", dark=False, scale=2)
        self.assertEqual(next_tick.size, initial.size)
        self.assertNotEqual(next_tick.tobytes(), original)
        initial.thumbnail((60, 30))
        restored = mountain_clock("40:00", "focus", dark=False, scale=2)
        self.assertEqual(restored.tobytes(), original)
        self.assertEqual(ranges.cache_info().misses, 1)
