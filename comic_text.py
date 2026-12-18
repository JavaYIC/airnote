"""Draw the comic lettering preset with native Tk text items."""

COMIC_TEXT_INK = "#ffd324"
COMIC_TEXT_OUTLINE = "#181316"
COMIC_TEXT_SHADOW = "#e23238"


def comic_font(font):
    """Keep the selected family and size, with the preset's bold slant."""
    return font.cget("family"), font.cget("size"), "bold italic"


def draw_comic_text(canvas, x, y, *, text, font, width=None, tags=(), color=None):
    """Draw within a northwest-anchored budget and return the farthest shadow."""
    line_height = font.metrics("linespace")
    stroke = max(1, round(line_height * .07))
    depth = stroke + max(1, round(line_height * .11))
    diagonal = max(1, round(stroke * .707))

    # Keep stroke and shadow inside the requested width. Tk text bboxes add
    # one horizontal pixel on either side of the glyph layout.
    options = {"text": text, "font": comic_font(font), "anchor": "nw", "tags": ("comic_text", *tags)}
    if width is not None:
        options["width"] = max(1, width - stroke - depth - 2)
    x += stroke + 1
    y += stroke

    shadow = canvas.create_text(x + depth, y + depth, fill=COMIC_TEXT_SHADOW, **options)
    for offset in range(depth - 1, 0, -1):
        canvas.create_text(x + offset, y + offset, fill=COMIC_TEXT_SHADOW, **options)
    outline = ((-stroke, 0), (stroke, 0), (0, -stroke), (0, stroke),
               (-diagonal, -diagonal), (-diagonal, diagonal),
               (diagonal, -diagonal), (diagonal, diagonal))
    for dx, dy in outline:
        canvas.create_text(x + dx, y + dy, fill=COMIC_TEXT_OUTLINE, **options)
    canvas.create_text(x, y, fill=color or COMIC_TEXT_INK, **options)
    return shadow
