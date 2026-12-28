"""Window lifetime and actions for built-in desktop components."""
import tkinter as tk
from functools import partial
from tkinter import messagebox

import win_api
from branding import APP_NAME
from desktop_layout import (
    WIDGET_NAMES,
    Builtin,
    add_view,
    primary,
    remove_view,
    update_view,
    views,
)
from desktop_view import TIMER_WIDTH, maintain_clock, refresh_view
from inline_editor import MenuHeading, MenuItem
from overlay import TEXT_KEY, WIDTH, HintList
from timer_ink import light_background
from wheel_zoom import next_scale


class Companion:
    """Only the presentation is per window. The app owns the editor, clocks and alarms."""

    def __init__(self, desktop, kind, record):
        self.desktop, self.owner, self.widget = desktop, desktop.owner, kind
        self.key = Builtin(kind)
        self.root = tk.Toplevel(self.owner.root)
        self.root.withdraw()
        self.root.title(f"{APP_NAME} {WIDGET_NAMES[kind]}")
        self.root.overrideredirect(True)
        self.root.configure(bg=TEXT_KEY)
        self.root.attributes("-transparentcolor", TEXT_KEY)
        self.content = HintList(self.root, self.owner.theme, transparent=True,
                                frame_budget=self.owner.content.frame_budget)
        self.content.pack(fill="both", expand=True)
        self.content.set_gear(lambda _event: self.begin_edit(), self.drop_gear)
        self.content.bind("<ButtonRelease-1>", self.activate, add="+")
        self.content.bind("<Button-3>", lambda event: desktop.menu(kind, event))
        self.content.bind("<Control-MouseWheel>", self.zoom_with_wheel)
        self.root.protocol("WM_DELETE_WINDOW", lambda: desktop.set_visible(kind, False))
        previous = self.owner.edit_root_position if kind == primary(self.owner.config) else None
        self.position = tuple(record["position"] or previous or self.owner.blocks.next_position())
        self.hidden = True
        self.wheel_remainder = 0
        self.next_background_check = 0.
        self.last_render = None
        self.content_height = 1
        self.record = record
        self.apply(record)

    @property
    def topmost(self):
        return self.record["topmost"]

    @property
    def widget_scale(self):
        return self.owner.zoom.scale(self.key, self.record["widget_scale"])

    def overlay_width(self):
        return self.content.fitted_width

    def overlay_height(self):
        return self.content_height

    def apply(self, record):
        if record["position"] and record["position"] != self.record["position"]:
            self.position = tuple(record["position"])
        self.record = record
        self.root.attributes("-alpha", record["opacity"])
        self.content.set_theme(self.owner.theme)
        cfg = self.owner.config
        if self.widget == "text":
            self.content.prepare_text(cfg["font_family"], cfg["text_color"], cfg["text_effect"],
                                      animate=not self.owner.reduce_motion)
        self.fit_monitor(*self.position)
        if not self.hidden:
            win_api.make_overlay(self.root, topmost=self.topmost)

    def fit_monitor(self, x, y, *, scale=None, anchored=False):
        area = win_api.work_area(self.root) if anchored else win_api.work_area(point=(x, y))
        left, top, right, bottom = area
        scale = self.widget_scale if scale is None else scale
        preferred = WIDTH if self.widget == "text" else TIMER_WIDTH
        self.width = min(round(preferred * scale), max(200, right - left - 16))
        self.max_content = max(102, min(520, bottom - top - 136))
        scroll = self.content.yview()[0]
        self.content.set_scale(scale, reflow=False)
        refresh_view(self.owner, self, force=True, resize=False)
        self.content.yview_moveto(scroll)
        self.position = win_api.clamp_to_area(area, x, y, self.overlay_width(), self.content_height, margin=4)
        self.resize_overlay()

    def resize_overlay(self):
        width, height = self.overlay_width(), self.content_height
        self.root.geometry(f"{width}x{height}")
        if not self.hidden and not self.content.dragging_gear:
            x, y = self.position
            self.position = win_api.clamp_window(self.root, x, y, width, height, margin=4)
            win_api.place_window(self.root, *self.position)

    def show(self):
        if self.hidden:
            self.root.deiconify()
            self.root.update_idletasks()
            win_api.place_window(self.root, *self.position)
            win_api.make_overlay(self.root, topmost=self.topmost)
            self.hidden = False

    def hide(self):
        if not self.hidden:
            self.content.update_gear_at(None, None)
            self.hidden = True
            self.root.withdraw()

    def contains_pointer(self, x, y):
        if self.hidden or not self.root.winfo_ismapped():
            return False
        left, top = self.root.winfo_rootx(), self.root.winfo_rooty()
        return left <= x < left + self.root.winfo_width() and top <= y < top + self.root.winfo_height()

    def begin_edit(self):
        self.owner.begin_edit(kind=self.widget)

    def activate(self, _event):
        if not self.hidden and self.widget in self.owner.timers:
            self.owner.activate_timer(self.widget)

    def drop_gear(self, previous):
        self.fit_monitor(*win_api.window_position(self.root))
        if self.position != previous and not self.desktop.update(self.widget, position=list(self.position)):
            self.fit_monitor(*previous)

    def zoom_with_wheel(self, event):
        scale, self.wheel_remainder = next_scale(self.widget_scale, self.wheel_remainder, event.delta)
        if scale != self.widget_scale:
            self.owner.close_menu(restore_focus=False)
            previous = self.position
            self.fit_monitor(*previous, scale=scale, anchored=True)
            fitted = self.position if self.widget != "pomodoro" else None
            self.owner.zoom.queue(self.key, scale, previous, fitted)
        return "break"

    def poll(self, now):
        if not self.hidden:
            maintain_clock(self.owner, self, now, light_background)
            refresh_view(self.owner, self)


