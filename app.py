"""Windows desktop overlays for notes, countdowns and Pomodoro sessions."""
import copy
import os
from pathlib import Path
import sys
from time import monotonic
from typing import Callable, NamedTuple
import tkinter as tk
from tkinter import messagebox, ttk
import winsound

from comic_text import COMIC_TEXT_INK
from color_picker import ColorPicker
from edit_tools import InlineTools
from model import (MAX_FOCUS_ROUNDS, MAX_SCALE, MAX_TIMER_SECONDS, MIN_SCALE, WIDGET_KINDS,
                   load_config, normalize_text_color, profile_key, resolve, save_config)
from overlay import GAP, TEXT_KEY, WIDTH, HintList, rounded, visible_text_color
from popup_shadow import PopupShadow, SHADOW_MARGIN
from settings import SettingsWindow, configure_styles
from text_effects import glyph_clusters, jelly_color, supports_glyph_effect, wave_color
from themes import (DEFAULT_TEXT_EFFECT, DEFAULT_THEME, FONT_BODY, FONT_SMALL, FONT_TRAY, MOTION_MS,
                    POPUP_MS, RADIUS_POPUP, SPACE, TEXT_EFFECT_NAMES, THEMES,
                    TRAY_MENU_INSET, TRAY_MENU_RADIUS, TRAY_MENU_WIDTH,
                    font_options, get_theme, interpolate_theme)
from timers import DEFAULT_TIMER_SETTINGS, Timer, format_time
from tray_icons import menu_icon
import win_api

APP_NAME = "AirNote"
# Keep the original data folder so existing notes and settings load in AirNote.
CONFIG_PATH = Path(os.environ.get("APPDATA", str(Path.home()))) / "DeskHint" / "config.json"
ICON = Path(__file__).resolve().parent / "assets" / "airnote.ico"
EDITOR_CHROME = 116
POPUP_WIDTH = 214
TIMER_WIDTH = 248
WHEEL_DELTA = 120
WHEEL_SCALE_STEP = .05
WIDGET_NAMES = dict(zip(WIDGET_KINDS, ("倒计时", "自定义文字", "番茄钟")))
PHASE_NAMES = {"countdown": "倒计时", "focus": "专注", "short_break": "短休", "long_break": "长休"}


class MenuItem(NamedTuple):
    title: str
    action: Callable[[], None]
    selected: bool = False
    preview: tuple[str, str] | None = None
    icon: str | None = None


class MenuHeading(NamedTuple):
    title: str
    detail: str = ""


