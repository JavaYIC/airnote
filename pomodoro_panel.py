"""Two-dial Pomodoro sheet. The desktop controller still owns saving and timing."""
import tkinter as tk
from functools import partial
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from overlay import GAP
from pomodoro_controls import SWATCHES, configure_dial_styles, icon
from pomodoro_dial import DIAL_SIZE, MinuteDial
from popup_shadow import PopupShadow
from themes import FONT_BODY, FONT_SMALL, POMODORO_STYLES, THEME_NAMES
from timers import MAX_FOCUS_ROUNDS, MAX_TIMER_SECONDS

WIDTH = 398
HEIGHT = 337
EXTRA = 44
RADIUS = 22


class StyleChoice(tk.Frame):
    """Two native radio choices with the same selection API as the theme picker."""

    def __init__(self, parent):
        super().__init__(parent, bd=0)
        self.names = tuple(POMODORO_STYLES.values())
        self.value = tk.StringVar(self, self.names[0])
        self.buttons = []
        for i, name in enumerate(self.names):
            button = ttk.Radiobutton(self, text=name, value=name, variable=self.value,
                                     style="Dial.TRadiobutton", takefocus=True,
                                     command=lambda: self.event_generate("<<ComboboxSelected>>"))
            button.place(x=70 * i, y=0, width=68, height=28)
            self.buttons.append(button)

    def current(self, index=None):
        if index is not None:
            self.value.set(self.names[index])
        return self.names.index(self.value.get())

    def get(self):
        return self.value.get()


