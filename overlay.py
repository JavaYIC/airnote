"""Text layout for floating notes and application shortcuts."""
import re
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Iterable
from math import ceil
from weakref import WeakSet

from ascii_text import AsciiText
from book_clock import book_clock
from comic_text import ComicPages, draw_comic_text
from glitch_text import GlitchText
from hover_gear import GEAR_ICON_INSET, GEAR_SIZE, HoverGear
from mountain_clock import mountain_clock
from raster_surface import RasterFrame, RasterSurface
from tech_text import TechText
from text_effects import JellyText, WaveText, supports_glyph_effect
from themes import (
    FONT_BODY,
    FONT_FLOATING,
    TIMER_FAMILY,
    get_theme,
    normalize_text_effect,
    resolve_font_family,
)
from timer_ink import compact_clock, countdown_ink, timer_line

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


def clock_renderer(style):
    """Settings and the desktop must use the same transparent face."""
    if style == "mountain":
        return mountain_clock
    if style == "book":
        return book_clock
    return None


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


Effect = WaveText | JellyText | AsciiText | TechText | GlitchText


class AnimationBudget:
    """Share a frame rate ceiling across notes in this application only."""

    FRAMES_PER_SECOND = 80

    def __init__(self):
        self.active: WeakSet[tk.Canvas] = WeakSet()

    def delay(self, base_ms):
        return max(base_ms, ceil(1000 * len(self.active) / self.FRAMES_PER_SECOND))


