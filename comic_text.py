"""Draw the comic lettering preset with native Tk text items."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

COMIC_TEXT_INK = "#ffd324"
COMIC_TEXT_OUTLINE = "#181316"
COMIC_TEXT_SHADOW = "#e23238"


def comic_font(font):
    """Keep the selected family and size, with the preset's bold slant."""
    return font.cget("family"), font.cget("size"), "bold italic"


def _dimensions(font):
    line_height = font.metrics("linespace")
    stroke = max(1, round(line_height * .07))
    depth = stroke + max(1, round(line_height * .11))
    return stroke, depth


def draw_comic_text(canvas, x, y, *, text, font, width=None, tags=(), color=None):
    """Draw within a northwest-anchored budget and return the farthest shadow."""
    stroke, depth = _dimensions(font)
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


@dataclass(frozen=True, slots=True)
class _Page:
    x: int
    top: int
    width: int
    text: str
    color: str | None


class ComicPages:
    """Measure once with Tk, then keep the outline layers only near the viewport."""

    ROWS = 6
    MARGIN = 60

    def __init__(self, canvas, font):
        self.canvas, self.font = canvas, font
        self.stroke, self.depth = _dimensions(font)
        self.face = comic_font(font)
        self.step = self.ROWS * int(canvas.tk.call("font", "metrics", self.face, "-linespace"))
        self.pages: list[_Page] = []
        self.tops: list[int] = []
        self.painted: set[int] = set()
        self.right = 0

    def layout(self, x, y, text, width, color):
        # Limit the number of Tk text chunks visited by each index lookup.
        # Adjacent chunks share their outline padding, just like native rows.
        batch = self.ROWS * 16
        if text.count("\n") < batch:
            return self._measure(x, y, text, width, color)
        rows = text.split("\n")
        for start in range(0, len(rows), batch):
            value = "\n".join(rows[start:start + batch])
            y = self._measure(x, y, value, width, color) - self.stroke - self.depth
        return y + self.stroke + self.depth

    def _measure(self, x, y, text, width, color):
        # Reuse the exact shadow geometry, including native word wrapping.
        # No measuring item survives until Tk paints.
        c = self.canvas
        extra = self.stroke + self.depth
        item = c.create_text(x + extra + 1, y + extra, text=text, anchor="nw",
                             width=max(1, width - extra - 2), font=self.face)
        try:
            _, top, right, bottom = c.bbox(item)
            self.right = max(self.right, right)
            if bottom - top <= self.step:
                self.pages.append(_Page(x, y, width, text, color))
            else:
                # Tk 8.6 offsets count UTF-16 units, including surrogate pairs.
                # Query line boundaries before slicing to preserve CJK, tabs,
                # explicit blank lines and words wrapped inside long paragraphs.
                end = c.index(item, "end")
                wide = end != len(text)
                source = text.encode("utf-16-le") if wide else b""
                start = 0
                for offset in range(0, bottom - top, self.step):
                    next_top = top + offset + self.step
                    stop = c.index(item, f"@0,{next_top}") if next_top < bottom else end
                    part = source[start * 2:stop * 2].decode("utf-16-le") if wide else text[start:stop]
                    if next_top < bottom:
                        part = part.removesuffix("\n")
                    if part.strip():
                        self.pages.append(_Page(x, y + offset, width, part, color))
                    start = stop
        finally:
            c.delete(item)
        return bottom

    def finish(self):
        self.pages.sort(key=lambda page: page.top)
        self.tops = [page.top for page in self.pages]

    def paint(self, height):
        top = self.canvas.canvasy(0)
        first = bisect_left(self.tops, top - self.step - self.stroke - self.depth - self.MARGIN)
        last = bisect_right(self.tops, top + height + self.MARGIN)
        visible = set(range(first, last))
        for index in self.painted - visible:
            self.canvas.delete(f"comic-page-{index}")
        for index in sorted(visible - self.painted):
            page = self.pages[index]
            draw_comic_text(self.canvas, page.x, page.top, text=page.text, font=self.font, width=page.width,
                            color=page.color, tags=(f"comic-page-{index}",))
        self.painted = visible
