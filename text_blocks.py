"""Independent floating text blocks sharing the inline editor."""
import tkinter as tk
import tkinter.font as tkfont
from collections import ChainMap
from functools import partial
from tkinter import messagebox, ttk
from uuid import uuid4

import win_api
from branding import APP_NAME
from inline_editor import InlineTextEditing, MenuHeading, MenuItem
from model import new_text_block
from overlay import TEXT_KEY, WIDTH, HintList
from settings import _ellipsize, _png, bind_caption, sync_scrollbar
from settings_controls import configure_settings_styles, settings_palette
from themes import FONT_BODY, FONT_SMALL, FONT_TITLE, TEXT_EFFECT_NAMES


class TextBlock(InlineTextEditing):
    def __init__(self, collection, key):
        self.collection, self.key = collection, key
        self.root = tk.Toplevel(collection.owner.root)
        self.root.withdraw()
        self.root.title(f"{APP_NAME} 文字块")
        self.root.overrideredirect(True)
        self.root.configure(bg=TEXT_KEY)
        self.root.attributes("-transparentcolor", TEXT_KEY)
        self.reduce_motion = collection.owner.reduce_motion
        self.theme = self.visual_theme = collection.owner.theme
        self.hidden, self.editing = True, False
        x, y = self.config["position"] or collection.next_position()
        self.position = (x, y)
        self.monitor_width = WIDTH
        self.max_content = 520
        self.content_height = 1
        self.edit_scale = tk.DoubleVar(self.root, self.widget_scale)

        self.content = HintList(self.root, self.theme, transparent=True,
                                frame_budget=collection.owner.content.frame_budget)
        self.content.pack(fill="both", expand=True)
        self.content.set_gear(lambda _event: self.begin_edit(), self.drop_gear)
        self.content.bind("<Button-3>", self.open_menu)
        self.content.bind("<Control-MouseWheel>", self.zoom_with_wheel)
        self.build_inline_editor()
        self.root.bind("<Escape>", lambda _event: self.finish_edit() or "break")
        self.root.bind("<Button-3>", self.save_on_right_click, add="+")
        self.root.bind("<Destroy>", self._cleanup, add="+")
        self.root.protocol("WM_DELETE_WINDOW", self.request_remove)
        self.apply_palette(self.theme)
        self.render_saved()

    @property
    def config(self):
        return self.collection.records[self.key]

    @property
    def widget_scale(self):
        return self.collection.owner.zoom.scale(self.key, self.config["widget_scale"])

    @property
    def topmost(self):
        return self.config["topmost"]

    @property
    def display_text(self):
        return self.config["text"]

    def _cleanup(self, event):
        if event.widget is self.root and self.menu_timer is not None:
            self.root.after_cancel(self.menu_timer)
            self.menu_timer = None

    def render_saved(self):
        self.content.font.configure(weight="normal", slant="roman")
        self.content.prepare_text(self.config["font_family"], self.config["text_color"],
                                  self.config["text_effect"], animate=not self.reduce_motion)
        self.fit_monitor(*self.position, repaint=True)

    def apply_palette(self, theme):
        self.theme = self.visual_theme = theme
        self.content.set_theme(theme)
        self.apply_editor_palette(theme)
        self.root.attributes("-alpha", 1.0 if self.editing else self.config["opacity"])
        if self.format_bar is not None:
            self.format_bar.apply_theme(theme)

    def apply_theme(self, theme):
        self.close_menu(restore_focus=False)
        self.apply_palette(theme)
        if self.editing:
            self.preview_inline_effect()
        else:
            self.fit_monitor(*self.position, repaint=True)

    def fit_monitor(self, x, y, *, repaint=False, scale=None):
        left, top, right, bottom = win_api.work_area(point=(x, y))
        width, height = max(80, right - left - 16), max(40, min(520, bottom - top - 72))
        reflow = repaint or (width, height) != (self.monitor_width, self.max_content)
        self.monitor_width, self.max_content = width, height
        self.position = (x, y)
        if reflow and self.editing:
            self.measure_inline_text()
        else:
            if reflow:
                scale = self.widget_scale if scale is None else scale
                scroll = self.content.yview()[0]
                self.content.set_view(min(self.monitor_width, round(WIDTH * scale)), self.max_content)
                self.content.set_scale(scale, reflow=False)
                self.content_height = self.content.render(self.display_text, plain=True)
                self.content.yview_moveto(scroll)
            self.resize_overlay()

    def resize_overlay(self):
        width, height = self.overlay_width(), self.overlay_height()
        self.root.geometry(f"{width}x{height}")
        if self.content.dragging_gear:
            return
        self.position = win_api.clamp_window(self.root, *self.position, width, height, margin=4)
        win_api.place_window(self.root, *self.position)
        self.follow_format_bar(*self.position)

    def show_overlay(self, *, focus=True):
        if self.hidden:
            self.resize_overlay()
            self.root.deiconify()
            # Tk creates a new native wrapper on the first map. A SetWindowPos
            # made against a withdrawn child alone leaves it at the origin.
            self.root.update_idletasks()
            win_api.place_window(self.root, *self.position)
            win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost or self.editing)
            self.hidden = False
            if self.editing:
                self.follow_format_bar(*self.position)
        if self.editing and focus:
            win_api.make_overlay(self.root, activate=True, topmost=True)
            self.focus_editor()

    def hide(self):
        if self.hidden:
            return
        self.close_menu(restore_focus=False)
        self.content.update_gear_at(None, None)
        self.hidden = True
        if self.format_bar is not None:
            self.format_bar.withdraw()
        self.root.withdraw()

    def contains_pointer(self, x, y):
        if self.hidden or not self.root.winfo_ismapped():
            return False
        left, top = self.root.winfo_rootx(), self.root.winfo_rooty()
        return left <= x < left + self.root.winfo_width() and top <= y < top + self.root.winfo_height()

    def update_gear(self, x, y):
        if not self.hidden and not self.editing:
            self.content.update_gear_at(x, y)

    def begin_edit(self, *, select_all=False):
        if self.editing:
            self.show_overlay()
            return
        if not self.collection.owner.flush_zoom():
            return
        self.close_menu()
        self.edit_original_position = self.position
        self.edit_position_changed = False
        self.wheel_remainder = 0
        self.drag = None
        self.editing = True
        self.content.update_gear_at(None, None)
        self.content.pack_forget()
        self.edit_scale.set(self.widget_scale)
        self.begin_inline_text(self.config, self.display_text)
        if select_all:
            self.editor.tag_add("sel", "1.0", "end-1c")

    def save_position(self, position):
        return self.collection.update(self.key, position=list(position))

    def save_wheel_scale(self, scale):
        previous = self.position
        self.fit_monitor(*previous, repaint=True, scale=scale)
        self.collection.owner.zoom.queue(self.key, scale, previous, self.position)

    def save_edit(self):
        if not self.editing:
            return
        self.close_menu()
        self.measure_inline_text()
        if self.collection.update(self.key, commit=True, text=self.editor.get("1.0", "end-1c"),
                                  font_family=self.edit_font, text_effect=self.edit_effect,
                                  text_color=self.edit_color, widget_scale=round(self.edit_scale.get(), 2),
                                  position=list(self.position)):
            self.finish_edit(saved=True)

    def finish_edit(self, *, saved=False):
        if not self.editing:
            return
        self.close_menu(restore_focus=False)
        self.editing = False
        self.wheel_remainder = 0
        self.drag = None
        if not saved:
            self.position = self.edit_original_position
        self.end_inline_text()
        if not saved and self.key in self.collection.drafts:
            self.collection.discard(self.key)
            return
        self.root.attributes("-alpha", self.config["opacity"])
        self.content.pack(fill="both", expand=True)
        self.render_saved()
        win_api.make_overlay(self.root, topmost=self.topmost)
        if not self.config.get("visible", True) or self.collection.owner.hidden:
            self.hide()
        self.collection.refresh_manager()

    def toggle_pin(self):
        if self.collection.update(self.key, topmost=not self.topmost):
            win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost or self.editing)

    def set_opacity(self, opacity):
        if self.collection.update(self.key, opacity=opacity) and not self.editing:
            self.root.attributes("-alpha", opacity)
            self.content.resume_effect()

    def open_menu(self, event):
        if self.menu:
            self.close_menu()
        else:
            position = (event.x_root, event.y_root)
            self.show_menu((MenuItem("编辑文字块", self.begin_edit),
                            MenuItem("窗口置顶", self.toggle_pin, self.topmost),
                            MenuItem("不透明度…", lambda: self.open_opacity_menu(position)),
                            None, MenuItem("移除文字块…", self.request_remove)), position)
        return "break"

    def open_opacity_menu(self, position):
        current = self.config["opacity"]
        items = tuple(MenuItem(f"{value:.0%}", partial(self.set_opacity, value), value == current)
                      for value in (.55, .70, .85, 1.0))
        self.show_menu((MenuHeading("不透明度"), *items), position)

    def request_remove(self):
        self.collection.remove(self.key)

    def destroy(self):
        self.close_menu(restore_focus=False)
        self.root.destroy()


