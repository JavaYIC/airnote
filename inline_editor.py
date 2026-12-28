"""Inline text editing and popup menus shared by the desktop overlays."""
import tkinter as tk
from abc import ABC, abstractmethod
from collections.abc import Callable
from functools import partial
from time import monotonic
from typing import Literal, NamedTuple

import win_api
from color_picker import ColorPicker
from comic_text import COMIC_TEXT_INK
from edit_tools import InlineTools
from model import MAX_SCALE, MIN_SCALE, normalize_text_color
from overlay import GAP, WIDTH, HintList, rounded, visible_text_color
from popup_shadow import SHADOW_MARGIN, PopupShadow
from text_effects import (
    MAX_EFFECT_CHARS,
    glyph_clusters,
    jelly_color,
    supports_glyph_effect,
    wave_color,
)
from themes import (
    DEFAULT_TEXT_EFFECT,
    FONT_BODY,
    FONT_SMALL,
    FONT_TRAY,
    POPUP_MS,
    RADIUS_POPUP,
    SPACE,
    TEXT_EFFECT_NAMES,
    TRAY_MENU_INSET,
    TRAY_MENU_RADIUS,
    font_options,
)
from tray_icons import menu_icon

POPUP_WIDTH = 214
WHEEL_DELTA = 120
WHEEL_SCALE_STEP = .05


class MenuItem(NamedTuple):
    title: str
    action: Callable[[], None]
    selected: bool = False
    preview: tuple[str, str] | None = None
    icon: str | None = None


class MenuHeading(NamedTuple):
    title: str
    detail: str | tk.StringVar = ""


class PopupMenu(tk.Toplevel):
    """Keep the menu's native shadow and the images referenced by Tk alive."""

    def __init__(self, parent):
        super().__init__(parent)
        self.icons: list[tk.PhotoImage] = []
        self.shadow: PopupShadow | None = None
        self.pending: dict[str, str] = {}

    def defer(self, kind: str, action: Callable[[], None]):
        """Coalesce focus/hover changes and cancel them with their menu."""
        if kind in self.pending:
            self.after_cancel(self.pending[kind])

        def run():
            self.pending.pop(kind)
            action()

        self.pending[kind] = self.after_idle(run)

    def destroy(self):
        for pending in self.pending.values():
            self.after_cancel(pending)
        self.pending.clear()
        super().destroy()


