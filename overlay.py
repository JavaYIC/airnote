"""Text layout for floating notes and application shortcuts."""
import re
import tkinter as tk
import tkinter.font as tkfont

from ascii_text import AsciiText
from comic_text import draw_comic_text
from hover_gear import GEAR_ICON_INSET, GEAR_SIZE, HoverGear
from raster_surface import RasterSurface
from tech_text import TechText
from text_effects import JellyText, WaveText, supports_glyph_effect
from themes import FONT_BODY, FONT_FLOATING, get_theme, normalize_text_effect, resolve_font_family

WIDTH = 392
# The menu uses a unique corner key. Text uses neutral gray to keep the
# color-keyed glyph edges neutral when Windows anti-aliases them.
GAP = "#bdee63"
TEXT_KEY = "#888888"
GEAR_MARGIN = 4
GEAR_GAP = 8 - GEAR_ICON_INSET
GEAR_NEARBY = 20
TIMER_CLOCK_SIZE = 38
INK_ROLES = {"body": "text", "clock": "text", "key": "accent_ink", "muted": "muted"}


def visible_text_color(color):
    """Keep text visible when the selected color matches the window's transparency key."""
    return "#898989" if color and color.lower() == TEXT_KEY else color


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
        self.base_font = FONT_FLOATING if transparent else FONT_BODY
        self.font = tkfont.Font(root=parent, font=self.base_font)
        self.key_font = self.font
        self.timer_font = tkfont.Font(root=parent, family="Consolas", size=-TIMER_CLOCK_SIZE)
        self.timer_caption = tkfont.Font(root=parent, font=FONT_BODY)
        self.text_scale = 1.0
        self.timer_content = self.timer_layout = None
        self.gear = None
        self.text = ""
        self.plain = False
        self.layout_width = WIDTH
        self.fitted_width = WIDTH
        self.max_height = 520
        self.content_height = 1
        self.text_effect = "plain"
        self.text_color = None
        self.jelly = JellyText(self)
        self.raster = RasterSurface(self)
        self.effect_renderers = {"wave": WaveText(self), "jelly": self.jelly,
                                 "ascii": AsciiText(self), "tech": TechText(self)}
        self.animate_effect = True
        self.bind("<MouseWheel>", self._scroll)
        self.bind("<Map>", lambda _event: self.resume_effect())
        self.bind("<Unmap>", self._unmap, add="+")
        self.bind("<Destroy>", lambda _event: self.clear_effects(), add="+")

    def _unmap(self, _event):
        for effect in self.effect_renderers.values():
            effect.stop()
        self.update_gear_at(None, None)

    def resume_effect(self):
        renderer = self.effect_renderers.get(self.text_effect)
        if renderer:
            renderer.resume()

    def clear_effects(self):
        for renderer in self.effect_renderers.values():
            renderer.clear()
        self.raster.clear()

    def _scroll(self, event):
        if event.delta:
            direction = -1 if event.delta > 0 else 1
            self.yview_scroll(direction * max(1, abs(event.delta) // 120), "units")
        return "break"

    def set_theme(self, theme):
        self.theme = theme
        self.configure(bg=TEXT_KEY if self.transparent else theme["panel"])
        for tag, role in INK_ROLES.items():
            self.itemconfigure(tag, fill=theme[role])
        if self.text_color:
            color = visible_text_color(self.text_color) if self.transparent else self.text_color
            self.itemconfigure("note_ink", fill=color)
        if self.gear is not None:
            self.gear.theme = theme
            self.gear.configure(bg=self.cget("bg"))
            self.gear.paint()

    def set_view(self, width, max_height):
        self.layout_width = width
        self.max_height = max_height
        if not self.transparent:
            self.fitted_width = width
            self.configure(width=width)

    def set_gear(self, command):
        if self.gear is None:
            self.gear = HoverGear(self, command)
        else:
            self.gear.command = command

    def update_gear_at(self, x, y):
        gear = self.gear
        if gear is None:
            return
        near = False
        if x is not None and y is not None and self.winfo_ismapped():
            if gear.click_pending():
                return
            left, top = self.winfo_rootx(), self.winfo_rooty()
            near = (left - GEAR_NEARBY <= x < left + self.winfo_width() + GEAR_NEARBY and
                    top - GEAR_NEARBY <= y < top + self.winfo_height() + GEAR_NEARBY)
        placed = bool(gear.winfo_manager())
        if near:
            if not placed:
                gear.place(relx=1, x=-GEAR_MARGIN, y=GEAR_MARGIN, anchor="ne")
            gear.show_at(left + self.winfo_width() - GEAR_MARGIN - GEAR_SIZE, top + GEAR_MARGIN, x, y)
        elif placed and not near:
            gear.hide()

    def set_scale(self, scale):
        """Reflow the current read view at a different font scale."""
        scale = max(0.7, min(2.0, float(scale)))
        if scale == self.text_scale:
            return min(self.content_height, self.max_height)
        self.text_scale = scale
        self.font.configure(size=round(self.base_font[1] * scale))
        self.timer_caption.configure(size=round(FONT_BODY[1] * scale))
        return self._reflow()

    def set_font_family(self, family):
        """Apply the font to note text and timer captions, then remeasure the view."""
        family = resolve_font_family(self, family)
        if family == self.font.cget("family"):
            return min(self.content_height, self.max_height)
        self.font.configure(family=family)
        self.timer_caption.configure(family=family)
        return self._reflow()

    def set_text_effect(self, effect, *, animate=True):
        """Apply the selected glyph effect without changing the authored text."""
        effect = normalize_text_effect(effect)
        if effect == self.text_effect and animate == self.animate_effect:
            return min(self.content_height, self.max_height)
        self.text_effect = effect
        self.animate_effect = animate
        renderer = self.effect_renderers.get(effect)
        if renderer:
            renderer.animated = animate
        return self._reflow()

    def set_text_color(self, color):
        """Set a note's #RRGGBB color, or use None for the style's default."""
        if color == self.text_color:
            return min(self.content_height, self.max_height)
        self.text_color = color
        if self.timer_content is not None:
            return min(self.content_height, self.max_height)
        return self._reflow()

    def _reflow(self):
        scroll = self.yview()[0]
        if self.timer_content is not None:
            self.timer_layout = None
            height = self.render_timer(*self.timer_content)
        else:
            height = self.render(self.text, plain=self.plain)
        self.yview_moveto(scroll)
        return height

    def right_padding(self, padding):
        return GEAR_SIZE + GEAR_MARGIN + GEAR_GAP if self.gear is not None else padding

    def content_right(self, padding):
        return self.layout_width - self.right_padding(padding)

    def _draw_note_text(self, x, y, text, width, font, role, effect):
        color = self.text_color if role in ("body", "key") else None
        if self.transparent:
            color = visible_text_color(color)
        renderer = self.effect_renderers.get(effect)
        if renderer:
            return renderer.draw(text, x, y, width, font, self.theme, color=color)
        if effect == "comic":
            item = draw_comic_text(self, x, y, text=text, font=font, width=width, color=color)
            return self.bbox(item)[3]
        tags = (role, "note_ink") if role in ("body", "key") else (role,)
        item = self.create_text(x, y, text=text, anchor="nw", width=width,
                                fill=color or self.theme[INK_ROLES[role]], font=font, tags=tags)
        return self.bbox(item)[3]

    def render(self, text, *, plain=False):
        self.text = text
        self.plain = plain
        self.timer_content = self.timer_layout = None
        self.clear_effects()
        self.delete("all")
        width = self.layout_width
        has_text = bool(text.strip())
        if self.transparent and not has_text:
            return self.fit(1)
        padding = 4 if self.transparent else 16
        min_height = 1 if self.transparent else 102
        left, right = padding, self.content_right(padding)
        effect = self.text_effect if self.transparent and has_text else "plain"
        if effect in self.effect_renderers and not supports_glyph_effect(text):
            effect = "plain"
        if plain:
            value = text if has_text else "便签为空，点击编辑添加文字。"
            bottom = self._draw_note_text(left, 2 if self.transparent else 14, value, right - left,
                                          self.font, "body" if has_text else "muted", effect)
            return self.fit(max(min_height, bottom + padding))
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
                    bottom = self._draw_note_text(left, top, key, key_width, self.key_font, "key", effect)
                    row_bottom = max(row_bottom, bottom)
                if description:
                    x = description_x if key else left
                    bottom = self._draw_note_text(x, top, description, right - x, self.font,
                                                  "body" if has_text else "muted", effect)
                    row_bottom = max(row_bottom, bottom)
                y = max(y + 32, row_bottom + (4 if self.transparent else 7))
        return self.fit(max(min_height, y + padding))

    def render_timer(self, label, clock, hint=""):
        """Render a stable, transparent timer with a separate tabular clock."""
        self.timer_content = (label, clock, hint)
        layout = (label, hint, len(clock), self.text_scale, self.layout_width, self.max_height)
        if self.timer_layout == layout:
            self.itemconfigure("clock", text=clock)
            return min(self.content_height, self.max_height)
        self.timer_layout = layout
        self.clear_effects()
        self.delete("all")
        padding = 4 if self.transparent else 16
        available = self.content_right(padding) - padding
        y = 2 if self.transparent else 14
        if label:
            item = self.create_text(padding, y, text=label, anchor="nw", width=available,
                                    fill=self.theme["accent_ink"], font=self.timer_caption, tags="key")
            y = self.bbox(item)[3] + 3
        target = round(TIMER_CLOCK_SIZE * self.text_scale)
        self.timer_font.configure(size=-target)
        measured = self.timer_font.measure(clock)
        if measured > available:
            self.timer_font.configure(size=-max(1, int(target * available / measured)))
        item = self.create_text(padding, y, text=clock, anchor="nw", fill=self.theme["text"],
                                font=self.timer_font, tags="clock")
        y = self.bbox(item)[3]
        if hint:
            item = self.create_text(padding, y + 4, text=hint, anchor="nw", width=available,
                                    fill=self.theme["muted"], font=self.timer_caption, tags="muted")
            y = self.bbox(item)[3]
        return self.fit(y + padding)

    def fit(self, total):
        if self.gear is not None:
            total = max(total, GEAR_SIZE + 2 * GEAR_MARGIN)
        self.content_height = total
        visible = min(total, self.max_height)
        self.fitted_width = self.layout_width
        if self.transparent:
            # Wrap at the layout cap, then remove unused space after the
            # widest drawn line. A child gear does not contribute to this box.
            bounds = self.bbox("all")
            minimum = GEAR_SIZE + 2 * GEAR_MARGIN if self.gear is not None else 1
            width = bounds[2] + self.right_padding(4) if bounds else minimum
            self.fitted_width = min(self.layout_width, max(minimum, width))
        self.configure(width=self.fitted_width, height=visible,
                       scrollregion=(0, 0, self.fitted_width, total))
        self.yview_moveto(0)
        self.resume_effect()
        return visible
