"""Settings and application picker for AirNote."""
import base64
import copy
from functools import lru_cache
import math
from pathlib import Path
import struct
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, ttk
import zlib

import win_api
from themes import DEFAULT_THEME, FONT_BODY, FONT_SMALL, FONT_TITLE, RADIUS_SMALL, SPACE, THEME_NAMES, get_theme


XS, SM, MD, LG, EDGE = SPACE
OPACITY_DEFAULT = 1.0


@lru_cache(maxsize=128)
def _png(fill, edge, radius):
    """Small alpha-aware image stretched by ttk without scaling the corners."""
    def rgb(color):
        return tuple(bytes.fromhex(color.lstrip("#")))

    def chunk(kind, payload):
        content = kind + payload
        return struct.pack(">I", len(payload)) + content + struct.pack(">I", zlib.crc32(content))

    solid, border = rgb(fill), rgb(edge)
    size = 2 * radius + 3
    mid = size / 2
    center = mid - radius
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        dy = max(0, abs(y + .5 - mid) - center)
        for x in range(size):
            dx = max(0, abs(x + .5 - mid) - center)
            distance = math.hypot(dx, dy) - radius
            alpha = max(0, min(1, .5 - distance))
            inside = max(0, min(1, -.5 - distance))
            weight = inside / alpha if alpha else 0
            rows.extend(round(a * weight + b * (1 - weight)) for a, b in zip(solid, border))
            rows.append(round(255 * alpha))
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    return base64.b64encode(data + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def configure_styles(root, theme):
    """Recolor the shared ttk controls without recreating widgets or styles."""
    style = ttk.Style(root)
    if style.theme_use() != "clam":
        style.theme_use("clam")
    if getattr(root, "_deskhint_style_palette", None) == theme:
        return
    root._deskhint_style_palette = theme.copy()
    root.option_add("*Font", FONT_BODY)
    t = theme
    surface = t.get("input", t["panel"])
    pressed = t.get("pressed", t["selected"])
    skins = {
        "DeskButton": {
            "normal": (t["control"], t["control"]),
            "active": (t["hover"], t["hover"]),
            "pressed": (pressed, pressed),
            "focus": (t["control"], t["focus"]),
            "focus active": (t["hover"], t["focus"]),
            "focus pressed": (pressed, t["focus"]),
            "disabled": (t["panel"], t["border"]),
        },
        "DeskPrimary": {
            "normal": (t["selected"], t["selected"]),
            "active": (t["selected"], t["accent_ink"]),
            "pressed": (pressed, t["accent_ink"]),
            "focus": (t["selected"], t["focus"]),
            "focus active": (t["selected"], t["focus"]),
            "focus pressed": (pressed, t["focus"]),
            "disabled": (t["panel"], t["border"]),
        },
        "DeskEntry": {
            "normal": (surface, t["input_border"]),
            "focus": (surface, t["focus"]),
            "disabled": (t["panel"], t["border"]),
        },
        "DeskTab": {
            "normal": (t["bg"], t["bg"]),
            "active": (t["hover"], t["hover"]),
            "selected": (t["selected"], t["selected"]),
            "focus": (t["bg"], t["focus"]),
            "focus selected": (t["selected"], t["focus"]),
        },
        "DeskScaleTrough": {
            "normal": (t["control"], t["control"]),
        },
        "DeskScaleThumb": {
            "normal": (t["accent"], t["accent"]),
            "active": (t["accent_hover"], t["accent_hover"]),
            "focus": (t["accent"], t["focus"]),
            "pressed": (t["accent_hover"], t["focus"]),
        },
    }
    images = getattr(root, "_deskhint_settings_images", None)
    if images is None:
        images = root._deskhint_settings_images = {}
    for name, states in skins.items():
        radius = {"DeskScaleTrough": 2, "DeskScaleThumb": 6}.get(name, RADIUS_SMALL)
        for state, colors in states.items():
            key = (name, state)
            data = _png(*colors, radius)
            if key not in images:
                images[key] = tk.PhotoImage(master=root, data=data)
            else:
                images[key].configure(data=data)
        element = {"DeskScaleTrough": "DeskScale.trough", "DeskScaleThumb": "DeskScale.slider"}.get(name, f"{name}.plate")
        if element not in style.element_names():
            priority = ("disabled", "focus pressed", "focus active", "focus selected",
                        "pressed", "focus", "selected", "active")
            state_images = [(state, images[name, state]) for state in priority if state in states]
            style.element_create(element, "image", images[name, "normal"], *state_images,
                                 border=(radius + 1,) * 4, padding=0, sticky="ew" if name == "DeskScaleTrough" else "nsew")

    for name, element in (("Desk.TButton", "DeskButton"), ("Primary.Desk.TButton", "DeskPrimary")):
        style.layout(name, [(f"{element}.plate", {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})
        ]})])
        style.configure(name, font=FONT_BODY, background=t["bg"], foreground=t["text"],
                        padding=(MD, SM), anchor="center", width=0)
        style.map(name, foreground=[("disabled", t["muted"])],
                  background=[("!disabled", t["bg"]), ("disabled", t["bg"])])
    style.configure("Primary.Desk.TButton", foreground=t["selection_text"])
    style.layout("Desk.TEntry", [("DeskEntry.plate", {"sticky": "nsew", "children": [
        ("Entry.padding", {"sticky": "nsew", "children": [("Entry.textarea", {"sticky": "nsew"})]})
    ]})])
    style.configure("Desk.TEntry", padding=(MD, SM), font=FONT_BODY,
                    fieldbackground=surface, foreground=t["text"], insertcolor=t["text"],
                    selectbackground=t["selected"], selectforeground=t["selection_text"])
    style.map("Desk.TEntry", foreground=[("disabled", t["muted"])])
    style.layout("Desk.TNotebook", [("Notebook.padding", {"sticky": "nsew"})])
    style.configure("Desk.TNotebook", background=t["bg"], borderwidth=0, tabmargins=0)
    style.layout("Desk.TNotebook.Tab", [("DeskTab.plate", {"sticky": "nsew", "children": [
        ("Notebook.padding", {"sticky": "nsew", "children": [("Notebook.label", {"sticky": "nsew"})]})
    ]})])
    style.configure("Desk.TNotebook.Tab", font=FONT_BODY, background=t["bg"], foreground=t["muted"],
                    padding=(LG, SM), borderwidth=0)
    style.map("Desk.TNotebook.Tab", background=[("selected", t["selected"]), ("active", t["hover"])],
              foreground=[("selected", t["selection_text"]), ("active", t["text"])],
              padding=[("selected", (LG, SM)), ("!selected", (LG, SM))],
              expand=[("selected", (0, 0, 0, 0))])
    style.layout("Desk.Horizontal.TScale", [("DeskScale.trough", {"sticky": "we", "children": [
        ("DeskScale.slider", {"side": "left"})
    ]})])
    style.configure("Desk.Horizontal.TScale", background=t["bg"])
    style.layout("Desk.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {
        "sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": 1, "sticky": "nsew"})]
    })])
    style.configure("Desk.Vertical.TScrollbar", background=t["input_border"], troughcolor=t["panel"],
                    bordercolor=t["input_border"], borderwidth=0, arrowsize=8,
                    lightcolor=t["input_border"], darkcolor=t["input_border"])
    style.map("Desk.Vertical.TScrollbar", background=[("active", t["muted"])])
    style.configure("Desk.Treeview", rowheight=30, font=FONT_BODY, borderwidth=0, relief="flat",
                    background=t["panel"], fieldbackground=t["panel"], foreground=t["text"],
                    bordercolor=t["panel"], lightcolor=t["panel"], darkcolor=t["panel"])
    style.map("Desk.Treeview", background=[("selected", t["selected"])],
              foreground=[("selected", t["selection_text"])], bordercolor=[("focus", t["focus"])])