class HintList(tk.Canvas):
    def __init__(self, parent, theme=None, *, transparent=False, frame_budget=None):
        self.theme = theme or get_theme(None)
        self.frame_budget = frame_budget if frame_budget is not None else AnimationBudget()
        self.transparent = transparent
        super().__init__(parent, bg=TEXT_KEY if transparent else self.theme["panel"], highlightthickness=0,
                         borderwidth=0, width=WIDTH, height=1, yscrollincrement=20)
        self.base_font = FONT_FLOATING if transparent else FONT_BODY
        self.font = tkfont.Font(root=parent, family=self.base_font[0], size=self.base_font[1])
        self.key_font = self.font
        self.timer_font = tkfont.Font(root=parent, family=TIMER_FAMILY, size=-TIMER_CLOCK_SIZE)
        self.timer_boxes = {}
        self.light_backdrop = True
        self.timer_caption = tkfont.Font(root=parent, family=FONT_BODY[0], size=FONT_BODY[1])
        self.text_scale = 1.0
        self.timer_content = self.timer_layout = None
        self.gear: HoverGear | None = None
        self.text = ""
        self.plain = False
        self.layout_width = WIDTH
        self.fitted_width = WIDTH
        self.max_height = 520
        self.content_height = 1
        self.text_effect = "plain"
        self.text_color = None
        self.jelly = JellyText(self)
        self.comic_pages = None
        self.raster = RasterSurface(self)
        self.configure(yscrollcommand=self._viewport_changed)
        self.effect_renderers: dict[str, Effect] = {"wave": WaveText(self), "jelly": self.jelly,
                                                    "ascii": AsciiText(self), "tech": TechText(self),
                                                    "glitch": GlitchText(self)}
        self.animate_effect = True
        self.bind("<MouseWheel>", self._scroll)
        self.bind("<Map>", lambda _event: self.resume_effect(), add="+")
        self.bind("<Unmap>", self._unmap, add="+")
        self.bind("<Destroy>", lambda _event: self.clear_effects(), add="+")

    def schedule_frame(self, base_ms, callback):
        self.frame_budget.active.add(self)
        return self.after(self.frame_budget.delay(base_ms), callback)

    def _unmap(self, _event):
        self.frame_budget.active.discard(self)
        for effect in self.effect_renderers.values():
            effect.stop()
        self.update_gear_at(None, None)

    def resume_effect(self):
        if self.comic_pages is not None:
            self.comic_pages.paint(self.max_height)
            return
        if self.timer_content is not None:
            self.raster.present()
            return
        renderer = self.effect_renderers.get(self.text_effect)
        if renderer:
            renderer.resume()

    def clear_effects(self):
        self.frame_budget.active.discard(self)
        self.comic_pages = None
        for renderer in self.effect_renderers.values():
            renderer.clear()
        self.raster.clear()

    def _viewport_changed(self, *_args):
        if self.comic_pages is not None:
            if self.winfo_ismapped():
                self.comic_pages.paint(self.winfo_height())
        else:
            self.raster.present()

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
        self._apply_clock_ink()
        if self.text_color:
            color = visible_text_color(self.text_color) if self.transparent else self.text_color
            self.itemconfigure("note_ink", fill=color)
        if self.gear is not None:
            self.gear.configure(bg=self.cget("bg"))

    def set_view(self, width, max_height):
        self.layout_width = width
        self.max_height = max_height
        if not self.transparent:
            self.fitted_width = width
            self.configure(width=width)

    def set_gear(self, command, on_drop):
        if self.gear is None:
            self.gear = HoverGear(self, command, on_drop)
        else:
            self.gear.command = command
            self.gear.on_drop = on_drop

    @property
    def dragging_gear(self):
        return self.gear is not None and self.gear.drag_origin is not None

    def update_gear_at(self, x, y):
        gear = self.gear
        if gear is None:
            return
        near = False
        if x is not None and y is not None and self.winfo_ismapped():
            if gear.handle_input():
                return
            left, top = self.winfo_rootx(), self.winfo_rooty()
            near = (left - GEAR_NEARBY <= x < left + self.winfo_width() + GEAR_NEARBY and
                    top - GEAR_NEARBY <= y < top + self.winfo_height() + GEAR_NEARBY)
        placed = bool(gear.winfo_manager())
        if near != placed and self.timer_content is not None:
            self.itemconfigure("face_hint", state="normal" if near else "hidden")
        if near:
            if not placed:
                gear.place(relx=1, x=-GEAR_MARGIN, y=GEAR_MARGIN, anchor="ne")
            gear.show_at(left + self.winfo_width() - GEAR_MARGIN - GEAR_SIZE, top + GEAR_MARGIN, x, y)
        elif placed and not near:
            gear.hide()

    def set_scale(self, scale, *, reflow=True):
        """Reflow the current read view at a different font scale."""
        scale = max(0.7, min(2.0, float(scale)))
        if scale == self.text_scale:
            return min(self.content_height, self.max_height)
        self.text_scale = scale
        self.font.configure(size=round(self.base_font[1] * scale))
        self.timer_caption.configure(size=round(FONT_BODY[1] * scale))
        if reflow:
            return self._reflow()

    def set_font_family(self, family, *, reflow=True):
        """Apply the font to note text and timer captions, then remeasure the view."""
        family = resolve_font_family(self, family)
        if family == self.font.cget("family"):
            return min(self.content_height, self.max_height)
        self.font.configure(family=family)
        self.timer_caption.configure(family=family)
        self.timer_layout = None
        if reflow:
            return self._reflow()

    def set_text_effect(self, effect, *, animate=True, reflow=True):
        """Apply the selected glyph effect without changing the authored text."""
        effect = normalize_text_effect(effect)
        if effect == self.text_effect and animate == self.animate_effect:
            return min(self.content_height, self.max_height)
        self.text_effect = effect
        self.animate_effect = animate
        renderer = self.effect_renderers.get(effect)
        if renderer:
            renderer.animated = animate
        if reflow:
            return self._reflow()

    def set_text_color(self, color, *, reflow=True):
        """Set a note's #RRGGBB color, or use None for the style's default."""
        if color == self.text_color:
            return min(self.content_height, self.max_height)
        self.text_color = color
        if self.timer_content is not None:
            return min(self.content_height, self.max_height)
        if reflow:
            return self._reflow()

    def prepare_text(self, family, color, effect, *, animate):
        """Stage all visual properties before a single render of the new text."""
        self.set_font_family(family, reflow=False)
        self.set_text_color(color, reflow=False)
        self.set_text_effect(effect, animate=animate, reflow=False)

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
            if self.comic_pages is not None:
                return self.comic_pages.layout(x, y, text, width, color)
            item = draw_comic_text(self, x, y, text=text, font=font, width=width, color=color)
            return self.bbox(item)[3]
        tags = (role, "note_ink") if role in ("body", "key") else (role,)
        # Tk repaints every line of an intersecting canvas item. Page long
        # documents at authored newlines so scrolling only paints nearby rows.
        pages: Iterable[str]
        if text.count("\n") >= 32:
            lines = text.split("\n")
            pages = ("\n".join(lines[start:start + 32]) for start in range(0, len(lines), 32))
        else:
            pages = (text,)
        for page in pages:
            item = self.create_text(x, y, text=page, anchor="nw", width=width,
                                    fill=color or self.theme[INK_ROLES[role]], font=font, tags=tags)
            y = self.bbox(item)[3]
        return y

    def render(self, text, *, plain=False):
        self.text = text
        self.plain = plain
        self.timer_content = self.timer_layout = None
        self.timer_boxes = {}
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
        if effect == "comic" and (text.count("\n") >= ComicPages.ROWS or len(text) > 160):
            self.comic_pages = ComicPages(self, self.font)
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
        rows = [[columns(line) for line in block] for block in blocks]
        # All groups share key-column alignment. Long key names wrap instead of
        # shrinking text or stealing the description's available width.
        measured = [self.key_font.measure(key) for block in rows for key, _ in block if key]
        key_width = max(68, min(124, width // 3, max(measured, default=76)))
        gap = 16
        description_x = left + key_width + gap
        y = 2 if self.transparent else 7
        line_height = self.font.metrics("linespace")
        for index, block in enumerate(rows):
            if index:
                y += 14
            for key, description in block:
                top = y if self.transparent else y + 7
                row_bottom = top + line_height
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

    def _apply_clock_ink(self):
        if self.timer_content is None:
            return
        palette, phase = self.timer_content[-2:]
        if self.transparent and phase == "countdown":
            ink = countdown_ink(palette, self.light_backdrop)
            self.itemconfigure("clock", fill=ink)
            self.itemconfigure("key", fill=palette.focus if palette else ink)
            self.itemconfigure("muted", fill=palette.rest if palette else ink)
        elif palette:
            self.itemconfigure("clock", fill=palette.primary)
            self.itemconfigure("key", fill=palette.accent(phase))
            self.itemconfigure("muted", fill=palette.accent(phase))

    def _present_timer(self):
        """Keep Tk's layout and fallback, but composite glyph coverage only once."""
        frames = []
        for tag, (left, top, right, bottom) in self.timer_boxes.items():
            font = self.timer_font if tag == "clock" else self.timer_caption
            try:
                line = timer_line(self.itemcget(tag, "text"), font.cget("family"),
                                  abs(int(font.cget("size"))), self.itemcget(tag, "fill"), tag == "clock")
            except OSError:
                self.raster.clear()
                for role in self.timer_boxes:
                    self.itemconfigure(role, state="normal")
                return
            if line.width > right - left + 2:
                line = line.copy()
                line.thumbnail((right - left + 2, bottom - top + 4))
            frames.append(RasterFrame(max(0, left - 1), (top + bottom - line.height) // 2, line))
        for tag in self.timer_boxes:
            self.itemconfigure(tag, state="hidden")
        self.raster.present(frames, hit_width=self.fitted_width - self.right_padding(4))

    def _reset_timer_layout(self):
        # Keep the live timer input surface through a change of hint, size or
        # backdrop. Hiding it drops queued native clicks and wheel deltas. The
        # next present replaces its pixels in place, without a blank frame.
        if not self.raster.hit_width or not self.raster.layer.visible:
            self.clear_effects()
        self.delete("all")
        self.timer_boxes = {}

    def render_timer(self, label, clock, hint="", style="classic", paused=False, palette=None, phase=None):
        """Render a stable, transparent timer with a separate tabular clock."""
        self.timer_content = (label, clock, hint, style, paused, palette, phase)
        if style == "compact" and phase == "countdown":
            try:
                frame = compact_clock(clock, scale=self.text_scale, ink=countdown_ink(palette, self.light_backdrop),
                                      paused=paused)
            except OSError:
                pass  # Keep the classic Tk layout and hit target if rasterization fails.
            else:
                return self._render_face(frame, hint, palette, phase, style)
        render = clock_renderer(style)
        if render:
            try:
                frame = render(clock, phase, dark=self.theme["mode"] == "dark",
                               scale=self.text_scale, paused=paused, palette=palette)
            except OSError:
                # The native glyph surface failed. Remove its previous pixels
                # and leave Tk's own text and pointer bindings in charge.
                self.raster.clear()
            else:
                return self._render_face(frame, hint, palette, phase, style)
        layout = (label, hint, len(clock), self.text_scale, self.layout_width, self.max_height, palette, phase,
                  self.light_backdrop, self.theme["name"])
        if self.timer_layout == layout:
            self.itemconfigure("clock", text=clock)
            if self.timer_boxes:
                self._present_timer()
            return min(self.content_height, self.max_height)
        self.timer_layout = layout
        self._reset_timer_layout()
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
        self._apply_clock_ink()
        if self.transparent and render is None:
            self.timer_boxes = {tag: self.bbox(tag) for tag in ("key", "clock", "muted") if self.bbox(tag)}
            width = max(box[2] for box in self.timer_boxes.values()) + 3
            height = self.fit(y + padding, ink_width=width)
            self._present_timer()
            return height
        return self.fit(y + padding)

    def _render_face(self, frame, hint, palette, phase, style):
        # Reserve the gear's gutter even for a 24-hour timer.
        available = max(1, self.content_right(4))
        if frame.width > available:
            frame.thumbnail((available, frame.height))
        layout = (style, frame.size, self.text_scale, self.layout_width, self.max_height, palette, phase)
        if self.timer_layout == layout:
            self.itemconfigure("face_hint", text=hint)
            self.raster.present([RasterFrame(0, 0, frame)], hit_width=self.fitted_width - self.right_padding(4))
            return min(self.content_height, self.max_height)

        self.timer_layout = layout
        self._reset_timer_layout()
        # Measure once before hiding the hover hint so the clock never moves on hover.
        size = max(10, min(16, round(11 * self.text_scale)))
        item = self.create_text(4, frame.height + 1, text=hint, anchor="nw", font=(FONT_BODY[0], -size),
                                fill=self.theme["muted"], tags=("muted", "face_hint", f"{style}_hint"))
        height = self.bbox(item)[3] + 3
        if self.gear is None or not self.gear.winfo_manager():
            self.itemconfigure(item, state="hidden")
        self._apply_clock_ink()
        height = self.fit(height, ink_width=frame.width - round(4 * self.text_scale))
        self.raster.present([RasterFrame(0, 0, frame)], hit_width=self.fitted_width - self.right_padding(4))
        return height

    def fit(self, total, *, ink_width=None):
        if self.comic_pages is not None:
            self.comic_pages.finish()
            ink_width = self.comic_pages.right
        if self.gear is not None:
            total = max(total, GEAR_SIZE + 2 * GEAR_MARGIN)
        self.content_height = total
        visible = min(total, self.max_height)
        self.fitted_width = self.layout_width
        if self.transparent:
            # Wrap at the layout cap, then remove unused space after the
            # widest drawn line. A child gear does not contribute to this box.
            if ink_width is None:
                bounds = self.bbox("all")
                ink_width = bounds[2] if bounds else 0
            minimum = GEAR_SIZE + 2 * GEAR_MARGIN if self.gear is not None else 1
            width = ink_width + self.right_padding(4) if ink_width else minimum
            self.fitted_width = min(self.layout_width, max(minimum, width))
        self.configure(width=self.fitted_width, height=visible,
                       scrollregion=(0, 0, self.fitted_width, total))
        self.yview_moveto(0)
        self.resume_effect()
        return visible