class InlineTextEditing(ABC):
    """Share the edit toolbar, effect previews and menus across floating text surfaces."""

    root: tk.Tk | tk.Toplevel
    content: HintList
    theme: dict[str, str]
    visual_theme: dict[str, str]
    editing: bool
    hidden: bool
    reduce_motion: bool
    monitor_width: int
    max_content: int
    content_height: int
    edit_scale: tk.DoubleVar

    @property
    @abstractmethod
    def widget_scale(self) -> float: ...

    @abstractmethod
    def apply_palette(self, theme): ...

    @abstractmethod
    def fit_monitor(self, x, y, *, repaint=False): ...

    @abstractmethod
    def resize_overlay(self): ...

    @abstractmethod
    def show_overlay(self): ...

    @abstractmethod
    def save_edit(self): ...

    @abstractmethod
    def finish_edit(self, *, saved=False): ...

    @abstractmethod
    def save_wheel_scale(self, scale): ...

    @abstractmethod
    def save_position(self, position: tuple[int, int]) -> bool: ...

    @property
    def editing_text(self):
        return self.editing

    def overlay_width(self):
        return self.content.fitted_width

    def overlay_height(self):
        return self.content_height

    def focus_editor(self):
        self.editor.focus_force()

    def apply_editor_palette(self, theme):
        # A color-keyed Text passes every gap between letters to the window below.
        self.editor.configure(bg=theme["input"], fg=theme["text"], insertbackground=theme["text"],
                              highlightbackground=theme["input_border"], highlightcolor=theme["focus"],
                              selectbackground=theme["selected"], selectforeground=theme["selection_text"])

    def select_inline_text(self, _event):
        self.editor.tag_add("sel", "1.0", "end-1c")
        self.editor.mark_set("insert", "end-1c")
        return "break"

    def preview_edit_size(self, _event=None):
        self.measure_inline_text()

    def build_inline_editor(self):
        self.menu: PopupMenu | ColorPicker | None = None
        self.menu_timer: str | None = None
        self.preview_canvas: HintList | None = None
        self.preview_origin: tuple[tuple[int, int], int, int, float] | None = None
        self.format_bar: InlineTools | None = None
        self.drag: tuple[int, int, int, int] | None = None
        self.wheel_remainder = 0
        self.editor = tk.Text(self.root, width=1, height=1, wrap="word", undo=True,
                              font=self.content.font, padx=4, pady=2, borderwidth=0, highlightthickness=1,
                              insertwidth=2, exportselection=False)
        self.effect_tags = set()
        self.editor.bind("<ButtonPress-1>", lambda _: self.focus_editor(), add="+")
        for key in ("a", "A"):
            self.editor.bind(f"<Control-{key}>", self.select_inline_text)
        self.editor.bind("<<Modified>>", self.inline_text_modified)
        self.editor.bind("<Control-Return>", self.save_shortcut)
        self.editor.bind("<Control-s>", self.save_shortcut)
        self.editor.bind("<F6>", self.focus_toolbar)
        self.editor.bind("<Control-MouseWheel>", self.zoom_with_wheel)

    def save_shortcut(self, _event):
        self.save_edit()
        return "break"

    def focus_toolbar(self, _event):
        if self.format_bar is not None:
            self.format_bar.buttons["font"].focus_force()
        return "break"

    def follow_format_bar(self, x, y):
        if self.format_bar is not None and not self.hidden and self.root.winfo_ismapped():
            self.format_bar.follow(x, y, self.overlay_width(), self.overlay_height())

    def zoom_with_wheel(self, event):
        self.wheel_remainder += event.delta
        steps, remainder = divmod(abs(self.wheel_remainder), WHEEL_DELTA)
        direction = -1 if self.wheel_remainder < 0 else 1
        self.wheel_remainder = direction * remainder
        if not steps:
            return "break"
        current = self.edit_scale.get() if self.editing else self.widget_scale
        scale = round(max(MIN_SCALE, min(MAX_SCALE, current + direction * steps * WHEEL_SCALE_STEP)), 2)
        if scale == current:
            return "break"
        self.close_menu()
        if self.editing:
            self.edit_scale.set(scale)
            self.preview_edit_size()
        else:
            self.save_wheel_scale(scale)
        return "break"

    def drop_gear(self, previous):
        """A read-mode drag commits only the final, monitor-fitted position."""
        self.close_menu(restore_focus=False)
        self.fit_monitor(*win_api.window_position(self.root))
        target = win_api.window_position(self.root)
        if target != previous and not self.save_position(target):
            self.fit_monitor(*previous, repaint=True)

    def drag_start(self, event):
        self.close_menu()
        x, y = win_api.window_position(self.root)
        self.drag = (event.x_root - x, event.y_root - y, x, y)

    def drag_move(self, event):
        if self.drag:
            x, y = event.x_root - self.drag[0], event.y_root - self.drag[1]
            win_api.place_window(self.root, x, y)
            self.follow_format_bar(x, y)

    def drag_end(self, _event):
        if self.drag is None:
            return
        x, y = win_api.window_position(self.root)
        moved = (x, y) != self.drag[2:]
        self.drag = None
        if moved:
            self.fit_monitor(x, y)
            if self.editing:
                self.edit_position_changed = True

    def begin_inline_text(self, config, text):
        scroll = self.content.yview()[0]
        self.edit_font = config["font_family"]
        self.edit_effect = config["text_effect"]
        self.edit_color = config["text_color"]
        self.content.set_text_effect(DEFAULT_TEXT_EFFECT, animate=False, reflow=False)
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", text)
        self.editor.edit_reset()
        self.editor.edit_modified(False)
        self.editor.pack(fill="both", expand=True, padx=(0, self.content.right_padding(4) - 4))
        self.root.attributes("-alpha", 1.0)
        self.apply_palette(self.theme)
        self.preview_inline_effect()
        self.measure_inline_text()
        self.show_overlay()
        if self.content.content_height > self.content_height:
            self.editor.yview_moveto(scroll)
            self.editor.mark_set("insert", self.editor.index("@4,2"))
        else:
            self.editor.mark_set("insert", "end-1c")
            self.editor.see("insert")
        self.format_bar = InlineTools(self.root, choose=self.choose_inline_option,
                                      drag_start=self.drag_start, drag_move=self.drag_move,
                                      drag_end=self.drag_end, save=self.save_edit, zoom=self.zoom_with_wheel)
        self.format_bar.apply_theme(self.visual_theme)
        self.format_bar.protocol("WM_DELETE_WINDOW", self.finish_edit)
        self.format_bar.bind("<Escape>", lambda _: self.finish_edit() or "break")
        self.format_bar.bind("<Control-s>", self.save_shortcut)
        self.format_bar.bind("<F6>", lambda _: self.focus_editor() or "break")
        self.follow_format_bar(*win_api.window_position(self.root))

    def end_inline_text(self):
        """Release canceled drafts, undo history and per-session color tags."""
        self.clear_inline_preview()
        self.editor.pack_forget()
        self.editor.delete("1.0", "end")
        self.editor.edit_reset()
        self.editor.edit_modified(False)
        if self.effect_tags:
            self.editor.tag_delete(*self.effect_tags)
            self.effect_tags.clear()
        if self.format_bar is not None:
            self.format_bar.destroy()
            self.format_bar = None

    def sync_motion(self, reduced):
        self.reduce_motion = reduced
        for canvas in (self.content, self.preview_canvas):
            if canvas is None or canvas.text_effect not in canvas.effect_renderers:
                continue
            active = canvas is self.content or self.preview_origin is not None
            canvas.set_text_effect(canvas.text_effect, animate=not reduced,
                                   reflow=active and canvas.timer_content is None)

    def inline_text_modified(self, _event):
        if self.editing_text and self.editor.edit_modified():
            self.editor.edit_modified(False)
            if self.edit_color is not None or self.edit_effect != DEFAULT_TEXT_EFFECT:
                self.preview_inline_effect()
            self.measure_inline_text()

    def preview_inline_effect(self):
        """Preview the colors without moving the text under the caret."""
        text = self.editor.get("1.0", "end-1c")
        for tag in self.effect_tags:
            self.editor.tag_remove(tag, "1.0", "end")
        effect = self.edit_effect
        if effect in ("wave", "jelly") and not supports_glyph_effect(text):
            effect = DEFAULT_TEXT_EFFECT
        weight: Literal["bold", "normal"] = "bold" if effect != DEFAULT_TEXT_EFFECT else "normal"
        slant: Literal["italic", "roman"] = "italic" if effect == "comic" else "roman"
        font = self.content.font
        if (font.cget("weight"), font.cget("slant")) != (weight, slant):
            font.configure(weight=weight, slant=slant)
        color = self.edit_color
        if effect == "jelly":
            offset = hue = 0
            for glyph in glyph_clusters(text):
                end = offset + len(glyph)
                if not glyph.isspace():
                    tag = self.preview_color_tag(jelly_color(hue, self.edit_color))
                    self.editor.tag_add(tag, f"1.0+{offset}c", f"1.0+{end}c")
                    hue += 1
                offset = end
        else:
            if color is None and effect == "comic":
                color = COMIC_TEXT_INK
            elif color is None and effect == "wave":
                color = wave_color(self.visual_theme)
            if color is not None:
                tag = self.preview_color_tag(color)
                self.editor.tag_add(tag, "1.0", "end-1c")
        # Keep custom light/dark ink legible without changing the saved color.
        bg, caret = self.visual_theme["input"], self.visual_theme["text"]
        if effect == "jelly":
            bg, caret = "#171717", "#ffffff"
        elif color is not None:
            red, green, blue = self.editor.winfo_rgb(color)
            if (.2126 * red + .7152 * green + .0722 * blue) / 65535 > .46:
                bg, caret = "#111111", "#ffffff"
            else:
                bg, caret = "#ffffff", "#171717"
        self.editor.configure(bg=bg, insertbackground=caret)
        self.editor.tag_raise("sel")

    def preview_color_tag(self, color):
        color = visible_text_color(color)
        tag = f"effect_{color[1:]}"
        if tag not in self.effect_tags:
            self.editor.tag_configure(tag, foreground=color)
            self.effect_tags.add(tag)
        return tag

    def measure_inline_text(self):
        scale = self.edit_scale.get()
        width = min(self.monitor_width, round(WIDTH * scale))
        self.content.set_view(width, self.max_content)
        self.content.set_scale(scale, reflow=False)
        text = self.editor.get("1.0", "end-1c")
        # A long note already needs the full editing viewport. Rebuilding a
        # hidden Canvas text layout on every keystroke doubles the work in Tk.
        if len(text) > MAX_EFFECT_CHARS and text.strip():
            changed = (self.content.fitted_width, self.content_height) != (width, self.max_content)
            self.content.fitted_width = width
            self.content_height = self.max_content
            self.content.content_height = self.max_content + 1
            if changed:
                self.resize_overlay()
            return
        self.content_height = self.content.render(text, plain=True)
        self.content.fitted_width = min(width, max(168, self.content.fitted_width + 12))
        self.content_height = min(self.max_content, max(40, self.content_height + 4))
        # Empty content normally collapses to the gear's hit box. While
        # editing, leave room for the caret, IME composition and the first line.
        if not text.strip():
            self.content.fitted_width = min(width, InlineTools.WIDTH)
            self.content_height = min(self.max_content, max(self.content_height,
                                      self.content.font.metrics("linespace") + 6))
        self.resize_overlay()

    def choose_inline_option(self, kind, anchor):
        if not self.editing_text:
            return
        self.close_menu()
        if kind == "color":
            def select(color):
                self.close_menu(restore_focus=False)
                self.set_inline_option("color", color)

            self.menu = ColorPicker(self.root, anchor, self.visual_theme, self.edit_color,
                                    preview=lambda value: self.show_inline_preview("color", value),
                                    restore=self.clear_inline_preview, commit=select, close=self.close_menu)
            self.menu.bind("<Button-3>", self.save_on_right_click)
            return
        if kind == "font":
            selected = self.edit_font
            options = font_options(self.root).items()
        else:
            kind = "effect"
            selected = self.edit_effect
            options = TEXT_EFFECT_NAMES.items()
        items: list[MenuItem | None] = [
            MenuItem(label, partial(self.set_inline_option, kind, key), key == selected, (kind, key))
            for key, label in options
        ]
        if kind == "effect" and selected != DEFAULT_TEXT_EFFECT:
            items.extend((None, MenuItem("恢复普通文字", partial(self.set_inline_option, kind, DEFAULT_TEXT_EFFECT),
                                         preview=(kind, DEFAULT_TEXT_EFFECT))))
        left, top = win_api.anchor_position(anchor)
        self.show_menu(items, (left, top + anchor.winfo_height()),
                       above=top, width=168)

    def show_inline_preview(self, kind, value):
        """Render the draft with the hovered candidate while the menu keeps focus."""
        font = value if kind == "font" else self.edit_font
        effect = value if kind == "effect" else self.edit_effect
        color = value if kind == "color" else self.edit_color
        theme = self.visual_theme
        if self.preview_origin is None:
            self.preview_origin = (win_api.window_position(self.root), self.overlay_width(),
                                   self.overlay_height(), self.editor.yview()[0])
        (x, y), edit_width, edit_height, scroll = self.preview_origin
        if self.preview_canvas is None:
            self.preview_canvas = HintList(self.root, theme, transparent=True,
                                           frame_budget=self.content.frame_budget)
            self.preview_canvas.bind("<Control-MouseWheel>", self.zoom_with_wheel)
        canvas = self.preview_canvas
        pad = self.content.right_padding(4) - canvas.right_padding(4)
        canvas.set_theme(theme)
        canvas.set_view(self.content.layout_width - pad, self.max_content)
        canvas.set_scale(self.edit_scale.get(), reflow=False)
        canvas.prepare_text(font, color, effect, animate=not self.reduce_motion)
        height = max(edit_height, canvas.render(self.editor.get("1.0", "end-1c"), plain=True))
        width = max(edit_width, canvas.fitted_width + pad)
        if self.format_bar is not None and self.format_bar.winfo_rooty() >= y + edit_height:
            y = min(y, self.format_bar.winfo_rooty() - height - InlineTools.GAP)
        x, y = win_api.clamp_window(self.root, x, y, width, height, margin=4, anchored=True)
        self.root.geometry(f"{width}x{height}")
        win_api.place_window(self.root, x, y)
        canvas.place(x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.tkraise(canvas)
        canvas.yview_moveto(scroll)

    def clear_inline_preview(self):
        if self.preview_origin is None or self.preview_canvas is None:
            return
        (x, y), width, height, scroll = self.preview_origin
        self.preview_origin = None
        self.preview_canvas.place_forget()
        self.preview_canvas.clear_effects()
        self.preview_canvas.delete("all")
        self.preview_canvas.text = ""
        self.root.geometry(f"{width}x{height}")
        win_api.place_window(self.root, x, y)
        self.editor.yview_moveto(scroll)

    def set_inline_option(self, kind, value):
        if kind == "font":
            self.edit_font = value
            self.content.set_font_family(value, reflow=False)
        else:
            if kind == "color":
                self.edit_color = normalize_text_color(value)
            else:
                self.edit_effect = value
            self.preview_inline_effect()
        self.measure_inline_text()
        self.focus_editor()

    def save_on_right_click(self, _event):
        if self.editing:
            self.save_edit()
            return "break"

    def show_menu(self, items, position, *, above=None, width=POPUP_WIDTH, tray=False):
        theme = self.visual_theme
        inset = TRAY_MENU_INSET if tray else SPACE[1]
        radius = TRAY_MENU_RADIUS if tray else RADIUS_POPUP
        row_padding = 3 if tray else (4 if above is not None else 6)
        menu = self.menu = PopupMenu(self.root)
        menu.withdraw()
        menu.protocol("WM_DELETE_WINDOW", self.close_menu)
        menu.overrideredirect(True)
        menu.attributes("-topmost", True)
        menu.attributes("-transparentcolor", GAP)
        menu_canvas = tk.Canvas(menu, bg=GAP, bd=0, highlightthickness=0)
        menu_canvas.pack(fill="both", expand=True)
        panel = tk.Frame(menu_canvas, bg=theme["surface"], bd=0)
        panel.place(x=inset, y=inset, relwidth=1, width=-2 * inset)

        def execute(command):
            self.close_menu()
            command()

        rows: dict[tk.Button, tuple[str, str] | None] = {}
        preview_row = None

        def preview_choice(widget, _event=None):
            nonlocal preview_row
            if self.menu is not menu or preview_row is widget:
                return
            preview_row = widget
            choice = rows[widget]
            if choice is not None:
                self.show_inline_preview(*choice)

        def leave_preview(widget, _event):
            # An adjacent row can take over this preview before idle.
            def restore():
                nonlocal preview_row
                if self.menu is menu and preview_row is widget:
                    preview_row = None
                    self.clear_inline_preview()

            if preview_row is widget:
                menu.defer("preview", restore)

        def shade(widget, option, color, _event):
            widget.configure(**{option: color})

        def invoke(widget, _event):
            widget.invoke()
            return "break"

        spacer = None
        if not tray:
            spacer = tk.PhotoImage(master=menu, width=16, height=16)
            menu.icons.append(spacer)
        for item in items:
            if item is None:
                tk.Frame(panel, bg=theme["border"], height=1).pack(
                    fill="x", padx=4 if tray else 6, pady=4)
                continue
            if isinstance(item, MenuHeading):
                heading = tk.Frame(panel, bg=theme["surface"])
                heading.pack(fill="x", padx=11, pady=(4, 2))
                tk.Label(heading, text=item.title, font=FONT_SMALL, bg=theme["surface"],
                         fg=theme["muted"], padx=0, pady=0).pack(side="left")
                if item.detail:
                    detail = tk.Label(heading, font=FONT_SMALL, bg=theme["surface"],
                                      fg=theme["accent_ink"], padx=0, pady=0)
                    if isinstance(item.detail, tk.StringVar):
                        detail.configure(textvariable=item.detail)
                    else:
                        detail.configure(text=item.detail)
                    detail.pack(side="right")
                continue
            base, ink = theme["surface"], theme["text"]
            if not tray and item.selected:
                base, ink = theme["chip"], theme["accent_ink"]
            button = tk.Button(panel, text="  " + item.title,
                               anchor="w", padx=10 if tray else 8,
                               pady=row_padding,
                               bd=0, font=FONT_TRAY if tray else FONT_BODY,
                               cursor="arrow" if tray else "hand2",
                               bg=base, fg=ink, activebackground=theme["hover" if tray else "pressed"],
                               activeforeground=ink, highlightthickness=1,
                               highlightbackground=base, highlightcolor=theme["focus"],
                               command=partial(execute, item.action))
            icon_name = "check" if item.selected else item.icon if tray else None
            if icon_name:
                icon_ink = theme["accent_ink"] if item.selected else theme["muted"]
                menu.icons.append(menu_icon(menu, icon_name, icon_ink))
                button.configure(image=menu.icons[-1], compound="left")
            elif spacer:
                button.configure(image=spacer, compound="left")
            if tray:
                button.bind("<ButtonPress-1>", partial(shade, button, "activebackground", theme["pressed"]))
                button.bind("<ButtonRelease-1>", partial(shade, button, "activebackground", theme["hover"]))
            button.pack(fill="x")
            button.bind("<Enter>", partial(shade, button, "bg", theme["hover"]))
            button.bind("<Leave>", partial(shade, button, "bg", base))
            if item.preview is not None:
                button.bind("<Enter>", partial(preview_choice, button), add="+")
                button.bind("<Leave>", partial(leave_preview, button), add="+")
                button.bind("<FocusIn>", partial(preview_choice, button), add="+")
            button.bind("<Return>", partial(invoke, button))
            rows[button] = item.preview

        def navigate(step):
            focused = menu.focus_get()
            index = -1 if step > 0 else 0
            if isinstance(focused, tk.Button) and focused in rows:
                index = buttons.index(focused)
            target = buttons[(index + step) % len(buttons)]
            target.focus_set()
            preview_choice(target)
            return "break"

        buttons = list(rows)

        def close_unfocused():
            if self.menu is menu and not win_api.popup_has_focus(menu):
                self.close_menu(restore_focus=False)

        menu.bind("<Escape>", lambda _event: self.close_menu())
        menu.bind("<Down>", lambda _event: navigate(1))
        menu.bind("<Up>", lambda _event: navigate(-1))
        if self.editing_text and above is not None:
            menu.bind("<Button-3>", self.save_on_right_click)
        menu.update_idletasks()
        height = panel.winfo_reqheight() + 2 * inset
        menu.geometry(f"{width}x{height}")
        rounded(menu_canvas, 0, 0, width - 1, height - 1, radius,
                fill=theme["surface"], outline=theme["border"])
        x, anchor_y = position
        left, top, right, bottom = win_api.work_area(point=position)
        margin = SHADOW_MARGIN
        if anchor_y + 6 + height + margin <= bottom:
            y = anchor_y + 6
        else:
            y = (anchor_y if above is None else above) - height - 6
        x = max(left + margin, min(x, right - width - margin))
        y = max(top + margin, min(y, bottom - height - margin))
        initial_alpha = .72 if tray else .32
        if not self.reduce_motion:
            menu.attributes("-alpha", initial_alpha)
        win_api.show_popup(menu, x, y, menu, lambda _: menu.defer("focus", close_unfocused))
        menu.shadow = PopupShadow(menu, x, y, width, height, radius, dark=theme["mode"] == "dark")
        if not self.reduce_motion:
            start = monotonic()

            def animate():
                self.menu_timer = None
                if self.menu is menu:
                    fraction = min(1, (monotonic() - start) * 1000 / POPUP_MS)
                    menu.attributes("-alpha", 1 - (1 - initial_alpha) * (1 - fraction) ** 3)
                    if fraction < 1:
                        self.menu_timer = self.root.after(16, animate)

            animate()

    def close_menu(self, *, restore_focus=True):
        if self.menu_timer is not None:
            self.root.after_cancel(self.menu_timer)
            self.menu_timer = None
        if self.menu:
            menu, self.menu = self.menu, None
            self.clear_inline_preview()
            menu.destroy()
            if self.editing and restore_focus:
                self.focus_editor()