def _center(widget, parent, width, height):
    left, top, right, bottom = win_api.work_area(parent)
    px, py, pw, ph = parent.winfo_rootx(), parent.winfo_rooty(), parent.winfo_width(), parent.winfo_height()
    widget.geometry(f"{width}x{height}")
    widget.deiconify()
    widget.update_idletasks()
    frame_x, frame_y = win_api.window_position(widget)
    edge = max(0, widget.winfo_rootx() - frame_x)
    caption = max(0, widget.winfo_rooty() - frame_y)
    frame_width, frame_height = width + 2 * edge, height + caption + edge
    x = px + (pw - frame_width) // 2
    y = py + (ph - frame_height) // 2
    if right - left > frame_width and bottom - top > frame_height:
        x = max(left + SM, min(x, right - frame_width - SM))
        y = max(top + SM, min(y, bottom - frame_height - SM))
    else:
        x, y = left, top
    win_api.place_window(widget, x, y)


def _round(canvas, bounds, radius, fill, outline=""):
    x0, y0, x1, y1 = bounds
    points = (x0, y0 + radius, x0, y0, x0 + radius, y0, x1 - radius, y0, x1, y0, x1, y0 + radius,
              x1, y1 - radius, x1, y1, x1 - radius, y1, x0 + radius, y1, x0, y1, x0, y1 - radius)
    canvas.create_polygon(points, smooth=True, splinesteps=12, fill=fill, outline=outline)


