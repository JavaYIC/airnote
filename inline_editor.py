"""Inline text editing and popup menus shared by the desktop overlays."""
from time import monotonic
from typing import Callable, NamedTuple
import tkinter as tk

from color_picker import ColorPicker
from comic_text import COMIC_TEXT_INK
from edit_tools import InlineTools
from model import MAX_SCALE, MIN_SCALE, normalize_text_color
from overlay import GAP, WIDTH, HintList, rounded, visible_text_color
from popup_shadow import PopupShadow, SHADOW_MARGIN
from text_effects import glyph_clusters, jelly_color, supports_glyph_effect, wave_color
from themes import (DEFAULT_TEXT_EFFECT, FONT_BODY, FONT_SMALL, FONT_TRAY, POPUP_MS,
                    RADIUS_POPUP, SPACE, TEXT_EFFECT_NAMES, TRAY_MENU_INSET,
                    TRAY_MENU_RADIUS, font_options)
from tray_icons import menu_icon
import win_api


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
    detail: str = ""


class InlineTextEditing:
    """Share the edit toolbar, effect previews and menus across floating text surfaces."""

    def build_inline_editor(self):
        self.editor = tk.Text(self.root, width=1, height=1, wrap="word", undo=True,
                              font=self.content.font, padx=4, pady=2, borderwidth=0, highlightthickness=0,
                              insertwidth=2, exportselection=False)
        self.effect_tags = set()
        self.editor.bind("<<Modified>>", self.inline_text_modified)
        self.editor.bind("<Control-Return>", lambda _event: self.save_edit() or "break")
        self.editor.bind("<Control-MouseWheel>", self.zoom_with_wheel)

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
            if self.editing_text:
                self.measure_inline_text()
            else:
                self.preview_edit_size()
        else:
            self.save_wheel_scale(scale)
        return "break"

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

    def begin_inline_text(self):
        scroll = self.content.yview()[0]
        self.edit_font = self.config["font_family"]
        self.edit_effect = self.config["text_effect"]
        self.edit_color = self.config["text_color"]
        self.content.set_text_effect(DEFAULT_TEXT_EFFECT, animate=False)
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", self.display_text)
        self.editor.edit_reset()
        self.editor.edit_modified(False)
        self.editor.pack(fill="both", expand=True, padx=(0, self.content.right_padding(4) - 4))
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
        self.follow_format_bar(*win_api.window_position(self.root))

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
        weight = "bold" if effect != DEFAULT_TEXT_EFFECT else "normal"
        slant = "italic" if effect == "comic" else "roman"
        font = self.content.font
        if (font.cget("weight"), font.cget("slant")) != (weight, slant):
            font.configure(weight=weight, slant=slant)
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
            color = self.edit_color
            if color is None and effect == "comic":
                color = COMIC_TEXT_INK
            elif color is None and effect == "wave":
                color = wave_color(self.visual_theme)
            if color is not None:
                tag = self.preview_color_tag(color)
                self.editor.tag_add(tag, "1.0", "end-1c")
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
        self.content.set_scale(scale)
        self.content_height = self.content.render(self.editor.get("1.0", "end-1c"), plain=True)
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
        items = tuple(MenuItem(label, lambda value=key: self.set_inline_option(kind, value),
                               key == selected, (kind, key))
                      for key, label in options)
        top = anchor.winfo_rooty()
        self.show_menu(items, (anchor.winfo_rootx(), top + anchor.winfo_height()),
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
            self.preview_canvas = HintList(self.root, theme, transparent=True)
            self.preview_canvas.bind("<Control-MouseWheel>", self.zoom_with_wheel)
        canvas = self.preview_canvas
        pad = self.content.right_padding(4) - canvas.right_padding(4)
        canvas.set_theme(theme)
        canvas.set_view(self.content.layout_width - pad, self.max_content)
        canvas.set_scale(self.edit_scale.get())
        canvas.set_font_family(font)
        canvas.set_text_color(color)
        canvas.set_text_effect(effect, animate=not self.reduce_motion)
        height = max(edit_height, canvas.render(self.editor.get("1.0", "end-1c"), plain=True))
        width = max(edit_width, canvas.fitted_width + pad)
        if self.format_bar.winfo_rooty() >= y + edit_height:
            y = min(y, self.format_bar.winfo_rooty() - height - InlineTools.GAP)
        x, y = win_api.clamp_window(self.root, x, y, width, height, margin=4, anchored=True)
        self.root.geometry(f"{width}x{height}")
        win_api.place_window(self.root, x, y)
        canvas.place(x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.tkraise(canvas)
        canvas.yview_moveto(scroll)

    def clear_inline_preview(self):
        if self.preview_origin is None:
            return
        (x, y), width, height, scroll = self.preview_origin
        self.preview_origin = None
        self.preview_canvas.place_forget()
        self.root.geometry(f"{width}x{height}")
        win_api.place_window(self.root, x, y)
        self.editor.yview_moveto(scroll)

    def set_inline_option(self, kind, value):
        if kind == "font":
            self.edit_font = value
            self.content.set_font_family(value)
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
        menu = self.menu = tk.Toplevel(self.root)
        menu.withdraw()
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

        rows = {}
        preview_row = None

        def preview_choice(widget):
            nonlocal preview_row
            if self.menu is not menu or preview_row is widget:
                return
            preview_row = widget
            choice = rows[widget]
            if choice is not None:
                self.show_inline_preview(*choice)

        def leave_preview(widget):
            # An adjacent row can take over this preview before idle.
            def restore():
                nonlocal preview_row
                if self.menu is menu and preview_row is widget:
                    preview_row = None
                    self.clear_inline_preview()

            if preview_row is widget:
                self.root.after_idle(restore)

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
                    tk.Label(heading, text=item.detail, font=FONT_SMALL, bg=theme["surface"],
                             fg=theme["accent_ink"], padx=0, pady=0).pack(side="right")
                continue
            base, ink = theme["surface"], theme["text"]
            if tray:
                prefix = "  "
            elif item.selected:
                base, ink, prefix = theme["chip"], theme["accent_ink"], "✓   "
            else:
                prefix = "     "
            button = tk.Button(panel, text=prefix + item.title,
                               anchor="w", padx=10 if tray else 8,
                               pady=row_padding,
                               bd=0, font=FONT_TRAY if tray else FONT_BODY,
                               cursor="arrow" if tray else "hand2",
                               bg=base, fg=ink, activebackground=theme["hover" if tray else "pressed"],
                               activeforeground=ink, highlightthickness=1,
                               highlightbackground=base, highlightcolor=theme["focus"],
                               command=lambda action=item.action: execute(action))
            if tray and item.icon is not None:
                icon_name = "check" if item.selected else item.icon
                icon_ink = theme["accent_ink"] if item.selected else theme["muted"]
                button.image = menu_icon(menu, icon_name, icon_ink)
                button.configure(image=button.image, compound="left")
                button.bind("<ButtonPress-1>",
                            lambda _event, widget=button: widget.configure(activebackground=theme["pressed"]))
                button.bind("<ButtonRelease-1>",
                            lambda _event, widget=button: widget.configure(activebackground=theme["hover"]))
            button.pack(fill="x")
            button.bind("<Enter>", lambda _event, widget=button: widget.configure(bg=theme["hover"]))
            button.bind("<Leave>", lambda _event, widget=button, bg=base: widget.configure(bg=bg))
            if item.preview is not None:
                button.bind("<Enter>", lambda _event, widget=button: preview_choice(widget), add="+")
                button.bind("<Leave>", lambda _event, widget=button: leave_preview(widget), add="+")
            button.bind("<Return>", lambda _event, widget=button: widget.invoke())
            rows[button] = item.preview

        def navigate(step):
            focused = menu.focus_get()
            index = buttons.index(focused) if focused in rows else (-1 if step > 0 else 0)
            target = buttons[(index + step) % len(buttons)]
            target.focus_set()
            preview_choice(target)
            return "break"

        buttons = list(rows)

        def close_unfocused():
            if self.menu is menu and menu.focus_displayof() not in (menu, *rows):
                self.close_menu(restore_focus=False)

        menu.bind("<Escape>", lambda _event: self.close_menu())
        menu.bind("<Down>", lambda _event: navigate(1))
        menu.bind("<Up>", lambda _event: navigate(-1))
        menu.bind("<FocusOut>", lambda _event: self.root.after_idle(close_unfocused))
        if self.editing_text:
            menu.bind("<Button-3>", self.save_on_right_click)
        menu.update_idletasks()
        height = panel.winfo_reqheight() + 2 * inset
        menu.geometry(f"{width}x{height}")
        rounded(menu_canvas, 0, 0, width - 1, height - 1, radius,
                fill=theme["surface"], outline=theme["border"])
        x, anchor_y = position
        left, top, right, bottom = win_api.work_area(point=position)
        if anchor_y + 6 + height <= bottom:
            y = anchor_y + 6
        else:
            y = (anchor_y if above is None else above) - height - 6
        margin = SHADOW_MARGIN if tray else SPACE[0]
        x = max(left + margin, min(x, right - width - margin))
        y = max(top + margin, min(y, bottom - height - margin))
        initial_alpha = .72 if tray else .32
        if not self.reduce_motion:
            menu.attributes("-alpha", initial_alpha)
        menu.deiconify()
        menu.update_idletasks()
        win_api.place_window(menu, x, y)
        win_api.make_overlay(menu, activate=True)
        if tray:
            menu.popup_shadow = PopupShadow(menu, x, y, width, height, radius, dark=theme["mode"] == "dark")
        menu.focus_force()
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