class TextBlocks:
    def __init__(self, owner):
        self.owner = owner
        self.windows = {}
        self.drafts = {}
        self.manager = None

    @property
    def saved(self):
        return self.owner.config["text_blocks"]

    @property
    def records(self):
        # Drafts participate in showing, hiding and managing windows, but no
        # unrelated settings save can accidentally commit a placeholder.
        return ChainMap(self.drafts, self.saved) if self.drafts else self.saved

    def _persist(self, records):
        parent = self.manager.window if self.manager is not None else self.owner.root
        return self.owner.persist({**self.owner.config, "text_blocks": records}, parent=parent)

    def update(self, key, *, commit=False, **changes):
        record = {**self.records[key], **changes}
        if key in self.drafts and not commit:
            self.drafts[key] = record
        elif not self._persist({**self.saved, key: record}):
            return False
        else:
            self.drafts.pop(key, None)
        self.refresh_manager()
        return True

    def get_window(self, key):
        if key not in self.windows:
            self.windows[key] = TextBlock(self, key)
        return self.windows[key]

    def set_visible(self, key, show):
        block = self.windows.get(key)
        if key not in self.records or block and block.editing:
            return False
        if not self.update(key, visible=show):
            return False
        if show:
            self.owner.show_overlay()
        elif block:
            block.hide()
        return True

    def add(self):
        if not self.owner.flush_zoom():
            return None
        key = uuid4().hex
        data = new_text_block("新建文字块")
        data["position"] = list(self.next_position())
        self.drafts[key] = data
        self.close_manager()
        self.owner.show_overlay()
        block = self.get_window(key)
        block.begin_edit(select_all=True)
        return block

    def next_position(self):
        point = self.owner.position or self.owner.root.winfo_pointerxy()
        left, top, right, bottom = win_api.work_area(point=point)
        anchor_x = max(left + 16, min(point[0], right - 176))
        first_y = max(top + 16, point[1] + self.owner.overlay_height() + 20)
        occupied = [(point[0], point[1], self.owner.overlay_width(), self.owner.overlay_height())]
        occupied.extend((*block.position, block.overlay_width(), block.overlay_height())
                        for block in (*self.windows.values(), *self.owner.desktop.windows.values()) if not block.hidden)
        rows = (*range(first_y, bottom - 52, 64), *range(top + 16, min(first_y, bottom - 52), 64))
        columns = (*range(anchor_x, left + 15, -184), *range(anchor_x + 184, right - 159, 184))
        for x in columns:
            for y in rows:
                if all(x + 160 <= ox or ox + width <= x or y + 52 <= oy or oy + height <= y
                       for ox, oy, width, height in occupied):
                    return x, y
        return anchor_x, min(max(top + 16, bottom - 64), first_y)

    def remove(self, key):
        block = self.windows.get(key)
        parent = self.manager.window if self.manager else block.root if block else self.owner.root
        preview = " ".join(self.records[key]["text"].split()) or "空白文字块"
        label = preview[:36] + ("…" if len(preview) > 36 else "")
        warning = "未保存的修改也会丢失。" if block and block.editing else "移除后无法撤销。"
        if not messagebox.askyesno("移除文字块", f"移除「{label}」？\n{warning}", parent=parent, default="no"):
            return
        if key in self.drafts or self._persist({k: v for k, v in self.saved.items() if k != key}):
            self.discard(key)

    def discard(self, key):
        self.drafts.pop(key, None)
        block = self.windows.pop(key, None)
        if block is not None:
            block.destroy()
        self.refresh_manager()

    def show_all(self):
        for key, record in self.records.items():
            block = self.windows.get(key)
            if record.get("visible", True) or block and block.editing:
                self.get_window(key).show_overlay(focus=False)
            elif block:
                block.hide()

    def hide_all(self):
        for block in self.windows.values():
            block.hide()

    def update_gears(self, x, y):
        for block in self.windows.values():
            block.update_gear(x, y)

    def block_at(self, x, y):
        # Tk reports the current native stacking order, bottom to top. The main
        # overlay is also a candidate, even when its text has transparent gaps.
        windows = (*self.windows.values(), *self.owner.desktop.windows.values())
        candidates = {str(b.root): b for b in windows if b.contains_pointer(x, y)}
        if not candidates:
            return None
        root = self.owner.root
        if root.winfo_ismapped():
            left, top = root.winfo_rootx(), root.winfo_rooty()
            if left <= x < left + root.winfo_width() and top <= y < top + root.winfo_height():
                candidates[str(root)] = None
        order = root.tk.splitlist(root.tk.call("wm", "stackorder", root))
        return next((candidates[str(name)] for name in reversed(order) if str(name) in candidates), None)

    def apply_theme(self, theme):
        for block in self.windows.values():
            block.apply_theme(theme)
        if self.manager is not None:
            self.manager.apply_theme(theme)

    def refresh_manager(self):
        if self.manager is not None:
            self.manager.refresh()

    def open_manager(self):
        if self.manager is None:
            self.manager = TextBlockManager(self)
        self.manager.window.lift()
        target = self.manager.listing if self.records else self.manager.add_button
        target.focus_force()

    def close_manager(self):
        if self.manager is not None:
            manager, self.manager = self.manager, None
            manager.window.destroy()


