"""Windows desktop overlays for notes, countdowns and Pomodoro sessions."""
import os
import sys
import tkinter as tk
import winsound
from functools import partial
from pathlib import Path
from time import monotonic
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk

import win_api
from book_clock import clock_palette
from branding import APP_NAME, ICON_FILE
from countdown_panel import CountdownPanel
from desktop_layout import (
    WIDGET_NAMES,
    Builtin,
    multiple,
    primary,
    select_view,
    update_view,
    views,
    visible,
)
from desktop_view import PHASE_NAMES, TIMER_WIDTH, maintain_clock, refresh_view
from desktop_windows import DesktopWindows
from inline_editor import POPUP_WIDTH, InlineTextEditing, MenuHeading, MenuItem
from model import (
    MAX_SCALE,
    MIN_SCALE,
    ConfigConflict,
    profile_key,
    read_config,
    save_config,
)
from overlay import GAP, TEXT_KEY, WIDTH, HintList, clock_renderer
from pomodoro_controls import configure_dial_styles, dial_palette
from pomodoro_panel import WIDTH as POMODORO_WIDTH
from pomodoro_panel import PomodoroPanel
from recovery import history_dir, read_or_recover, save_conflict, save_previous
from ringtone import AlarmManager, RingtonePlayer
from settings import SettingsWindow, _png
from settings_controls import configure_timer_styles, settings_palette, watch_write
from text_blocks import TextBlocks
from themes import (
    DEFAULT_POMODORO_STYLE,
    DEFAULT_THEME,
    FONT_BODY,
    FONT_SMALL,
    FONT_TITLE,
    MOTION_MS,
    POMODORO_STYLES,
    SPACE,
    THEMES,
    TIMER_FAMILY,
    TRAY_MENU_WIDTH,
    get_theme,
    interpolate_theme,
)
from timer_ink import compact_clock, light_background
from timer_session import TimerSession
from timers import (
    DEFAULT_TIMER_SETTINGS,
    TimerInputError,
    TimerService,
    format_time,
    parse_timer_fields,
)
from wheel_zoom import WheelZoom

# Keep the original data folder so existing notes and settings load in NotePop.
CONFIG_PATH = Path(os.environ.get("APPDATA", str(Path.home()))) / "DeskHint" / "config.json"
ICON = Path(__file__).resolve().parent / "assets" / ICON_FILE
EDITOR_CHROME = 116
TRAY_POLL_MS = 25


