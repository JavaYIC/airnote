"""Text layout for floating notes and application shortcuts."""
import re
import tkinter as tk
import tkinter.font as tkfont

from themes import FONT_BODY, FONT_FLOATING, get_theme

WIDTH = 392
# The menu uses a unique corner key. Text uses neutral gray to keep the
# color-keyed glyph edges neutral when Windows anti-aliases them.
GAP = "#bdee63"
TEXT_KEY = "#888888"


def groups(text):
    """Blank lines separate groups; pipe or legacy wide spaces split columns."""
    return [block.splitlines() for block in re.split(r"\n\s*\n", text.strip()) if block.strip()]


def columns(line):
    if "|" in line:
        return tuple(part.strip() for part in line.split("|", 1))
    legacy = re.split(r"\t+| {2,}", line.strip(), maxsplit=1)
    if len(legacy) == 2:
        return tuple(legacy)
    return None, line.strip()


def rounded(canvas, x, y, right, bottom, radius, **options):
    return canvas.create_polygon(
        x + radius, y, right - radius, y, right - radius, y,
        right, y, right, y + radius, right, y + radius,
        right, bottom - radius, right, bottom - radius, right, bottom,
        right - radius, bottom, right - radius, bottom,
        x + radius, bottom, x + radius, bottom, x, bottom,
        x, bottom - radius, x, bottom - radius, x, y + radius,
        x, y + radius, x, y, x + radius, y,
        smooth=True, splinesteps=12, **options,
    )


class HintList(tk.Canvas):
    def __init__(self, parent, theme=None, *, transparent=False):
        self.theme = theme or get_theme(None)
        self.transparent = transparent
        super().__init__(parent, bg=TEXT_KEY if transparent else self.theme["panel"], highlightthickness=0,
                         borderwidth=0, width=WIDTH, height=1, yscrollincrement=20)
        self.font = tkfont.Font(root=parent, font=FONT_FLOATING if transparent else FONT_BODY)
        self.key_font = self.font
        self.text = ""
        self.plain = False
        self.layout_width = WIDTH
        self.max_height = 520
        self.content_height = 1
        self.bind("<MouseWheel>", self._scroll)

    def _scroll(self, event):
        if event.delta:
            direction = -1 if event.delta > 0 else 1
            self.yview_scroll(direction * max(1, abs(event.delta) // 120), "units")
        return "break"

    def set_theme(self, theme):
        self.theme = theme
        self.configure(bg=TEXT_KEY if self.transparent else theme["panel"])
        for tag, role in (("body", "text"), ("key", "accent_ink"), ("muted", "muted")):
            self.itemconfigure(tag, fill=theme[role])

    def set_view(self, width, max_height):
        self.layout_width = width
        self.max_height = max_height
        self.configure(width=width)

    def render(self, text, *, plain=False):
        self.text = text
        self.plain = plain
        self.delete("all")
        width = self.layout_width
        has_text = bool(text.strip())
        if self.transparent and not has_text:
            return self.fit(1)
        padding = 4 if self.transparent else 16
        min_height = 1 if self.transparent else 102
        left, right = padding, width - padding
        if plain:
            value = text if has_text else "便签为空，点击编辑添加文字。"
            label = self.create_text(left, 2 if self.transparent else 14,
                                     text=value, anchor="nw", width=right - left,
                                     fill=self.theme["text"] if has_text else self.theme["muted"],
                                     font=self.font, tags="body" if has_text else "muted")
            return self.fit(max(min_height, self.bbox(label)[3] + padding))
        blocks = groups(text)
        if not blocks:
            blocks = [["暂无内容，点击编辑添加提示。"]]
        pairs = [columns(line) for block in blocks for line in block]
        # All groups share key-column alignment. Long key names wrap instead of
        # shrinking text or stealing the description's available width.
        measured = [self.key_font.measure(key) for key, _ in pairs if key]
        key_width = max(68, min(124, width // 3, max(measured, default=76)))
        gap = 16
        description_x = left + key_width + gap
        y = 2 if self.transparent else 7
        for index, block in enumerate(blocks):
            if index:
                y += 14
            for line in block:
                key, description = columns(line)
                top = y if self.transparent else y + 7
                row_bottom = top + self.font.metrics("linespace")
                if key:
                    item = self.create_text(left, top, text=key, anchor="nw",
                                            width=key_width, fill=self.theme["accent_ink"],
                                            font=self.key_font, tags="key")
                    row_bottom = max(row_bottom, self.bbox(item)[3])
                if description:
                    x = description_x if key else left
                    item = self.create_text(x, top, text=description, anchor="nw",
                                            width=right - x,
                                            fill=self.theme["text"] if has_text else self.theme["muted"],
                                            font=self.font, tags="body" if has_text else "muted")
                    row_bottom = max(row_bottom, self.bbox(item)[3])
                y = max(y + 32, row_bottom + (4 if self.transparent else 7))
        return self.fit(max(min_height, y + padding))

    def fit(self, total):
        self.content_height = total
        visible = min(total, self.max_height)
        self.configure(height=visible, scrollregion=(0, 0, self.layout_width, total))
        self.yview_moveto(0)
        return visible