class DeskHint:
    def __init__(self, root):
        self.root = root
        root.iconbitmap(default=str(ICON))
        try:
            self.config = load_config(CONFIG_PATH)
        except (OSError, ValueError) as error:
            messagebox.showerror("配置无法读取", f"请修正或移走原配置后重启。\n{CONFIG_PATH}\n\n{error}")
            root.destroy()
            return
        self.config.setdefault("mode", "application")
        self.timers = {kind: Timer(kind, self.config.get("timers")) for kind in ("countdown", "pomodoro")}

        self.current = None
        self.last_render = None
        self.settings = None
        self.tray = None
        self.hidden = self.editing = False
        self.menu = None
        self.format_bar = None
        self.preview_canvas = None
        self.preview_origin = None
        self.menu_timer = self.theme_timer = self.notice_timer = None
        self.drag = None
        self.wheel_remainder = 0
        self.position = self.config.get("position")
        self.width = self.preferred_width()
        self.monitor_width = WIDTH * 2
        self.max_content = 520
        self.content_height = 102
        self.theme = get_theme(self.config.get("theme", DEFAULT_THEME))
        self.visual_theme = self.theme
        self.hotkey = win_api.VisibilityControl()
        self.reduce_motion = not win_api.animations_enabled()

        root.title(f"{APP_NAME} 桌面便签")
        root.overrideredirect(True)
        root.configure(bg=self.theme["bg"])
        root.attributes("-topmost", self.topmost)
        root.attributes("-alpha", self.config.get("opacity", 1.0))
        root.attributes("-transparentcolor", TEXT_KEY)
        self.configure_controls(self.theme)

        self.content = HintList(root, self.theme, transparent=True)
        self.content.pack(fill="both", expand=True)
        self.content.set_scale(self.widget_scale)
        self.content.set_font_family(self.config["font_family"])
        self.content.set_text_color(self.config["text_color"])
        self.content.set_text_effect(self.config["text_effect"], animate=not self.reduce_motion)
        self.content.set_gear(lambda _event: self.begin_edit())
        self.content.bind("<ButtonRelease-1>", self.activate_content, add="+")
        self.content.bind("<Button-3>", self.toggle_menu)
        self.content.bind("<Control-MouseWheel>", self.zoom_with_wheel)

        self.edit_panel = tk.Frame(root, bd=0, padx=12, pady=8)
        self.header = tk.Frame(self.edit_panel, bd=0)
        self.header.pack(fill="x", pady=(0, 8))
        self.heading = tk.Label(self.header, text="编辑文字", anchor="w", padx=0,
                                bd=0, font=(*FONT_BODY, "bold"))
        self.heading.pack(side="left", fill="x", expand=True)
        self.scope = tk.Label(self.header, anchor="e", padx=0, bd=0, font=FONT_SMALL)
        self.scope.pack(side="right")
        for widget in (self.header, self.heading, self.scope):
            widget.bind("<ButtonPress-1>", self.drag_start)
            widget.bind("<B1-Motion>", self.drag_move)
            widget.bind("<ButtonRelease-1>", self.drag_end)

        self.edit_tools = tk.Frame(self.edit_panel, bd=0)
        self.edit_tools.pack(fill="x", pady=(0, 8))
        self.size_label = tk.Label(self.edit_tools, bd=0, font=FONT_SMALL)
        self.size_label.pack(side="left", padx=(0, 8))
        self.edit_scale = tk.DoubleVar(master=root, value=1.0)
        self.scale_slider = ttk.Scale(self.edit_tools, from_=MIN_SCALE, to=MAX_SCALE, length=90,
                                     variable=self.edit_scale, command=self.preview_edit_size,
                                     style="Desk.Horizontal.TScale")
        self.scale_slider.pack(side="left")
        self.style_label = tk.Label(self.edit_tools, text="主题", bd=0, font=FONT_SMALL)
        self.styles = tuple(THEMES)
        self.style_picker = ttk.Combobox(self.edit_tools, state="readonly", width=8,
                                        values=tuple(THEMES[key]["name"] for key in self.styles))
        self.style_picker.pack(side="right", padx=(8, 0))
        self.style_label.pack(side="right")
        self.style_picker.bind("<<ComboboxSelected>>", self.preview_edit_style)

        self.footer = tk.Frame(self.edit_panel, bd=0)
        self.footer.pack(fill="x", side="bottom", pady=(8, 0))
        self.status = tk.Label(self.footer, font=FONT_SMALL, anchor="w", padx=0, bd=0)
        ttk.Button(self.footer, text="保存", width=5, style="Note.Primary.TButton",
                   command=self.save_edit).pack(side="right")
        ttk.Button(self.footer, text="取消", width=5, style="Note.TButton",
                   command=self.finish_edit).pack(side="right", padx=(0, SPACE[0]))
        self.status.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.editor = tk.Text(root, width=1, height=1, wrap="word", undo=True,
                              font=self.content.font, padx=4, pady=2, borderwidth=0, highlightthickness=0,
                              insertwidth=2, exportselection=False)
        self.effect_tags = set()
        self.editor.bind("<<Modified>>", self.inline_text_modified)
        self.editor.bind("<Control-Return>", lambda _event: self.save_edit() or "break")
        self.editor.bind("<Control-MouseWheel>", self.zoom_with_wheel)
        self.timer_panel = tk.Frame(self.edit_panel, bd=0)
        self.timer_fields = {}
        self.timer_first_field = None
        self.timer_preview = None
        root.bind("<Control-Return>", lambda _event: self.save_edit() or "break")
        root.bind("<Escape>", lambda _event: self.finish_edit() or "break")
        root.bind("<Button-3>", self.save_on_right_click, add="+")

        self.name = ""
        self.status_role = "muted"
        self.apply_palette(self.theme)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.bind("<Destroy>", self.cleanup, add="+")
        root.bind("<Control-e>", lambda _event: self.begin_edit() or "break")
        root.bind("<Map>", self.on_map, add="+")
        self.poll()
        self.poll_timer = root.after(300, self.poll_loop)
        self.visibility_timer = root.after(100, self.visibility_loop)

    def configure_controls(self, theme):
        configure_styles(self.root, theme)
        style = ttk.Style(self.root)
        for name in ("Note.TButton", "Note.Primary.TButton"):
            base = "Primary.Desk.TButton" if name == "Note.Primary.TButton" else "Desk.TButton"
            style.layout(name, style.layout(base))
            style.configure(name, font=FONT_SMALL, padding=(12, 5),
                            foreground=style.lookup(base, "foreground"), anchor="center")

    @property
    def mode(self):
        return self.config.get("mode", "application")

    @property
    def widget(self):
        return self.config.get("widget", "text")

    @property
    def widget_scale(self):
        return self.config.get("widget_scale", 1.0)

    @property
    def editing_text(self):
        return self.editing and self.widget == "text"

    def preferred_width(self):
        return round((WIDTH if self.widget == "text" else TIMER_WIDTH) * self.widget_scale)

    @property
    def topmost(self):
        return self.config.get("topmost", True)

    def persist(self, *, report=True):
        try:
            save_config(CONFIG_PATH, self.config)
            return True
        except OSError as error:
            if report:
                messagebox.showerror("保存失败", str(error), parent=self.settings or self.root)
            return False

    def apply_palette(self, theme):
        self.visual_theme = theme
        self.root.configure(bg=theme["bg"] if self.editing and not self.editing_text else TEXT_KEY)
        for widget in (self.edit_panel, self.header, self.edit_tools, self.footer, self.timer_panel):
            widget.configure(bg=theme["toolbar"])
        self.heading.configure(bg=theme["toolbar"], fg=theme["text"])
        self.scope.configure(bg=theme["toolbar"], fg=theme["muted"])
        for label in (self.size_label, self.style_label):
            label.configure(bg=theme["toolbar"], fg=theme["muted"])
        for child in self.timer_panel.winfo_children():
            if isinstance(child, tk.Label):
                child.configure(bg=theme["toolbar"], fg=theme["text"])
        self.status.configure(bg=theme["toolbar"], fg=theme[self.status_role])
        self.editor.configure(bg=TEXT_KEY, fg=theme["text"], insertbackground=theme["text"],
                              selectbackground=theme["selected"], selectforeground=theme["selection_text"])
        self.content.set_theme(theme)
        if self.format_bar is not None:
            self.format_bar.apply_theme(theme)

    def on_map(self, event):
        if event.widget == self.root:
            self.root.after_idle(self.reposition)

    def reposition(self):
        if not self.root.winfo_ismapped():
            return
        if self.position is None:
            left, top, right, _ = win_api.work_area()
            self.position = (max(left, right - WIDTH - 36), top + 72)
        self.fit_monitor(*self.position, repaint=True)
        win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost or self.editing)

    def fit_monitor(self, x, y, *, repaint=False, anchored=False):
        left, top, right, bottom = win_api.work_area(point=(x, y))
        self.monitor_width = max(200, right - left - 16)
        width = min(self.preferred_width(), self.monitor_width)
        max_content = max(102, min(520, bottom - top - EDITOR_CHROME - 20))
        if (width, max_content) != (self.width, self.max_content) or repaint:
            self.width, self.max_content = width, max_content
            if self.editing_text:
                self.measure_inline_text()
            elif self.editing:
                self.resize_overlay()
            else:
                scroll = self.content.yview()[0]
                self.refresh_note(force=True)
                self.content.yview_moveto(scroll)
        else:
            self.resize_overlay()
        self.position = win_api.clamp_window(self.root, x, y, self.overlay_width(), self.overlay_height(),
                                             margin=4, anchored=anchored)
        win_api.place_window(self.root, *self.position)
        self.follow_format_bar(*self.position)

    def overlay_width(self):
        if self.editing and not self.editing_text:
            return min(self.monitor_width, max(WIDTH, self.width))
        return self.content.fitted_width

    def overlay_height(self):
        if self.editing and not self.editing_text:
            base_height = 254 if self.widget == "pomodoro" else 228
            return base_height + round(24 * max(0, self.edit_scale.get() - 1))
        return self.content_height

    def resize_overlay(self):
        width, height = self.overlay_width(), self.overlay_height()
        self.root.geometry(f"{width}x{height}")
        if not self.root.winfo_ismapped():
            return
        if self.position is not None:
            self.position = win_api.clamp_window(self.root, *self.position, width, height, margin=4, anchored=True)
            win_api.place_window(self.root, *self.position)
            self.follow_format_bar(*self.position)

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

    def save_wheel_scale(self, scale):
        previous, position = self.config, self.position
        self.config = {**previous, "widget_scale": scale}
        self.content.set_scale(scale)
        if self.position is not None:
            self.fit_monitor(*self.position, repaint=True, anchored=True)
        if self.position is not None and self.position != position:
            self.config["position"] = list(self.position)
        if not self.persist():
            self.config, self.position = previous, position
            self.content.set_scale(self.widget_scale)
            self.reposition()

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

    def toggle_pin(self):
        if self.save_appearance(topmost=not self.topmost):
            win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost)

    def toggle_hidden(self):
        self.close_menu()
        if self.hidden:
            self.show_overlay()
        else:
            self.hidden = True
            self.content.update_gear_at(None, None)
            if self.format_bar is not None:
                self.format_bar.withdraw()
            self.root.withdraw()

    def show_overlay(self):
        self.hidden = False
        self.root.deiconify()
        self.root.update_idletasks()
        win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost or self.editing)
        if self.editing:
            self.focus_editor()
            self.follow_format_bar(*win_api.window_position(self.root))

    def open_from_tray(self):
        self.toggle_menu(position=self.root.winfo_pointerxy(), choose_widget=True)

    def open_tray_menu(self, x, y):
        if self.editing:
            self.save_edit()
            return
        self.toggle_menu(position=(x, y), tray=True)

    def poll_visibility(self):
        toggle, show = self.hotkey.check()
        if self.hotkey.take_edit_request():
            self.begin_edit()
        elif show:
            self.show_overlay()
            if not self.display_text.strip():
                self.begin_edit()
        elif toggle:
            self.toggle_hidden()

    def visibility_loop(self):
        if self.tray is not None:
            self.tray.poll()
            if self.tray is None:
                return
        self.poll_visibility()
        if not self.editing and not self.hidden and self.root.winfo_ismapped():
            self.content.update_gear_at(*self.root.winfo_pointerxy())
        self.visibility_timer = self.root.after(100, self.visibility_loop)

    def cleanup(self, event):
        if event.widget != self.root:
            return
        for timer in (self.menu_timer, self.theme_timer, self.notice_timer, self.poll_timer, self.visibility_timer):
            if timer is not None:
                self.root.after_cancel(timer)
        if self.tray is not None:
            self.tray.close()
            self.tray = None
        self.hotkey.close()

    def poll(self):
        completed = [timer.tick() for timer in self.timers.values()]
        if any(completed):
            try:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except RuntimeError:
                pass
        current = win_api.foreground()
        if current:
            self.current = current
        self.refresh_note()

    def poll_loop(self):
        self.poll()
        self.poll_timer = self.root.after(300, self.poll_loop)

    def note_target(self):
        current = self.current or {}
        return "" if self.mode == "fixed" else profile_key(
            self.config, current.get("process", ""), current.get("path", ""))

    def activate_content(self, _event):
        timer = self.timers.get(self.widget)
        if timer is not None and not self.editing:
            timer.toggle()
            self.refresh_note()

    def refresh_note(self, *, force=False):
        if self.editing and not force:
            return
        timer = self.timers.get(self.widget)
        fixed = self.mode == "fixed"
        if timer is not None:
            name = PHASE_NAMES[timer.phase]
            remaining = timer.seconds_left
            text = format_time(remaining)
            hint = "点击暂停" if timer.running else "点击开始"
            if self.widget == "pomodoro":
                name = "番茄钟 · " + name
            elif remaining == 0:
                hint = "已结束 · 点击重新开始"
            rendered = (self.widget, name, text, hint)
        else:
            current = self.current or {}
            name, text, bound = (("桌面便签", self.config["fallback"], False) if fixed else
                                 resolve(self.config, current.get("process", ""), current.get("path", "")))
            rendered = (self.widget, self.mode, name, text, bound)
        first_render = self.last_render is None
        if not force and rendered == self.last_render:
            return
        self.last_render = rendered
        self.name, self.display_text = name, text
        scope = name if timer is not None or not fixed else "拖动标题移动"
        self.scope.configure(text=scope[:12] + "…" if len(scope) > 12 else scope)
        previous_width = self.content.fitted_width
        self.content.set_view(self.width, self.max_content)
        height = self.content.render_timer(name, text, hint) if timer is not None else self.content.render(text, plain=fixed)
        if first_render or force or height != self.content_height or self.content.fitted_width != previous_width:
            self.content_height = height
            self.resize_overlay()
        if self.notice_timer is None and not self.editing:
            self.default_status()

    def default_status(self):
        self.notice_timer = None
        label = "右键保存并退出"
        self.status_role = "muted"
        self.status.configure(text=label, fg=self.visual_theme["muted"])

    def notify(self, text, role="success"):
        if self.notice_timer is not None:
            self.root.after_cancel(self.notice_timer)
        self.status_role = role
        self.status.configure(text=text, fg=self.visual_theme[role])
        self.notice_timer = self.root.after(2500, self.default_status)

    def begin_edit(self):
        if self.settings and self.settings.winfo_exists():
            self.open_settings()
            return
        self.close_menu()
        self.drag = None
        if self.editing:
            self.show_overlay()
            return
        self.refresh_note()
        self.edit_target = self.note_target()
        self.edit_original_position = self.position
        self.edit_position_changed = False
        self.wheel_remainder = 0
        if self.theme_timer is not None:
            self.root.after_cancel(self.theme_timer)
            self.theme_timer = None
        self.editing = True
        self.content.update_gear_at(None, None)
        self.content.pack_forget()
        self.edit_scale.set(self.widget_scale)
        theme_id = self.config.get("theme", DEFAULT_THEME)
        self.style_picker.current(self.styles.index(theme_id if theme_id in self.styles else DEFAULT_THEME))
        if self.editing_text:
            self.begin_inline_text()
            return
        self.heading.configure(text="编辑" + WIDGET_NAMES[self.widget])
        self.populate_timer_editor()
        self.preview_edit_size()
        self.apply_palette(self.theme)
        self.edit_panel.pack(fill="both", expand=True)
        self.root.configure(bg=self.visual_theme["bg"])
        self.root.attributes("-transparentcolor", "")
        self.root.attributes("-alpha", 1.0)
        if self.notice_timer is not None:
            self.root.after_cancel(self.notice_timer)
        self.default_status()
        self.resize_overlay()
        self.show_overlay()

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

    def populate_timer_editor(self):
        for child in self.timer_panel.winfo_children():
            child.destroy()
        values = {**DEFAULT_TIMER_SETTINGS, **self.config.get("timers", {})}
        if self.widget == "countdown":
            minutes, seconds = divmod(values["countdown_seconds"], 60)
            fields = (("minutes", "分钟", minutes), ("seconds", "秒", seconds))
        else:
            fields = (("focus_seconds", "专注（分）", values["focus_seconds"] // 60),
                      ("short_break_seconds", "短休（分）", values["short_break_seconds"] // 60),
                      ("long_break_seconds", "长休（分）", values["long_break_seconds"] // 60),
                      ("long_break_every", "长休间隔（轮）", values["long_break_every"]))
        self.timer_fields = {}
        self.timer_first_field = None
        self.timer_preview = tk.Label(self.timer_panel, bd=0, anchor="w",
                                      text=format_time(self.timers[self.widget].seconds_left))
        self.timer_preview.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 7))
        for index, (key, label, value) in enumerate(fields):
            row, column = divmod(index, 2)
            column *= 2
            tk.Label(self.timer_panel, text=label, font=FONT_SMALL, bd=0, anchor="w").grid(
                row=row + 1, column=column, sticky="w", padx=(0, 6), pady=2)
            variable = self.timer_fields[key] = tk.StringVar(master=self.root, value=str(value))
            entry = ttk.Entry(self.timer_panel, width=7, textvariable=variable)
            entry.grid(row=row + 1, column=column + 1, sticky="ew", padx=(0, 8), pady=2)
            self.timer_panel.columnconfigure(column + 1, weight=1)
            if self.timer_first_field is None:
                self.timer_first_field = entry
        ttk.Button(self.timer_panel, text="保存并重置", style="Note.TButton",
                   command=lambda: self.save_edit(reset_timer=True)).grid(
            row=3, column=0, columnspan=4, sticky="w", pady=(7, 0))
        self.timer_panel.pack(fill="both", expand=True)

    def focus_editor(self):
        widget = self.editor if self.widget == "text" else self.timer_first_field
        if widget is not None:
            widget.focus_force()

    def preview_edit_size(self, _event=None):
        scale = self.edit_scale.get()
        self.size_label.configure(text=f"大小 {scale:.0%}")
        if self.timer_preview is not None and self.timer_preview.winfo_exists():
            self.timer_preview.configure(font=("Consolas", -round(25 * scale), "bold"))
        if self.editing and self.widget != "text":
            self.resize_overlay()

    def preview_edit_style(self, _event=None):
        theme = get_theme(self.styles[self.style_picker.current()])
        self.configure_controls(theme)
        self.apply_palette(theme)

    def save_on_right_click(self, _event):
        if self.editing:
            self.save_edit()
            return "break"

    def timer_settings_from_editor(self):
        try:
            values = {key: int(variable.get()) for key, variable in self.timer_fields.items()}
        except ValueError:
            raise ValueError("请输入整数时长") from None
        if self.widget == "countdown":
            minutes, seconds = values["minutes"], values["seconds"]
            if minutes < 0 or not 0 <= seconds < 60 or not 0 < minutes * 60 + seconds <= MAX_TIMER_SECONDS:
                raise ValueError("秒数为 0–59，总时长最多 24 小时")
            return {"countdown_seconds": minutes * 60 + seconds}
        if not all(1 <= values[key] <= MAX_TIMER_SECONDS // 60 for key in ("focus_seconds", "short_break_seconds", "long_break_seconds")):
            raise ValueError("番茄钟时长须为 1–1440 分钟")
        if not 1 <= values["long_break_every"] <= MAX_FOCUS_ROUNDS:
            raise ValueError("长休间隔须为 1–99 轮")
        return {key: value * 60 if key.endswith("_seconds") else value for key, value in values.items()}

    def save_edit(self, *, reset_timer=False):
        if not self.editing:
            return
        self.close_menu()
        previous = self.config
        updated = copy.deepcopy(previous)
        timer = self.timers.get(self.widget)
        if timer is not None:
            try:
                timer_settings = self.timer_settings_from_editor()
            except ValueError as error:
                self.notify(str(error), "danger")
                return
            updated["timers"] = {**updated.get("timers", {}), **timer_settings}
        else:
            text = self.editor.get("1.0", "end-1c")
            if self.edit_target:
                updated["profiles"][self.edit_target]["text"] = text
            else:
                updated["fallback"] = text
            updated["font_family"] = self.edit_font
            updated["text_effect"] = self.edit_effect
            updated["text_color"] = self.edit_color
        updated["widget_scale"] = round(self.edit_scale.get(), 2)
        updated["theme"] = self.styles[self.style_picker.current()]
        if self.editing_text:
            self.measure_inline_text()
        if self.position is not None and (self.edit_position_changed
                                          or (self.editing_text and self.position != self.edit_original_position)):
            updated["position"] = list(self.position)
        self.config = updated
        if not self.persist(report=self.editing_text):
            self.config = previous
            self.notify("保存失败，编辑内容已保留", "danger")
            return
        if timer is not None:
            timer.configure(timer_settings)
            if reset_timer:
                timer.reset()
        self.finish_edit(saved=True)

    def finish_edit(self, *, saved=False):
        if not self.editing:
            return
        if self.notice_timer is not None:
            self.root.after_cancel(self.notice_timer)
            self.notice_timer = None
        self.close_menu()
        self.editing = False
        self.wheel_remainder = 0
        if not saved or (self.widget != "text" and not self.edit_position_changed):
            self.position = self.edit_original_position
        self.edit_panel.pack_forget()
        self.editor.pack_forget()
        if self.format_bar is not None:
            self.format_bar.destroy()
            self.format_bar = None
        self.content.pack(fill="both", expand=True)
        self.root.configure(bg=TEXT_KEY)
        self.root.attributes("-transparentcolor", TEXT_KEY)
        self.root.attributes("-alpha", self.config.get("opacity", 1.0))
        self.theme = get_theme(self.config.get("theme", DEFAULT_THEME))
        self.configure_controls(self.theme)
        self.apply_palette(self.theme)
        self.content.font.configure(weight="normal", slant="roman")
        self.content.set_font_family(self.config["font_family"])
        self.content.set_text_color(self.config["text_color"])
        self.content.set_text_effect(self.config["text_effect"], animate=not self.reduce_motion)
        self.content.set_scale(self.widget_scale)
        if self.position is not None:
            self.fit_monitor(*self.position, repaint=True)
        else:
            self.width = min(self.preferred_width(), self.monitor_width)
            self.refresh_note(force=True)
        win_api.make_overlay(self.root, activate=False, topmost=self.topmost)

    def toggle_menu(self, event=None, *, position=None, choose_widget=False, tray=False):
        if self.menu:
            self.close_menu()
            return
        if choose_widget:
            items = tuple(MenuItem(label, lambda key=kind: self.change_widget(key), self.widget == kind)
                          for kind, label in WIDGET_NAMES.items())
        else:
            items = self.context_menu_items(tray=tray)
        if position is None:
            position = ((event.x_root, event.y_root) if event else
                        (self.root.winfo_rootx() + 8, self.root.winfo_rooty() + 24))
        self.show_menu(items, position, width=TRAY_MENU_WIDTH if tray else POPUP_WIDTH, tray=tray)

    def context_menu_items(self, *, tray):
        edit = MenuItem("编辑组件", self.begin_edit, icon="edit")
        pin = MenuItem("窗口置顶", self.toggle_pin, self.topmost, icon="pin")
        settings = MenuItem("设置…", self.open_settings, icon="settings")
        visibility = MenuItem("显示组件" if self.hidden else "隐藏组件", self.toggle_hidden,
                              icon="show" if self.hidden else "hide")
        quit_item = MenuItem("退出", self.quit, icon="exit")
        modes = ()
        if self.widget == "text":
            modes = (
                MenuItem("固定便签", lambda: self.change_mode("fixed"), self.mode == "fixed", icon="note"),
                MenuItem("跟随应用", lambda: self.change_mode("application"), self.mode == "application", icon="app"),
            )
        if tray:
            items = (MenuHeading("组件", WIDGET_NAMES[self.widget]), edit, pin, visibility, None)
            if modes:
                items += (MenuHeading("显示方式"), *modes, None)
            return (*items, settings, None, quit_item)
        items = (edit, pin, None)
        if modes:
            items += (*modes, None)
        return (*items, settings, None, visibility, quit_item)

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

    def change_widget(self, kind):
        if self.editing:
            self.show_overlay()
            self.notify("请先保存或取消编辑")
            return
        if kind != self.widget and not self.save_appearance(widget=kind):
            return
        self.show_overlay()
        self.reposition()

    def change_mode(self, mode):
        if self.editing:
            self.notify("请先保存或取消编辑")
        elif self.mode != mode and self.save_appearance(mode=mode):
            self.refresh_note()

    def open_settings(self):
        if self.editing:
            self.show_overlay()
            self.notify("请先保存或取消编辑")
            return
        self.close_menu()
        if self.settings and self.settings.winfo_exists():
            self.settings.lift()
            self.settings.focus_force()
            return
        self.settings = SettingsWindow(self, APP_NAME)
        win_api.make_overlay(self.settings, activate=True)

    def apply_theme(self):
        target = self.theme = get_theme(self.config.get("theme", DEFAULT_THEME))
        self.configure_controls(target)
        if self.settings and self.settings.winfo_exists():
            self.settings.apply_theme(target)
        if self.theme_timer is not None:
            self.root.after_cancel(self.theme_timer)
            self.theme_timer = None

        def settle():
            self.apply_palette(target)
            if not self.editing and self.widget == "text" and self.config["text_effect"] in ("wave", "ascii", "tech"):
                scroll = self.content.yview()[0]
                self.refresh_note(force=True)
                self.content.yview_moveto(scroll)

        if self.reduce_motion or not self.root.winfo_ismapped():
            settle()
            return
        start = monotonic()
        origin = self.visual_theme

        def animate():
            self.theme_timer = None
            fraction = min(1, (monotonic() - start) * 1000 / MOTION_MS) if not self.hidden else 1
            if fraction < 1:
                self.apply_palette(interpolate_theme(origin, target, 1 - (1 - fraction) ** 3))
                self.theme_timer = self.root.after(16, animate)
            else:
                settle()

        animate()

    def save_appearance(self, **changes):
        previous = self.config
        self.config = {**previous, **changes}
        if not self.persist():
            self.config = previous
            return False
        if "theme" in changes:
            self.apply_theme()
        if "opacity" in changes and not self.editing:
            self.preview_opacity(self.config["opacity"])
        return True

    def preview_opacity(self, opacity):
        self.root.attributes("-alpha", opacity)
        self.content.resume_effect()

    def quit(self):
        if self.editing:
            self.show_overlay()
            self.notify("请先保存或取消编辑")
            return
        if self.settings and self.settings.winfo_exists():
            self.settings.close()
            if self.settings is not None:
                return
        if self.persist():
            self.root.destroy()


def main():
    from tray import TrayIcon

    win_api.enable_dpi_awareness()
    mutex, already_running = win_api.open_instance_mutex()
    if already_running:
        try:
            win_api.VisibilityControl.request_show()
        finally:
            if mutex:
                win_api.kernel32.CloseHandle(mutex)
        return
    try:
        root = tk.Tk()
        root.withdraw()
        application = DeskHint(root)
        if not hasattr(application, "config"):
            return
        application.show_overlay()
        application.tray = TrayIcon(APP_NAME, ICON, application.open_from_tray, application.open_tray_menu)
        if "--edit" in sys.argv:
            root.after_idle(application.begin_edit)
        elif "--settings" in sys.argv:
            root.after(200, application.open_settings)
        root.mainloop()
    finally:
        if mutex:
            win_api.kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()