class DeskHint(InlineTextEditing):
    def __init__(self, root):
        self.root = root
        root.iconbitmap(default=str(ICON))
        try:
            loaded = read_or_recover(CONFIG_PATH, self.confirm_recovery)
            if loaded is None:
                root.destroy()
                return
            self.config, self.config_revision = loaded
        except (OSError, ValueError) as error:
            messagebox.showerror("配置无法读取", f"请修正或移走原配置后重启。\n{CONFIG_PATH}\n\n{error}")
            root.destroy()
            return
        self.config.setdefault("mode", "application")
        self.timer_service = TimerService(self.config.get("timers", {}))
        self.session = TimerSession(CONFIG_PATH.parent)
        self.session.load(self.timer_service)
        self.timers = self.timer_service.clocks
        self.tray_status = {kind: tk.StringVar(root) for kind in self.timers}
        self.ringtone = RingtonePlayer()
        self.alarms = AlarmManager(self.ringtone, self.system_chime)
        self.setup_widget = None
        self.setup_layout = None
        self.restore_hidden = False

        self.current = None
        self.name = self.display_text = ""
        self.last_render = None
        self.settings: SettingsWindow | None = None
        self.tray = None
        self.hidden = self.editing = False
        self.closed = False
        self.map_timer = None
        self.startup_timer = None
        self.theme_timer = self.notice_timer = None
        self.zoom = WheelZoom(root, self.flush_zoom)
        position = self.config.get("position")
        self.position = (position[0], position[1]) if position else None
        self.width = self.preferred_width()
        self.monitor_width = WIDTH * 2
        self.max_content = 520
        self.content_height = 102
        self.theme = get_theme(self.config.get("theme", DEFAULT_THEME))
        self.visual_theme = self.theme
        self.hotkey = win_api.VisibilityControl()
        self.reduce_motion = not win_api.animations_enabled()
        self.next_motion_check = monotonic() + 2
        self.next_background_check = 0.0
        self.desktop = DesktopWindows(self)
        self.blocks = TextBlocks(self)

        root.title(f"{APP_NAME} 桌面便签")
        root.overrideredirect(True)
        root.configure(bg=self.theme["bg"])
        root.attributes("-topmost", self.topmost)
        root.attributes("-alpha", self.config.get("opacity", 1.0))
        root.attributes("-transparentcolor", TEXT_KEY)
        ttk.Style(root).theme_use("clam")
        root.option_add("*Font", FONT_BODY)

        self.content = HintList(root, self.theme, transparent=True)
        self.content.pack(fill="both", expand=True)
        self.content.set_scale(self.widget_scale, reflow=False)
        self.content.prepare_text(self.config["font_family"], self.config["text_color"],
                                  self.config["text_effect"], animate=not self.reduce_motion)
        self.content.set_gear(lambda _event: self.begin_edit(), self.drop_gear)
        self.content.bind("<ButtonRelease-1>", self.activate_content, add="+")
        self.content.bind("<Button-3>", self.toggle_menu)
        self.content.bind("<Control-MouseWheel>", self.zoom_with_wheel)

        self.build_timer_editor()
        self.build_inline_editor()
        root.bind("<Control-s>", self.save_shortcut)
        root.bind("<Control-Return>", lambda _event: self.save_edit() or "break")
        root.bind("<Escape>", self.cancel_edit)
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
        self.next_hover_check = 0.0
        self.visibility_timer = root.after(TRAY_POLL_MS, self.visibility_loop)
        self.dial_warmup = root.after(350, self.warm_dials)

    def warm_dials(self, *, controls=False):
        """Split cold Tk work across frames after the desktop overlay is visible."""
        self.dial_warmup = None
        if self.editing or self.closed or self.dial_editor.faders:
            return
        palette = dial_palette(self.theme)
        if not controls:
            configure_dial_styles(self.root, palette, _png)
            self.dial_warmup = self.root.after(50, partial(self.warm_dials, controls=True))
        else:
            self.dial_editor.build_controls({**DEFAULT_TIMER_SETTINGS, **self.config.get("timers", {})})
            self.dial_editor.prepare_graphics(palette)

    def build_timer_editor(self):
        """Keep the settings, preview and footer in stable rows at any scale."""
        self.edit_panel = tk.Frame(self.root, bd=0, padx=16, pady=14)
        self.header = tk.Frame(self.edit_panel, bd=0)
        self.heading = tk.Label(self.header, anchor="w", bd=0, padx=0, font=(*FONT_TITLE, "bold"))
        self.heading.pack(side="left")
        self.scope = tk.Label(self.header, anchor="w", bd=0, padx=0, font=FONT_SMALL)
        self.scope.pack(side="left", fill="x", expand=True, padx=(10, 0))
        for widget in (self.header, self.heading, self.scope):
            widget.configure(cursor="fleur")
            widget.bind("<ButtonPress-1>", self.drag_start)
            widget.bind("<B1-Motion>", self.drag_move)
            widget.bind("<ButtonRelease-1>", self.drag_end)
        self.styles = tuple(THEMES)
        self.theme_name = tk.StringVar(self.root)
        self.style_picker = ttk.Combobox(self.header, state="readonly", width=7, font=FONT_SMALL,
                                         style="Timer.TCombobox", takefocus=True, textvariable=self.theme_name,
                                         values=tuple(THEMES[key]["name"] for key in self.styles))
        self.style_picker.pack(side="right", padx=(8, 0))
        self.style_picker.bind("<<ComboboxSelected>>", self.preview_edit_style)
        self.style_label = tk.Label(self.header, text="软件主题", bd=0, font=FONT_SMALL)
        self.style_label.pack(side="right")
        self.pomodoro_styles = tuple(POMODORO_STYLES)

        self.edit_tools = tk.Frame(self.edit_panel, bd=0, height=68)
        self.edit_tools.pack_propagate(False)
        self.edit_scale = tk.DoubleVar(master=self.root, value=1.0)
        self.scale_slider = ttk.Scale(self.edit_tools, from_=MIN_SCALE, to=MAX_SCALE, length=98,
                                     variable=self.edit_scale, command=self.preview_edit_size,
                                     style="Timer.Horizontal.TScale")
        self.scale_slider.bind("<Left>", partial(self.adjust_size, -.05))
        self.scale_slider.bind("<Right>", partial(self.adjust_size, .05))
        self.edit_panel.bind("<Control-MouseWheel>", self.zoom_with_wheel)
        self.size_label = tk.Label(self.edit_tools, bd=0, font=FONT_SMALL)
        self.timer_preview = tk.Label(self.edit_tools, bd=0, padx=0, pady=0, anchor="w")
        self.timer_preview_photo: ImageTk.PhotoImage | None = None
        self.timer_preview_key: tuple | None = None

        self.countdown_panel = self.timer_panel = tk.Frame(self.edit_panel, bd=0)
        self.countdown_editor = CountdownPanel(self)
        self.timer_fields: dict[str, tk.StringVar] = {}
        self.timer_entries: dict[str, ttk.Entry] = {}
        self.timer_first_field = None
        self.auto_start_break = tk.BooleanVar(master=self.root)
        self.long_break_enabled = tk.BooleanVar(master=self.root)
        self.status = tk.Label(self.edit_panel, font=FONT_SMALL, anchor="w", bd=0, padx=0, pady=0)
        self.divider = tk.Frame(self.edit_panel, height=1)
        self.footer = tk.Frame(self.edit_panel, bd=0)
        self.timer_reset = ttk.Button(self.footer, text="保存并重置", style="Timer.TButton",
                                      command=partial(self.save_edit, reset_timer=True))
        self.timer_start = ttk.Button(self.footer, text="开始专注", style="Primary.Timer.TButton",
                                      command=partial(self.save_edit, start_timer=True))
        self.timer_save = ttk.Button(self.footer, text="保存", style="Primary.Timer.TButton",
                                     command=self.save_edit)
        self.timer_cancel = ttk.Button(self.footer, text="取消", style="Ghost.Timer.TButton",
                                       command=self.finish_edit)
        self.dial_editor = PomodoroPanel(self)
        self.pomodoro_picker = self.dial_editor.style_choices
        self.pomodoro_picker.bind("<<ComboboxSelected>>", self.preview_edit_style)
        self.pack_countdown()

    def pack_countdown(self):
        self.timer_panel = self.countdown_panel
        self.edit_panel.configure(padx=16, pady=14)
        self.header.pack(fill="x")
        self.edit_tools.pack(fill="x")
        self.scale_slider.pack(side="right", padx=(8, 0))
        self.size_label.pack(side="right")
        self.timer_preview.pack(side="left", fill="x", expand=True)
        self.timer_panel.pack(fill="x")
        self.status.pack(fill="x", pady=(8, 12))
        self.divider.pack(fill="x", pady=(0, 12))
        self.footer.pack(fill="x")
        self.timer_save.pack(side="right")
        self.timer_cancel.pack(side="right", padx=(0, SPACE[0]))

    @property
    def mode(self):
        return self.config.get("mode", "application")

    @property
    def widget(self):
        # The tray shortcut can preview a clock without replacing the current
        # note or persisting a widget change until the user commits.
        return self.setup_widget or primary(self.config)

    @property
    def view_config(self):
        if self.setup_widget is not None:
            return self.setup_layout or views(self.config).get(self.setup_widget, self.config)
        return self.config

    @property
    def widget_scale(self):
        return self.zoom.scale(None, self.view_config.get("widget_scale", 1.0))

    @property
    def pomodoro_style(self):
        style = self.config.get("pomodoro_style", DEFAULT_POMODORO_STYLE)
        # Retain the legacy fallback for unrecognised saved styles without overwriting them.
        return style if style in self.pomodoro_styles else "book"

    @property
    def pomodoro_color(self):
        value = self.config.get("pomodoro_color")
        return value if clock_palette(value) else "auto"

    @property
    def editing_text(self):
        return self.editing and self.widget == "text"

    def preferred_width(self, scale=None):
        return round((WIDTH if self.widget == "text" else TIMER_WIDTH)
                     * (self.widget_scale if scale is None else scale))

    @property
    def topmost(self):
        return self.view_config.get("topmost", True)

    def persist(self, updated, *, report=True, parent=None):
        """Publish the in-memory snapshot only after a successful disk write."""
        changes = self.zoom.take()
        updated = self.zoom.merge(changes, self.config, updated)
        try:
            revision = save_config(CONFIG_PATH, updated, expected_revision=self.config_revision,
                                   before_replace=save_previous)
        except (OSError, ValueError) as error:
            for key, change in changes.items():
                if key is None:
                    self.position = change.original
                    self.reposition()
                elif isinstance(key, Builtin):
                    companion = self.desktop.windows.get(key.kind)
                    if companion is not None and change.original is not None:
                        companion.fit_monitor(*change.original)
                elif key in self.blocks.windows and change.original is not None:
                    self.blocks.windows[key].fit_monitor(*change.original, repaint=True)
            self.save_error = str(error)
            if isinstance(error, ConfigConflict):
                try:
                    copy_path = save_conflict(CONFIG_PATH, updated)
                    self.save_error += (f"\n本次修改已另存为草稿：\n{copy_path}\n\n"
                                        "重启后可在「设置 → 恢复备份」选择这份草稿。恢复会替换整份配置。")
                except (OSError, ValueError) as copy_error:
                    self.save_error += f"\n草稿另存失败，请先手动复制本次修改。\n{copy_error}"
            if report or isinstance(error, ConfigConflict):
                messagebox.showerror("保存失败", self.save_error, parent=parent or self.settings or self.root)
            return False
        previous = self.config
        self.config, self.config_revision = updated, revision
        if self.settings and (primary(previous) != primary(updated)
                              or previous.get("opacity") != updated.get("opacity")):
            self.settings.sync_opacity()
        if any(isinstance(key, Builtin) for key in changes):
            self.desktop.sync()
        if changes:
            self.blocks.refresh_manager()
        return True

    def flush_zoom(self):
        return not self.zoom.pending or self.persist(self.config)

    def confirm_recovery(self, error, backup):
        return messagebox.askyesno("恢复 NotePop 配置",
                                   f"{error}\n\n是否从最近的有效备份恢复？\n{backup.name}\n"
                                   "损坏的原文件会单独保留。选「否」将退出，不改动文件。",
                                   default="no", parent=self.root)

    def restore_backup(self):
        window = self.settings
        if not window:
            return

        def ready():
            if self.editing or window.dirty or window.editor.edit_modified() or any(
                    block.editing for block in self.blocks.windows.values()):
                window.show_notice("请先保存或取消正在编辑的内容", "danger")
                return False
            if any(clock.started for clock in self.timers.values()) or self.alarms.active:
                window.show_notice("请先结束或重置计时并停止铃声", "danger")
                return False
            return True

        if not ready():
            return
        filename = filedialog.askopenfilename(parent=window, title="选择配置备份或冲突草稿",
                                              initialdir=str(history_dir(CONFIG_PATH)),
                                              filetypes=[("NotePop 配置", "*.json")])
        if not filename or window is not self.settings:
            return
        try:
            data, revision = read_config(filename)
            if revision is None:
                raise ValueError("该文件已不存在")
        except (OSError, ValueError) as error:
            messagebox.showerror("无法恢复", str(error), parent=window)
            return
        if not window._message("恢复整份配置？",
                               f"将使用「{Path(filename).name[:70]}」中的便签、文字块、绑定和设置。"
                               "当前配置会先备份。恢复后程序将退出，重新打开即可使用。",
                               "恢复并退出", confirm=True):
            return
        if window is self.settings and ready() and self.flush_zoom() and self.persist(data, parent=window):
            if not self.session.save({}):
                messagebox.showwarning("计时进度未清除", self.session.error, parent=window)
            self.root.destroy()

    def apply_palette(self, theme):
        self.visual_theme = theme
        self.root.configure(bg=theme["bg"] if self.editing and not self.editing_text else TEXT_KEY)
        timer_open = self.editing and not self.editing_text
        palette = theme
        if timer_open:
            palette = dial_palette(theme) if self.dial_editor.active else settings_palette(theme)
        bg = palette["bg"] if timer_open else palette["toolbar"]
        if timer_open and not self.dial_editor.active:
            configure_timer_styles(self.root, palette, _png, self.style_picker, *self.countdown_editor.pickers.values())
            self.root.configure(bg=bg)
        for widget in (self.edit_panel, self.header, self.edit_tools, self.footer, self.timer_panel):
            widget.configure(bg=bg)
        self.divider.configure(bg=palette["border"])
        for label in (self.heading, self.timer_preview):
            label.configure(bg=bg, fg=palette["text"])
        for label in (self.size_label, self.style_label, self.scope):
            label.configure(bg=bg, fg=palette["muted"])
        for child in self.timer_panel.winfo_children():
            if isinstance(child, tk.Label):
                child.configure(bg=bg, fg=palette["text"])
        self.status.configure(bg=bg, fg=palette[self.status_role])
        if self.dial_editor.active:
            self.dial_editor.apply_palette(palette, _png)
        elif timer_open and self.countdown_editor.pickers:
            self.countdown_editor.preview_inks(palette)
        self.apply_editor_palette(theme)
        self.content.set_theme(theme)
        if self.format_bar is not None:
            self.format_bar.apply_theme(theme)

    def on_map(self, event):
        if event.widget == self.root and self.map_timer is None:
            self.map_timer = self.root.after_idle(self._mapped)

    def _mapped(self):
        self.map_timer = None
        self.reposition()

    def reposition(self):
        if not self.root.winfo_ismapped():
            return
        if self.position is None:
            left, top, right, _ = win_api.work_area()
            self.position = (max(left, right - WIDTH - 36), top + 72)
        self.fit_monitor(*self.position, repaint=True)
        win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost or self.editing)

    def _monitor_limits(self, area):
        left, top, right, bottom = area
        return max(200, right - left - 16), max(102, min(520, bottom - top - EDITOR_CHROME - 20))

    def fit_monitor(self, x, y, *, repaint=False, anchored=False, scale=None):
        area = win_api.work_area(self.root) if anchored else win_api.work_area(point=(x, y))
        self.monitor_width, max_content = self._monitor_limits(area)
        width = min(self.preferred_width(scale), self.monitor_width)
        if (width, max_content) != (self.width, self.max_content) or repaint:
            self.width, self.max_content = width, max_content
            if self.editing_text:
                self.measure_inline_text()
            elif not self.editing:
                scroll = self.content.yview()[0]
                self.content.set_scale(self.widget_scale if scale is None else scale, reflow=False)
                self.refresh_note(force=True, resize=False)
                self.content.yview_moveto(scroll)
        # Pick the monitor before moving. Moving twice while Tk still reports
        # the old, larger size can shift the anchor onto a neighbouring display.
        width, height = self.overlay_width(), self.overlay_height()
        self.root.geometry(f"{width}x{height}")
        if repaint or anchored:
            self.position = win_api.clamp_to_area(area, x, y, width, height, margin=4)
        else:
            # Dragging is the one case where the new rectangle chooses the monitor.
            self.position = win_api.clamp_window(self.root, x, y, width, height, margin=4)
        win_api.place_window(self.root, *self.position)
        self.follow_format_bar(*self.position)

    def overlay_width(self):
        if self.editing and not self.editing_text:
            return min(self.monitor_width, POMODORO_WIDTH if self.dial_editor.active else 408)
        return self.content.fitted_width

    def overlay_height(self):
        if self.editing and not self.editing_text:
            return self.dial_editor.height if self.dial_editor.active else 342
        return self.content_height

    def resize_overlay(self):
        width, height = self.overlay_width(), self.overlay_height()
        self.root.geometry(f"{width}x{height}")
        if self.content.dragging_gear or not self.root.winfo_ismapped():
            return
        if self.position is not None:
            # The shared editor's HWND may still be on the previous component's
            # monitor. The target anchor is already known before the first resize.
            area = win_api.work_area(point=self.position)
            self.position = win_api.clamp_to_area(area, *self.position, width, height, margin=4)
            win_api.place_window(self.root, *self.position)
            self.follow_format_bar(*self.position)

    def save_position(self, position):
        return self.persist({**self.config, "position": list(position)})

    def save_wheel_scale(self, scale):
        position = self.position
        if self.position is not None:
            self.fit_monitor(*self.position, repaint=True, anchored=True, scale=scale)
        fitted = self.position if self.widget != "pomodoro" else None
        self.zoom.queue(None, scale, position, fitted)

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
            self.blocks.hide_all()
            self.desktop.hide_all()
            self.root.withdraw()
        self.blocks.refresh_manager()

    def apply_primary(self):
        """Apply a committed position and appearance without touching other windows."""
        position = self.config.get("position")
        self.position = tuple(position) if position else None
        self.root.attributes("-alpha", self.config.get("opacity", 1.0))
        if self.hidden or not visible(self.config, self.widget):
            self.content.update_gear_at(None, None)
            self.root.withdraw()
            return
        if not self.root.winfo_ismapped():
            self.root.deiconify()
            self.root.update_idletasks()
        self.reposition()

    def show_overlay(self):
        was_hidden = self.hidden
        self.hidden = False
        if was_hidden:
            self.poll()
        if self.editing or self.setup_widget or visible(self.config, self.widget):
            self.root.deiconify()
            self.root.update_idletasks()
            win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost or self.editing)
        else:
            self.root.withdraw()
        self.desktop.sync()
        self.blocks.show_all()
        if was_hidden:
            self.blocks.refresh_manager()
        if self.editing:
            self.focus_editor()
            self.follow_format_bar(*win_api.window_position(self.root))

    def open_from_tray(self):
        self.toggle_menu(position=self.root.winfo_pointerxy(), choose_widget=True)

    def open_tray_menu(self, x, y):
        self.close_menu(restore_focus=False)
        self.update_timers()
        self.toggle_menu(position=(x, y), tray=True)

    def refresh_foreground(self):
        current = win_api.foreground()
        if current is not None:
            self.current = current

    def poll_visibility(self):
        toggle, show = self.hotkey.check()
        if self.hotkey.take_edit_request():
            block = self.blocks.block_at(*self.root.winfo_pointerxy())
            (block or self).begin_edit()
        elif show:
            self.show_overlay()
            if not self.root.winfo_ismapped() and not self.desktop.windows and not any(
                    not b.hidden for b in self.blocks.windows.values()):
                self.blocks.open_manager()
            elif self.root.winfo_ismapped() and not self.display_text.strip():
                self.begin_edit()
        elif toggle:
            self.toggle_hidden()

    def visibility_loop(self):
        try:
            self.update_visibility()
        finally:
            if not self.closed:
                self.visibility_timer = self.root.after(TRAY_POLL_MS, self.visibility_loop)

    def update_visibility(self):
        if self.tray is not None:
            self.tray.poll()
            if self.tray is None:
                return
        # Check the cheap tray flags promptly without polling every block more often.
        now = monotonic()
        if now < self.next_hover_check:
            return
        self.next_hover_check = now + .1
        self.poll_visibility()
        if not self.hidden:
            pointer = self.root.winfo_pointerxy()
            if not self.editing and self.root.winfo_ismapped():
                self.content.update_gear_at(*pointer)
            self.blocks.update_gears(*pointer)
            self.desktop.update_gears(*pointer)

    def cleanup(self, event):
        if event.widget != self.root:
            return
        self.closed = True
        self.zoom.take()
        self.ringtone.close()
        for timer in (self.menu_timer, self.theme_timer, self.notice_timer, self.map_timer, self.startup_timer,
                      self.poll_timer, self.visibility_timer, self.dial_warmup):
            if timer is not None:
                self.root.after_cancel(timer)
        if self.tray is not None:
            self.tray.close()
            self.tray = None
        self.hotkey.close()

    @staticmethod
    def system_chime():
        try:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except RuntimeError:
            pass

    def poll_ringtone(self, countdown_done, pomodoro_done):
        was_pending = self.alarms.pending is not None
        finished = self.alarms.update(countdown_done, pomodoro_done, self.config.get("pomodoro_mp3"))
        if self.dial_editor.active and (finished or pomodoro_done or was_pending):
            self.dial_editor.update_sound()
            if finished and finished[1]:
                self.notify("铃声无法播放，请重新选择", "danger")

    def stop_alarm(self):
        self.alarms.stop()
        if self.dial_editor.active:
            self.dial_editor.update_sound()
        self.refresh_note()
        self.desktop.refresh("pomodoro")

    def update_timers(self, kind=None, action=None, settings=None):
        ended = self.timer_service.advance(kind, action, settings)
        if action or ended:
            self.session.save(self.timer_service.checkpoint())
        if self.editing and self.widget == "pomodoro":
            if "pomodoro" in ended:
                self.refresh_timer_preview()
            if not self.hidden and self.notice_timer is None:
                self.show_pomodoro_progress()
        self.poll_ringtone(ended.get("countdown"), ended.get("pomodoro"))
        manager = self.blocks.manager
        if self.menu or manager and manager.page.winfo_ismapped():
            self.update_tray_status()
            if manager:
                manager.tick()

    def update_tray_status(self):
        for kind, timer in self.timers.items():
            status = "计时中" if timer.running else "已暂停" if timer.started else "待开始"
            if kind == "pomodoro":
                status = f"{PHASE_NAMES[timer.phase]} · {status}"
            elif timer.seconds_left == 0:
                status = "已结束"
            detail = f"{status}  {format_time(timer.seconds_left)}"
            if detail != self.tray_status[kind].get():
                self.tray_status[kind].set(detail)

    def poll(self):
        self.update_timers()
        if not self.hidden:
            now = monotonic()
            if not self.editing:
                maintain_clock(self, self, now, light_background)
            if now >= self.next_motion_check:
                self.next_motion_check = now + 2
                reduced = not win_api.animations_enabled()
                if self.reduce_motion != reduced:
                    self.sync_motion(reduced)
                    for block in self.blocks.windows.values():
                        block.sync_motion(reduced)
                    self.desktop.sync(refresh=True)
            if self.mode == "application" and (visible(self.config, "text") or self.widget == "text" and self.editing):
                self.refresh_foreground()
            if visible(self.config, self.widget) or self.last_render is None:
                self.refresh_note()
            self.desktop.poll(now)

    def poll_loop(self):
        try:
            self.poll()
        finally:
            if not self.closed:
                self.poll_timer = self.root.after(300, self.poll_loop)

    def note_target(self):
        current = self.current or {}
        return "" if self.mode == "fixed" else profile_key(
            self.config, current.get("process", ""), current.get("path", ""))

    def activate_content(self, _event):
        if self.widget in self.timers and not self.editing:
            self.activate_timer(self.widget)

    def activate_timer(self, kind):
        if kind == "pomodoro" and self.alarms.active:
            self.stop_alarm()
            return
        self.update_timers(kind, "toggle")
        if kind == self.widget:
            self.refresh_note()
        else:
            self.desktop.refresh(kind)

    def refresh_note(self, *, force=False, resize=True):
        if self.editing and not force:
            return
        if not refresh_view(self, self, force=force, resize=resize):
            return
        scope = self.name if self.widget in self.timers or self.mode != "fixed" else "拖动标题移动"
        self.scope.configure(text=scope[:12] + "…" if len(scope) > 12 else scope)
        if self.notice_timer is None and not self.editing:
            self.default_status()

    def default_status(self):
        self.notice_timer = None
        self.status_role = "muted"
        self.status.configure(fg=self.visual_theme["muted"])
        if self.dial_editor.sound_open:
            self.dial_editor.reset_sound_hint()
        if self.widget == "pomodoro":
            self.show_pomodoro_progress()
        else:
            self.status.configure(text="保存会保留当前进度，重置会应用新时长")

    def show_pomodoro_progress(self):
        timer = self.timers["pomodoro"]
        if timer.started:
            phase = PHASE_NAMES[timer.phase]
            state = "剩余" if timer.running else "暂停"
            label = f"{phase} · {state} {format_time(timer.seconds_left)}"
        else:
            label = "" if timer.phase == "focus" else f"{PHASE_NAMES[timer.phase]} · 待开始"
        if self.status.cget("text") != label:
            self.status.configure(text=label)
            self.dial_editor.update_grille()

    def notify(self, text, role="success"):
        if self.editing_text and self.format_bar is not None:
            self.format_bar.notify(text)
            return
        if self.dial_editor.appearance:
            self.dial_editor.leave_appearance()
        if self.notice_timer is not None:
            self.root.after_cancel(self.notice_timer)
        self.status_role = role
        self.status.configure(text=text, image="", fg=self.visual_theme[role])
        if self.dial_editor.sound_open:
            self.dial_editor.sound_hint.configure(text=text, fg=self.dial_editor.palette[role])
        self.notice_timer = self.root.after(2500, self.default_status)

    def begin_edit(self, *, pomodoro=False, kind=None):
        if not self.flush_zoom():
            return
        if self.settings and self.settings.winfo_exists():
            # A binding dialog can hold an unsaved path before the settings
            # page itself is marked dirty. Leave that modal in charge.
            for window in self.settings.winfo_children():
                if isinstance(window, tk.Toplevel) and window.winfo_viewable():
                    window.lift()
                    return
            if (not pomodoro and not kind) or self.settings.dirty or self.settings.editor.edit_modified():
                self.open_settings()
                if pomodoro or kind:
                    self.settings.show_notice("请先保存或取消提示内容的修改", "danger")
                return
            self.settings.close()
        self.close_menu()
        self.drag = None
        if self.editing:
            self.show_overlay()
            return
        target = "pomodoro" if pomodoro else kind or self.widget
        self.edit_root_position = self.position
        self.edit_existing_view = kind is not None and kind in views(self.config)
        self.restore_hidden = (pomodoro or kind is not None) and self.hidden
        if target != self.widget:
            if pomodoro:
                selected = self.selected_layout(self.config, target)
                self.setup_layout = views(selected)[target]
            self.setup_widget = target
            companion = self.desktop.windows.get(target)
            position = companion.position if companion else self.view_config.get("position")
            if position:
                self.position = tuple(position)
                self.monitor_width, self.max_content = self._monitor_limits(win_api.work_area(point=self.position))
            self.content.set_scale(self.widget_scale, reflow=False)
            self.width = min(self.preferred_width(), self.monitor_width)
        if self.widget == "text" and self.mode == "application":
            # A hotkey can arrive between foreground polls. Snapshot the new
            # target and its text together, then keep it fixed throughout editing.
            self.refresh_foreground()
        if self.widget == "text":
            # A clock editor reads the timer state directly. Rendering its hidden
            # desktop face here would put rasterization back on the tray click path.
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
            self.begin_inline_text(self.config, self.display_text)
            return
        self.heading.configure(text=WIDGET_NAMES[self.widget])
        self.scope.configure(text="")
        self.populate_timer_editor()
        self.preview_edit_size(render=False)
        self.apply_palette(self.theme)
        self.edit_panel.pack(fill="both", expand=True)
        self.root.attributes("-transparentcolor", GAP if self.dial_editor.active else "")
        self.root.attributes("-alpha", 1.0)
        if self.notice_timer is not None:
            self.root.after_cancel(self.notice_timer)
        self.default_status()
        self.resize_overlay()
        self.show_overlay()
        if self.widget == "pomodoro":
            self.timer_entries["focus_seconds"].selection_range(0, "end")

    def populate_timer_editor(self):
        self.timer_fields.clear()
        self.timer_entries.clear()
        values = {**DEFAULT_TIMER_SETTINGS, **self.config.get("timers", {})}
        if self.widget == "pomodoro":
            self.dial_editor.prepare(values)
        else:
            self.countdown_editor.prepare(values)
        self.update_timer_preview()

    def timer_entry(self, parent, key, value):
        variable = self.timer_fields[key] = tk.StringVar(master=self.root, value=str(value))
        entry = ttk.Entry(parent, width=1, font=FONT_BODY, style="Timer.TEntry", textvariable=variable)
        self.timer_entries[key] = entry
        watch_write(entry, variable, partial(self.update_timer_preview, key))
        return entry

    def update_timer_preview(self, field=None, *_):
        if self.dial_editor.active and field in self.timer_fields:
            # A Chinese IME can enter full-width digits. Tk spinboxes otherwise
            # treat them as an empty value on the next increment.
            variable = self.timer_fields[field]
            raw = variable.get()
            if len(raw) <= 8 and not raw.isascii() and raw.isdecimal():
                variable.set("".join(str(int(char)) for char in raw))
        for entry in self.timer_entries.values():
            entry.state(["!invalid"])
        if self.dial_editor.active:
            self.dial_editor.update_fields()
        self.refresh_timer_preview()
        if self.notice_timer is not None:
            self.root.after_cancel(self.notice_timer)
            self.default_status()

    def refresh_timer_preview(self):
        timer = self.timers[self.widget]
        if self.widget == "pomodoro":
            if self.scope.cget("text") != PHASE_NAMES[timer.phase]:
                self.scope.configure(text=PHASE_NAMES[timer.phase])
            action = "开始专注" if timer.phase == "focus" else "开始休息"
            action = "重新开始" if timer.started else action
            if self.timer_start.cget("text") != action:
                self.timer_start.configure(text=action)
                self.dial_editor.layout_buttons()
        try:
            values = self.timer_settings_from_editor()
        except TimerInputError:
            clock = "--:--"
        else:
            key = timer.phase + "_seconds"
            seconds = values.get(key, self.config.get("timers", {}).get(key, DEFAULT_TIMER_SETTINGS[key]))
            clock = format_time(seconds)
        if self.dial_editor.active and not self.dial_editor.appearance:
            # The appearance page is hidden. Opening it paints the latest value.
            if self.timer_preview_photo is not None or self.timer_preview.cget("text") != clock:
                self.timer_preview.configure(text=clock, image="")
                self.timer_preview_photo = None
        else:
            self.paint_timer_preview(clock)

    def paint_timer_preview(self, clock):
        photo = None
        if self.widget == "countdown":
            palette = self.countdown_editor.preview_inks(self.visual_theme)
            if self.countdown_editor.style == "compact" and clock != "--:--":
                try:
                    preview = compact_clock(clock, scale=self.edit_scale.get(), ink=self.timer_preview.cget("fg"),
                                            paused=False)
                    preview.thumbnail((174, 60))
                    photo = ImageTk.PhotoImage(preview, master=self.timer_preview)
                except OSError:
                    pass  # A system without raster fonts can still preview and edit the time.
            self.timer_preview.configure(text=clock, image=photo or "")
            self.timer_preview_photo = photo
            return
        style = self.pomodoro_styles[self.pomodoro_picker.current()]
        render = clock_renderer(style)
        phase = self.timers["pomodoro"].phase
        palette = self.dial_editor.preview_inks(phase, render is None) if self.dial_editor.active else None
        if clock and clock != "--:--" and render:
            dark = self.theme["mode"] == "dark"
            key = (style, clock, phase, dark, self.edit_scale.get(), palette)
            if self.timer_preview_photo is not None and self.timer_preview_key == key:
                return
            try:
                preview = render(clock, phase, dark=dark, palette=palette,
                                 scale=self.edit_scale.get(), desktop=False)
                preview.thumbnail((310, 94))
                photo = ImageTk.PhotoImage(preview, master=self.timer_preview)
                self.timer_preview_key = key
            except OSError:
                pass  # The plain time stays visible if Windows cannot supply the glyphs.
        self.timer_preview.configure(text=clock, image=photo or "")
        self.timer_preview_photo = photo

    def focus_editor(self):
        widget = self.editor if self.widget == "text" else self.timer_first_field
        if self.dial_editor.appearance:
            widget = self.dial_editor.done
        elif self.dial_editor.sound_open:
            widget = self.dial_editor.browse
        if widget is not None:
            widget.focus_force()

    def preview_edit_size(self, _event=None, *, render=True):
        if self.editing_text:
            self.measure_inline_text()
            return
        scale = self.edit_scale.get()
        if self.dial_editor.active and _event is not None:
            # Match the 5% keyboard and wheel steps without rounding a saved
            # custom scale just because its editor was opened.
            scale = round(scale * 20) / 20
            self.edit_scale.set(scale)
        self.size_label.configure(text=f"{scale:.0%}" if self.dial_editor.active else f"大小 {scale:.0%}")
        self.timer_preview.configure(font=(TIMER_FAMILY, -min(43, round(31 * scale))))
        if render and self.widget in self.timers:
            self.paint_timer_preview(self.timer_preview.cget("text"))

    def adjust_size(self, step, _event):
        self.edit_scale.set(round(max(MIN_SCALE, min(MAX_SCALE, self.edit_scale.get() + step)), 2))
        self.preview_edit_size()
        return "break"

    def preview_edit_style(self, _event=None):
        if not self.dial_editor.active:
            self.apply_palette(get_theme(self.styles[self.style_picker.current()]))
        self.refresh_timer_preview()

    def timer_settings_from_editor(self):
        fields = {key: var.get() for key, var in self.timer_fields.items()}
        values = parse_timer_fields(self.widget, fields, long_break_enabled=self.long_break_enabled.get())
        if self.widget == "pomodoro":
            values.update(auto_start_break=self.auto_start_break.get(), long_break_enabled=self.long_break_enabled.get())
        return values

    def edit_moves_widget(self):
        # The mixer borrows the clock's window, never its saved position.
        if self.widget == "pomodoro":
            return False
        return self.edit_position_changed or (self.editing_text and self.position != self.edit_original_position)

    def save_edit(self, *, reset_timer=False, start_timer=False):
        if not self.editing:
            return
        self.close_menu()
        updated = self.config.copy()
        timer = self.timers.get(self.widget)
        if timer is not None:
            if self.dial_editor.sound_open:
                self.dial_editor.leave_sound()
            try:
                timer_settings = self.timer_settings_from_editor()
            except TimerInputError as error:
                if self.dial_editor.appearance:
                    self.dial_editor.leave_appearance()
                entry = self.timer_entries[error.field]
                entry.state(["invalid"])
                if error.field in self.dial_editor.faders:
                    self.dial_editor.faders[error.field].redraw()
                entry.focus_set()
                entry.selection_range(0, "end")
                self.notify(str(error), "danger")
                return
            updated["timers"] = {**updated.get("timers", {}), **timer_settings}
            if self.widget == "countdown":
                self.countdown_editor.save_into(updated)
            if self.widget == "pomodoro":
                chosen = self.pomodoro_styles[self.pomodoro_picker.current()]
                if chosen != self.pomodoro_style:
                    updated["pomodoro_style"] = chosen
                color = self.dial_editor.color_id.get()
                if color != self.pomodoro_color:
                    updated["pomodoro_color"] = color
                if self.dial_editor.sound_path:
                    updated["pomodoro_mp3"] = self.dial_editor.sound_path
                else:
                    updated.pop("pomodoro_mp3", None)
        else:
            text = self.editor.get("1.0", "end-1c")
            if self.edit_target:
                profiles = self.config["profiles"]
                updated["profiles"] = {**profiles, self.edit_target: {**profiles[self.edit_target], "text": text}}
            else:
                updated["fallback"] = text
            updated["font_family"] = self.edit_font
            updated["text_effect"] = self.edit_effect
            updated["text_color"] = self.edit_color
        placement: dict = {"widget_scale": round(self.edit_scale.get(), 2)}
        chosen_theme = self.styles[self.style_picker.current()]
        # Preserve unknown IDs from newer versions when the user only edits text or time.
        if self.widget == "countdown" and (updated.get("theme") in self.styles or chosen_theme != DEFAULT_THEME):
            updated["theme"] = chosen_theme
        if self.editing_text:
            self.measure_inline_text()
        if self.position is not None and self.edit_moves_widget():
            placement["position"] = list(self.position)
        if self.edit_existing_view:
            updated = update_view(updated, self.widget, **placement)
        else:
            if self.widget != primary(updated) or not visible(updated, self.widget):
                updated = select_view(updated, self.widget, origin=self.edit_root_position,
                                      spare=self.edit_original_position)
            updated.update(placement)
        if not self.persist(updated, report=self.editing_text):
            self.notify("保存失败，已保留修改", "danger")
            return
        if timer is not None:
            action = "restart" if start_timer else "reset" if reset_timer else "configure"
            self.update_timers(self.widget, action, timer_settings)
        self.finish_edit(saved=True)

    def cancel_edit(self, _event=None):
        if self.dial_editor.sound_open or self.dial_editor.appearance:
            self.dial_editor.cancel_subpage()
        else:
            self.finish_edit()
        return "break"

    def finish_edit(self, *, saved=False):
        if not self.editing:
            return
        if self.notice_timer is not None:
            self.root.after_cancel(self.notice_timer)
            self.notice_timer = None
        self.close_menu()
        self.drag = None
        if not saved or not self.edit_moves_widget():
            self.position = self.edit_original_position
        self.editing = False
        self.wheel_remainder = 0
        self.edit_panel.pack_forget()
        self.dial_editor.close()
        if self.widget == "text":
            self.end_inline_text()
        if self.widget != primary(self.config):
            self.position = self.edit_root_position
            if self.config.get("position"):
                self.position = tuple(self.config["position"])
        self.setup_widget = None
        self.setup_layout = None
        self.content.pack(fill="both", expand=True)
        self.root.configure(bg=TEXT_KEY)
        self.root.attributes("-transparentcolor", TEXT_KEY)
        self.root.attributes("-alpha", self.config.get("opacity", 1.0))
        previous_theme = self.theme
        self.theme = get_theme(self.config.get("theme", DEFAULT_THEME))
        self.apply_palette(self.theme)
        if self.theme != previous_theme:
            self.blocks.apply_theme(self.theme)
        self.content.font.configure(weight="normal", slant="roman")
        self.content.prepare_text(self.config["font_family"], self.config["text_color"],
                                  self.config["text_effect"], animate=not self.reduce_motion)
        self.content.set_scale(self.widget_scale, reflow=False)
        if self.position is not None:
            self.fit_monitor(*self.position, repaint=True)
        else:
            self.width = min(self.preferred_width(), self.monitor_width)
            self.refresh_note(force=True)
        win_api.make_overlay(self.root, activate=False, topmost=self.topmost)
        if not visible(self.config, self.widget):
            self.root.withdraw()
        self.desktop.sync(refresh=True)
        self.blocks.refresh_manager()
        if self.restore_hidden and not saved and not self.hidden:
            self.toggle_hidden()
        self.restore_hidden = False

    def toggle_menu(self, event=None, *, position=None, choose_widget=False, tray=False):
        if self.menu:
            self.close_menu()
            return
        if choose_widget:
            items = tuple(MenuItem(label, partial(self.change_widget, kind), visible(self.config, kind))
                          for kind, label in WIDGET_NAMES.items())
        else:
            items = self.context_menu_items(tray=tray)
        if position is None:
            position = ((event.x_root, event.y_root) if event else
                        (self.root.winfo_rootx() + 8, self.root.winfo_rooty() + 24))
        with_icons = not choose_widget
        self.show_menu(items, position, width=TRAY_MENU_WIDTH if with_icons else POPUP_WIDTH, tray=with_icons)

    def context_menu_items(self, *, tray):
        edit = MenuItem("编辑组件", self.begin_edit, icon="edit")
        pin = MenuItem("窗口置顶", self.toggle_pin, self.topmost, icon="pin")
        settings = MenuItem("设置…", self.open_settings, icon="settings")
        text_blocks = (MenuItem("新建文字块", self.blocks.add, icon="note"),
                       MenuItem("桌面组件…", self.blocks.open_manager, icon="app"))
        visibility = MenuItem("显示组件" if self.hidden else "隐藏组件", self.toggle_hidden,
                              icon="show" if self.hidden else "hide")
        quit_item = MenuItem("退出", self.quit, icon="exit")
        modes: tuple[MenuItem, ...] = ()
        if self.widget == "text" or tray and visible(self.config, "text"):
            modes = (
                MenuItem("固定便签", lambda: self.change_mode("fixed"), self.mode == "fixed", icon="note"),
                MenuItem("跟随应用", lambda: self.change_mode("application"), self.mode == "application", icon="app"),
            )
        items: tuple[MenuItem | MenuHeading | None, ...]
        if tray:
            pomodoro = MenuItem("番茄钟…", partial(self.begin_edit, pomodoro=True), icon="timer")
            self.update_tray_status()
            status = tuple(MenuHeading(WIDGET_NAMES[k], self.tray_status[k])
                           for k, timer in self.timers.items() if timer.started or timer.phase.endswith("break"))
            items = (MenuItem("停止铃声", self.stop_alarm, icon="silence"), None) if self.alarms.active else ()
            if self.session.error:
                items += (MenuHeading("计时进度异常", "请检查数据目录"), None)
            if status:
                items += (*status, None)
            items += (MenuHeading("组件", WIDGET_NAMES[self.widget]), pin, visibility, None, pomodoro, *text_blocks, None)
            if modes:
                items += (MenuHeading("显示方式"), *modes, None)
            return (*items, settings, None, quit_item)
        hide_this = MenuItem("隐藏此组件", partial(self.desktop.set_visible, self.widget, False), icon="hide")
        items = (edit, pin, hide_this, None, *text_blocks, None)
        if modes:
            items += (*modes, None)
        return (*items, settings, None, visibility, quit_item)

    def selected_layout(self, config, kind):
        spare = self.blocks.next_position() if multiple(config) and not visible(config, kind) else None
        return select_view(config, kind, origin=self.position, spare=spare)

    def change_widget(self, kind):
        if self.editing:
            self.show_overlay()
            self.notify("请先保存或取消编辑")
            return
        if not self.flush_zoom():
            return
        if kind == "text" and self.mode == "application":
            self.refresh_foreground()
        if kind == self.widget and visible(self.config, kind):
            self.show_overlay()
            self.reposition()
            return
        target = self.selected_layout(self.config, kind)
        was_hidden, position = self.hidden, self.position
        # Paint the selected view before a potentially slow disk flush. Other
        # windows are reconciled only after the new layout is committed.
        self.setup_widget = kind
        self.setup_layout = views(target)[kind]
        self.wheel_remainder = 0
        try:
            self.hidden = False
            if target.get("position"):
                self.position = tuple(target["position"])
            self.root.attributes("-alpha", target.get("opacity", 1.0))
            self.root.deiconify()
            self.root.update_idletasks()
            self.reposition()
            self.root.update_idletasks()
        finally:
            self.setup_widget = None
            self.setup_layout = None
        if not self.persist(target):
            self.position = position
            self.root.attributes("-alpha", self.config.get("opacity", 1.0))
            self.reposition()
            if was_hidden:
                self.toggle_hidden()
            elif not visible(self.config, self.widget):
                self.root.withdraw()
            return
        self.show_overlay()
        self.blocks.refresh_manager()

    def change_mode(self, mode):
        if self.editing:
            self.notify("请先保存或取消编辑")
        elif self.mode != mode and self.save_appearance(mode=mode):
            self.poll()
            if self.settings is not None:
                self.settings.update_format_hint()

    def open_settings(self, *, components=False):
        if self.editing:
            self.show_overlay()
            self.notify("请先保存或取消编辑")
            return
        self.close_menu()
        if self.settings and self.settings.winfo_exists():
            self.settings.lift()
            self.settings.focus_force()
        else:
            self.refresh_foreground()
            self.settings = SettingsWindow(self, APP_NAME)
            self.settings.present()
        if components:
            self.settings.show_components()

    def apply_theme(self):
        target = self.theme = get_theme(self.config.get("theme", DEFAULT_THEME))
        self.blocks.apply_theme(target)
        if self.settings and self.settings.winfo_exists():
            self.settings.apply_theme(target)
        if self.theme_timer is not None:
            self.root.after_cancel(self.theme_timer)
            self.theme_timer = None

        def settle():
            self.apply_palette(target)
            self.desktop.sync(refresh=True)
            effect = self.config["text_effect"]
            timer = self.widget in self.timers
            animated_ink = self.widget == "text" and effect in ("wave", "ascii", "tech", "glitch")
            if not self.editing and (timer or animated_ink):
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
        if not self.persist({**self.config, **changes}):
            return False
        if "theme" in changes:
            self.apply_theme()
        if "opacity" in changes and not self.editing:
            self.preview_opacity(self.config["opacity"])
        self.blocks.refresh_manager()
        return True

    def preview_opacity(self, opacity):
        self.root.attributes("-alpha", opacity)
        self.content.resume_effect()

    def quit(self):
        if self.editing:
            self.show_overlay()
            self.notify("请先保存或取消编辑")
            return
        block = next((item for item in self.blocks.windows.values() if item.editing), None)
        if block is not None:
            block.show_overlay()
            messagebox.showinfo("文字块正在编辑", "请点击「完成」保存，或按 Esc 取消编辑后再退出。", parent=block.root)
            return
        if self.settings and self.settings.winfo_exists():
            self.settings.close()
            if self.settings is not None:
                return
        if not self.flush_zoom():
            return
        self.update_timers()
        saved = self.session.save(self.timer_service.checkpoint(closing=True))
        if not saved and not messagebox.askyesno("计时进度未保存", f"{self.session.error}\n仍要退出吗？",
                                                default="no", parent=self.root):
            return
        # Each committed edit is already durable. Closing a read-only note
        # must not rewrite an externally edited file or fail on a full disk.
        self.root.update_idletasks()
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
            application.startup_timer = root.after_idle(application.begin_edit)
        elif "--settings" in sys.argv:
            application.startup_timer = root.after(200, application.open_settings)
        root.mainloop()
    finally:
        if mutex:
            win_api.kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()
