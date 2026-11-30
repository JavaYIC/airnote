"""Windows desktop note and application-aware prompt."""
import copy
import os
from pathlib import Path
import sys
from time import monotonic
import tkinter as tk
from tkinter import messagebox, ttk

from model import load_config, profile_key, resolve, save_config
from overlay import GAP, TEXT_KEY, WIDTH, HintList, rounded
from settings import SettingsWindow, configure_styles
from themes import (DEFAULT_THEME, FONT_BODY, FONT_SMALL, MOTION_MS, POPUP_MS,
                    RADIUS_POPUP, SPACE, get_theme, interpolate_theme)
import win_api

APP_NAME = "AirNote"
# Keep the original data folder so existing notes and settings load in AirNote.
CONFIG_PATH = Path(os.environ.get("APPDATA", str(Path.home()))) / "DeskHint" / "config.json"
ICON = Path(__file__).resolve().parent / "assets" / "combo-styles" / "02-frosted-acrylic-app.ico"
EDITOR_CHROME = 80
POPUP_WIDTH = 214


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

        self.current = None
        self.last_render = None
        self.settings = None
        self.tray = None
        self.hidden = self.editing = False
        self.menu = None
        self.menu_timer = self.theme_timer = self.notice_timer = None
        self.drag = None
        self.editor_anchor = None
        self.position = self.config.get("position")
        self.width = WIDTH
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
        self.content.bind("<ButtonPress-1>", self.drag_start)
        self.content.bind("<B1-Motion>", self.drag_move)
        self.content.bind("<ButtonRelease-1>", self.drag_end)
        self.content.bind("<Double-Button-1>", lambda _event: self.begin_edit() or "break")
        self.content.bind("<Button-3>", self.toggle_menu)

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

        self.footer = tk.Frame(self.edit_panel, bd=0)
        self.footer.pack(fill="x", side="bottom", pady=(8, 0))
        self.status = tk.Label(self.footer, font=FONT_SMALL, anchor="w", padx=0, bd=0)
        self.status.pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(self.footer, text="保存", width=5, style="Note.Primary.TButton",
                   command=self.save_edit).pack(side="right")
        ttk.Button(self.footer, text="取消", width=5, style="Note.TButton",
                   command=self.finish_edit).pack(side="right", padx=(0, SPACE[0]))
        self.editor = tk.Text(self.edit_panel, wrap="word", undo=True, autoseparators=True,
                              font=FONT_BODY, padx=12, pady=8, borderwidth=0, highlightthickness=1,
                              spacing2=3, insertwidth=2, exportselection=False)
        self.editor.pack(fill="both", expand=True)
        self.editor.bind("<Control-Return>", lambda _event: self.save_edit() or "break")
        self.editor.bind("<Escape>", lambda _event: self.finish_edit() or "break")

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
        self.root.configure(bg=theme["bg"] if self.editing else TEXT_KEY)
        for widget in (self.edit_panel, self.header, self.footer):
            widget.configure(bg=theme["toolbar"])
        self.heading.configure(bg=theme["toolbar"], fg=theme["text"])
        self.scope.configure(bg=theme["toolbar"], fg=theme["muted"])
        self.status.configure(bg=theme["toolbar"], fg=theme[self.status_role])
        self.editor.configure(bg=theme["input"], fg=theme["text"], insertbackground=theme["text"],
                              selectbackground=theme["selected"], selectforeground=theme["selection_text"],
                              highlightbackground=theme["input_border"], highlightcolor=theme["focus"])
        self.content.set_theme(theme)

    def on_map(self, event):
        if event.widget == self.root:
            self.root.after_idle(self.reposition)

    def reposition(self):
        if not self.root.winfo_ismapped():
            return
        if self.position is None:
            left, top, right, _ = win_api.work_area()
            self.position = (max(left, right - WIDTH - 36), top + 72)
        if self.editing and self.editor_anchor is not None:
            self.resize_overlay()
        else:
            self.fit_monitor(*self.position, repaint=True)
        win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost or self.editing)

    def fit_monitor(self, x, y, *, repaint=False):
        left, top, right, bottom = win_api.work_area(point=(x, y))
        width = min(WIDTH, max(254, right - left - 16))
        max_content = max(102, min(520, bottom - top - EDITOR_CHROME - 20))
        if (width, max_content) != (self.width, self.max_content) or repaint:
            self.width, self.max_content = width, max_content
            if self.editing:
                self.resize_overlay()
            else:
                scroll = self.content.yview()[0]
                self.refresh_note(force=True)
                self.content.yview_moveto(scroll)
        else:
            self.resize_overlay()
        self.position = win_api.clamp_window(self.root, x, y, self.width, self.overlay_height(), margin=4)
        win_api.place_window(self.root, *self.position)

    def overlay_height(self):
        if self.editing:
            return min(self.max_content, max(158, self.content_height)) + EDITOR_CHROME
        return self.content_height

    def resize_overlay(self):
        height = self.overlay_height()
        self.root.geometry(f"{self.width}x{height}")
        if not self.root.winfo_ismapped():
            return
        if self.editing and self.editor_anchor is not None:
            left, top, right, bottom = win_api.work_area(point=self.editor_anchor)
            x = max(left, (left + right - self.width) // 2)
            y = max(top, (top + bottom - height) // 2)
            win_api.place_window(self.root, x, y)
        elif self.position is not None:
            self.position = win_api.clamp_window(self.root, *self.position, self.width, height, margin=4)
            win_api.place_window(self.root, *self.position)

    def drag_start(self, event):
        self.close_menu()
        x, y = win_api.window_position(self.root)
        self.drag = (event.x_root - x, event.y_root - y, x, y)

    def drag_move(self, event):
        if self.drag:
            x, y = event.x_root - self.drag[0], event.y_root - self.drag[1]
            win_api.place_window(self.root, x, y)

    def drag_end(self, _event):
        if self.drag is None:
            return
        x, y = win_api.window_position(self.root)
        moved = (x, y) != self.drag[2:]
        self.drag = None
        if moved:
            self.editor_anchor = None
            self.fit_monitor(x, y)
            self.save_appearance(position=list(self.position))

    def toggle_pin(self):
        if self.save_appearance(topmost=not self.topmost):
            win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost)

    def toggle_hidden(self):
        self.close_menu()
        if self.hidden:
            self.show_overlay()
        else:
            self.hidden = True
            self.root.withdraw()

    def show_overlay(self):
        self.hidden = False
        self.root.deiconify()
        self.root.update_idletasks()
        win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost or self.editing)
        if self.editing:
            self.editor.focus_force()

    def open_from_tray(self):
        self.editor_anchor = self.root.winfo_pointerxy()
        self.begin_edit()
        if self.editing:
            self.resize_overlay()
        else:
            self.editor_anchor = None

    def open_tray_menu(self, x, y):
        self.toggle_menu(position=(x, y))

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

    def refresh_note(self, *, force=False):
        if self.editing and not force:
            return
        current = self.current or {}
        fixed = self.mode == "fixed"
        name, text, bound = (("桌面便签", self.config["fallback"], False) if fixed else
                             resolve(self.config, current.get("process", ""), current.get("path", "")))
        rendered = (self.mode, name, text, bound)
        if not force and rendered == self.last_render:
            return
        self.last_render = rendered
        self.name, self.display_text = name, text
        self.scope.configure(text=(name[:12] + "…" if len(name) > 12 else name) if not fixed else "")
        self.content.set_view(self.width, self.max_content)
        self.content_height = self.content.render(text, plain=fixed)
        self.resize_overlay()
        if self.notice_timer is None and not self.editing:
            self.default_status()

    def default_status(self):
        self.notice_timer = None
        label = "Ctrl + Enter 保存"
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
        self.editing = True
        self.content.pack_forget()
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", self.display_text)
        self.editor.edit_reset()
        self.editor.mark_set("insert", "end-1c")
        self.edit_panel.pack(fill="both", expand=True)
        self.root.configure(bg=self.visual_theme["bg"])
        self.root.attributes("-transparentcolor", "")
        self.root.attributes("-alpha", 1.0)
        if self.notice_timer is not None:
            self.root.after_cancel(self.notice_timer)
        self.default_status()
        self.resize_overlay()
        self.show_overlay()

    def save_edit(self):
        if not self.editing:
            return
        previous = self.config
        self.config = copy.deepcopy(previous)
        text = self.editor.get("1.0", "end-1c")
        if self.edit_target:
            self.config["profiles"][self.edit_target]["text"] = text
        else:
            self.config["fallback"] = text
        if not self.persist(report=False):
            self.config = previous
            self.notify("保存失败，文字仍在编辑框", "danger")
            return
        self.finish_edit()

    def finish_edit(self):
        if not self.editing:
            return
        if self.notice_timer is not None:
            self.root.after_cancel(self.notice_timer)
            self.notice_timer = None
        self.editing = False
        self.editor_anchor = None
        self.edit_panel.pack_forget()
        self.content.pack(fill="both", expand=True)
        self.root.configure(bg=TEXT_KEY)
        self.root.attributes("-transparentcolor", TEXT_KEY)
        self.root.attributes("-alpha", self.config.get("opacity", 1.0))
        self.refresh_note(force=True)
        win_api.make_overlay(self.root, activate=False, topmost=self.topmost)

    def toggle_menu(self, event=None, *, position=None):
        if self.menu:
            self.close_menu()
            return
        theme = self.visual_theme
        menu = self.menu = tk.Toplevel(self.root)
        menu.withdraw()
        menu.overrideredirect(True)
        menu.attributes("-topmost", True)
        menu.attributes("-transparentcolor", GAP)
        menu_canvas = tk.Canvas(menu, bg=GAP, bd=0, highlightthickness=0)
        menu_canvas.pack(fill="both", expand=True)
        panel = tk.Frame(menu_canvas, bg=theme["surface"], bd=0)
        panel.place(x=8, y=8, relwidth=1, width=-16)
        items = (
            ("编辑文字", self.begin_edit, False),
            ("窗口置顶", self.toggle_pin, self.topmost),
            None,
            ("固定便签", lambda: self.change_mode("fixed"), self.mode == "fixed"),
            ("跟随应用", lambda: self.change_mode("application"), self.mode == "application"),
            None,
            ("改用深色文字" if self.theme["mode"] == "dark" else "改用浅色文字", self.toggle_theme, False),
            ("设置…", self.open_settings, False),
            None,
            ("显示文字" if self.hidden else "隐藏文字", self.toggle_hidden, False),
            ("退出", self.quit, False),
        )

        def execute(command):
            self.close_menu()
            command()

        rows = []
        for item in items:
            if item is None:
                tk.Frame(panel, bg=theme["border"], height=1).pack(fill="x", padx=6, pady=4)
                continue
            title, command, selected = item
            base = theme["chip"] if selected else theme["surface"]
            ink = theme["accent_ink"] if selected else theme["text"]
            button = tk.Button(panel, text=("✓   " if selected else "     ") + title,
                               anchor="w", padx=8, pady=6, bd=0, font=FONT_BODY, cursor="hand2",
                               bg=base, fg=ink, activebackground=theme["pressed"],
                               activeforeground=ink, highlightthickness=1,
                               highlightbackground=base, highlightcolor=theme["focus"],
                               command=lambda action=command: execute(action))
            button.pack(fill="x")
            button.bind("<Enter>", lambda _event, widget=button: widget.configure(bg=theme["hover"]))
            button.bind("<Leave>", lambda _event, widget=button, bg=base: widget.configure(bg=bg))
            button.bind("<Return>", lambda _event, widget=button: widget.invoke())
            rows.append(button)

        def navigate(step):
            focused = menu.focus_get()
            index = rows.index(focused) if focused in rows else (-1 if step > 0 else 0)
            rows[(index + step) % len(rows)].focus_set()
            return "break"

        def close_unfocused():
            if self.menu is menu and menu.focus_displayof() not in (menu, *rows):
                self.close_menu()

        menu.bind("<Escape>", lambda _event: self.close_menu())
        menu.bind("<Down>", lambda _event: navigate(1))
        menu.bind("<Up>", lambda _event: navigate(-1))
        menu.bind("<FocusOut>", lambda _event: self.root.after_idle(close_unfocused))
        menu.update_idletasks()
        height = panel.winfo_reqheight() + 16
        menu.geometry(f"{POPUP_WIDTH}x{height}")
        rounded(menu_canvas, 0, 0, POPUP_WIDTH - 1, height - 1, RADIUS_POPUP,
                fill=theme["surface"], outline=theme["border"])
        if position is None:
            position = ((event.x_root, event.y_root) if event else
                        (self.root.winfo_rootx() + 8, self.root.winfo_rooty() + 24))
        x, anchor_y = position
        left, top, right, bottom = win_api.work_area(point=position)
        y = anchor_y + 6 if anchor_y + 6 + height <= bottom else anchor_y - height - 6
        x = max(left + 4, min(x, right - POPUP_WIDTH - 4))
        y = max(top + 4, min(y, bottom - height - 4))
        if not self.reduce_motion:
            menu.attributes("-alpha", .32)
        menu.deiconify()
        menu.update_idletasks()
        win_api.place_window(menu, x, y)
        win_api.make_overlay(menu, activate=True)
        menu.focus_force()
        if not self.reduce_motion:
            start = monotonic()

            def animate():
                self.menu_timer = None
                if self.menu is menu:
                    fraction = min(1, (monotonic() - start) * 1000 / POPUP_MS)
                    menu.attributes("-alpha", 1 - .68 * (1 - fraction) ** 3)
                    if fraction < 1:
                        self.menu_timer = self.root.after(16, animate)

            animate()

    def close_menu(self):
        if self.menu_timer is not None:
            self.root.after_cancel(self.menu_timer)
            self.menu_timer = None
        if self.menu:
            menu, self.menu = self.menu, None
            menu.destroy()
            if self.editing:
                self.editor.focus_force()

    def change_mode(self, mode):
        if self.editing:
            self.notify("请先保存或取消编辑")
        elif self.mode != mode and self.save_appearance(mode=mode):
            self.refresh_note()

    def toggle_theme(self):
        self.save_appearance(theme="paper" if self.theme["mode"] == "dark" else "slate")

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
        if self.reduce_motion or not self.root.winfo_ismapped():
            self.apply_palette(target)
            return
        start = monotonic()
        origin = self.visual_theme

        def animate():
            self.theme_timer = None
            fraction = min(1, (monotonic() - start) * 1000 / MOTION_MS) if not self.hidden else 1
            self.apply_palette(interpolate_theme(origin, target, 1 - (1 - fraction) ** 3))
            if fraction < 1:
                self.theme_timer = self.root.after(16, animate)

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
            self.root.attributes("-alpha", self.config["opacity"])
        return True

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