class PomodoroPanel:
    """Display one native editing surface, with a reversible appearance subpage."""

    def __init__(self, host):
        self.host = host
        parent = host.edit_panel
        self.active = self.appearance = False
        self.palette: dict[str, str] = {}
        self.shadow = self.shadow_job = self.shadow_bounds = None
        self.shell = tk.Label(parent, bd=0, padx=0, pady=0, highlightthickness=0, bg=GAP)
        self.top = tk.Frame(parent, bd=0)
        self.title = tk.Label(self.top, bd=0, padx=0, font=(FONT_BODY[0], -16, "bold"), anchor="w")
        for w in (self.top, self.title, host.status):
            w.configure(cursor="fleur")
            w.bind("<ButtonPress-1>", host.drag_start)
            w.bind("<B1-Motion>", host.drag_move)
            w.bind("<ButtonRelease-1>", host.drag_end)
        self.look = self._tool("桌面外观", self.open_appearance)
        self.cancel = self._tool("取消", host.finish_edit)
        self.back = self._tool("返回", partial(self.leave_appearance, cancel=True))
        self.done = self._tool("完成", self.leave_appearance)
        self.dials = {}
        self.options = {}
        self._build_appearance()
        parent.bind("<Configure>", self._resized, add="+")
        parent.bind("<Unmap>", self._hide_shadow, add="+")
        parent.bind("<Map>", self._queue_shadow, add="+")
        host.root.bind("<Configure>", self._queue_shadow, add="+")
        host.root.bind("<Destroy>", self._destroy, add="+")
        host.root.bind("<Alt-a>", self._shortcut, add="+")
        host.root.bind("<Control-MouseWheel>", self._zoom, add="+")

    def _tool(self, name, action):
        return ttk.Button(self.top, style="DialTool.TButton", text=name, command=action,
                          cursor="hand2", takefocus=True)

    def _build_appearance(self):
        h = self.host
        tools = h.edit_tools
        self.preview_base = tk.Label(tools, bd=0, padx=0, pady=0, highlightthickness=0)
        self.style_choices = StyleChoice(tools)
        self.headings = [tk.Label(tools, text=name, font=(FONT_BODY[0], -13), bd=0, padx=0, anchor="w")
                         for name in ("样式", "主题", "大小")]
        self.theme_label = tk.Label(tools, bd=0, padx=0, font=FONT_SMALL, anchor="w", textvariable=h.theme_name)
        self.colors = {}
        for key in SWATCHES:
            self.colors[key] = ttk.Radiobutton(
                tools, text=THEME_NAMES[key], value=THEME_NAMES[key], variable=h.theme_name,
                style=f"Dial.{key}.TRadiobutton", command=h.preview_edit_style, cursor="hand2", takefocus=True)

    def prepare(self, values):
        h = self.host
        self.active = True
        self.appearance = False
        self.shell_key = None
        for parent in (h.edit_panel, h.edit_tools, h.footer):
            for child in parent.pack_slaves():
                child.pack_forget()
        h.edit_panel.configure(padx=0, pady=0)
        h.timer_start.configure(style="DialMain.TButton", compound="left", cursor="hand2")
        h.timer_save.configure(style="DialAlt.TButton", cursor="hand2")
        h.timer_reset.configure(style="DialAlt.TButton", cursor="hand2")
        h.scale_slider.configure(style="Dial.Horizontal.TScale")
        h.timer_preview.configure(anchor="center")
        h.pomodoro_picker.current(h.pomodoro_styles.index(h.pomodoro_style))
        timer = h.timers["pomodoro"]
        h.auto_start_break.set(timer.auto_start_break)
        h.long_break_enabled.set(timer.long_break_enabled)
        self.expanded = timer.long_break_enabled
        body = h.timer_panel
        for key, title, role in (("focus_seconds", "专注", "amber"), ("short_break_seconds", "休息", "mint")):
            dial = MinuteDial(body, title, role, self._entry, key, values[key] // 60)
            self.dials[key] = dial
            for widget in (dial, dial.entry):
                widget.bind("<Control-MouseWheel>", h.zoom_with_wheel)
        self.options = {}
        for name, label, variable in (("专注结束后自动开始休息", "自动休息", h.auto_start_break),
                                      ("启用长休", "长休", h.long_break_enabled)):
            button = ttk.Checkbutton(body, text=name, variable=variable, style="Switch.TCheckbutton",
                                     command=h.update_timer_preview, cursor="hand2", takefocus=True)
            caption = tk.Label(body, text=label, font=(FONT_BODY[0], -13), anchor="w", bd=0, padx=0, cursor="hand2")
            caption.bind("<ButtonRelease-1>", partial(self._toggle, button))
            self.options[name] = (caption, button)
        self.separator = tk.Frame(body, bd=0)
        self.rule = tk.Frame(body, bd=0)
        self.rule_labels = []
        for i, label in enumerate(("每", "轮长休", "分钟")):
            item = tk.Label(self.rule, text=label, bd=0, font=FONT_SMALL, padx=0)
            item.grid(row=0, column=2 * i, padx=6)
            self.rule_labels.append(item)
        for i, key in enumerate(("long_break_every", "long_break_seconds")):
            n = values[key] if i == 0 else values[key] // 60
            limit = MAX_FOCUS_ROUNDS if i == 0 else MAX_TIMER_SECONDS // 60
            field = h.timer_entry(self.rule, key, n, maximum=limit)
            field.configure(justify="center", width=4 if i == 0 else 6)
            field.bind("<Control-MouseWheel>", h.zoom_with_wheel)
            field.grid(row=0, column=i * 2 + 1, padx=4)
        h.timer_first_field = h.timer_entries["focus_seconds"]

    @staticmethod
    def _toggle(button, _event):
        button.invoke()

    def _zoom(self, event):
        if self.active:
            return self.host.zoom_with_wheel(event)

    @property
    def dragging(self):
        return any(dial.drag_limit is not None for dial in self.dials.values())

    def _entry(self, parent, field, minutes):
        h = self.host
        return h.timer_entry(parent, field, minutes), h.timer_fields[field]

    def update_fields(self):
        h = self.host
        expanded = h.long_break_enabled.get()
        for key in ("long_break_every", "long_break_seconds"):
            h.timer_entries[key].state(["!disabled"] if expanded else ["disabled"])
        for dial in self.dials.values():
            dial.redraw()
        if expanded != self.expanded:
            self.expanded = expanded
            self.layout()
            h.resize_overlay()

    @property
    def height(self):
        if self.appearance:
            return 327
        return HEIGHT + (EXTRA if self.expanded else 0)

    def _shortcut(self, _event):
        if self.active and not self.appearance:
            self.open_appearance()
            return "break"

    def open_appearance(self):
        h = self.host
        if self.appearance or not self.active:
            return
        self.before = h.style_picker.current(), h.pomodoro_picker.current(), h.edit_scale.get()
        self.appearance = True
        self.layout()
        h.resize_overlay()
        self.back.focus_set()

    def leave_appearance(self, *, cancel=False):
        h = self.host
        if not self.appearance:
            return
        if cancel:
            theme, face, scale = self.before
            h.style_picker.current(theme)
            h.pomodoro_picker.current(face)
            h.edit_scale.set(scale)
            h.preview_edit_size()
            h.preview_edit_style()
        self.appearance = False
        self.layout()
        h.resize_overlay()
        self.look.focus_set()

    def apply_palette(self, t, png):
        h = self.host
        self.palette = t
        configure_dial_styles(h.root, t, png)
        h.root.configure(bg=GAP)
        h.edit_panel.configure(bg=GAP)
        for frame in (self.top, self.rule, self.style_choices):
            frame.configure(bg=t["bg"])
        for label in [self.title, *self.headings, *self.rule_labels, *(x[0] for x in self.options.values())]:
            label.configure(bg=t["bg"], fg=t["text"])
        self.theme_label.configure(bg=t["bg"], fg=t["muted"])
        self.separator.configure(bg=t["border"])
        self.preview_base.configure(bg=t["bg"])
        h.timer_preview.configure(bg=t["inset"])
        for dial in self.dials.values():
            dial.set_palette(t)
        self.icons = []
        for button, glyph, size in ((self.look, "\ue790", 17), (self.cancel, "\ue8bb", 12),
                                    (self.back, "\ue76b", 14)):
            image = icon(h.root, glyph, t["muted"], size)
            self.icons.append(image)
            button.configure(image=image, compound="image")
        play = icon(h.root, "▶", t["primary_ink"], 12, "Segoe UI Symbol")
        self.icons.append(play)
        h.timer_start.configure(image=play)
        self.layout()

    def _surface(self, width):
        t = self.palette
        key = (width, self.height, t["bg"], t["mode"])
        if self.shell_key == key:
            return
        self.shell_key = key
        shape = Image.new("RGB", (width, self.height), GAP)
        ImageDraw.Draw(shape).rounded_rectangle((0, 0, width - 1, self.height - 1), RADIUS,
                                                fill=t["bg"], outline=t["border"])
        self.shell_photo = ImageTk.PhotoImage(shape, master=self.shell)
        self.shell.configure(image=self.shell_photo)
        self.shell.place(x=0, y=0, width=width, height=self.height)
        self.shell.lower()
        self._queue_shadow()

    def layout(self):
        if not self.active or not self.palette:
            return
        h = self.host
        width = h.overlay_width()
        margin = max(6, min(20, (width - 348) // 2))
        inner = width - margin * 2
        self._surface(width)
        self.top.place(x=margin+1, y=15, width=inner+4, height=30)
        if self.appearance:
            h.timer_panel.place_forget()
            h.status.place_forget()
            h.footer.place_forget()
            self.look.place_forget()
            self.cancel.place_forget()
            self.back.place(x=0, y=1, width=28, height=28)
            self.title.configure(text="桌面外观")
            self.title.place(x=34, y=0, width=120, height=30)
            self.done.place(relx=1, anchor="ne", width=49, height=28)
            self._show_appearance(margin+1, inner-2)
            return
        self.back.place_forget()
        self.done.place_forget()
        h.edit_tools.place_forget()
        self.title.configure(text="番茄钟")
        self.title.place(x=0, y=0, width=56, height=30)
        self.look.place(relx=1, x=-35, y=1, width=28, height=28, anchor="ne")
        self.cancel.place(relx=1, y=1, width=28, height=28, anchor="ne")
        h.status.place(x=margin+61, y=15, width=inner-128, height=30)
        h.status.lift()
        h.timer_panel.place(x=margin, y=58, width=inner, height=self.height-126)
        for index, dial in enumerate(self.dials.values()):
            x = 0 if not index else inner - DIAL_SIZE
            dial.place(x=x, y=0, width=DIAL_SIZE, height=DIAL_SIZE)
        for index, (label, button) in enumerate(self.options.values()):
            x = 8 if not index else inner // 2 + 23
            end = inner // 2 - 22 if not index else inner - 8
            label.place(x=x, y=173, width=end-x-41, height=32)
            button.place(x=end-37, y=176, width=41, height=27)
        self.separator.place(x=inner//2, y=181, width=1, height=17)
        if self.expanded:
            self.rule.place(relx=.5, y=214, anchor="n")
        else:
            self.rule.place_forget()
        h.footer.place(x=margin+1, y=self.height-57, width=inner-2, height=38)
        self.layout_buttons()

    def layout_buttons(self):
        h = self.host
        h.timer_save.place(x=0, y=0, height=38, width=83)
        if h.timers["pomodoro"].started:
            h.timer_reset.place(x=93, y=0, height=38, width=106)
            x = 209
        else:
            h.timer_reset.place_forget()
            x = 93
        h.timer_start.place(x=x, y=0, height=38, relwidth=1, width=-x)

    def _show_appearance(self, x, width):
        h = self.host
        tools = h.edit_tools
        tools.place(x=x, y=51, width=width, height=268)
        base = Image.new("RGB", (width, 108), self.palette["bg"])
        ImageDraw.Draw(base).rounded_rectangle((0, 0, width - 1, 107), 12, fill=self.palette["inset"])
        self.base_photo = ImageTk.PhotoImage(base, master=tools)
        self.preview_base.configure(image=self.base_photo)
        self.preview_base.place(x=0, y=9, width=width, height=108)
        self.preview_base.lower()
        h.timer_preview.place(x=13, y=11, width=width-26, height=104)
        for i, label in enumerate(self.headings):
            label.place(x=0, y=133+43*i, width=44, height=30)
        self.style_choices.place(relx=1, y=134, width=138, height=28, anchor="ne")
        self.theme_label.place(x=56, y=176, width=65, height=30)
        for i, button in enumerate(self.colors.values()):
            button.place(relx=1, x=-31*(5-i), y=178, width=26, height=26, anchor="ne")
        h.scale_slider.place(x=56, y=221, width=width-116, height=28)
        h.size_label.place(relx=1, y=220, width=52, height=30, anchor="ne")
        h.preview_edit_size()

    def _resized(self, event):
        if self.active and self.shell_key and event.width != self.shell_key[0]:
            self.layout()

    def _queue_shadow(self, event=None):
        if event is not None and event.widget not in (self.host.root, self.host.edit_panel):
            return
        if self.active and self.shadow_job is None:
            self.shadow_job = self.host.root.after_idle(self._align_shadow)

    def _align_shadow(self):
        self.shadow_job = None
        panel = self.host.edit_panel
        if not self.active or not panel.winfo_ismapped():
            return
        x, y = panel.winfo_rootx(), panel.winfo_rooty()
        bounds = panel.winfo_width(), panel.winfo_height(), self.palette["mode"] == "dark"
        if bounds != self.shadow_bounds:
            self._hide_shadow()
            self.shadow = PopupShadow(panel, x, y, bounds[0], bounds[1], RADIUS, dark=bounds[2])
            self.shadow_bounds = bounds
        elif self.shadow:
            self.shadow.move(x, y)

    def _hide_shadow(self, _event=None):
        if self.shadow_job is not None:
            self.host.root.after_cancel(self.shadow_job)
            self.shadow_job = None
        if self.shadow:
            self.shadow.close()
            self.shadow = self.shadow_bounds = None

    def _destroy(self, event):
        if event.widget == self.host.root:
            self._hide_shadow()

    def close(self):
        if not self.active:
            return
        self.active = self.appearance = False
        self._hide_shadow()
        h = self.host
        for parent in (h.edit_panel, h.edit_tools, h.footer):
            for child in parent.place_slaves():
                child.place_forget()
        self.dials.clear()
        self.options.clear()
        self.palette = {}
        self.shell_key = None
        h.timer_start.configure(image="", compound="none", style="Primary.Timer.TButton")
        h.timer_save.configure(style="Primary.Timer.TButton")
        h.timer_reset.configure(style="Timer.TButton")
        h.scale_slider.configure(style="Timer.Horizontal.TScale")
        h.timer_preview.configure(anchor="w")
        h.pack_countdown()
