"""The anchored palette for in-place note editing."""
import tkinter as tk
from time import monotonic

import win_api
from model import normalize_text_color
from overlay import GAP as CORNER_KEY
from overlay import rounded
from popup_shadow import SHADOW_MARGIN, PopupShadow
from themes import FONT_SMALL, POPUP_MS, RADIUS_POPUP

PRESET_COLORS = (
    "#f5f5f5", "#cbd5e1", "#64748b", "#171717", "#fb7185", "#f97316",
    "#facc15", "#34d399", "#22d3ee", "#60a5fa", "#a78bfa", "#f472b6",
)


class ColorPicker(tk.Toplevel):
    WIDTH = 244
    HEIGHT = 198
    SWATCH_WIDTH = 32
    SWATCH_HEIGHT = 28

    def __init__(self, owner, anchor, theme, selected, *, preview, commit, close, restore=None):
        super().__init__(owner, bg=CORNER_KEY)
        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-transparentcolor", CORNER_KEY)
        self.geometry(f"{self.WIDTH}x{self.HEIGHT}")
        self.theme = theme
        self.selected = normalize_text_color(selected)
        self.preview = preview
        self.commit = commit
        self.close = close
        self.restore = restore if restore is not None else lambda: preview(self.selected)
        self._hovered = None
        self._hover_job = self._focus_job = self._animation = None
        self._previewing = False
        self._preview_color = None

        self.canvas = tk.Canvas(self, bg=CORNER_KEY, bd=0, highlightthickness=0, takefocus=0)
        self.canvas.pack(fill="both", expand=True)
        rounded(self.canvas, 0, 0, self.WIDTH - 1, self.HEIGHT - 1, RADIUS_POPUP,
                fill=theme["surface"], outline=theme["border"])
        self.canvas.create_text(12, 11, anchor="nw", text="预设颜色",
                                font=FONT_SMALL, fill=theme["muted"])
        self.canvas.create_line(12, 104, self.WIDTH - 12, 104, fill=theme["border"])

        self.swatches = {}
        for index, color in enumerate(PRESET_COLORS):
            row, column = divmod(index, 6)
            self.add_swatch(color, 12 + column * 37, 34 + row * 33)

        self.hex_value = tk.StringVar(master=self, value=self.selected or "")
        self.entry = tk.Entry(self.canvas, textvariable=self.hex_value, font=("Consolas", -14),
                              bg=theme["input"], fg=theme["text"], insertbackground=theme["text"],
                              selectbackground=theme["selected"], selectforeground=theme["selection_text"],
                              justify="center", relief="flat", bd=0, highlightthickness=1,
                              highlightbackground=theme["input_border"], highlightcolor=theme["focus"])
        self.entry.place(x=12, y=113, width=152, height=28)
        self.entry.bind("<Return>", self.apply_hex)
        self.apply_button = self.add_button("应用", self.apply_hex, primary=True)
        self.apply_button.place(x=172, y=113, width=60, height=28)
        self.feedback = self.canvas.create_text(12, 144, anchor="nw", font=FONT_SMALL)
        self.default_button = self.add_button("恢复默认配色", lambda: self.commit(None))
        self.default_button.place(x=12, y=164, width=220, height=24)
        self.default_button.bind("<Enter>", lambda _event: self.hover(self.default_button, None), add="+")
        self.default_button.bind("<Leave>", lambda _event: self.leave(self.default_button), add="+")
        if self.selected is None:
            self.default_button.configure(text="✓  恢复默认配色", fg=theme["accent_ink"])

        self._hex_trace = self.hex_value.trace_add("write", self.update_hex)
        self.update_hex()
        self.bind("<Escape>", lambda _event: self.dismiss())
        self.protocol("WM_DELETE_WINDOW", self.dismiss)
        self.entry.bind("<Down>", lambda _: self.focus_swatch(0))
        self.show_at(anchor)

    def add_swatch(self, color, x, y):
        theme = self.theme
        width, height = self.SWATCH_WIDTH, self.SWATCH_HEIGHT
        swatch = tk.Canvas(self.canvas, bg=theme["surface"], bd=0, highlightthickness=0,
                           cursor="hand2", takefocus=1, name=f"swatch_{color[1:]}")
        swatch.place(x=x, y=y, width=width, height=height)
        ring = rounded(swatch, 0, 0, width - 1, height - 1, 8, fill=theme["surface"], outline=theme["surface"])
        rounded(swatch, 3, 3, width - 4, height - 4, 5, fill=color, outline=theme["input_border"])
        self.swatches[color] = swatch

        def paint(*, hovered=False, pressed=False):
            ring_color = theme["surface"]
            if pressed or color == self.selected:
                ring_color = theme["accent_ink"]
            elif hovered or str(swatch.tk.call("focus", "-displayof", swatch)) == str(swatch):
                ring_color = theme["focus"]
            swatch.itemconfigure(ring, outline=ring_color)

        def enter(_event):
            paint(hovered=True)
            self.hover(swatch, color)

        def leave(_event):
            paint()
            self.leave(swatch)

        def press(_event):
            swatch.focus_set()
            paint(pressed=True)

        def release(event):
            if 0 <= event.x < width and 0 <= event.y < height:
                self.commit(color)

        def activate(_event):
            self.commit(color)
            return "break"

        swatch.bind("<Enter>", enter)
        swatch.bind("<Leave>", leave)
        swatch.bind("<ButtonPress-1>", press)
        swatch.bind("<ButtonRelease-1>", release)
        swatch.bind("<Return>", activate)
        swatch.bind("<space>", activate)
        def focus(_event):
            paint()
            self.hover(swatch, color)

        swatch.bind("<FocusIn>", focus)
        swatch.bind("<FocusOut>", leave)
        index = PRESET_COLORS.index(color)
        swatch.bind("<Left>", lambda _: self.focus_swatch(index - 1))
        swatch.bind("<Right>", lambda _: self.focus_swatch(index + 1))
        swatch.bind("<Up>", lambda _: self.focus_swatch(index - 6))
        swatch.bind("<Down>", lambda _: self.focus_swatch(index + 6))
        paint()

    def focus_swatch(self, index):
        self.swatches[PRESET_COLORS[index % len(PRESET_COLORS)]].focus_set()
        return "break"

    def add_button(self, label, action, *, primary=False):
        theme = self.theme
        base = theme["accent" if primary else "surface"]
        ink = theme["accent_text" if primary else "text"]
        hover = theme["accent_hover" if primary else "hover"]
        button = tk.Button(self.canvas, text=label, command=action, font=FONT_SMALL,
                           relief="flat", bd=0, padx=8, pady=0, highlightthickness=1,
                           bg=base, fg=ink, activebackground=theme["accent_hover" if primary else "pressed"],
                           activeforeground=ink, disabledforeground=theme["muted"], cursor="hand2",
                           highlightbackground=base, highlightcolor=theme["focus"])

        def shade(background):
            if button.cget("state") != tk.DISABLED:
                button.configure(bg=background, highlightbackground=background)

        button.bind("<Enter>", lambda _event: shade(hover))
        button.bind("<Leave>", lambda _event: shade(base))
        button.bind("<Return>", lambda _event: button.invoke() or "break")
        return button

    def hover(self, widget, color):
        self._hovered = widget
        self.canvas.itemconfigure(self.feedback, text=color or "默认配色", fill=self.theme["text"])
        self.set_preview(color)

    def leave(self, widget):
        if self._hover_job is not None:
            self.after_cancel(self._hover_job)
        self._hover_job = self.after_idle(self.restore_hover, widget)

    def restore_hover(self, widget):
        self._hover_job = None
        if self._hovered is widget:
            self._hovered = None
            self.update_hex()

    def set_preview(self, color):
        if color == self.selected:
            if self._previewing:
                self._previewing = False
                self.restore()
        elif not self._previewing or color != self._preview_color:
            self._previewing = True
            self._preview_color = color
            self.preview(color)

    def update_hex(self, *_args, submitting=False):
        theme = self.theme
        value = self.hex_value.get().strip()
        color = normalize_text_color(value)
        digits = value.removeprefix("#")
        invalid = color is None and (submitting or len(digits) > 6 or
                                     any(digit not in "0123456789abcdefABCDEF" for digit in digits))
        self.entry.configure(highlightbackground=theme["danger" if invalid else "input_border"],
                             highlightcolor=theme["danger" if invalid else "focus"])
        self.canvas.itemconfigure(self.feedback, text="请输入 6 位十六进制色值" if invalid else "输入 #RRGGBB",
                                  fill=theme["danger" if invalid else "muted"])
        background = theme["accent" if color else "control"]
        self.apply_button.configure(state=tk.NORMAL if color else tk.DISABLED,
                                    bg=background, highlightbackground=background,
                                    cursor="hand2" if color else "arrow")
        if self._hovered is None:
            self.set_preview(color or self.selected)
        return color

    def apply_hex(self, _event=None):
        color = self.update_hex(submitting=True)
        if color is not None:
            self.commit(color)
        return "break"

    def check_focus(self, _event):
        if self._focus_job is None:
            self._focus_job = self.after_idle(self.close_unfocused)

    def close_unfocused(self):
        self._focus_job = None
        if not win_api.popup_has_focus(self):
            self.close(restore_focus=False)

    def dismiss(self):
        self.close()
        return "break"

    def show_at(self, anchor):
        toolbar = anchor.winfo_toplevel()
        anchor_x, anchor_y = win_api.anchor_position(anchor)
        below = anchor_y + anchor.winfo_height() + 6
        left, top, right, bottom = win_api.work_area(toolbar)
        margin = SHADOW_MARGIN
        y = below if below + self.HEIGHT + margin <= bottom else anchor_y - self.HEIGHT - 6
        x = max(left + margin, min(anchor_x, right - self.WIDTH - margin))
        y = max(top + margin, min(y, bottom - self.HEIGHT - margin))
        animate = win_api.animations_enabled()
        if animate:
            self.attributes("-alpha", .72)
        win_api.show_popup(self, x, y, self.entry, self.check_focus)
        self.shadow = PopupShadow(self, x, y, self.WIDTH, self.HEIGHT, RADIUS_POPUP,
                                  dark=self.theme["mode"] == "dark")
        self.entry.selection_range(0, tk.END)
        if animate:
            self.animate_in(monotonic())

    def animate_in(self, started):
        self._animation = None
        fraction = min(1, (monotonic() - started) * 1000 / POPUP_MS)
        self.attributes("-alpha", 1 - .28 * (1 - fraction) ** 3)
        if fraction < 1:
            self._animation = self.after(16, self.animate_in, started)

    def destroy(self):
        for job in (self._hover_job, self._focus_job, self._animation):
            if job is not None:
                self.after_cancel(job)
        self.hex_value.trace_remove("write", self._hex_trace)
        super().destroy()
