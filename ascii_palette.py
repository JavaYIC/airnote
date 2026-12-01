"""Readable spectrum ramps for ASCII text on light and dark desktops."""

from themes import mix_color


SPECTRUM = {
    "light": (
        "#b12662", "#b42c49", "#b13a30", "#a14c12",
        "#8a5b03", "#746600", "#586b16", "#3a7034",
        "#17734f", "#066e72", "#126c99", "#335db6",
        "#514ac0", "#7540b1", "#8f38a1", "#a12d83",
    ),
    "dark": (
        "#ff82af", "#ff818a", "#ff9379", "#ffad69",
        "#ffd06d", "#f0df72", "#d8e978", "#a7e789",
        "#76e1ab", "#66ddcb", "#75d8fa", "#8dbdff",
        "#aab0ff", "#c79cff", "#e093f8", "#f98ddd",
    ),
}


def _ramps(spectrum, contrast_ink, contrast_step):
    ramps = []
    for band, ink in enumerate(spectrum):
        lit = spectrum[(band + 2) % len(spectrum)]
        next_ink = spectrum[(band + 4) % len(spectrum)]
        passive = tuple(mix_color(ink, lit, level / 5) for level in range(6))
        # The cursor extends the shift and increases contrast against the desktop.
        hover = tuple(mix_color(mix_color(lit, next_ink, level / 3), contrast_ink, level * contrast_step)
                      for level in (1, 2, 3))
        ramps.append(passive + hover)
    return tuple(ramps)


_PALETTES = {
    "light": _ramps(SPECTRUM["light"], "#37243a", .08),
    "dark": _ramps(SPECTRUM["dark"], "#fffaf0", .17),
}


def ascii_palette(mode):
    """Return sixteen cyclic color bands with six passive and three hover shades."""
    return _PALETTES[mode]