def _ellipsize(text, width, font, *, middle=False):
    if font.measure(text) <= width:
        return text

    def abbreviated(length):
        if middle:
            return text[:(length + 1) // 2] + "…" + text[len(text) - length // 2:]
        return text[:length] + "…"

    start, last = 0, len(text)
    while start < last:
        length = (start + last + 1) // 2
        if font.measure(abbreviated(length)) <= width:
            start = length
        else:
            last = length - 1
    return abbreviated(start)


class ApplicationPicker(tk.Frame):
    """Editable path field with a keyboard-accessible, monitor-clamped list."""

    def __init__(self, dialog, variable, choices, theme):
        super().__init__(dialog, bg=theme["bg"], borderwidth=0)
        self.dialog, self.variable, self.choices, self.theme = dialog, variable, choices, theme
        self.popup = None
        self.entry = ttk.Entry(self, textvariable=variable, style="Desk.TEntry", font=FONT_BODY)
        self.entry.pack(side="left", fill="x", expand=True)
        self.trigger = ttk.Button(self, text="⌄", width=2, style="Desk.TButton", command=self.toggle)
        self.trigger.pack(side="right", padx=(XS, 0))
        self.trigger.state(["!disabled"] if choices else ["disabled"])
        self.entry.bind("<Down>", self.open)
        self.entry.bind("<Alt-Down>", self.open)
        self.dialog.bind("<Button-1>", self._outside_click, add="+")
        self.dialog.bind("<Configure>", self._reposition, add="+")

    def toggle(self):
        if self.popup is None:
            self.open()
        else:
            self.close()
            self.entry.focus_set()

    def open(self, _event=None):
        if self.popup or not self.choices:
            return "break"
        t = self.theme
        self.popup = popup = tk.Toplevel(self)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.transient(self.dialog)
        popup.attributes("-topmost", True)
        shell = tk.Frame(popup, bg=t["border"], padx=1, pady=1)
        shell.pack(fill="both", expand=True)
        self.listing = listing = tk.Listbox(shell, bg=t["panel"], fg=t["text"],
                                            selectbackground=t["selected"], selectforeground=t["selection_text"],
                                            relief="flat", borderwidth=0, highlightthickness=0,
                                            height=min(len(self.choices), 7), font=FONT_BODY,
                                            exportselection=False, activestyle="none")
        if len(self.choices) > 7:
            scrollbar = ttk.Scrollbar(shell, command=listing.yview, style="Desk.Vertical.TScrollbar")
            scrollbar.pack(side="right", fill="y")
            listing.configure(yscrollcommand=scrollbar.set)
        listing.pack(fill="both", expand=True)
        self.labels = tuple(self.choices)
        font = tkfont.Font(root=popup, font=FONT_BODY)
        width = self.anchor_width() - 3 * SM
        listing.insert("end", *(_ellipsize(label, width, font, middle=True) for label in self.labels))
        index = self.labels.index(self.variable.get()) if self.variable.get() in self.choices else 0
        listing.selection_set(index)
        listing.activate(index)
        listing.see(index)
        listing.bind("<ButtonRelease-1>", self._choose)
        listing.bind("<Return>", self._choose)
        listing.bind("<Escape>", self._cancel)
        listing.bind("<Tab>", self._cancel)
        listing.bind("<Alt-Up>", self._cancel)
        popup.deiconify()
        popup.update_idletasks()
        self._reposition()
        listing.focus_force()
        return "break"

    def _reposition(self, event=None):
        if not self.popup or (event is not None and event.widget != self.dialog):
            return
        left, top, right, bottom = win_api.work_area(self)
        width = min(self.anchor_width(), right - left - 2 * SM)
        height = self.popup.winfo_reqheight()
        x = max(left + SM, min(self.winfo_rootx(), right - width - SM))
        y = self.winfo_rooty() + self.winfo_height() + XS
        if y + height + SM > bottom:
            y = max(top + SM, self.winfo_rooty() - height - XS)
        self.popup.geometry(f"{width}x{height}")
        self.popup.update_idletasks()
        win_api.place_window(self.popup, x, y)

    def anchor_width(self):
        width = self.winfo_width()
        return width if width > 1 else self.winfo_reqwidth()

    def _choose(self, _event=None):
        selection = self.listing.curselection()
        if selection:
            self.variable.set(self.labels[selection[0]])
        return self._cancel()

    def _cancel(self, _event=None):
        self.close()
        self.entry.focus_set()
        return "break"

    def close(self):
        if self.popup is not None:
            popup, self.popup = self.popup, None
            popup.destroy()

    def _outside_click(self, event):
        if self.popup and not str(event.widget).startswith(f"{self}."):
            self.close()


class SettingsWindow(tk.Toplevel):
    def __init__(self, owner, app_name):
        super().__init__(owner.root)
        self.withdraw()
        self.owner = owner
        self.title(f"{app_name} 设置")
        self.minsize(548, 430)
        self.attributes("-topmost", True)
        self.palette_widgets = []
        self.skin_cards = {}
        self.hover_card = None
        self.draft = copy.deepcopy(owner.config)
        self.selected = None
        self.dirty = False
        self.loading = False
        self.notice_timer = None
        self.notice_role = "muted"
        self.theme = owner.theme
        self.register(self, bg="bg")
        self.bind("<Escape>", lambda _: self.close())
        self.bind("<Control-Return>", lambda _: self.save())
        self.protocol("WM_DELETE_WINDOW", self.close)

        header = self.frame(self)
        header.pack(fill="x", padx=EDGE, pady=(LG, MD))
        self.label(header, "设置", font=(*FONT_TITLE, "bold"), role="text").pack(side="left")
        ttk.Button(header, text="使用帮助", style="Desk.TButton", command=self.help).pack(side="right")
        self.notebook = ttk.Notebook(self, style="Desk.TNotebook")
        self.notebook.enable_traversal()
        self.bindings_page = self.frame(self.notebook)
        self.appearance_page = self.frame(self.notebook)
        self.notebook.add(self.bindings_page, text="提示内容")
        self.notebook.add(self.appearance_page, text="外观")
        self.build_bindings()
        self.build_appearance()

        footer = self.frame(self)
        footer.pack(side="bottom", fill="x", padx=EDGE, pady=(MD, LG))
        ttk.Button(footer, text="保存", style="Primary.Desk.TButton", command=self.save).pack(side="right")
        ttk.Button(footer, text="关闭", style="Desk.TButton", command=self.close).pack(side="right", padx=(0, SM))
        self.notice = self.label(footer, "", role="muted", font=FONT_SMALL)
        self.notice.pack(side="left", fill="x", expand=True, padx=(0, SM))
        self.notebook.pack(fill="both", expand=True, padx=EDGE)
        self.notebook.bind("<<NotebookTabChanged>>", self._tab_changed, add="+")
        self.refresh("")
        self.name_var.trace_add("write", self.mark_dirty)
        self.apply_theme(owner.theme)
        left, top, right, bottom = win_api.work_area(owner.root)
        _center(self, owner.root, min(724, max(548, right - left - 2 * EDGE)),
                min(504, max(430, bottom - top - 2 * EDGE)))
        self._title_theme(self)
        self.lift(owner.root)
        self.focus_force()
        self.update_notice()

    def register(self, widget, **roles):
        self.palette_widgets.append((widget, roles))
        widget.configure(**{option: self.color(role) for option, role in roles.items()})
        return widget

    def color(self, role):
        fallbacks = {"input": "panel", "success": "accent_ink", "danger": "accent_ink", "surface": "panel"}
        return self.theme.get(role, self.theme.get(fallbacks.get(role, "text")))

    def frame(self, parent, role="bg", **kwargs):
        return self.register(tk.Frame(parent, borderwidth=0, **kwargs), bg=role)

    def label(self, parent, text="", role="muted", font=FONT_BODY, surface="bg", **kwargs):
        return self.register(tk.Label(parent, text=text, font=font, borderwidth=0,
                                      anchor="w", **kwargs), bg=surface, fg=role)

    def build_bindings(self):
        main = self.frame(self.bindings_page)
        main.pack(fill="both", expand=True, pady=(MD, 0))
        left = self.frame(main, width=172)
        left.pack(side="left", fill="y", padx=(0, LG))
        left.pack_propagate(False)
        self.label(left, "应用", role="text", font=(*FONT_BODY, "bold")).pack(anchor="w", pady=(0, SM))
        actions = self.frame(left)
        actions.pack(side="bottom", fill="x", pady=(SM, 0))
        ttk.Button(actions, text="绑定应用", style="Desk.TButton", command=self.add_binding).pack(side="left")
        self.remove_button = ttk.Button(actions, text="移除", style="Desk.TButton", command=self.remove)
        self.remove_button.pack(side="right")
        list_frame = self.register(tk.Frame(left, padx=1, pady=1, borderwidth=0), bg="border")
        list_frame.pack(fill="both", expand=True)
        self.listing = ttk.Treeview(list_frame, show="tree", selectmode="browse", height=4, style="Desk.Treeview")
        self.listing.column("#0", width=120, minwidth=0, stretch=True)
        list_scroll = ttk.Scrollbar(list_frame, command=self.listing.yview, style="Desk.Vertical.TScrollbar")
        list_scroll.pack(side="right", fill="y")
        self.listing.configure(yscrollcommand=list_scroll.set)
        self.listing.pack(fill="both", expand=True)
        self.listing.bind("<<TreeviewSelect>>", self.select)
        self.listing.bind("<Configure>", self._fit_binding_names)

        right = self.frame(main)
        right.pack(side="left", fill="both", expand=True)
        self.name_var = tk.StringVar(self)
        self.process_var = tk.StringVar(self)
        self._small_font = tkfont.Font(root=self, font=FONT_SMALL)
        self._body_font = tkfont.Font(root=self, font=FONT_BODY)
        self.label(right, "显示名称", role="text", font=(*FONT_BODY, "bold")).pack(anchor="w", pady=(0, SM))
        self.name_entry = ttk.Entry(right, textvariable=self.name_var, font=FONT_BODY, style="Desk.TEntry", width=1)
        self.name_entry.pack(fill="x")
        self._source = self.label(right, "", font=FONT_SMALL, width=1)
        self._source.pack(fill="x", pady=(XS, MD))
        self._source.bind("<Configure>", self._fit_source)
        self._source.bind("<Button-3>", self._copy_source)
        heading = self.frame(right)
        heading.pack(fill="x", pady=(0, SM))
        self.label(heading, "提示内容", role="text", font=(*FONT_BODY, "bold")).pack(side="left")
        self.label(heading, "快捷键 | 说明", font=FONT_SMALL).pack(side="right")
        content = self.frame(right, "panel")
        content.pack(fill="both", expand=True)
        self.editor = self.register(tk.Text(content, relief="flat", borderwidth=0, highlightthickness=1,
                          wrap="word", font=FONT_BODY, padx=MD, pady=SM, width=1, height=3, undo=True),
                          bg="panel", fg="text", insertbackground="text", selectbackground="selected",
                          selectforeground="selection_text", highlightbackground="border", highlightcolor="focus")
        scrollbar = ttk.Scrollbar(content, command=self.editor.yview, style="Desk.Vertical.TScrollbar")
        scrollbar.pack(side="right", fill="y")
        self.editor.pack(side="left", fill="both", expand=True)
        self.editor.configure(yscrollcommand=scrollbar.set)
        self.editor.bind("<<Modified>>", self.editor_changed)
        self.editor.bind("<Control-Return>", self._save_key)

    def build_appearance(self):
        page = self.appearance_page
        self.label(page, "悬浮窗主题", role="text", font=(*FONT_BODY, "bold")).pack(anchor="w", pady=(MD, SM))
        cards = self.frame(page)
        cards.pack(fill="x")
        order = ("paper", "slate", "jade", "iris", "sand", "rose")
        for index, theme_id in enumerate(order):
            card = tk.Canvas(cards, width=104, height=74, highlightthickness=0,
                             borderwidth=0, cursor="hand2", takefocus=True)
            column = index % 3
            card.grid(row=index // 3, column=column, padx=(0, 0 if column == 2 else SM),
                      pady=(0, SM), sticky="ew")
            cards.grid_columnconfigure(column, weight=1, uniform="theme")
            card.bind("<ButtonRelease-1>", lambda _, key=theme_id: self.choose_theme(key))
            card.bind("<Return>", lambda _, key=theme_id: self.choose_theme(key))
            card.bind("<space>", lambda _, key=theme_id: self.choose_theme(key))
            card.bind("<Configure>", lambda _, key=theme_id: self.paint_card(key))
            card.bind("<FocusIn>", lambda _, key=theme_id: self.paint_card(key))
            card.bind("<FocusOut>", lambda _, key=theme_id: self.paint_card(key))
            card.bind("<Enter>", lambda _, key=theme_id: self._hover(key))
            card.bind("<Leave>", lambda _, key=theme_id: self._hover(None))
            self.skin_cards[theme_id] = card
        divider = self.frame(page, "border", height=1)
        divider.pack(fill="x", pady=(SM, MD))
        controls = self.frame(page)
        controls.pack(fill="x")
        self.label(controls, "悬浮窗不透明度", role="text", font=(*FONT_BODY, "bold")).pack(side="left")
        self.opacity_var = tk.DoubleVar(self, value=self.owner.config.get("opacity", OPACITY_DEFAULT))
        self.opacity_label = self.label(controls, f"{self.opacity_var.get():.0%}", role="text")
        self.opacity_label.pack(side="right")
        self.scale = ttk.Scale(page, from_=.55, to=1, variable=self.opacity_var,
                              style="Desk.Horizontal.TScale", command=self.preview_opacity)
        self.scale.pack(fill="x", pady=(SM, 0))
        self.scale.bind("<ButtonRelease-1>", lambda _: self.commit_opacity())
        self.scale.bind("<KeyRelease>", lambda _: self.commit_opacity())

    def _hover(self, key):
        previous, self.hover_card = self.hover_card, key
        if previous:
            self.paint_card(previous)
        if key:
            self.paint_card(key)

    def paint_card(self, theme_id):
        card = self.skin_cards[theme_id]
        t = get_theme(theme_id)
        selected = theme_id == self.owner.config.get("theme", DEFAULT_THEME)
        card.configure(bg=self.theme["bg"])
        card.delete("all")
        width = max(card.winfo_width(), 104)
        face = self.theme["selected"] if selected else self.theme["hover"] if self.hover_card == theme_id else self.theme["panel"]
        focused = self.focus_get() == card
        edge = self.theme["focus"] if focused or selected else self.theme["border"]
        _round(card, (1, 1, width - 1, 72), RADIUS_SMALL, face, edge)
        _round(card, (8, 8, width - 8, 45), 5, t["panel"], t["border"])
        card.create_rectangle(15, 15, 25, 25, fill=t["accent"], outline="")
        card.create_line(32, 19, min(width - 18, 73), 19, fill=t["accent_ink"], width=2)
        card.create_line(15, 34, min(width - 18, 87), 34, fill=t["input_border"], width=2)
        card.create_text(MD, 59, text=THEME_NAMES[theme_id], anchor="w",
                         fill=self.theme["text"], font=FONT_BODY)
        if selected:
            card.create_line(width - 25, 59, width - 22, 62, width - 16, 55,
                             fill=self.theme["accent_ink"], width=1.5, capstyle="round", joinstyle="round")

    def apply_theme(self, theme):
        self.theme = theme
        configure_styles(self.owner.root, theme)
        for widget, roles in self.palette_widgets:
            if widget.winfo_exists():
                widget.configure(**{option: self.color(role) for option, role in roles.items()})
        self.notice.configure(fg=self.color(self.notice_role))
        for key in self.skin_cards:
            self.paint_card(key)
        self._title_theme(self)

    def _title_theme(self, widget):
        win_api.set_title_theme(widget, self.theme["mode"] == "dark",
                                background=self.theme["bg"], foreground=self.theme["text"])

    def show_notice(self, text, role="success"):
        self.notice_role = role
        self.notice.configure(text=text, fg=self.color(role))
        if self.notice_timer:
            self.after_cancel(self.notice_timer)
        self.notice_timer = self.after(3600, self._resume_notice)

    def _resume_notice(self):
        self.notice_timer = None
        self.update_notice()

    def update_notice(self):
        if self.dirty:
            text = "有未保存的更改"
        elif not self.owner.hotkey.registered:
            text = "显示快捷键被占用，可双击程序恢复"
        elif self.notebook.select() == str(self.appearance_page):
            text = "外观更改会自动保存"
        else:
            text = ""
        self.notice_role = "muted"
        self.notice.configure(text=text, fg=self.color("muted"))

    def _tab_changed(self, _event):
        if not self.notice_timer:
            self.update_notice()

    def choose_theme(self, theme_id):
        if theme_id != self.owner.config.get("theme", DEFAULT_THEME) and self.owner.save_appearance(theme=theme_id):
            self.show_notice("主题已保存")

    def preview_opacity(self, _=None):
        value = self.opacity_var.get()
        self.opacity_label.configure(text=f"{value:.0%}")
        self.owner.root.attributes("-alpha", round(value, 2))

    def commit_opacity(self):
        value = round(self.opacity_var.get(), 2)
        if value == self.owner.config.get("opacity", OPACITY_DEFAULT):
            return
        if self.owner.save_appearance(opacity=value):
            self.show_notice("不透明度已保存")
        else:
            self.opacity_var.set(self.owner.config.get("opacity", OPACITY_DEFAULT))
            self.preview_opacity()

    def mark_dirty(self, *_):
        if not self.loading and not self.dirty:
            self.dirty = True
            self.update_notice()

    def editor_changed(self, _):
        if self.editor.edit_modified():
            self.mark_dirty()
            self.editor.edit_modified(False)

    def stash(self):
        if self.selected is None:
            return
        text = self.editor.get("1.0", "end-1c")
        if self.selected == "":
            self.draft["fallback"] = text
        else:
            self.draft["profiles"][self.selected] = {
                "name": self.name_var.get().strip() or self.selected, "text": text
            }

    def _fit_source(self, _event=None):
        text = self.process_var.get()
        width = self._source.winfo_width() - XS
        if width >= SM:
            self._source.configure(text=_ellipsize(text, width, self._small_font, middle=True))

    def _fit_binding_names(self, _event=None):
        width = max(SM, self.listing.winfo_width() - 2 * SM)
        for index, key in enumerate(self.keys):
            name = self.draft["profiles"][key]["name"] if key else "通用提示"
            text = _ellipsize(" ".join(name.split()), width, self._body_font)
            self.listing.item(str(index), text="  " + text)

    def _copy_source(self, _event):
        if self.selected:
            self.clipboard_clear()
            self.clipboard_append(self.selected)
            self.show_notice("程序路径已复制")

    def select(self, _=None):
        selected = self.listing.selection()
        if not selected:
            return
        key = self.keys[int(selected[0])]
        if key == self.selected:
            return
        self.stash()
        self.selected = key
        self.loading = True
        self.name_entry.configure(state="normal")
        self.name_var.set(self.draft["profiles"][key]["name"] if key else "通用提示")
        self.name_entry.configure(state="normal" if key else "readonly")
        self.remove_button.state(["!disabled"] if key else ["disabled"])
        self.process_var.set(key or "未指定专属提示时显示")
        self._fit_source()
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", self.draft["profiles"][key]["text"] if key else self.draft["fallback"])
        self.editor.edit_modified(False)
        self.editor.edit_reset()
        self.loading = False

    def refresh(self, key=""):
        self.keys = [""] + sorted(self.draft["profiles"])
        self.listing.delete(*self.listing.get_children())
        for index in range(len(self.keys)):
            self.listing.insert("", "end", iid=str(index))
        self._fit_binding_names()
        index = str(self.keys.index(key))
        self.listing.selection_set(index)
        self.listing.focus(index)
        self.listing.see(index)
        self.select()

    def _save_key(self, _event):
        self.save()
        return "break"

    def save(self):
        self.stash()
        old = self.owner.config
        updated = copy.deepcopy(old)
        updated["profiles"] = copy.deepcopy(self.draft["profiles"])
        updated["fallback"] = self.draft["fallback"]
        self.owner.config = updated
        if self.owner.persist():
            self.dirty = False
            key, self.selected = self.selected, None
            self.refresh(key or "")
            if hasattr(self.owner, "refresh_note"):
                self.owner.refresh_note()
            self.show_notice("提示已保存")
        else:
            self.owner.config = old
            self.show_notice("保存失败，内容仍在编辑器中", "danger")

    def _dialog(self, title):
        dialog = tk.Toplevel(self)
        dialog.withdraw()
        dialog.title(title)
        dialog.configure(bg=self.theme["bg"])
        dialog.resizable(False, False)
        dialog.transient(self)
        return dialog

    def _show_dialog(self, dialog, width, height, focus):
        _center(dialog, self, width, height)
        self._title_theme(dialog)
        dialog.grab_set()
        focus.focus_set()

    def add_binding(self):
        dialog = self._dialog("绑定应用")
        t = self.theme
        heading = tk.Label(dialog, text="绑定应用", bg=t["bg"], fg=t["text"], font=(*FONT_TITLE, "bold"))
        heading.pack(anchor="w", padx=LG, pady=(LG, SM))
        tk.Label(dialog, text="选择运行中的应用，或输入程序名、完整路径。",
                 bg=t["bg"], fg=t["muted"], font=FONT_BODY).pack(anchor="w", padx=LG)
        choices = {}
        for item in win_api.running_apps():
            title = " ".join(item["title"].split())
            label = f"{title[:32]}{'…' if len(title) > 32 else ''}  ·  {item['process']}"
            unique = label
            suffix = 2
            while unique in choices:
                unique = f"{label} ({suffix})"
                suffix += 1
            choices[unique] = item
        current_label = next((label for label, item in choices.items()
                              if self.owner.current and item["path"] == self.owner.current["path"]), "")
        process = tk.StringVar(dialog, value=current_label)
        picker = ApplicationPicker(dialog, process, choices, t)
        picker.pack(fill="x", padx=LG, pady=(MD, XS))
        hint = "例如 anki.exe" if choices else "可直接填写程序名，例如 anki.exe"
        helper = tk.Label(dialog, text=hint, bg=t["bg"], fg=t["muted"], font=FONT_SMALL)
        helper.pack(anchor="w", padx=LG)

        def browse():
            picker.close()
            filename = filedialog.askopenfilename(parent=dialog, title="选择应用程序",
                                                  filetypes=[("应用程序", "*.exe")])
            if filename:
                process.set(filename)

        def add():
            picker.close()
            chosen = choices.get(process.get())
            raw = chosen["path"] if chosen else process.get().strip().strip('"')
            key = raw.replace("/", "\\").casefold()
            if not key.endswith(".exe") or len(key) <= 4 or any(c in key for c in '*?"<>|'):
                helper.configure(text="请选择应用，或填写以 .exe 结尾的程序名或路径。", fg=self.color("danger"))
                picker.entry.focus_set()
                return "break"
            self.stash()
            if key not in self.draft["profiles"]:
                name = "Anki" if chosen and "anki" in chosen["title"].casefold() else Path(raw).stem
                self.draft["profiles"][key] = {"name": name, "text": ""}
                self.mark_dirty()
            self.selected = None
            self.refresh(key)
            dialog.destroy()
            self.editor.focus_set()
            return "break"

        process.trace_add("write", lambda *_: helper.configure(text=hint, fg=t["muted"]))
        actions = tk.Frame(dialog, bg=t["bg"])
        actions.pack(side="bottom", fill="x", padx=LG, pady=(SM, LG))
        ttk.Button(actions, text="选择文件", style="Desk.TButton", command=browse).pack(side="left")
        ttk.Button(actions, text="绑定", style="Primary.Desk.TButton", command=add).pack(side="right")
        ttk.Button(actions, text="取消", style="Desk.TButton", command=dialog.destroy).pack(side="right", padx=(0, SM))
        dialog.bind("<Return>", lambda _: add())
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        self._show_dialog(dialog, min(512, self.winfo_width() - EDGE), 206, picker.entry)

    def _message(self, title, text, primary, confirm=False):
        dialog = self._dialog(title)
        width = min(438, self.winfo_width() - EDGE)
        t = self.theme
        tk.Label(dialog, text=title, bg=t["bg"], fg=t["text"], font=(*FONT_TITLE, "bold")).pack(
            anchor="w", padx=LG, pady=(LG, MD))
        tk.Label(dialog, text=text, bg=t["bg"], fg=t["muted"], font=FONT_BODY, justify="left",
                 wraplength=width - 2 * LG).pack(anchor="w", padx=LG)
        result = False

        def accept():
            nonlocal result
            result = True
            dialog.destroy()

        actions = tk.Frame(dialog, bg=t["bg"])
        actions.pack(fill="x", padx=LG, pady=(LG, LG))
        focus = ttk.Button(actions, text=primary, style="Primary.Desk.TButton", command=accept)
        focus.pack(side="right")
        if confirm:
            focus = ttk.Button(actions, text="取消", style="Desk.TButton", command=dialog.destroy)
            focus.pack(side="right", padx=(0, SM))
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.update_idletasks()
        self._show_dialog(dialog, width, dialog.winfo_reqheight(), focus)
        self.wait_window(dialog)
        return result

    def remove(self):
        key = self.selected
        if not key:
            return
        name = self.draft["profiles"][key]["name"]
        if self._message("移除绑定", f"移除「{name[:40]}{'…' if len(name) > 40 else ''}」的绑定和提示内容？",
                         "移除", confirm=True):
            del self.draft["profiles"][key]
            self.mark_dirty()
            self.selected = None
            self.refresh()

    def help(self):
        self._message("使用帮助", "左键点击托盘图标可选择显示内容。悬停组件后点击齿轮进入编辑。\n"
                      "拖动编辑框标题可移动位置，右键可保存并退出编辑。\n\n"
                      "计时模式中，点击数字可开始或暂停。按 Ctrl + Alt + H 显示或隐藏组件。", "知道了")

    def close(self):
        if self.editor.edit_modified():
            self.mark_dirty()
        if self.dirty and not self._message("放弃未保存的更改？", "本次修改的提示内容将被丢弃。",
                                           "放弃并关闭", confirm=True):
            return
        self.commit_opacity_if_changed()
        if self.notice_timer:
            self.after_cancel(self.notice_timer)
            self.notice_timer = None
        self.destroy()
        self.owner.settings = None

    def commit_opacity_if_changed(self):
        value = round(self.opacity_var.get(), 2)
        if value != self.owner.config.get("opacity", OPACITY_DEFAULT):
            self.owner.save_appearance(opacity=value)
