"""One lazy settings page for the desktop layout and live timer controls."""
import tkinter.font as tkfont
from functools import partial
from tkinter import ttk

from desktop_layout import WIDGET_NAMES, Builtin, views
from inline_editor import MenuItem
from model import MAX_SCALE, MIN_SCALE
from settings_controls import _ellipsize, sync_scrollbar
from themes import FONT_BODY, FONT_SMALL, SPACE, TEXT_EFFECT_NAMES
from tray_icons import menu_icon

XS, SM, MD, LG, EDGE = SPACE
ICONS = {"text": "note", "countdown": "hourglass", "pomodoro": "timer"}
SIZES = (MIN_SCALE, .85, 1., 1.25, 1.5, 1.75, MAX_SCALE)
OPACITIES = (.55, .65, .75, .85, .95, 1.)


class ComponentPage:
    """Selection uses typed IDs, so user-defined block keys cannot shadow clocks."""

    def __init__(self, window, page):
        self.window, self.page, self.owner = window, page, window.owner
        self.blocks = self.owner.blocks
        self.keys: list[Builtin | str] = []
        self.timer_rows: dict[str, str] = {}
        self.row_titles: dict[tuple[int, str], str] = {}
        self.pending_titles: dict[int, tuple[int, str]] = {}
        self.icons: dict = {}
        self.popup = None
        self.last_alarm = False
        self.font = tkfont.Font(page, font=FONT_BODY)
        self.build_toolbar()
        self.build_list()
        self.build_actions()
        self.apply_theme()
        window.bind("<Control-n>", self.new_block, add="+")

    def new_block(self, _event):
        if self.page.winfo_ismapped():
            self.blocks.add()
            return "break"

    def build_toolbar(self):
        bar = self.window.make_frame(self.page)
        bar.pack(fill="x", pady=(MD, SM))
        self.add_button = ttk.Button(bar, text="＋ 添加组件", style="Primary.Workbench.TButton",
                                     command=self.add_menu)
        self.add_button.pack(side="right")
        self.global_button = ttk.Button(bar, style="Ghost.Workbench.TButton", command=self.owner.toggle_hidden)
        self.global_button.pack(side="right", padx=(SM, SM))
        self.count = self.window.label(bar, role="text", font=(*FONT_BODY, "bold"))
        self.count.pack(side="left", fill="x", expand=True)

    def build_list(self):
        rows = ttk.Frame(self.page, padding=(SM, SM), style="Sidebar.Workbench.TFrame")
        rows.pack(fill="both", expand=True)
        rows.columnconfigure(0, weight=1)
        rows.rowconfigure(1, weight=1)
        self.labels = self.window.make_frame(rows, "sidebar", height=20)
        self.labels.grid(row=0, column=0, sticky="ew", pady=(0, XS))
        self.columns = [self.window.label(self.labels, title, font=FONT_SMALL, surface="sidebar")
                        for title in ("组件", "状态", "可见性", "大小")]
        self.empty = self.window.label(rows, "桌面上还没有组件，点击「添加组件」开始",
                                       surface="sidebar")
        tree = self.listing = ttk.Treeview(rows, columns=("state", "visible", "scale"), show="tree",
                                           height=1, style="Workbench.Treeview", selectmode="browse", takefocus=True)
        tree.column("#0", width=140, minwidth=50, stretch=True)
        for name, width in (("state", 168), ("visible", 72), ("scale", 58)):
            tree.column(name, width=width, minwidth=width, stretch=False)
        self.scroll = ttk.Scrollbar(rows, command=tree.yview, style="Workbench.Vertical.TScrollbar")
        self.scroll.grid(row=1, column=1, sticky="ns")
        tree.configure(yscrollcommand=self.scroll_rows)
        tree.grid(row=1, column=0, sticky="nsew")
        for event, command in (("<<TreeviewSelect>>", self.update_actions), ("<Configure>", self.layout),
                               ("<Double-Button-1>", self.double_click), ("<Return>", self.edit_selected),
                               ("<F2>", self.edit_selected), ("<Delete>", self.remove_selected),
                               ("<space>", self.toggle_visible)):
            tree.bind(event, command)

    def build_actions(self):
        detail = self.window.make_frame(self.page)
        detail.pack(fill="x", pady=(SM, XS))
        self.size_button = ttk.Button(detail, style="Ghost.Workbench.TButton", command=self.sizes)
        self.opacity_button = ttk.Button(detail, style="Ghost.Workbench.TButton", command=self.opacities)
        for button in (self.size_button, self.opacity_button):
            button.pack(side="left")
        self.position = self.window.label(detail, font=FONT_SMALL)
        self.position.pack(side="right", padx=(SM, 0))
        bar = self.window.make_frame(self.page)
        bar.pack(fill="x", pady=(0, MD))
        self.edit_button = ttk.Button(bar, text="编辑", style="Workbench.TButton", command=self.edit_selected)
        self.visible_button = ttk.Button(bar, style="Workbench.TButton", command=self.toggle_visible)
        self.pin_button = ttk.Button(bar, style="Workbench.TButton", command=self.toggle_pin)
        self.run_button = ttk.Button(bar, style="Workbench.TButton", command=self.run_timer)
        for button in (self.edit_button, self.visible_button, self.pin_button):
            button.pack(side="left", padx=(0, SM))
        self.remove_button = ttk.Button(bar, text="移除…", style="Ghost.Workbench.TButton",
                                        command=self.remove_selected)
        self.remove_button.pack(side="right")

    def apply_theme(self):
        self.icons = {kind: menu_icon(self.window, icon, self.window.color("muted")) for kind, icon in ICONS.items()}
        self.layout()

    def close(self):
        if self.popup and self.owner.menu is self.popup:
            self.owner.close_menu(restore_focus=False)
        self.icons.clear()
        self.row_titles.clear()
        self.pending_titles.clear()

    def focus_list(self):
        (self.listing if self.keys else self.add_button).focus_force()

    def selected(self):
        selection = self.listing.selection()
        return self.keys[int(selection[0])] if selection else None

    def select(self, key):
        iid = str(self.keys.index(key))
        self.listing.selection_set(iid)
        self.listing.focus(iid)
        self.listing.see(iid)
        self.update_actions()

    def record(self, key):
        if isinstance(key, Builtin):
            return views(self.owner.config).get(key.kind, {})
        return self.blocks.records.get(key, {})

    def refresh(self):
        old = self.selected()
        old_index = self.keys.index(old) if old in self.keys else 0
        h = self.owner
        slots = views(h.config)
        self.keys = [Builtin(kind) for kind in WIDGET_NAMES if kind in slots] + list(self.blocks.records)
        count = sum(self.record(key).get("visible", True) for key in self.keys)
        self.count.configure(text=f"已显示 {0 if h.hidden else count} / {len(self.keys)} 个组件")
        self.global_button.configure(text="恢复显示" if h.hidden else "临时隐藏全部")
        self.global_button.state(("!disabled",) if h.hidden or count else ("disabled",))
        self.timer_rows.clear()
        self.pending_titles.clear()
        self.listing.delete(*self.listing.get_children())
        if not self.keys:
            self.row_titles.clear()
            self.labels.grid_remove()
            self.listing.grid_remove()
            self.scroll.grid_remove()
            self.empty.place(relx=.5, rely=.5, anchor="center")
            self.update_actions()
            return
        self.empty.place_forget()
        self.labels.grid()
        self.listing.grid()
        h.update_tray_status()
        for index, key in enumerate(self.keys):
            iid = str(index)
            self.listing.insert("", "end", iid=iid)
            if isinstance(key, Builtin) and key.kind in h.timers:
                self.timer_rows[key.kind] = iid
        self.layout()
        self.select(old if old in self.keys else self.keys[min(old_index, len(self.keys) - 1)])

    def layout(self, _event=None):
        tree = self.listing
        width = max(120, tree.winfo_width() - 298)
        self.pending_titles.clear()
        # Keep only the current rows and width. A pin or visibility change
        # shouldn't cause Tk to remeasure every unchanged multilingual label.
        titles: dict[tuple[int, str], str] = {}
        for label, x in zip(self.columns, (SM, width, width + 168, width + 240)):
            label.place(x=x, y=0)
        for index, key in enumerate(self.keys):
            record = self.record(key)
            if isinstance(key, Builtin):
                kind = key.kind
                name = WIDGET_NAMES[kind]
                if kind == "text":
                    name = self.owner.config["fallback"] if self.owner.mode == "fixed" else "应用提示"
                    state = "固定便签" if self.owner.mode == "fixed" else "跟随应用"
                else:
                    state = self.owner.tray_status[kind].get()
            else:
                kind, name = "text", record["text"]
                block = self.blocks.windows.get(key)
                state = ("未保存" if key in self.blocks.drafts else "编辑中" if block and block.editing
                         else TEXT_EFFECT_NAMES.get(record.get("text_effect"), "普通文字"))
            visible = ("隐藏" if not record.get("visible", True) else "临时隐藏" if self.owner.hidden else "显示")
            name = " ".join(name[:1024].split()) or "（空白文字）"
            token = (width, name)
            if token in self.row_titles:
                title = titles[token] = self.row_titles[token]
            else:
                self.pending_titles[index] = token
                title = name if len(name) <= 16 else name[:16] + "…"
            tree.item(str(index), text=title, image=self.icons[kind],
                      values=(state, visible, f'{record["widget_scale"]:.0%}'))
        self.row_titles = titles
        self.measure_visible_rows(*tree.yview())

    def scroll_rows(self, first, last):
        sync_scrollbar(self.scroll, first, last)
        self.measure_visible_rows(float(first), float(last))

    def measure_visible_rows(self, first, last):
        # This tree is flat with equal-height rows. Prefetch a row on each
        # side so even partially visible labels are ready when scrolling.
        if not self.pending_titles or not self.listing.winfo_ismapped():
            return
        count = len(self.keys)
        for index in range(max(0, int(first * count) - 1), min(count, int(last * count) + 2)):
            token = self.pending_titles.pop(index, None)
            if token is None:
                continue
            if token not in self.row_titles:
                width, name = token
                self.row_titles[token] = _ellipsize(name, width - 42, self.font)
            self.listing.item(str(index), text=self.row_titles[token])

    def tick(self):
        """Reuse the app poll. A second changing must never rebuild or scroll the list."""
        if not self.page.winfo_ismapped():
            return
        if self.last_alarm != self.owner.alarms.active:
            self.last_alarm = self.owner.alarms.active
            self.update_actions()
        for kind, iid in self.timer_rows.items():
            status = self.owner.tray_status[kind].get()
            if self.listing.set(iid, "state") != status:
                self.listing.set(iid, "state", status)
                if self.selected() == Builtin(kind):
                    self.update_actions()

    def update_actions(self, _event=None):
        key = self.selected()
        record = self.record(key) if key is not None else {}
        kind = key.kind if isinstance(key, Builtin) else None
        block = self.blocks.windows.get(key)
        editing = block is not None and block.editing
        for button in (self.edit_button, self.remove_button):
            button.state(("!disabled",) if record else ("disabled",))
        for button in (self.visible_button, self.size_button, self.opacity_button, self.pin_button):
            button.state(("!disabled",) if record and not editing else ("disabled",))
        self.visible_button.configure(text="隐藏" if record.get("visible", True) else "显示")
        self.pin_button.configure(text="取消置顶" if record.get("topmost") else "置顶")
        self.size_button.configure(text=f'大小  {record.get("widget_scale", 1):.0%} ▾')
        self.opacity_button.configure(text=f'不透明度  {record.get("opacity", 1):.0%} ▾')
        point = record.get("position")
        anchor = f"{point[0]}, {point[1]}" if point else "自动"
        self.position.configure(text=f"位置 {anchor} · 长按齿轮拖动" if record else "")
        if kind in self.owner.timers:
            timer = self.owner.timers[kind]
            label = ("停止铃声" if kind == "pomodoro" and self.owner.alarms.active
                     else "暂停" if timer.running else "继续" if timer.started else "开始")
            self.run_button.configure(text=label)
            if not self.run_button.winfo_manager():
                self.run_button.pack(side="left")
        else:
            self.run_button.pack_forget()

    def menu(self, button, items, width=178):
        h = self.owner
        h.close_menu(restore_focus=False)
        x, y = button.winfo_rootx(), button.winfo_rooty()
        if button is self.add_button:
            x += button.winfo_width() - width
        h.show_menu(items, (x, y + button.winfo_height()), above=y, width=width, tray=True)
        self.popup = h.menu

    def add_menu(self):
        items = [MenuItem("新建文字块", self.blocks.add, icon="note")]
        slots = views(self.owner.config)
        for kind, name in WIDGET_NAMES.items():
            if kind not in slots or not slots[kind]["visible"]:
                label = "显示" + name if kind in slots else name
                items.append(MenuItem(label, partial(self.add, kind), icon=ICONS[kind]))
        self.menu(self.add_button, items)

    def add(self, kind):
        if self.owner.desktop.add(kind):
            self.select(Builtin(kind))
            self.focus_list()

    def sizes(self):
        self.percent_menu(self.size_button, "widget_scale", SIZES)

    def opacities(self):
        self.percent_menu(self.opacity_button, "opacity", OPACITIES)

    def percent_menu(self, button, field, options):
        key = self.selected()
        current = self.record(key)[field]
        items = [MenuItem(f"{value:.0%}", partial(self.change, key, **{field: value}), value == current)
                 for value in sorted({*options, current})]
        self.menu(button, items, max(106, button.winfo_width()))

    def change(self, key, **changes):
        if not self.owner.flush_zoom() or key not in self.keys:
            return
        if isinstance(key, Builtin):
            self.owner.desktop.update(key.kind, **changes)
        else:
            self.blocks.change_appearance(key, **changes)
        self.focus_list()

    def run_timer(self):
        key = self.selected()
        if isinstance(key, Builtin) and key.kind in self.owner.timers:
            self.owner.activate_timer(key.kind)
            self.update_actions()

    def toggle_pin(self):
        key = self.selected()
        self.change(key, topmost=not self.record(key)["topmost"])

    def toggle_visible(self, _event=None):
        key = self.selected()
        if key is not None:
            show = not self.record(key).get("visible", True)
            if isinstance(key, Builtin):
                self.owner.desktop.set_visible(key.kind, show)
            else:
                self.blocks.set_visible(key, show)
        return "break"

    def edit_selected(self, _event=None):
        key = self.selected()
        if isinstance(key, Builtin):
            self.owner.begin_edit(kind=key.kind)
        elif key is not None and self.blocks.close_manager():
            self.owner.show_overlay()
            self.blocks.get_window(key).begin_edit()
        return "break"

    def double_click(self, event):
        iid = self.listing.identify_row(event.y)
        if iid:
            self.select(self.keys[int(iid)])
            self.edit_selected()
        return "break"

    def remove_selected(self, _event=None):
        key = self.selected()
        if isinstance(key, Builtin):
            self.owner.desktop.remove(key.kind)
        elif key is not None:
            self.blocks.remove(key)
        return "break"
