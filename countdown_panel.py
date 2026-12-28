"""Countdown form and isolated appearance draft; no timer or file mutations."""
import tkinter as tk
from tkinter import ttk

from book_clock import CLOCK_PALETTES, clock_palette
from themes import FONT_BODY, FONT_SMALL

STYLES = {"classic": "经典 · 含提示", "compact": "精简 · 仅数字"}
COLORS = {"auto": "自动对比度", **{k: p.name + (" · 浅色字" if p.light_ink else " · 深色字")
                             for k, p in CLOCK_PALETTES.items()}}


class CountdownPanel:
    def __init__(self, host):
        self.host = host
        self.pickers: dict[str, ttk.Combobox] = {}

    def prepare(self, values):
        h = self.host
        panel = h.timer_panel
        for child in panel.winfo_children():
            child.destroy()
        h.timer_reset.pack(side="left")
        minutes, seconds = divmod(values["countdown_seconds"], 60)
        fields = (("minutes", "分钟", minutes), ("seconds", "秒", seconds))
        for index, (key, label, value) in enumerate(fields):
            pad = (4, 0) if index else (0, 4)
            panel.columnconfigure(index, weight=1, uniform="field")
            self.label(panel, label, 0, index, pad)
            h.timer_entry(panel, key, value).grid(row=1, column=index, sticky="ew", padx=pad)
        for index, (key, label, choices) in enumerate((("countdown_style", "桌面样式", STYLES),
                                                       ("countdown_color", "文字配色", COLORS))):
            pad = (4, 0) if index else (0, 4)
            self.label(panel, label, 2, index, pad)
            picker = ttk.Combobox(panel, style="Timer.TCombobox", values=tuple(choices.values()),
                                  state="readonly", width=1, takefocus=True, font=FONT_BODY)
            current = h.config.get(key)
            picker.current(tuple(choices).index(current) if current in choices else 0)
            picker.grid(row=3, column=index, sticky="ew", padx=pad)
            picker.bind("<<ComboboxSelected>>", self.preview)
            self.pickers[key] = picker
        h.timer_first_field = h.timer_entries["minutes"]

    @staticmethod
    def label(panel, text, row, column, pad):
        tk.Label(panel, text=text, font=FONT_SMALL, bd=0, padx=0, anchor="w").grid(
            row=row, column=column, sticky="w", padx=pad, pady=(10 if row else 0, 5))

    def preview(self, _event=None):
        self.host.refresh_timer_preview()

    @property
    def style(self):
        return tuple(STYLES)[self.pickers["countdown_style"].current()]

    @property
    def color(self):
        return tuple(COLORS)[self.pickers["countdown_color"].current()]

    def preview_inks(self, theme):
        palette = clock_palette(self.color)
        bg = ("#20232b" if palette.light_ink else "#f7f6f3") if palette else theme["bg"]
        self.host.timer_preview.configure(bg=bg, fg=palette.primary if palette else theme["text"])
        return palette

    def save_into(self, updated):
        # Don't discard a newer version's unknown preset when only the time changed.
        for key, value, choices in (("countdown_style", self.style, STYLES), ("countdown_color", self.color, COLORS)):
            if updated.get(key) in choices or value != next(iter(choices)):
                updated[key] = value
