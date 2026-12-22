"""A self-contained, read-only, live preview. No NotePop config, mutex or hotkeys."""

import math
import sys
import time
import tkinter as tk
from functools import lru_cache, partial
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from faces import FACES, clock_frame
from PIL import Image, ImageDraw, ImageTk

import win_api
from raster_surface import RasterFrame, RasterSurface

TITLE = "NotePop  ·  桌面番茄钟预览"
FAMILY = "Microsoft YaHei UI"
BASE = Path(__file__).resolve().parent
ICON = (BASE if getattr(sys, "frozen", False) else BASE.parents[1]) / "assets/notepop.ico"
DARK = {
    "bg": "#191A1D",
    "ink": "#F1F2F4",
    "muted": "#ACAFB6",
    "edge": "#36383D",
    "surface": "#222326",
    "hover": "#2A2C30",
    "down": "#333539",
    "selected": "#282A2F",
    "active": "#CDD0D6",
    "primary": "#F2F2F3",
    "primary_hover": "#D9DDE2",
    "on_primary": "#1B1C1F",
    "focus": "#9BCEFF",
    "dim": "#818690",
}
LIGHT = {
    "bg": "#FAFAFA",
    "ink": "#1C1E21",
    "muted": "#60646B",
    "edge": "#E0E1E4",
    "surface": "#F1F2F4",
    "hover": "#E9EBEE",
    "down": "#DADCE1",
    "selected": "#FFFFFF",
    "active": "#484B51",
    "primary": "#1D1F23",
    "primary_hover": "#373A40",
    "on_primary": "#FFFFFF",
    "focus": "#165CB3",
    "dim": "#85878E",
}
TRANSPARENT = "#878886"


