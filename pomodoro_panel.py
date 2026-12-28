"""Pomodoro mixer. The desktop controller still owns saving and timing."""
import os
import tkinter as tk
from functools import partial
from tkinter import filedialog, ttk

from PIL import Image, ImageDraw, ImageTk

from overlay import GAP
from pomodoro_controls import (
    SWATCHES,
    configure_dial_styles,
    icon,
    indicator,
    mixer_header,
)
from pomodoro_dial import FADER_HEIGHT, MinuteFader
from popup_shadow import PopupShadow
from ringtone import local_mp3
from settings_controls import invoke_on_return, watch_write
from themes import FONT_BODY, FONT_SMALL, POMODORO_STYLES
from timers import MAX_FOCUS_ROUNDS, MAX_TIMER_SECONDS

WIDTH = 380
HEIGHT = 364
EXTRA = 44
RADIUS = 15
SOUND_HINT = "试听最多 10 秒。点击「完成」返回，再保存设置。"


class StyleChoice(tk.Frame):
    """A keyboard-navigable row with the same selection API as the theme picker."""

    CELL = 68
    GAP = 2

    def __init__(self, parent):
        self.names = tuple(POMODORO_STYLES.values())
        width = (self.CELL + self.GAP) * len(self.names) - self.GAP
        super().__init__(parent, bd=0, width=width, height=28)
        self.value = tk.StringVar(self, self.names[0])
        self.buttons = []
        for i, name in enumerate(self.names):
            button = ttk.Radiobutton(self, text=name, value=name, variable=self.value,
                                     style="Dial.TRadiobutton", takefocus=True, cursor="hand2",
                                     command=lambda: self.event_generate("<<ComboboxSelected>>"))
            button.place(x=(self.CELL + self.GAP) * i, y=0, width=self.CELL, height=28)
            button.bind("<Return>", invoke_on_return)
            for arrow, step in (("Left", -1), ("Right", 1)):
                button.bind(f"<{arrow}>", partial(self.step, i + step))
            self.buttons.append(button)

    def step(self, index, _event):
        target = self.buttons[index % len(self.buttons)]
        target.focus_set()
        target.invoke()
        return "break"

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
        self.active = self.appearance = self.sound_open = False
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
        self.back = self._tool("返回", self.cancel_subpage)
        self.done = self._tool("完成", self.leave_appearance)
        self.faders = {}
        self.body = tk.Frame(parent, bd=0)
        self.sound_path = ""
        self.sound_button = ttk.Button(self.body, text="铃声", style="Sound.TButton", command=self.open_sound,
                                       cursor="hand2", compound="left")
        self.sound_file = ttk.Button(self.body, style="File.TButton", command=self.open_sound,
                                     cursor="hand2", compound="right", takefocus=False)
        self.listen = ttk.Button(self.body, text="试听", command=self.preview_sound,
                                 style="Sound.TButton", cursor="hand2", compound="left")
        self._build_sound_page(parent)
        self.fields: dict[str, tk.StringVar] = {}
        self.entries: dict[str, ttk.Entry] = {}
        self.graphics_palette = None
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

    def _build_sound_page(self, parent):
        self.sound_page = page = tk.Frame(parent, bd=0)
        self.sound_name = tk.Label(page, font=FONT_BODY, bd=0, compound="top", pady=0)
        self.sound_hint = tk.Label(page, font=FONT_SMALL, anchor="w", justify="left", bd=0, text=SOUND_HINT)
        self.browse = ttk.Button(page, text="选 MP3", command=self.choose_sound, compound="left",
                                 style="DialAlt.TButton", cursor="hand2")
        self.sound_play = ttk.Button(page, text="试听", command=self.preview_sound, compound="left",
                                     style="DialAlt.TButton", cursor="hand2")
        self.reset_sound = ttk.Button(page, text="还原", command=partial(self.set_sound, ""),
                                      style="DialAlt.TButton", cursor="hand2")
        self.sound_done = ttk.Button(page, text="完成", command=self.leave_sound,
                                     style="DialMain.TButton", cursor="hand2")
        self.sound_cancel = ttk.Button(page, text="取消", command=partial(self.leave_sound, cancel=True),
                                       style="DialAlt.TButton", cursor="hand2")

    def open_sound(self):
        if not self.active or self.appearance or self.sound_open:
            return
        self.sound_before = self.sound_path
        self.sound_open = True
        self.reset_sound_hint()
        self.layout()
        self.host.resize_overlay()
        self.browse.focus_set()

    def leave_sound(self, *, cancel=False):
        if not self.sound_open:
            return
        if self.host.ringtone.preview:
            self.host.ringtone.stop()
        if cancel:
            self.sound_path = self.sound_before
        self.sound_open = False
        self.layout()
        self.host.resize_overlay()
        self.sound_button.focus_set()

    def cancel_subpage(self):
        if self.sound_open:
            self.leave_sound(cancel=True)
        else:
            self.leave_appearance(cancel=True)

    def reset_sound_hint(self):
        self.sound_hint.configure(text=SOUND_HINT, fg=self.palette["muted"])

    def choose_sound(self):
        if self.host.ringtone.preview:
            self.host.ringtone.stop()
            self.update_sound()
        path = filedialog.askopenfilename(parent=self.host.root, title="选择番茄钟到时铃声",
                                          filetypes=[("MP3 音频", "*.mp3")])
        if path:
            if not local_mp3(path):
                self.host.notify("请选择本地 MP3 文件", "danger")
                return
            self.set_sound(os.path.normpath(path))

    def set_sound(self, path):
        if self.host.ringtone.preview:
            self.host.ringtone.stop()
        self.sound_path = path
        if self.sound_open:
            self.reset_sound_hint()
        self.update_sound()

    def update_sound(self):
        name = os.path.basename(self.sound_path) or "系统提示音"

        def fit(font, limit):
            if int(self.body.tk.call("font", "measure", font, name)) <= limit:
                return name
            prefix, extension = os.path.splitext(name)
            prefix = prefix[:48]
            while prefix and int(self.body.tk.call("font", "measure", font, prefix + "…" + extension)) > limit:
                prefix = prefix[:-1]
            return prefix + "…" + extension

        width = min(WIDTH, self.host.overlay_width())
        self.sound_file.configure(text=fit(FONT_SMALL, max(40, width - 228)))
        self.sound_name.configure(text="\n" + fit(FONT_BODY, width - 68))
        for button in (self.listen, self.sound_play):
            button.configure(text="停止" if self.host.alarms.active else "试听")
        self.reset_sound.state(["!disabled" if self.sound_path else "disabled"])

    def preview_sound(self):
        player = self.host.ringtone
        if self.host.alarms.active:
            self.host.alarms.stop()
        elif self.sound_path:
            player.play(self.sound_path, preview=True)
        else:
            self.host.system_chime()
        self.update_sound()

    def _build_appearance(self):
        h = self.host
        tools = h.edit_tools
        self.preview_base = tk.Label(tools, bd=0, padx=0, pady=0, highlightthickness=0)
        self.style_choices = StyleChoice(tools)
        self.headings = [tk.Label(tools, text=name, font=(FONT_BODY[0], -13), bd=0, padx=0, anchor="w")
                         for name in ("样式", "配色", "大小")]
        self.color_label = tk.Label(tools, bd=0, padx=0, font=FONT_SMALL, anchor="w")
        self.color_id = tk.StringVar(tools, "auto")
        self.preview_color = None
        self.preview_width = 0
        self.preview_key = None
        self.classic_phase = tk.Label(tools, bd=0, padx=0, pady=0, font=FONT_SMALL)
        self.colors = {}
        for key, palette in SWATCHES.items():
            self.colors[key] = ttk.Radiobutton(
                tools, text=palette.name if palette else "自动", value=key, variable=self.color_id,
                style=f"Dial.{key}.TRadiobutton", command=self.show_color, cursor="hand2", takefocus=True)
            button = self.colors[key]
            button.bind("<Enter>", partial(self.show_color, key))
            button.bind("<Leave>", lambda e: self.show_color())
            for arrow, step in (("Left", -1), ("Right", 1)):
                button.bind(f"<{arrow}>", partial(self.step_color, key, step))

    def step_color(self, key, step, _event):
        keys = tuple(self.colors)
        target = self.colors[keys[(keys.index(key) + step) % len(keys)]]
        target.focus_set()
        target.invoke()
        return "break"

    def show_color(self, key=None, _event=None):
        if self.appearance:
            self.preview_color = key
            self.host.refresh_timer_preview()

    def preview_inks(self, phase, classic):
        key = self.preview_color or self.color_id.get()
        palette = SWATCHES[key]
        if not self.appearance:
            return palette
        t = self.palette
        bg = ("#20232B" if palette.light_ink else "#F7F6F3") if palette else t["inset"]
        self.color_label.configure(text=palette.name if palette else "自动")
        width = self.preview_width
        if self.preview_key != (width, bg, t["bg"]):
            base = Image.new("RGB", (width, 108), t["bg"])
            ImageDraw.Draw(base).rounded_rectangle((0, 0, width - 1, 107), 12, fill=bg)
            self.base_photo = ImageTk.PhotoImage(base, master=self.host.edit_tools)
            self.preview_base.configure(image=self.base_photo)
            self.preview_key = width, bg, t["bg"]
        preview = self.host.timer_preview
        preview.configure(bg=bg, fg=palette.primary if palette else self.host.theme["text"])
        if classic:
            label = "专注" if phase == "focus" else "长休" if phase == "long_break" else "休息"
            self.classic_phase.configure(bg=bg, text=f"番茄钟 · {label}",
                                         fg=palette.accent(phase) if palette else self.host.theme["accent_ink"])
            self.classic_phase.place(x=12, y=21, width=width-24, height=20)
        else:
            self.classic_phase.place_forget()
        preview.place(x=13, y=42 if classic else 11, width=width-26, height=64 if classic else 104)
        return palette

    def prepare(self, values):
        h = self.host
        self.build_controls(values)
        # Reuse the widgets, never an abandoned draft. Keep traces silent until
        # all four values and both switches have been restored together.
        for key, variable in self.fields.items():
            value = values[key] if key == "long_break_every" else values[key] // 60
            if variable.get() != str(value):
                variable.set(str(value))
            self.entries[key].selection_clear()
            self.entries[key].icursor("end")
        for fader in self.faders.values():
            fader.reset_input()
        h.timer_panel = self.body
        h.timer_fields.update(self.fields)
        h.timer_entries.update(self.entries)
        h.timer_first_field = self.entries["focus_seconds"]
        self.appearance = self.sound_open = False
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
        self.preview_color = None
        self.color_id.set(h.pomodoro_color)
        path = h.config.get("pomodoro_mp3")
        self.sound_path = path if local_mp3(path) else ""
        self.update_sound()
        timer = h.timers["pomodoro"]
        h.auto_start_break.set(timer.auto_start_break)
        h.long_break_enabled.set(timer.long_break_enabled)
        self.expanded = timer.long_break_enabled
        self.active = True

    def build_controls(self, values):
        if self.faders:
            return
        h = self.host
        body = self.body
        for key, title, role in (("focus_seconds", "专注", "focus_led"), ("short_break_seconds", "休息", "rest_led")):
            fader = MinuteFader(body, title, role, self._entry, key, values[key] // 60)
            self.faders[key] = fader
            for widget in (fader, fader.entry):
                widget.bind("<Control-MouseWheel>", h.zoom_with_wheel)
        for label, variable in (("自动休息", h.auto_start_break), ("长休", h.long_break_enabled)):
            button = ttk.Checkbutton(body, text=label, variable=variable, style="Mixer.TCheckbutton",
                                     compound="left", command=h.update_timer_preview, cursor="hand2", takefocus=True)
            button.bind("<Return>", invoke_on_return)
            self.options[label] = button
        self.rule = tk.Frame(body, bd=0)
        self.rule_labels = []
        for i, label in enumerate(("每", "轮长休", "分钟")):
            item = tk.Label(self.rule, text=label, bd=0, font=FONT_SMALL, padx=0)
            item.grid(row=0, column=2 * i, padx=6)
            self.rule_labels.append(item)
        for i, key in enumerate(("long_break_every", "long_break_seconds")):
            n = values[key] if i == 0 else values[key] // 60
            limit = MAX_FOCUS_ROUNDS if i == 0 else MAX_TIMER_SECONDS // 60
            field, _ = self._entry(self.rule, key, n, maximum=limit)
            field.configure(justify="center", width=4 if i == 0 else 6)
            field.bind("<Control-MouseWheel>", h.zoom_with_wheel)
            field.grid(row=0, column=i * 2 + 1, padx=4)

    def _zoom(self, event):
        if self.active:
            return self.host.zoom_with_wheel(event)

    @property
    def dragging(self):
        return any(fader.drag_limit is not None for fader in self.faders.values())

    def _entry(self, parent, field, minutes, *, maximum=None):
        h = self.host
        variable = self.fields[field] = tk.StringVar(master=h.root, value=str(minutes))
        entry: ttk.Entry
        if maximum is None:
            entry = ttk.Entry(parent, width=1, font=FONT_BODY, textvariable=variable)
        else:
            entry = ttk.Spinbox(parent, from_=1, to=maximum, increment=1, font=FONT_BODY,
                                style="Rule.TSpinbox", textvariable=variable)
        self.entries[field] = entry
        watch_write(entry, variable, lambda *_: self.active and h.update_timer_preview(field))
        entry.bind("<Return>", partial(invoke_on_return, button=h.timer_start))
        return entry, variable

    def update_fields(self):
        h = self.host
        expanded = h.long_break_enabled.get()
        for key in ("long_break_every", "long_break_seconds"):
            h.timer_entries[key].state(["!disabled"] if expanded else ["disabled"])
        for fader in self.faders.values():
            fader.redraw()
        if expanded != self.expanded:
            self.expanded = expanded
            self.layout()
            h.resize_overlay()

    @property
    def height(self):
        if self.appearance:
            return 327
        if self.sound_open:
            return HEIGHT
        return HEIGHT + (EXTRA if self.expanded else 0)

    def _shortcut(self, _event):
        if self.active and not self.appearance:
            self.open_appearance()
            return "break"

    def open_appearance(self):
        h = self.host
        if self.appearance or self.sound_open or not self.active:
            return
        if h.ringtone.preview:
            h.ringtone.stop()
            self.update_sound()
        self.before = self.color_id.get(), h.pomodoro_picker.current(), h.edit_scale.get()
        self.appearance = True
        self.layout()
        h.resize_overlay()
        self.back.focus_set()

    def leave_appearance(self, *, cancel=False):
        h = self.host
        if not self.appearance:
            return
        self.preview_color = None
        if cancel:
            color, face, scale = self.before
            self.color_id.set(color)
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
        for frame in (self.top, self.rule, self.style_choices, self.sound_page):
            frame.configure(bg=t["bg"])
        for label in [self.title, *self.headings, *self.rule_labels]:
            label.configure(bg=t["bg"], fg=t["text"])
        self.color_label.configure(bg=t["bg"], fg=t["muted"])
        self.sound_name.configure(bg=t["inset"], fg=t["text"])
        self.sound_hint.configure(bg=t["bg"], fg=t["muted"])
        self.preview_base.configure(bg=t["bg"])
        h.timer_preview.configure(bg=t["inset"])
        self.prepare_graphics(t)
        h.timer_start.configure(image=self.play_icon)
        self.layout()

    def prepare_graphics(self, t):
        if self.graphics_palette == t:
            return
        h = self.host
        for fader in self.faders.values():
            fader.set_palette(t)
        self.indicators = (indicator(h.root, t, False), indicator(h.root, t, True))
        for button in self.options.values():
            button.configure(image=(self.indicators[0], "selected", self.indicators[1]))
        self.mark, self.vents = mixer_header(h.root, t)
        self.icons = []
        for button, glyph, size in ((self.look, "\ue790", 17), (self.cancel, "\ue8bb", 12),
                                    (self.back, "\ue76b", 14)):
            image = icon(h.root, glyph, t["muted"], size)
            self.icons.append(image)
            button.configure(image=image, compound="image")
        for widget, glyph, size, color in (
                (self.sound_button, "\ue7f6", 16, "text"), (self.sound_file, "\ue76c", 11, "muted"),
                (self.listen, "\ue767", 15, "text"), (self.sound_play, "\ue767", 15, "text"),
                (self.browse, "\ue8b7", 15, "text"), (self.sound_name, "\ue8d6", 26, "focus")):
            image = icon(h.root, glyph, t[color], size)
            self.icons.append(image)
            widget.configure(image=image)
        self.play_icon = icon(h.root, "▶", t["primary_ink"], 13, "Segoe UI Symbol")
        self.graphics_palette = t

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
        margin = max(6, min(21, (width - 338) // 2))
        inner = width - margin * 2
        self._surface(width)
        self.top.place(x=margin, y=12, width=inner+6, height=30)
        self.sound_page.place_forget()
        if self.appearance or self.sound_open:
            h.timer_panel.place_forget()
            h.status.place_forget()
            h.footer.place_forget()
            self.look.place_forget()
            self.cancel.place_forget()
            self.back.place(x=0, y=1, width=28, height=28)
            self.title.configure(text="到时铃声" if self.sound_open else "桌面外观", image="")
            self.title.place(x=34, y=0, width=120, height=30)
            if self.sound_open:
                self.done.place_forget()
                self._show_sound(margin, inner)
                return
            self.done.place(relx=1, anchor="ne", width=49, height=28)
            self._show_appearance(margin+1, inner-2)
            return
        self.back.place_forget()
        self.done.place_forget()
        h.edit_tools.place_forget()
        self.title.configure(text="番茄钟", image=self.mark, compound="left", anchor="w")
        self.title.place(x=0, y=0, width=78, height=30)
        self.look.place(relx=1, x=-35, y=1, width=28, height=28, anchor="ne")
        self.cancel.place(relx=1, y=1, width=28, height=28, anchor="ne")
        h.status.place(x=margin+88, y=12, width=inner-148, height=30)
        h.status.lift()
        self.update_grille()
        h.timer_panel.place(x=margin, y=56, width=inner, height=self.height-126)
        for index, fader in enumerate(self.faders.values()):
            fader.set_width(inner)
            fader.place(x=0, y=index*(FADER_HEIGHT+4), width=inner, height=FADER_HEIGHT)
        half = (inner - 10) // 2
        for index, button in enumerate(self.options.values()):
            button.place(x=index*(inner-half), y=144, width=half, height=34)
        if self.expanded:
            self.rule.place(relx=.5, y=190, anchor="n")
        else:
            self.rule.place_forget()
        sound_y = 195 + (EXTRA if self.expanded else 0)
        self.sound_button.place(x=0, y=sound_y, width=58, height=36)
        self.sound_file.place(x=58, y=sound_y, width=inner-122, height=36)
        self.listen.place(x=inner-54, y=sound_y, width=54, height=36)
        h.footer.place(x=margin, y=self.height-61, width=inner, height=42)
        self.layout_buttons()

    def update_grille(self):
        status = self.host.status
        image = self.vents if self.active and self.graphics_palette and not status.cget("text") else ""
        if status.cget("image") != str(image):
            status.configure(image=image)

    def _show_sound(self, x, width):
        self.sound_page.place(x=x, y=52, width=width, height=293)
        self.sound_name.place(x=0, y=0, width=width, height=116)
        cell = (width - 20) // 3
        for index, button in enumerate((self.browse, self.sound_play, self.reset_sound)):
            button.place(x=index*(cell+10), y=128, width=cell, height=36)
        self.sound_hint.configure(wraplength=width-4)
        self.sound_hint.place(x=0, y=174, width=width, height=56)
        self.sound_cancel.place(x=0, y=251, width=92, height=42)
        self.sound_done.place(x=103, y=251, width=width-103, height=42)

    def layout_buttons(self):
        h = self.host
        h.timer_save.place(x=0, y=0, height=42, width=92)
        if h.timers["pomodoro"].started:
            h.timer_reset.place(x=103, y=0, height=42, width=97)
            x = 211
        else:
            h.timer_reset.place_forget()
            x = 103
        h.timer_start.place(x=x, y=0, height=42, relwidth=1, width=-x)

    def _show_appearance(self, x, width):
        h = self.host
        tools = h.edit_tools
        tools.place(x=x, y=51, width=width, height=268)
        self.preview_width = width
        self.preview_base.place(x=0, y=9, width=width, height=108)
        self.preview_base.lower()
        for i, label in enumerate(self.headings):
            label.place(x=0, y=133+43*i, width=44, height=30)
        self.style_choices.place(relx=1, y=134, anchor="ne")
        self.color_label.place(x=45, y=176, width=43, height=30)
        step = min(30, (width-112)//(len(self.colors)-1))
        for i, button in enumerate(self.colors.values()):
            button.place(relx=1, x=-step*(len(self.colors)-1-i), y=178, width=26, height=26, anchor="ne")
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
        if self.host.ringtone.preview:
            self.host.ringtone.stop()
        self.active = self.appearance = self.sound_open = False
        self.update_grille()
        self.classic_phase.place_forget()
        self._hide_shadow()
        h = self.host
        for parent in (h.edit_panel, h.edit_tools, h.footer):
            for child in parent.place_slaves():
                child.place_forget()
        self.palette = {}
        self.shell_key = None
        h.timer_start.configure(image="", compound="none", style="Primary.Timer.TButton")
        h.timer_save.configure(style="Primary.Timer.TButton")
        h.timer_reset.configure(style="Timer.TButton")
        h.scale_slider.configure(style="Timer.Horizontal.TScale")
        h.timer_preview.configure(anchor="w")
        h.pack_countdown()