class TextBlockManager:
    """List independent notes, keeping actions available even at minimum size."""

    def __init__(self, collection):
        self.collection = collection
        self.window = window = tk.Toplevel(collection.owner.root)
        window.withdraw()
        window.title(f"{APP_NAME} 文字块管理")
        window.minsize(300, 220)
        window.attributes("-topmost", True)
        window.protocol("WM_DELETE_WINDOW", collection.close_manager)
        window.bind("<Escape>", lambda _: collection.close_manager())
        window.bind("<Control-n>", lambda _: collection.add() and "break")
        self.apply_styles(collection.owner.theme)
        self.font = tkfont.Font(root=window, font=FONT_BODY)
        self.keys: list[str] = []
        self.header = tk.Frame(window)
        self.header.pack(fill="x", padx=16, pady=(10, 8))
        self.heading = tk.Label(self.header, text="文字块", font=(*FONT_TITLE, "bold"), bd=0, padx=0)
        self.heading.pack(side="left")
        self.count = tk.Label(self.header, font=FONT_SMALL, bd=0, anchor="w")
        self.count.pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(self.header, text="×", style="Ghost.Workbench.TButton",
                   command=collection.close_manager).pack(side="right")
        bind_caption(window, self.header, self.heading, self.count)

        # Reserve the footer before allocating remaining height to the list.
        self.actions = tk.Frame(window)
        self.actions.pack(side="bottom", fill="x", padx=16, pady=12)
        self.add_button = ttk.Button(self.actions, text="新建文字块", style="Primary.Workbench.TButton",
                                     command=collection.add)
        self.add_button.pack(side="left")
        self.edit_button = ttk.Button(self.actions, text="编辑", style="Workbench.TButton", command=self.edit_selected)
        self.edit_button.pack(side="right")
        self.remove_button = ttk.Button(self.actions, text="移除…", style="Ghost.Workbench.TButton",
                                        command=self.remove_selected)
        self.remove_button.pack(side="right", padx=(0, 4))
        self.grip = ttk.Sizegrip(window, style="Workbench.TSizegrip")
        self.grip.place(relx=1, rely=1, x=-2, y=-2, anchor="se")
        self.rows = ttk.Frame(window, padding=(8, 8), style="Sidebar.Workbench.TFrame")
        self.rows.pack(fill="both", expand=True, padx=16)
        self.rows.columnconfigure(0, weight=1)
        self.rows.rowconfigure(1, weight=1)
        self.labels = tk.Frame(self.rows)
        self.labels.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.column_labels = [tk.Label(self.labels, text=title, font=FONT_SMALL, bd=0, anchor="e" if title == "大小" else "w")
                              for title in ("内容", "样式", "大小")]
        self.listing = ttk.Treeview(self.rows, columns=("effect", "scale"), show="tree", selectmode="browse",
                                    height=1, style="Workbench.Treeview", takefocus=True)
        self.listing.column("#0", width=170, minwidth=50, stretch=True)
        self.listing.column("effect", width=112, minwidth=112, stretch=False)
        self.listing.column("scale", width=60, minwidth=60, stretch=False, anchor="e")
        self.scroll = ttk.Scrollbar(self.rows, command=self.listing.yview, style="Workbench.Vertical.TScrollbar")
        self.scroll.grid(row=1, column=1, sticky="ns")
        self.listing.configure(yscrollcommand=partial(sync_scrollbar, self.scroll))
        self.listing.grid(row=1, column=0, sticky="nsew")
        self.listing.bind("<<TreeviewSelect>>", self.update_actions)
        self.listing.bind("<Configure>", self.layout)
        self.listing.bind("<Double-Button-1>", self.double_click)
        self.listing.bind("<Return>", self.edit_selected)
        self.listing.bind("<F2>", self.edit_selected)
        self.listing.bind("<Delete>", self.remove_selected)
        self.empty = tk.Label(self.rows, font=FONT_BODY, bd=0, justify="center",
                              text="暂无文字块\n新建后可单独设置样式和位置")
        self.refresh()
        self.apply_theme(collection.owner.theme)
        window.geometry("464x316")
        window.update_idletasks()
        width, height = win_api.prepare_settings_frame(window)
        x, y = collection.owner.root.winfo_pointerxy()
        location = win_api.clamp_window(window, x - width // 2, y - height // 2, width, height, margin=8)
        win_api.place_window(window, *location)
        window.deiconify()

    def apply_styles(self, theme):
        colors = settings_palette(theme)
        configure_settings_styles(self.collection.owner.root, colors, _png)
        return colors

    def apply_theme(self, theme):
        colors = self.apply_styles(theme)
        for widget in (self.window, self.header, self.actions, self.heading, self.count):
            widget.configure(bg=colors["bg"])
        self.heading.configure(fg=colors["text"])
        self.count.configure(fg=colors["muted"])
        self.labels.configure(bg=colors["sidebar"])
        for widget in (*self.column_labels, self.empty):
            widget.configure(bg=colors["sidebar"], fg=colors["muted"])
        win_api.set_title_theme(self.window, theme["mode"] == "dark", background=colors["bg"],
                                foreground=colors["text"], border=colors["border"])

    def selected(self):
        selected = self.listing.selection()
        return self.keys[int(selected[0])] if selected else None

    def layout(self, _event=None):
        width = self.listing.winfo_width()
        if width <= 1 or not self.keys:
            return
        wide = width >= 350
        effect_width = 112 if wide else 0
        columns = ("effect", "scale") if wide else ("scale",)
        if tuple(self.listing.cget("displaycolumns")) != columns:
            self.listing.configure(displaycolumns=columns)
        text_width = width - 60 - effect_width
        content, effect, scale = self.column_labels
        self.labels.configure(height=self.font.metrics("linespace"))
        content.place(x=20, y=0, width=max(1, text_width - 20))
        if wide:
            effect.place(x=text_width, y=0, width=effect_width)
        else:
            effect.place_forget()
        scale.place(x=width - 60, y=0, width=48)
        for index, key in enumerate(self.keys):
            block = self.collection.records[key]
            preview = " ".join(block["text"].split()) or "（空白文字块）"
            if key in self.collection.drafts:
                preview = "未保存 · " + preview
            label = _ellipsize(preview, max(12, text_width - 36), self.font)
            style = TEXT_EFFECT_NAMES.get(block["text_effect"], "普通文字")
            self.listing.item(str(index), text=label, values=(style, f'{block["widget_scale"]:.0%}  '))

    def refresh(self):
        selected = self.selected()
        old_index = self.keys.index(selected) if selected in self.keys else 0
        self.keys = list(self.collection.records)
        self.count.configure(text=f"{len(self.keys)} 个")
        self.listing.delete(*self.listing.get_children())
        if self.keys:
            self.empty.place_forget()
            self.labels.grid()
            self.listing.grid()
            for index in range(len(self.keys)):
                self.listing.insert("", "end", iid=str(index))
            index = self.keys.index(selected) if selected in self.keys else min(old_index, len(self.keys) - 1)
            self.layout()
            self.listing.selection_set(str(index))
            self.listing.focus(str(index))
            self.listing.see(str(index))
        else:
            self.labels.grid_remove()
            self.listing.grid_remove()
            self.scroll.grid_remove()
            self.empty.place(relx=.5, rely=.5, anchor="center")
        self.update_actions()

    def update_actions(self, _event=None):
        state = ("!disabled",) if self.selected() else ("disabled",)
        self.edit_button.state(state)
        self.remove_button.state(state)

    def double_click(self, event):
        if self.listing.identify_row(event.y):
            self.edit_selected()

    def edit_selected(self, _event=None):
        key = self.selected()
        if key is not None:
            self.collection.close_manager()
            self.collection.owner.show_overlay()
            self.collection.get_window(key).begin_edit()

    def remove_selected(self, _event=None):
        key = self.selected()
        if key is not None:
            self.collection.remove(key)