class Sample:
    """A silent demonstration loop, separate from all desktop timers."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.playing = False
        self.choose(False)

    def choose(self, rest):
        self.rest = rest
        self.duration = 600 if rest else 2400
        self.examples = (600, 315, 89, 7) if rest else (2400, 1428, 366, 7)
        self.jump(0)

    def jump(self, index):
        self.index = index % len(self.examples)
        self.initial = self.examples[self.index]
        self.elapsed = 0.0
        self.start = self.clock()

    def read(self):
        elapsed = self.elapsed + (self.clock() - self.start if self.playing else 0.0)
        return (self.initial - math.floor(elapsed)) % (self.duration + 1), elapsed

    def toggle(self):
        self.elapsed = self.read()[1]
        self.start = self.clock()
        self.playing = not self.playing


def plate(width, height, radius, bg, fill, stroke, thickness=1):
    # Supersample only the plates, so text always uses Windows font metrics.
    w, h = width * 3, height * 3
    image = Image.new("RGB", (w, h), bg)
    ImageDraw.Draw(image).rounded_rectangle((0, 0, w - 1, h - 1), radius * 3, fill, stroke, thickness * 3)
    return image.resize((width, height), Image.Resampling.LANCZOS)


class Control(tk.Button):
    role: str
    box_size: tuple[int, int]
    hovering: bool
    pressing: bool
    plate: ImageTk.PhotoImage


class Tile(tk.Canvas):
    """A focusable specimen with stable bounds and a separately updated clock."""

    def __init__(self, parent, gallery, index):
        super().__init__(parent, takefocus=True, cursor="hand2", highlightthickness=0, bd=0, width=1, height=112)
        self.gallery = gallery
        self.face_id = index
        self.hover = self.pressed = False
        self.value = None
        self.base = self.create_image(0, 0, anchor="nw")
        self.sample = self.create_image(0, 0)
        self.number = self.create_text(0, 0, text=f"{index + 1:02d}", anchor="w", font=("Segoe UI", -12))
        self.label = self.create_text(0, 0, text=FACES[index].name, anchor="w", font=(FAMILY, -13))
        self.check = self.create_line([0, 0, 0, 0, 0, 0], width=1.8, capstyle="round", joinstyle="round")
        self.bind("<Configure>", self.layout)
        self.bind("<Enter>", lambda _: self.track(True))
        self.bind("<Leave>", lambda _: self.track(False))
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<FocusIn>", self.decorate)
        self.bind("<FocusOut>", self.decorate)
        self.bind("<Return>", self.activate)
        self.bind("<space>", self.activate)

    def layout(self, _=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return
        y = h - 21
        self.coords(self.number, 14, y)
        self.coords(self.label, 38, y)
        self.coords(self.check, w - 26, y, w - 23, y + 3, w - 17, y - 4)
        self.coords(self.sample, w // 2, (h - 28) // 2)
        self.decorate()
        self.update_time(self.gallery.sample.read()[0], force=True)

    def decorate(self, _=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return
        c = self.gallery.colors
        chosen = self.gallery.index == self.face_id
        focused = self.focus_get() == self and self.gallery.keyboard
        face = c["down" if self.pressed else "hover" if self.hover else "selected" if chosen else "surface"]
        outline = c["focus"] if focused else c["active"] if chosen else c["edge"] if self.hover else face
        self.configure(bg=c["bg"])
        self.background = self.gallery.skin(w, h, 12, c["bg"], face, outline, 2 if focused else 1)
        self.itemconfigure(self.base, image=self.background)
        self.itemconfigure(self.number, fill=c["muted"])
        self.itemconfigure(self.label, fill=c["ink"])
        self.itemconfigure(self.check, fill=c["ink"], state="normal" if chosen else "hidden")

    def update_time(self, seconds, force=False):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return
        key = (seconds, self.gallery.sample.rest, self.gallery.dark, self.gallery.berry, w, h)
        if self.value == key and not force:
            return
        self.value = key
        scale = min((w - 23) / 140, (h - 46) / 48, 1.1)
        frame = self.gallery.frame(self.face_id, seconds, scale)
        self.photo = ImageTk.PhotoImage(frame, master=self)
        self.itemconfigure(self.sample, image=self.photo)

    def track(self, inside):
        self.hover = inside
        if not inside:
            self.pressed = False
        self.decorate()

    def press(self, _):
        self.gallery.keyboard = False
        self.pressed = True
        self.decorate()

    def release(self, event):
        self.pressed = False
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.activate()
        self.decorate()

    def activate(self, event=None):
        if event is not None and self.gallery.index == self.face_id:
            # Bubble Space/Enter on a selected specimen to the playback/desktop controls.
            return None
        self.gallery.select(self.face_id, keyboard=event is not None)
        return "break"


class Trial:
    """Temporary transparent sample with the same hit area as the desktop timer."""

    def __init__(self, gallery):
        self.gallery = gallery
        self.root = root = tk.Toplevel(gallery.root)
        root.withdraw()
        root.title("NotePop · 桌面试放")
        root.overrideredirect(True)
        root.configure(bg=TRANSPARENT)
        root.attributes("-transparentcolor", TRANSPARENT)
        root.attributes("-topmost", True)
        self.canvas = tk.Canvas(root, bg=TRANSPARENT, width=1, height=1, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.surface = RasterSurface(self.canvas)
        self.size: tuple[int, int] | None = None
        self.drag = self.move_job = None
        self.moved = False
        self.canvas.bind("<ButtonPress-1>", self.start_drag)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<<RasterCaptureLost>>", self.end_drag)
        self.canvas.bind("<ButtonPress-3>", lambda _: gallery.end_trial())
        self.canvas.bind("<Control-MouseWheel>", gallery.wheel)
        root.protocol("WM_DELETE_WINDOW", gallery.end_trial)

    def first_position(self, width, height):
        host = self.gallery.root
        x, y = win_api.window_position(host)
        left, top, right, bottom = win_api.work_area(host)
        w, h = host.winfo_width(), host.winfo_height()
        midpoint = y + (h - height) // 2
        if x + w + 48 + width <= right:
            return x + w + 28, midpoint
        if x - left >= width + 48:
            return x - width - 28, midpoint
        if bottom - (y + h) >= height + 64:
            return x + (w - width) // 2, y + h + 48
        if y - top >= height + 24:
            return x + (w - width) // 2, y - height - 18
        # Leave the controls usable even on a small screen.
        return right - width - 12, top + 72

    def show(self, frame):
        size = frame.size
        if self.size != size:
            width, height = size
            if self.size is None:
                x, y = self.first_position(*size)
            else:
                x, y = win_api.window_position(self.root)
                x += (self.size[0] - width) // 2
                y += (self.size[1] - height) // 2
            self.end_drag()
            self.size = size
            self.root.geometry(f"{width}x{height}")
            self.root.update_idletasks()
            x, y = win_api.clamp_window(self.root, x, y, width, height, margin=5)
            win_api.place_window(self.root, x, y)
            if not self.root.winfo_ismapped():
                self.root.deiconify()
                self.root.update_idletasks()
                win_api.make_overlay(self.root, activate=False)
                win_api.place_window(self.root, x, y)
        self.surface.present([RasterFrame(0, 0, frame)], hit_width=size[0])

    def start_drag(self, event):
        self.end_drag()
        self.moved = False
        self.drag = event.x_root, event.y_root, *win_api.window_position(self.root)
        self.move_job = self.root.after(16, self.follow)

    def follow(self):
        self.move_job = None
        if self.drag:
            self.move(*self.root.winfo_pointerxy())
            self.move_job = self.root.after(16, self.follow)

    def move(self, x, y):
        if self.drag:
            px, py, left, top = self.drag
            if self.moved or max(abs(x - px), abs(y - py)) > 3:
                self.moved = True
                win_api.place_window(self.root, left + x - px, top + y - py)

    def release(self, event):
        if self.drag is None:
            return
        self.move(event.x_root, event.y_root)
        self.end_drag()
        if self.moved and self.size is not None:
            x, y = win_api.window_position(self.root)
            point = win_api.clamp_window(self.root, x, y, *self.size, margin=5)
            win_api.place_window(self.root, *point)
        else:
            self.gallery.toggle()

    def end_drag(self, _=None):
        if self.move_job:
            self.root.after_cancel(self.move_job)
        self.move_job = self.drag = None

    def destroy(self):
        self.end_drag()
        self.root.destroy()


class Gallery:
    """Keyboard and mouse navigation share one active design and one sample."""

    def __init__(self, root, clock=time.monotonic):
        self.root = root
        self.sample = Sample(clock)
        self.colors, self.dark, self.berry = LIGHT, False, False
        self.index, self.percent = 1, 200
        self.keyboard = False
        self.trial = None
        self.job = None
        self.last_key = None
        self.closed = False
        self.skin = lru_cache(maxsize=48)(lambda *args: ImageTk.PhotoImage(plate(*args), master=root))
        root.withdraw()
        root.title(TITLE)
        if ICON.is_file():
            root.iconbitmap(default=str(ICON))
        root.minsize(700, 480)
        left, top, right, bottom = win_api.work_area()
        width = min(980, max(700, right - left - 72))
        height = min(568, max(480, bottom - top - 96))
        root.geometry(f"{width}x{height}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.option_add("*Font", (FAMILY, -13))
        self.surfaces = [root]
        self.buttons = []
        self.labels = []
        self.bar = self.panel(root)
        self.bar.pack(side="top", fill="x", padx=26, pady=(18, 0))
        self.title = self.label(self.bar, "桌面番茄钟", 18, bold=True)
        self.title.pack(side="left", padx=(0, 14))
        self.state = self.label(self.bar, "独立预览", 12, muted=True)
        self.state.pack(side="left", pady=(4, 0))
        self.light_button = self.button(self.bar, "浅色", 58, self.theme, "light")
        self.light_button.pack(side="right")
        self.dark_button = self.button(self.bar, "深色", 58, self.theme, "dark")
        self.dark_button.pack(side="right", padx=(0, 3))
        self.divider = tk.Frame(self.bar, width=1, height=16)
        self.divider.pack(side="right", padx=12)
        self.berry_button = self.button(self.bar, "莓果", 54, self.palette, "berry")
        self.berry_button.pack(side="right")
        self.original_button = self.button(self.bar, "原色", 54, self.palette, "original")
        self.original_button.pack(side="right", padx=(0, 3))
        self.rule = tk.Frame(self.bar, width=1, height=16)
        self.rule.pack(side="right", padx=12)
        self.rest_button = self.button(self.bar, "休息", 58, self.phase, "rest")
        self.rest_button.pack(side="right")
        self.focus_button = self.button(self.bar, "专注", 58, self.phase, "focus")
        self.focus_button.pack(side="right", padx=(0, 3))

        foot = self.panel(root)
        foot.pack(side="bottom", fill="x", padx=26, pady=(18, 20))
        self.toggle_button = self.button(foot, "播放", 68, self.toggle, "toggle", 36)
        self.toggle_button.pack(side="left")
        self.time_button = self.button(foot, "换个时间", 82, self.next_time, "time", 36)
        self.time_button.pack(side="left", padx=(6, 0))
        self.tip = self.label(foot, "按 1 – 5 切换样式", 12, muted=True)
        self.tip.pack(side="left", padx=(14, 0))
        self.trial_button = self.button(foot, "桌面试放", 112, self.toggle_trial, "primary", 38)
        self.trial_button.pack(side="right", padx=(18, 0))
        self.plus = self.button(foot, "＋", 34, partial(self.zoom, 25), "plus", 34)
        self.plus.pack(side="right")
        self.percent_button = self.button(foot, "200%", 63, self.reset_zoom, "percent", 34)
        self.percent_button.pack(side="right", padx=2)
        self.minus = self.button(foot, "−", 34, partial(self.zoom, -25), "minus", 34)
        self.minus.pack(side="right")

        self.strip = self.panel(root)
        self.strip.pack(side="bottom", fill="x", padx=21)
        self.tiles = []
        for i in range(len(FACES)):
            self.strip.columnconfigure(i, weight=1, uniform="face")
            tile = Tile(self.strip, self, i)
            tile.grid(row=0, column=i, sticky="ew", padx=5)
            self.tiles.append(tile)
        self.description = self.label(root, FACES[self.index].detail, 13, muted=True)
        self.description.pack(side="bottom", pady=(4, 27))
        self.stage = tk.Canvas(root, highlightthickness=0, bd=0, width=1, height=1, cursor="hand2")
        self.stage.pack(side="top", fill="both", expand=True, padx=20, pady=(10, 0))
        self.surfaces.append(self.stage)
        self.hero = self.stage.create_image(0, 0)
        self.picture: ImageTk.PhotoImage | None = None
        self.stage.bind("<Configure>", self.center)
        self.stage.bind("<ButtonRelease-1>", lambda _: self.toggle())
        self.stage.bind("<Control-MouseWheel>", self.wheel)
        for i in range(5):
            root.bind(str(i + 1), lambda e, number=i: self.select(number, keyboard=True))
        for key, step in (("<Left>", -1), ("<Right>", 1)):
            root.bind(key, lambda e, delta=step: self.select((self.index + delta) % 5, keyboard=True))
        root.bind("<Escape>", lambda _: self.end_trial() if self.trial else self.close())
        root.bind("<Tab>", self.key_mode, add="+")
        root.bind("<space>", lambda _: self.toggle())
        root.bind("<Return>", lambda _: self.toggle_trial())
        root.bind("<Control-0>", lambda _: self.reset_zoom())
        root.bind("<Map>", self.map_state, add="+")
        root.bind("<Unmap>", self.map_state, add="+")
        self.apply_theme()
        root.update_idletasks()
        root.deiconify()
        root.update_idletasks()
        win_api.place_window(
            root, left + (right - left - width) // 2, top + max(6, (bottom - top - height - 36) // 2)
        )
        root.bind("<Destroy>", self.destroyed, add="+")
        self.refresh(force=True)

    def panel(self, parent):
        p = tk.Frame(parent, borderwidth=0)
        self.surfaces.append(p)
        return p

    def label(self, parent, text, size, bold=False, muted=False):
        label = tk.Label(
            parent, text=text, font=(FAMILY, -size, "bold" if bold else "normal"), padx=0, pady=0, bd=0
        )
        self.labels.append((label, "muted" if muted else "ink"))
        return label

    def button(self, parent, text, width, action, role, height=32):
        btn = Control(
            parent,
            text=text,
            cursor="hand2",
            bd=0,
            relief="flat",
            takefocus=True,
            font=(FAMILY, -13, "bold" if role == "primary" else "normal"),
            compound="center",
            padx=0,
            pady=0,
            highlightthickness=0,
            overrelief="flat",
        )
        btn.role = role
        btn.box_size = (width, height)
        btn.hovering = btn.pressing = False
        if role in ("dark", "light"):
            action = partial(action, role == "dark")
        if role in ("berry", "original"):
            action = partial(action, role == "berry")
        if role in ("rest", "focus"):
            action = partial(action, role == "rest")
        btn.configure(command=action)
        self.buttons.append(btn)
        self.paint_button(btn)

        def update(event):
            if event.type == tk.EventType.Enter:
                btn.hovering = True
            elif event.type == tk.EventType.Leave:
                btn.hovering = btn.pressing = False
            elif event.type == tk.EventType.ButtonPress:
                self.keyboard = False
                btn.pressing = True
            elif event.type == tk.EventType.ButtonRelease:
                btn.pressing = False
            self.paint_button(btn)

        def invoke(_):
            btn.invoke()
            return "break"

        for event in ("<Enter>", "<Leave>", "<ButtonPress-1>", "<ButtonRelease-1>", "<FocusIn>", "<FocusOut>"):
            btn.bind(event, update)
        btn.bind("<Return>", invoke)
        btn.bind("<space>", invoke)
        return btn

    def paint_button(self, btn):
        c, role = self.colors, btn.role
        selected = role in (
            "dark" if self.dark else "light",
            "rest" if self.sample.rest else "focus",
            "berry" if self.berry else "original",
        )
        primary = role == "primary"
        blocked = (role == "minus" and self.percent <= 75) or (role == "plus" and self.percent >= 300)
        base = (
            "primary_hover"
            if btn.hovering and primary
            else "primary"
            if primary
            else "down"
            if btn.pressing or selected
            else "hover"
            if btn.hovering and not blocked
            else "surface"
            if role in ("minus", "plus", "time", "toggle")
            else "bg"
        )
        ink = (
            "dim"
            if blocked
            else "on_primary"
            if primary
            else "ink"
            if selected or btn.hovering or role in ("minus", "plus", "time", "toggle", "percent")
            else "muted"
        )
        focus = self.keyboard and btn.focus_get() == btn
        color = c[base]
        if btn.pressing and primary:
            color = c["active"]
        shape = self.skin(*btn.box_size, 9, c["bg"], color, c["focus"] if focus else color, 2 if focus else 1)
        btn.plate = shape
        btn.configure(
            image=shape,
            bg=c["bg"],
            fg=c[ink],
            activebackground=c["bg"],
            activeforeground=c[ink],
            disabledforeground=c["dim"],
            state="disabled" if blocked else "normal",
            cursor="arrow" if blocked else "hand2",
        )

    def key_mode(self, _):
        self.keyboard = True

    def center(self, _=None):
        self.stage.coords(self.hero, self.stage.winfo_width() // 2, self.stage.winfo_height() // 2 + 4)
        self.refresh(force=True)

    def apply_theme(self):
        c = self.colors = (DARK if self.dark else LIGHT).copy()
        if self.berry:
            c.update(
                {"bg": "#231A21", "primary": "#FFCADE", "active": "#FFA5C9"} if self.dark else
                {"bg": "#FFF4FA", "primary": "#612044", "active": "#A23C62"}
            )
        for panel in self.surfaces:
            panel.configure(bg=c["bg"])
        for label, ink in self.labels:
            label.configure(bg=c["bg"], fg=c[ink])
        for btn in self.buttons:
            self.paint_button(btn)
        for tile in self.tiles:
            tile.decorate()
        self.divider.configure(bg=c["edge"])
        self.rule.configure(bg=c["edge"])
        win_api.set_title_theme(self.root, self.dark, background=c["bg"], foreground=c["ink"], border=c["edge"])

    def theme(self, dark):
        self.dark = dark
        self.apply_theme()
        self.refresh(force=True)

    def palette(self, berry):
        self.berry = berry
        self.apply_theme()
        self.refresh(force=True)

    def next_time(self):
        self.sample.jump(self.sample.index + 1)
        self.refresh(force=True)

    def phase(self, rest):
        if rest != self.sample.rest:
            self.sample.choose(rest)
            self.paint_button(self.rest_button)
            self.paint_button(self.focus_button)
            self.refresh(force=True)

    def toggle(self):
        self.sample.toggle()
        self.toggle_button.configure(text="暂停" if self.sample.playing else "继续")
        self.state.configure(text="独立演示" if self.sample.playing else "演示已暂停")
        self.refresh(force=True)

    def select(self, index, keyboard=False):
        self.keyboard = keyboard
        self.index = index
        if keyboard:
            self.tiles[index].focus_set()
        else:
            self.root.focus_set()
        self.description.configure(text=FACES[index].detail)
        for tile in self.tiles:
            tile.decorate()
        self.refresh(force=True)
        return "break"

    def zoom(self, delta):
        self.percent = max(75, min(300, self.percent + delta))
        self.percent_button.configure(text=f"{self.percent}%")
        self.paint_button(self.plus)
        self.paint_button(self.minus)
        self.refresh(force=True)

    def reset_zoom(self):
        self.zoom(200 - self.percent)

    def wheel(self, e):
        if e.delta:
            self.zoom(25 if e.delta > 0 else -25)
        return "break"

    def toggle_trial(self):
        if self.trial:
            self.end_trial()
        else:
            self.trial = Trial(self)
            self.tip.configure(text="拖动数字移动，右键收起")
            self.trial_button.configure(text="收起试放")
            self.refresh(force=True)

    def end_trial(self):
        if self.trial:
            trial, self.trial = self.trial, None
            trial.destroy()
            self.tip.configure(text="按 1 – 5 切换样式")
            self.trial_button.configure(text="桌面试放")
            if not self.root.winfo_ismapped():
                self.root.deiconify()
            self.refresh(force=True)

    def frame(self, index, seconds, scale, desktop=False):
        return clock_frame(
            index,
            seconds,
            self.sample.duration,
            scale=scale,
            rest=self.sample.rest,
            berry=self.berry,
            dark=self.dark,
            desktop=desktop,
        )

    def map_state(self, event):
        if event.widget is self.root and not self.closed:
            self.refresh(force=True)

    def refresh(self, force=False):
        if self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None
        if self.closed:
            return
        visible = self.root.winfo_ismapped()
        if not visible and not self.trial:
            return
        seconds, elapsed = self.sample.read()
        if force or seconds != self.last_key:
            self.last_key = seconds
            if visible:
                for tile in self.tiles:
                    tile.update_time(seconds)
                width, height = self.stage.winfo_width(), self.stage.winfo_height()
                size = min(self.percent / 100, max(0.5, (width - 8) / 142), max(0.5, (height - 14) / 48))
                picture = self.frame(self.index, seconds, size)
                if self.picture is not None and (self.picture.width(), self.picture.height()) == picture.size:
                    self.picture.paste(picture)
                else:
                    self.picture = ImageTk.PhotoImage(picture, master=self.stage)
                    self.stage.itemconfigure(self.hero, image=self.picture)
            if self.trial:
                self.trial.show(self.frame(self.index, seconds, self.percent / 100, desktop=True))
        if self.sample.playing:
            wait = max(32, math.ceil((1 - elapsed % 1) * 1000))
            self.job = self.root.after(wait, self.tick)

    def tick(self):
        self.job = None
        self.refresh()

    def destroyed(self, event):
        if event.widget is self.root:
            self.closed = True
            self.skin.cache_clear()

    def close(self):
        self.closed = True
        if self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None
        if self.trial:
            self.trial.destroy()
            self.trial = None
        self.root.destroy()


if __name__ == "__main__":
    win_api.enable_dpi_awareness()
    app = Gallery(tk.Tk())
    app.root.mainloop()
