"""Settings and application picker for NotePop."""
import base64
import copy
import math
import struct
import tkinter as tk
import tkinter.font as tkfont
import zlib
from functools import lru_cache, partial
from pathlib import Path
from tkinter import filedialog, ttk

from PIL import Image, ImageDraw, ImageTk

import win_api
from component_page import ComponentPage
from glyph_bitmap import text_mask
from model import binding_key, profile_key
from overlay import rounded
from settings_controls import (
    _ellipsize,
    configure_settings_styles,
    configure_theme_choices,
    settings_palette,
    sync_scrollbar,
    watch_write,
)
from themes import (
    DEFAULT_THEME,
    FONT_BODY,
    FONT_SMALL,
    FONT_TITLE,
    RADIUS_SMALL,
    SPACE,
    THEME_NAMES,
)

XS, SM, MD, LG, EDGE = SPACE
OPACITY_DEFAULT = 1.0


@lru_cache(maxsize=128)
def _png(fill, edge, radius, *, tile=(24, 6)):
    """Make a nine-slice plate with a center large enough for fast ttk tiling."""
    def rgb(color):
        return tuple(bytes.fromhex(color.lstrip("#")))

    def chunk(kind, payload):
        content = kind + payload
        return struct.pack(">I", len(payload)) + content + struct.pack(">I", zlib.crc32(content))

    solid, border = rgb(fill), rgb(edge)
    tile_width, tile_height = tile
    margin = radius + 1
    width, height = 2 * margin + tile_width, 2 * margin + tile_height

    def pixel(dx, dy):
        distance = math.hypot(dx, dy) - radius
        alpha = max(0, min(1, .5 - distance))
        inside = max(0, min(1, -.5 - distance))
        weight = inside / alpha if alpha else 0
        return bytes([round(a * weight + b * (1 - weight)) for a, b in zip(solid, border)]
                     + [round(255 * alpha)])

    # Only the corners need per-pixel calculations. The center and straight
    # edges repeat, both in this source image and when ttk paints a widget.
    border_rows = []
    for y in range(margin):
        dy = max(0, radius - .5 - y)
        side = [pixel(max(0, radius - .5 - x), dy) for x in range(margin)]
        border_rows.append(b"\0" + b"".join(side) + side[-1] * tile_width + b"".join(reversed(side)))
    rows = b"".join(border_rows) + border_rows[-1] * tile_height + b"".join(reversed(border_rows))
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    return base64.b64encode(data + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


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


def bind_caption(window, *widgets):
    """Keep the draggable caption reachable when released between displays."""
    origin = None

    def start(event):
        nonlocal origin
        x, y = win_api.window_position(window)
        origin = (event.x_root - x, event.y_root - y)

    def move(event):
        if origin is not None:
            win_api.place_window(window, event.x_root - origin[0], event.y_root - origin[1])

    def release(_event):
        nonlocal origin
        if origin is not None:
            origin = None
            x, y = win_api.window_position(window)
            width, height = window.winfo_width(), window.winfo_height()
            location = win_api.clamp_window(window, x, y, width, height, margin=4)
            win_api.place_window(window, *location)

    for widget in widgets:
        widget.bind("<ButtonPress-1>", start)
        widget.bind("<B1-Motion>", move)
        widget.bind("<ButtonRelease-1>", release)


class ApplicationPicker(tk.Frame):
    """Editable path field with a keyboard-accessible, monitor-clamped list."""

    def __init__(self, dialog, variable, choices, theme):
        super().__init__(dialog, bg=theme["bg"], borderwidth=0)
        self.dialog, self.variable, self.choices, self.theme = dialog, variable, choices, theme
        self.popup = None
        self.entry = ttk.Entry(self, textvariable=variable, style="Workbench.TEntry", font=FONT_BODY)
        self.entry.pack(side="left", fill="x", expand=True)
        self.trigger = ttk.Button(self, text="⌄", width=2, style="Workbench.TButton", command=self.toggle)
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
        popup.protocol("WM_DELETE_WINDOW", self._cancel)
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
            scrollbar = ttk.Scrollbar(shell, command=listing.yview, style="Workbench.Vertical.TScrollbar")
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
        popup.update_idletasks()
        self._reposition()
        popup.deiconify()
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
        self.skin_var = tk.StringVar(self)
        self.draft = {"profiles": copy.deepcopy(owner.config["profiles"]),
                      "fallback": owner.config["fallback"]}
        self.selected = None
        self.dirty = False
        self.loading = False
        self.notice_timer = None
        self.notice_role = "muted"
        self.theme = owner.theme
        self.colors = settings_palette(self.theme)
        configure_settings_styles(owner.root, self.colors, _png)
        self.theme_buttons = {}
        self.theme_swatches = []
        self.opacity_var = tk.DoubleVar(self, value=owner.config.get("opacity", OPACITY_DEFAULT))
        self.opacity_label = None
        self.bind_palette(self, bg="bg")
        self.bind("<Escape>", lambda _: self.close())
        self.bind("<Control-Return>", lambda _: self.save())
        self.bind("<Control-s>", self._save_key)
        self.bind("<F1>", lambda _: self.help())
        self.protocol("WM_DELETE_WINDOW", self.close)

        self.build_header(app_name)
        self.make_frame(self, "border", height=1).pack(fill="x")
        self.notebook = ttk.Notebook(self, style="Workbench.TNotebook")
        self.notebook.enable_traversal()
        self.bindings_page = self.make_frame(self.notebook)
        self.components_page = self.make_frame(self.notebook)
        self.components: ComponentPage | None = None
        self.appearance_page = self.make_frame(self.notebook)
        self.notebook.add(self.bindings_page, text="提示内容")
        self.notebook.add(self.components_page, text="桌面组件")
        self.notebook.add(self.appearance_page, text="外观")
        self.build_bindings()

        footer_area = self.make_frame(self)
        footer_area.pack(side="bottom", fill="x")
        self.make_frame(footer_area, "border", height=1).pack(fill="x")
        footer = self.make_frame(footer_area)
        footer.pack(fill="x", padx=EDGE, pady=MD)
        self.save_button = ttk.Button(footer, text="保存", style="Primary.Workbench.TButton", command=self.save)
        self.save_button.pack(side="right")
        ttk.Button(footer, text="关闭", style="Ghost.Workbench.TButton", command=self.close).pack(side="right", padx=(0, SM))
        ttk.Button(footer, text="恢复备份…", style="Ghost.Workbench.TButton",
                   command=owner.restore_backup).pack(side="left", padx=(0, SM))
        self.notice = self.label(footer, "", role="muted", font=FONT_SMALL)
        self.notice.pack(side="left", fill="x", expand=True, padx=(0, SM))
        grip = ttk.Sizegrip(footer_area, style="Workbench.TSizegrip")
        grip.place(relx=1, rely=1, x=-XS, y=-XS, anchor="se")
        self.notebook.pack(fill="both", expand=True, padx=EDGE)
        self.notebook.bind("<<NotebookTabChanged>>", self._tab_changed, add="+")
        self.refresh(owner.note_target() if owner.widget == "text" else "")
        watch_write(self.name_entry, self.name_var, self._name_changed)
        self.update_notice()

    def present(self):
        anchor = self.owner.root
        left, top, right, bottom = win_api.work_area(anchor)
        width = min(816, max(548, right - left - 2 * EDGE))
        height = min(494, max(430, bottom - top - 2 * EDGE))
        self.geometry(f"{width}x{height}")
        self.update_idletasks()
        width, height = win_api.prepare_settings_frame(self)
        self._title_theme(self)
        x = anchor.winfo_rootx() + (anchor.winfo_width() - width) // 2
        y = anchor.winfo_rooty() + (anchor.winfo_height() - height) // 2
        x = max(left + SM, min(x, right - width - SM))
        y = max(top + SM, min(y, bottom - height - SM))
        win_api.place_window(self, x, y)
        self.deiconify()
        self.lift()
        self.focus_force()

    def build_header(self, app_name):
        header = self.make_frame(self)
        header.pack(fill="x", padx=EDGE, pady=(SM, SM))
        brand = self.label(header, app_name, role="text", font=(*FONT_TITLE, "bold"))
        brand.pack(side="left")
        self.make_frame(header, "border", width=1, height=16).pack(side="left", padx=MD)
        title = self.label(header, "设置", font=FONT_SMALL)
        title.pack(side="left")
        bind_caption(self, header, brand, title)

        ttk.Button(header, text="×", style="Ghost.Workbench.TButton", command=self.close).pack(side="right")
        ttk.Button(header, text="使用帮助", style="Ghost.Workbench.TButton", command=self.help).pack(side="right", padx=(XS, SM))
        segment = ttk.Frame(header, style="SegmentGroup.Workbench.TFrame", padding=3)
        segment.pack(side="right")
        for key, label, fill, edge in (("paper", "白", "#ffffff", "#ababab"),
                                       ("slate", "黑", "#181818", "#777777")):
            swatch = tk.PhotoImage(master=self, width=10, height=10)
            swatch.put(((edge,) * 8,) * 8, to=(1, 1))
            swatch.put(((fill,) * 6,) * 6, to=(2, 2))
            self.theme_swatches.append(swatch)
            button = ttk.Button(segment, text=label, image=swatch, compound="left",
                                command=partial(self.choose_theme, key))
            button.pack(side="left", padx=(0, 1 if key == "paper" else 0))
            self.theme_buttons[key] = button
        self._update_theme_buttons()

    def _update_theme_buttons(self):
        selected = self.owner.config.get("theme", DEFAULT_THEME)
        if selected not in THEME_NAMES:
            selected = DEFAULT_THEME
        self.skin_var.set(selected)
        for key, button in self.theme_buttons.items():
            style = "Selected.Segment.Workbench.TButton" if key == selected else "Segment.Workbench.TButton"
            button.configure(style=style)

    def bind_palette(self, widget, **roles):
        self.palette_widgets.append((widget, roles))
        widget.configure(**{option: self.color(role) for option, role in roles.items()})
        return widget

    def color(self, role):
        fallbacks = {"input": "panel", "success": "accent_ink", "danger": "accent_ink", "surface": "panel"}
        return self.colors.get(role, self.colors.get(fallbacks.get(role, "text")))

    def make_frame(self, parent, role="bg", **kwargs):
        return self.bind_palette(tk.Frame(parent, borderwidth=0, **kwargs), bg=role)

    def label(self, parent, text="", role="muted", font=FONT_BODY, surface="bg", **kwargs):
        return self.bind_palette(tk.Label(parent, text=text, font=font, borderwidth=0,
                                      anchor="w", **kwargs), bg=surface, fg=role)

    def build_bindings(self):
        self.make_frame(self.bindings_page, "border", height=1).pack(fill="x")
        main = self.make_frame(self.bindings_page)
        main.pack(fill="both", expand=True, pady=(16, 16))
        left = ttk.Frame(main, width=196, padding=(13, 14), style="Sidebar.Workbench.TFrame")
        left.pack(side="left", fill="y", padx=(0, EDGE))
        left.pack_propagate(False)
        self.label(left, "应用", surface="sidebar", font=(*FONT_SMALL, "bold")).pack(anchor="w", padx=XS, pady=(0, SM))
        actions = self.make_frame(left, "sidebar")
        actions.pack(side="bottom", fill="x", pady=(SM, 0))
        self.make_frame(actions, "sidebar_border", height=1).pack(fill="x", pady=(0, SM))
        ttk.Button(actions, text="＋ 绑定应用", style="Sidebar.Workbench.TButton", command=self.add_binding).pack(side="left")
        self.remove_button = ttk.Button(actions, text="移除", style="Sidebar.Ghost.Workbench.TButton", command=self.remove)
        self.remove_button.pack(side="left", padx=(XS, 0))
        list_frame = self.make_frame(left, "sidebar")
        list_frame.pack(fill="both", expand=True)
        self.binding_icons = {}
        self.binding_width = 0
        self.listing = ttk.Treeview(list_frame, columns=("selected",), show="tree", selectmode="browse",
                                    height=4, style="Workbench.Treeview")
        self.listing.column("#0", width=130, minwidth=0, stretch=True)
        self.listing.column("selected", width=23, minwidth=23, stretch=False, anchor="center")
        list_scroll = ttk.Scrollbar(list_frame, command=self.listing.yview, style="Workbench.Vertical.TScrollbar")
        list_scroll.grid(row=0, column=1, sticky="ns")
        self.listing.configure(yscrollcommand=lambda a, b: sync_scrollbar(list_scroll, a, b))
        self.listing.grid(row=0, column=0, sticky="nsew")
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        self.listing.bind("<<TreeviewSelect>>", self.select)
        self.listing.bind("<Configure>", self._fit_binding_names)

        right = self.make_frame(main)
        right.pack(side="left", fill="both", expand=True)
        self.name_var = tk.StringVar(self)
        self.process_var = tk.StringVar(self)
        self._small_font = tkfont.Font(root=self, font=FONT_SMALL)
        self._body_font = tkfont.Font(root=self, font=FONT_BODY)
        self._title_font = tkfont.Font(root=self, font=(*FONT_TITLE, "bold"))
        self._heading = self.label(right, "", role="text", font=(*FONT_TITLE, "bold"), width=1)
        self._heading.pack(fill="x", pady=(0, SM))
        self._heading.bind("<Configure>", self._fit_title)
        self.name_row = self.make_frame(right)
        self.label(self.name_row, "显示名称", role="text", font=(*FONT_BODY, "bold")).pack(anchor="w", pady=(0, XS))
        self.name_entry = ttk.Entry(self.name_row, textvariable=self.name_var, font=FONT_BODY,
                                    style="Workbench.TEntry", width=1)
        self.name_entry.pack(fill="x")
        self._source = self.label(right, "", font=FONT_SMALL, width=1)
        self._source.pack(fill="x", pady=(XS, MD))
        self._source.bind("<Configure>", self._fit_source)
        self._source.bind("<Button-3>", self._copy_source)
        self._source.bind("<Button-1>", self._copy_source)
        heading = self.make_frame(right)
        heading.pack(fill="x", pady=(0, SM))
        self.label(heading, "提示内容", role="text", font=(*FONT_BODY, "bold")).pack(side="left")
        self.format_hint = self.label(heading, font=FONT_SMALL)
        self.format_hint.pack(side="right")
        self.editor_shell = self.bind_palette(tk.Canvas(right, borderwidth=0, highlightthickness=0, height=1, width=1), bg="bg")
        self.editor_shell.pack(fill="both", expand=True)
        content = self.make_frame(self.editor_shell, "panel")
        content.place(x=6, y=6, relwidth=1, relheight=1, width=-12, height=-12)
        self.editor = self.bind_palette(tk.Text(content, relief="flat", borderwidth=0, highlightthickness=0,
                          wrap="word", font=FONT_BODY, padx=6, pady=5, width=1, height=3, undo=True),
                          bg="panel", fg="text", insertbackground="text", selectbackground="selected",
                          selectforeground="selection_text")
        scrollbar = ttk.Scrollbar(content, command=self.editor.yview, style="Workbench.Vertical.TScrollbar")
        scrollbar.grid(row=0, column=1, sticky="ns", padx=(XS, 2))
        self.editor.grid(row=0, column=0, sticky="nsew")
        content.columnconfigure(0, weight=1)
        content.rowconfigure(0, weight=1)
        self.editor.configure(yscrollcommand=lambda a, b: sync_scrollbar(scrollbar, a, b))
        self.editor.bind("<<Modified>>", self.editor_changed)
        self.editor.bind("<Control-Return>", self._save_key)
        self.editor.bind("<Control-s>", self._save_key)
        self.editor.bind("<FocusIn>", self._draw_editor_shell)
        self.editor.bind("<FocusOut>", self._draw_editor_shell)
        self.editor_shell.bind("<Configure>", self._draw_editor_shell)

    def _draw_editor_shell(self, _event=None):
        canvas = self.editor_shell
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if min(width, height) < 2 * RADIUS_SMALL:
            return
        edge = "focus" if self.focus_get() == self.editor else "input_border"
        canvas.delete("border")
        shape = rounded(canvas, 1, 1, width - 1, height - 1, RADIUS_SMALL,
                        fill=self.color("panel"), outline=self.color(edge))
        canvas.addtag_withtag("border", shape)

    def build_appearance(self):
        page = self.appearance_page
        self.make_frame(page, "border", height=1).pack(fill="x")
        self.label(page, "悬浮窗主题", role="text", font=(*FONT_BODY, "bold")).pack(anchor="w", pady=(MD, SM))
        cards = self.make_frame(page)
        cards.pack(fill="x")
        order = ("paper", "slate", "jade", "iris", "sand", "rose")
        configure_theme_choices(self.owner.root, self.color("bg"), _png)
        for index, theme_id in enumerate(order):
            card = ttk.Radiobutton(cards, text=THEME_NAMES[theme_id], value=theme_id,
                                   variable=self.skin_var, style=f"{theme_id}.Choice.TRadiobutton",
                                   command=partial(self.choose_theme, theme_id), cursor="hand2", takefocus=True)
            column = index % 3
            card.grid(row=index // 3, column=column, padx=(0, 0 if column == 2 else SM),
                      pady=(0, SM), sticky="ew")
            cards.grid_columnconfigure(column, weight=1, uniform="theme")
            card.bind("<Return>", lambda event: event.widget.invoke() or "break")
            for key, step in (("Left", -1), ("Right", 1), ("Up", -3), ("Down", 3)):
                card.bind(f"<{key}>", partial(self.focus_card, order[(index + step) % len(order)]))
            self.skin_cards[theme_id] = card
        divider = self.make_frame(page, "border", height=1)
        divider.pack(fill="x", pady=(SM, MD))
        controls = self.make_frame(page)
        controls.pack(fill="x")
        self.label(controls, "主组件不透明度", role="text", font=(*FONT_BODY, "bold")).pack(side="left")
        self.opacity_label = self.label(controls, f"{self.opacity_var.get():.0%}", role="text")
        self.opacity_label.pack(side="right")
        self.scale = ttk.Scale(page, from_=.55, to=1, variable=self.opacity_var,
                              style="Workbench.Horizontal.TScale", command=self.preview_opacity)
        self.scale.pack(fill="x", pady=(SM, 0))
        self.scale.bind("<ButtonRelease-1>", lambda _: self.commit_opacity())
        self.scale.bind("<KeyRelease>", lambda _: self.commit_opacity())
        for key, amount in (("Left", -.01), ("Right", .01), ("Down", -.01), ("Up", .01)):
            self.scale.bind(f"<{key}>", partial(self.adjust_opacity, amount))

    def adjust_opacity(self, step, _event):
        self.opacity_var.set(round(min(1, max(.55, self.opacity_var.get() + step)), 2))
        self.preview_opacity()
        return "break"

    def focus_card(self, key, _event):
        self.skin_cards[key].focus_set()
        return "break"

    def apply_theme(self, theme):
        self.theme = theme
        self.colors = settings_palette(theme)
        configure_settings_styles(self.owner.root, self.colors, _png)
        for widget, roles in self.palette_widgets:
            if widget.winfo_exists():
                widget.configure(**{option: self.color(role) for option, role in roles.items()})
        self.notice.configure(fg=self.color(self.notice_role))
        self._update_theme_buttons()
        self.binding_icons.clear()
        self._fit_binding_names()
        self._draw_editor_shell()
        if self.components:
            self.components.apply_theme()
        if self.skin_cards:
            configure_theme_choices(self.owner.root, self.color("bg"), _png)
        self._title_theme(self)

    def _title_theme(self, widget):
        win_api.set_title_theme(widget, self.theme["mode"] == "dark",
                                background=self.color("bg"), foreground=self.color("text"),
                                border=self.color("border") if widget is self else None)

    def show_notice(self, text, role="success"):
        if self.dirty and role == "success":
            text += " · 提示内容未保存"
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
        elif not self.owner.hotkey.edit_registered:
            text = "编辑快捷键被占用，可点击齿轮编辑"
        elif self.notebook.select() == str(self.appearance_page):
            text = "外观更改会自动保存"
        elif self.notebook.select() == str(self.components_page):
            text = "组件更改会自动保存"
        elif self.selected and self.owner.mode == "fixed":
            text = "切换至「跟随应用」后显示专属提示"
        else:
            text = ""
        self.notice_role = "muted"
        self.notice.configure(text=text, fg=self.color("muted"))

    def _tab_changed(self, _event):
        selected = self.notebook.select()
        if not self.skin_cards and selected == str(self.appearance_page):
            self.build_appearance()
        if selected == str(self.components_page):
            self._ensure_components().refresh()
        self.save_button.state(("disabled",) if selected == str(self.components_page) and not self.dirty
                               else ("!disabled",))
        if not self.notice_timer:
            self.update_notice()

    def _ensure_components(self):
        if self.components is None:
            self.components = ComponentPage(self, self.components_page)
        return self.components

    def show_components(self):
        page = self._ensure_components()
        self.notebook.select(self.components_page)
        page.refresh()
        page.focus_list()

    def sync_opacity(self):
        value = self.owner.config.get("opacity", OPACITY_DEFAULT)
        self.opacity_var.set(value)
        if self.opacity_label is not None:
            self.opacity_label.configure(text=f"{value:.0%}")

    def choose_theme(self, theme_id, _event=None):
        if theme_id == self.owner.config.get("theme", DEFAULT_THEME):
            return
        if self.owner.save_appearance(theme=theme_id):
            self.show_notice("主题已保存")
        else:
            self._update_theme_buttons()

    def preview_opacity(self, _=None):
        value = self.opacity_var.get()
        if self.opacity_label is not None:
            self.opacity_label.configure(text=f"{value:.0%}")
        self.owner.preview_opacity(round(value, 2))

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
            self.save_button.state(("!disabled",))
            if self.notice_timer:
                self.after_cancel(self.notice_timer)
                self.notice_timer = None
            self.update_notice()

    def _name_changed(self, *_):
        if not self.loading:
            self.mark_dirty()
            self._fit_title()

    def editor_changed(self, _):
        if self.editor.edit_modified():
            self.mark_dirty()
            self.editor.edit_modified(False)

    def stash(self):
        if self.selected is None:
            return
        # Tk queues <<Modified>>. A selection or Ctrl+S can arrive before it.
        if self.editor.edit_modified():
            self.mark_dirty()
        text = self.editor.get("1.0", "end-1c")
        if self.selected == "":
            self.draft["fallback"] = text
        else:
            key = self.selected
            previous = self.draft["profiles"][key]
            name = self.name_var.get().strip() or key
            self.draft["profiles"][key] = {**previous, "name": name, "text": text}
            if name != previous["name"]:
                self._fit_binding_name(self.profile_keys.index(key), key)

    def _fit_title(self, _event=None):
        name = " ".join(self.name_var.get().split()) or self.selected or "通用提示"
        width = self._heading.winfo_width()
        if width > XS:
            self._heading.configure(text=_ellipsize(name, width - XS, self._title_font))

    def _fit_source(self, _event=None):
        text = self.process_var.get()
        width = self._source.winfo_width() - XS
        if width >= SM:
            self._source.configure(text=_ellipsize(text, width, self._small_font, middle=True))

    def _fit_binding_names(self, _event=None):
        if self.listing.winfo_width() <= 1:
            # The first Configure event supplies the real available width.
            return
        width = max(SM, self.listing.column("#0", "width") - 42)
        if _event is not None and self.binding_width == width:
            return
        self.binding_width = width
        for index, key in enumerate(self.profile_keys):
            self._fit_binding_name(index, key)

    def _fit_binding_name(self, index, key):
        name = self.draft["profiles"][key]["name"] if key else "通用提示"
        text = _ellipsize(" ".join(name.split()), self.binding_width, self._body_font)
        initial = (name.strip() or key)[:1].upper() if key else ""
        self.listing.item(str(index), text="  " + text, image=self._binding_icon(initial))

    def _binding_icon(self, initial):
        if initial in self.binding_icons:
            return self.binding_icons[initial]
        image = Image.new("RGBA", (27, 24))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((3, 0, 26, 23), radius=6, fill=self.color("input"),
                               outline=self.color("input_border"))
        ink = self.color("text")
        if initial:
            glyph = text_mask(initial, FONT_BODY[0], 12, bold=True)
            mask = Image.frombytes("L", (glyph.width, glyph.height), glyph.pixels)
            if mask.getbbox():
                mask = mask.crop(mask.getbbox())
                image.paste(ink, (3 + (24 - mask.width) // 2, (24 - mask.height) // 2), mask)
        else:
            for y in (8, 15):
                draw.line((10, y, 19, y), fill=ink)
        icon = self.binding_icons[initial] = ImageTk.PhotoImage(image, master=self)
        return icon

    def _copy_source(self, _event):
        if self.selected:
            self.clipboard_clear()
            self.clipboard_append(self.selected)
            self.show_notice("程序路径已复制")

    def select(self, _=None):
        selected = self.listing.selection()
        if not selected:
            return
        key = self.profile_keys[int(selected[0])]
        if key == self.selected:
            return
        self.stash()
        if self.selected in self.profile_keys:
            self.listing.set(str(self.profile_keys.index(self.selected)), "selected", "")
        self.listing.set(selected[0], "selected", "✓")
        self.selected = key
        self.loading = True
        self.name_entry.configure(state="normal")
        self.name_var.set(self.draft["profiles"][key]["name"] if key else "通用提示")
        self._fit_title()
        self.name_entry.configure(state="normal" if key else "readonly")
        if key:
            self.name_row.pack(fill="x", before=self._source)
        else:
            self.name_row.pack_forget()
        self.remove_button.state(["!disabled"] if key else ["disabled"])
        self.process_var.set(key or "固定便签和未绑定的应用会显示这段文字")
        self._source.configure(cursor="hand2" if key else "arrow")
        self._fit_source()
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", self.draft["profiles"][key]["text"] if key else self.draft["fallback"])
        self.editor.edit_modified(False)
        self.editor.edit_reset()
        self.editor.mark_set("insert", "1.0")
        if self.editor.winfo_ismapped():
            self.editor.yview_moveto(0)
        self.loading = False
        self.update_format_hint()

    def update_format_hint(self):
        shortcuts = self.selected or self.owner.mode == "application"
        self.format_hint.configure(text="快捷键  |  说明" if shortcuts else "保留空格和换行")
        if not self.notice_timer:
            self.update_notice()

    def refresh(self, key=""):
        self.profile_keys = [""] + sorted(self.draft["profiles"])
        self.listing.delete(*self.listing.get_children())
        for index in range(len(self.profile_keys)):
            self.listing.insert("", "end", iid=str(index))
        self._fit_binding_names()
        row = str(self.profile_keys.index(key))
        self.listing.selection_set(row)
        self.listing.focus(row)
        self.listing.see(row)
        self.select()

    def _save_key(self, _event):
        self.save()
        return "break"

    def save(self):
        if not self.dirty and self.notebook.select() == str(self.components_page):
            return
        self.stash()
        updated = {**self.owner.config, **copy.deepcopy(self.draft)}
        if self.owner.persist(updated):
            self.dirty = False
            self.editor.edit_modified(False)
            self.owner.refresh_note()
            self.owner.desktop.refresh("text")
            if self.components:
                self.components.refresh()
            if self.notebook.select() == str(self.components_page):
                self.save_button.state(("disabled",))
            self.show_notice("提示已保存")
        else:
            self.show_notice("保存失败，内容仍在编辑器中", "danger")

    def _dialog(self, title):
        dialog = tk.Toplevel(self)
        dialog.withdraw()
        dialog.title(title)
        dialog.configure(bg=self.color("bg"))
        dialog.resizable(False, False)
        dialog.transient(self)
        return dialog

    def _show_dialog(self, dialog, width, height, focus):
        dialog.update_idletasks()
        _center(dialog, self, width, max(height, dialog.winfo_reqheight()))
        self._title_theme(dialog)
        dialog.grab_set()
        focus.focus_set()

    def add_binding(self):
        dialog = self._dialog("绑定应用")
        t = self.colors
        tk.Label(dialog, text="选择运行中的应用，或输入程序名、完整路径。",
                 bg=t["bg"], fg=t["text"], font=FONT_BODY).pack(anchor="w", padx=LG, pady=(LG, 0))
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
            raw = chosen["path"] if chosen else process.get().strip()
            try:
                key = binding_key(raw)
            except ValueError as error:
                helper.configure(text=str(error), fg=self.color("danger"))
                picker.entry.focus_set()
                return "break"
            self.stash()
            key = profile_key(self.draft, key) or key
            if key not in self.draft["profiles"]:
                name = "Anki" if chosen and "anki" in chosen["title"].casefold() else Path(raw.strip('"')).stem
                self.draft["profiles"][key] = {"name": name, "text": ""}
                self.mark_dirty()
            self.selected = None
            self.refresh(key)
            dialog.destroy()
            self.editor.focus_set()
            return "break"

        watch_write(picker.entry, process, lambda *_: helper.configure(text=hint, fg=t["muted"]))
        actions = tk.Frame(dialog, bg=t["bg"])
        actions.pack(side="bottom", fill="x", padx=LG, pady=(SM, LG))
        ttk.Button(actions, text="选择文件", style="Workbench.TButton", command=browse).pack(side="left")
        ttk.Button(actions, text="绑定", style="Primary.Workbench.TButton", command=add).pack(side="right")
        ttk.Button(actions, text="取消", style="Ghost.Workbench.TButton", command=dialog.destroy).pack(side="right", padx=(0, SM))
        picker.entry.bind("<Return>", lambda _: add())
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        self._show_dialog(dialog, min(512, self.winfo_width() - EDGE), 178, picker.entry)

    def _message(self, title, text, primary, confirm=False):
        dialog = self._dialog(title)
        width = min(438, self.winfo_width() - EDGE)
        t = self.colors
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
        focus = ttk.Button(actions, text=primary, style="Primary.Workbench.TButton", command=accept)
        focus.pack(side="right")
        if confirm:
            focus = ttk.Button(actions, text="取消", style="Ghost.Workbench.TButton", command=dialog.destroy)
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
        self.stash()
        name = self.draft["profiles"][key]["name"]
        if self._message("移除绑定", f"移除「{name[:40]}{'…' if len(name) > 40 else ''}」的绑定和提示内容？",
                         "移除", confirm=True):
            del self.draft["profiles"][key]
            self.mark_dirty()
            self.selected = None
            self.refresh()

    def help(self):
        self._message("使用帮助", "左击托盘图标切换文字、倒计时和番茄钟。点击计时数字可开始或暂停。\n\n"
                      "右击托盘图标选择「番茄钟…」，填写专注和休息分钟数，点击「开始专注」。\n\n"
                      "右击托盘图标选择显示方式。固定便签一直显示通用提示，跟随应用会根据前台程序切换内容。\n\n"
                      "悬停文字，点击齿轮编辑。拖动工具栏左侧圆点移动位置，Ctrl + 滚轮缩放。F6 在文字和工具栏之间切换。\n\n"
                      "Ctrl + S 保存，Esc 取消。Ctrl + Alt + E 开始编辑，Ctrl + Alt + H 隐藏或显示全部浮窗。", "知道了")

    def close(self):
        if self.editor.edit_modified():
            self.mark_dirty()
        if self.dirty and not self._message("放弃未保存的更改？", "本次修改的提示内容将被丢弃。",
                                           "放弃并关闭", confirm=True):
            return
        self.commit_opacity()
        self.destroy()

    def destroy(self):
        # Tk also destroys child windows when the root closes, bypassing close().
        if self.components:
            self.components.close()
            self.components = None
        if self.notice_timer is not None:
            self.after_cancel(self.notice_timer)
            self.notice_timer = None
        if self.owner.settings is self:
            self.owner.settings = None
        super().destroy()
        self.binding_icons.clear()
        self.theme_swatches.clear()
        self.palette_widgets.clear()
