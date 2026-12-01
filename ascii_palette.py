"""Soft green ASCII ink and the brighter colors used by individual glints."""

from themes import mix_color


_INK_STOPS = {
    "light": (
        ("#53775f", "#9ac49b", "#69bd84"),
        ("#517567", "#9cc9ab", "#52bb91"),
        ("#55786e", "#96c3b4", "#58b5a7"),
        ("#60795c", "#a9c69a", "#89bc68"),
    ),
    "dark": (
        ("#6c9b7d", "#a5dabc", "#9bf7ae"),
        ("#649c87", "#a5dec7", "#86f6bb"),
        ("#679b92", "#a2d9cd", "#86f1d3"),
        ("#7b9e70", "#bbdba9", "#c4f7a3"),
    ),
}
_SPARKLES = {
    "light": ("#13d889", "#30dcb9", "#27b2d8", "#2377df", "#9650f0", "#a9c84a"),
    "dark": ("#6affaa", "#6cffe2", "#82e8ff", "#79b5ff", "#d391ff", "#defa77"),
}


def _ramps(stops):
    ramps = []
    for index, current in enumerate(stops):
        following = stops[(index + 1) % len(stops)]
        for band in range(4):
            ink, sheen, mint = (mix_color(start, end, band / 4) for start, end in zip(current, following))
            passive = tuple(mix_color(ink, sheen, level / 5) for level in range(6))
            hover = tuple(mix_color(sheen, mint, level / 3) for level in (1, 2, 3))
            ramps.append(passive + hover)
    return tuple(ramps)


_PALETTES = {mode: _ramps(stops) for mode, stops in _INK_STOPS.items()}


def ascii_palette(mode):
    """Return sixteen green bands with six base and three hover shades."""
    return _PALETTES[mode]


def sparkle_palette(mode):
    """Return the brighter accents for a small subset of the ASCII marks."""
    return _SPARKLES[mode]
