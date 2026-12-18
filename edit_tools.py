"""Formatting controls that follow the editable desktop note."""
import tkinter as tk

import win_api
from overlay import GAP as CORNER_KEY
from overlay import rounded
from themes import FONT_SMALL, RADIUS_PANEL, SPACE, get_theme


class InlineTools(tk.Toplevel):
    WIDTH = 232
    HEIGHT = 40
    GAP = SPACE[1]
    MARGIN = SPACE[0]

    def __init__(self, root, *, choose, drag_start, drag_move, drag_end, save, zoom):
        super().__init__(root, bg=CORNER_KEY)
        self.withdraw()
        self.overrideredirect(True)
        self.transient(root)
        self.attributes("-transparentcolor", CORNER_KEY)
        self.geometry(f"{self.WIDTH}x{self.HEIGHT}")

        self.canvas = tk.Canvas(self, bg=CORNER_KEY, borderwidth=0, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.body = rounded(self.canvas, 0, 0, self.WIDTH - 1, self.HEIGHT - 1, RADIUS_PANEL)
        self.separator = self.canvas.create_line(26, 12, 26, 28)
        self.grip = tk.Canvas(self.canvas, width=16, height=28, borderwidth=0,
                              highlightthickness=0, cursor="fleur")
        self.grip.place(x=7, y=6)
        for x in (5, 10):
            for y in (8, 13, 18):
                self.grip.create_oval(x, y, x + 2, y + 2, outline="", tags=("dots",))
        self.grip.bind("<Button-1>", drag_start)
        self.grip.bind("<B1-Motion>", drag_move)
        self.grip.bind("<ButtonRelease-1>", drag_end)

        self.buttons = {}
        for index, (kind, label) in enumerate((("font", "字体"), ("style", "样式"), ("color", "颜色"))):
            button = self.add_button(label + " ▾", x=31 + index * 51, width=50)
            button.configure(command=lambda choice=kind, anchor=button: choose(choice, anchor))
            self.buttons[kind] = button

        def complete(_event=None):
            save()
            return "break"

        self.done = self.add_button("完成", x=185, width=39, command=complete)
        self.feedback = tk.Label(self.canvas, bd=0, padx=0, font=FONT_SMALL)
        self.feedback_job = None
        self.bind("<Button-3>", complete)
        self.bind("<Control-MouseWheel>", zoom)
        self.apply_theme(get_theme())

    def add_button(self, text, *, x, width, command=None):
        button = tk.Button(self.canvas, text=text, command=command, font=FONT_SMALL,
                           relief="flat", overrelief="flat", borderwidth=0,
                           padx=0, pady=0, highlightthickness=1, cursor="hand2")
        button.place(x=x, y=6, width=width, height=28)
        button.bind("<Enter>", lambda _event: self.paint_button(button, hovered=True))
        button.bind("<Leave>", lambda _event: self.paint_button(button))
        button.bind("<Return>", lambda _event: button.invoke())
        return button

    def paint_button(self, button, *, hovered=False):
        theme = self.theme
        background = theme["hover" if hovered else "surface"]
        foreground = theme["accent_ink" if button is self.done else "text"]
        button.configure(bg=background, fg=foreground,
                         activebackground=theme["pressed"], activeforeground=foreground,
                         highlightbackground=background, highlightcolor=theme["focus"])

    def apply_theme(self, theme):
        self.theme = theme
        self.feedback.configure(bg=theme["surface"], fg=theme["text"])
        self.canvas.itemconfigure(self.body, fill=theme["surface"], outline=theme["border"])
        self.canvas.itemconfigure(self.separator, fill=theme["border"])
        self.grip.configure(bg=theme["surface"])
        self.grip.itemconfigure("dots", fill=theme["muted"])
        for button in (*self.buttons.values(), self.done):
            self.paint_button(button)

    def notify(self, text):
        if self.feedback_job is not None:
            self.after_cancel(self.feedback_job)
        self.feedback.configure(text=text)
        self.feedback.place(x=30, y=6, width=152, height=28)
        self.feedback_job = self.after(1800, self._dismiss)

    def _dismiss(self):
        self.feedback_job = None
        self.feedback.place_forget()

    def destroy(self):
        if self.feedback_job is not None:
            self.after_cancel(self.feedback_job)
        super().destroy()

    def follow(self, x, y, width, height):
        """Anchor to the note on its display, clear of the text when possible."""
        left, top, right, bottom = win_api.work_area(point=(x + width // 2, y + height // 2))
        left, top = left + self.MARGIN, top + self.MARGIN
        right, bottom = right - self.MARGIN, bottom - self.MARGIN
        px, py = x, y + height + self.GAP
        above = y - self.GAP - self.HEIGHT
        if py + self.HEIGHT > bottom:
            if above >= top:
                py = above
            elif x + width + self.GAP + self.WIDTH <= right:
                px, py = x + width + self.GAP, y
            elif x - self.GAP - self.WIDTH >= left:
                px, py = x - self.GAP - self.WIDTH, y
        px = max(left, min(px, right - self.WIDTH))
        py = max(top, min(py, bottom - self.HEIGHT))

        if self.state() == "withdrawn":
            self.update_idletasks()
            win_api.make_overlay(self)
            win_api.place_window(self, px, py)
            self.deiconify()
            self.update_idletasks()
        win_api.place_window(self, px, py)