class DesktopWindows:
    """Apply confirmed layout changes and keep only the required windows alive."""

    def __init__(self, owner):
        self.owner = owner
        self.windows: dict[str, Companion] = {}

    def sync(self, *, refresh=False):
        h = self.owner
        slots = views(h.config)
        for kind in list(self.windows):
            if kind == h.widget or kind not in slots or not slots[kind]["visible"]:
                removed = self.windows.pop(kind)
                removed.hide()
                removed.root.destroy()
        if h.hidden:
            self.hide_all()
            return
        for kind, record in slots.items():
            if kind == h.widget or not record["visible"]:
                continue
            view = self.windows.get(kind)
            if view is None:
                view = self.windows[kind] = Companion(self, kind, record)
            elif refresh or view.record != record or view.hidden:
                view.apply(record)
            view.show()

    def hide_all(self):
        for view in self.windows.values():
            view.hide()

    def update_gears(self, x, y):
        for view in self.windows.values():
            if not view.hidden:
                view.content.update_gear_at(x, y)

    def poll(self, now):
        for view in self.windows.values():
            view.poll(now)

    def refresh(self, kind):
        view = self.windows.get(kind)
        if view is not None and not view.hidden:
            refresh_view(self.owner, view)

    def update(self, kind, **changes):
        h = self.owner
        if kind not in views(h.config):
            return False
        if not h.persist(update_view(h.config, kind, **changes)):
            return False
        if kind == h.widget and not h.editing:
            h.apply_primary()
        self.sync()
        h.blocks.refresh_manager()
        return True

    def set_visible(self, kind, show):
        h = self.owner
        if h.editing and h.widget == kind:
            h.notify("请先保存或取消编辑")
            return False
        slots = views(h.config)
        if kind not in slots:
            return False
        changes = {}
        if show and not slots[kind]["visible"]:
            # A first tray switch intentionally reused the former slot. When both
            # are requested together, don't place two hit surfaces on top of one another.
            spot = slots[kind]["position"]
            if any(other["visible"] and other["position"] == spot for other in slots.values()):
                changes["position"] = list(h.blocks.next_position())
        if not self.update(kind, visible=show, **changes):
            return False
        if show:
            h.show_overlay()
        return True

    def add(self, kind):
        h = self.owner
        if h.editing or not h.flush_zoom():
            return False
        if kind in views(h.config):
            return self.set_visible(kind, True)
        spot = h.blocks.next_position()
        if not h.persist(add_view(h.config, kind, spot)):
            return False
        if kind == h.widget:
            h.apply_primary()
        h.show_overlay()
        h.blocks.refresh_manager()
        return True

    def remove(self, kind):
        h = self.owner
        if h.editing or not h.flush_zoom() or kind not in views(h.config):
            return False
        detail = ("保留便签文字和应用绑定。" if kind == "text" else
                  "运行中的计时会暂停，保留进度和设置。")
        if not messagebox.askyesno("移除桌面组件", f"从桌面移除「{WIDGET_NAMES[kind]}」？\n{detail}可随时重新添加。",
                                   parent=h.settings or h.root, default="no"):
            return False
        removing_primary = kind == h.widget
        if not h.persist(remove_view(h.config, kind)):
            return False
        if kind in h.timers:
            h.update_timers(kind, "pause")
            if kind == "pomodoro":
                h.stop_alarm()
        if removing_primary:
            h.apply_primary()
        self.sync()
        h.blocks.refresh_manager()
        return True

    def menu(self, kind, event):
        h = self.owner
        if h.menu:
            h.close_menu()
            return "break"
        record = views(h.config)[kind]
        position = event.x_root, event.y_root
        items = (MenuHeading(WIDGET_NAMES[kind]),
                 MenuItem("编辑组件", partial(h.begin_edit, kind=kind), icon="edit"),
                 MenuItem("窗口置顶", partial(self.update, kind, topmost=not record["topmost"]),
                          record["topmost"], icon="pin"),
                 MenuItem("隐藏此组件", partial(self.set_visible, kind, False), icon="hide"),
                 None, MenuItem("桌面组件…", h.blocks.open_manager, icon="app"))
        h.show_menu(items, position, tray=True)
        return "break"
