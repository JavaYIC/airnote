"""Independent floating text blocks sharing AirNote's inline editor."""
import tkinter as tk
from tkinter import messagebox, ttk
from uuid import uuid4

from inline_editor import InlineTextEditing, MenuHeading, MenuItem
from model import new_text_block
from overlay import TEXT_KEY, WIDTH, HintList
from settings import _png
from settings_controls import configure_settings_styles, settings_palette
from themes import FONT_BODY, FONT_TITLE, SPACE
import win_api


class TextBlock(InlineTextEditing):
    def __init__(self, collection, key):
        self.collection, self.key = collection, key
        self.root = tk.Toplevel(collection.owner.root)
        self.root.withdraw()
        self.root.title("AirNote 文字块")
        self.root.overrideredirect(True)
        self.root.configure(bg=TEXT_KEY)
        self.root.attributes("-transparentcolor", TEXT_KEY)
        self.reduce_motion = collection.owner.reduce_motion
        self.theme = self.visual_theme = collection.owner.theme
        self.hidden, self.editing = True, False
        self.position = tuple(self.config["position"] or collection.next_position())
        self.menu = self.menu_timer = self.format_bar = self.preview_canvas = self.preview_origin = None
        self.drag = None
        self.wheel_remainder = 0
        self.monitor_width = WIDTH
        self.max_content = 520
        self.content_height = 1
        self.edit_scale = tk.DoubleVar(self.root, self.widget_scale)

        self.content = HintList(self.root, self.theme, transparent=True)
        self.content.pack(fill="both", expand=True)
        self.content.set_gear(lambda _event: self.begin_edit())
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
    def editing_text(self):
        return self.editing

    @property
    def widget_scale(self):
        return self.config["widget_scale"]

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
        self.content.set_font_family(self.config["font_family"])
        self.content.set_text_color(self.config["text_color"])
        self.content.set_text_effect(self.config["text_effect"], animate=not self.reduce_motion)
        self.content.set_scale(self.widget_scale)
        self.fit_monitor(*self.position, repaint=True)

    def apply_palette(self, theme):
        self.theme = self.visual_theme = theme
        self.content.set_theme(theme)
        self.editor.configure(bg=TEXT_KEY, fg=theme["text"], insertbackground=theme["text"],
                              selectbackground=theme["selected"], selectforeground=theme["selection_text"])
        self.root.attributes("-alpha", self.config["opacity"])
        if self.format_bar is not None:
            self.format_bar.apply_theme(theme)

    def apply_theme(self, theme):
        self.close_menu(restore_focus=False)
        self.apply_palette(theme)
        if self.editing:
            self.preview_inline_effect()
        else:
            self.fit_monitor(*self.position, repaint=True)

    def overlay_width(self):
        return self.content.fitted_width

    def overlay_height(self):
        return self.content_height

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
                self.content.set_scale(scale)
                self.content_height = self.content.render(self.display_text, plain=True)
                self.content.yview_moveto(scroll)
            self.resize_overlay()

    def resize_overlay(self):
        width, height = self.overlay_width(), self.overlay_height()
        self.root.geometry(f"{width}x{height}")
        self.position = win_api.clamp_window(self.root, *self.position, width, height, margin=4)
        win_api.place_window(self.root, *self.position)
        self.follow_format_bar(*self.position)

    def show_overlay(self, *, focus=True):
        if self.hidden:
            self.root.update_idletasks()
            win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost or self.editing)
            self.resize_overlay()
            self.root.deiconify()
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

    def focus_editor(self):
        self.editor.focus_force()

    def begin_edit(self, *, select_all=False):
        if self.editing:
            self.show_overlay()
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
        self.begin_inline_text()
        if select_all:
            self.editor.tag_add("sel", "1.0", "end-1c")

    def save_wheel_scale(self, scale):
        previous = self.position
        self.fit_monitor(*previous, repaint=True, scale=scale)
        if not self.collection.update(self.key, widget_scale=scale, position=list(self.position)):
            self.fit_monitor(*previous, repaint=True)

    def save_edit(self):
        if not self.editing:
            return
        self.close_menu()
        self.measure_inline_text()
        if self.collection.update(self.key, text=self.editor.get("1.0", "end-1c"),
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
        self.editor.pack_forget()
        if self.format_bar is not None:
            self.format_bar.destroy()
            self.format_bar = None
        self.content.pack(fill="both", expand=True)
        self.render_saved()
        win_api.make_overlay(self.root, topmost=self.topmost)

    def toggle_pin(self):
        if self.collection.update(self.key, topmost=not self.topmost):
            win_api.make_overlay(self.root, activate=self.editing, topmost=self.topmost or self.editing)

    def set_opacity(self, opacity):
        if self.collection.update(self.key, opacity=opacity):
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
        items = tuple(MenuItem(f"{value:.0%}", lambda opacity=value: self.set_opacity(opacity), value == current)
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
        self.manager = None

    @property
    def records(self):
        return self.owner.config["text_blocks"]

    def _persist(self, records):
        previous = self.owner.config
        self.owner.config = {**previous, "text_blocks": records}
        if self.owner.persist(report=False):
            return True
        self.owner.config = previous
        parent = self.manager.window if self.manager is not None else self.owner.root
        messagebox.showerror("保存失败", "无法保存文字块，请检查配置目录的写入权限。", parent=parent)
        return False

    def update(self, key, **changes):
        if not self._persist({**self.records, key: {**self.records[key], **changes}}):
            return False
        self.refresh_manager()
        return True

    def get_window(self, key):
        if key not in self.windows:
            self.windows[key] = TextBlock(self, key)
        return self.windows[key]

    def add(self):
        key = uuid4().hex
        data = new_text_block("新建文字块")
        data["position"] = list(self.next_position())
        if not self._persist({**self.records, key: data}):
            return None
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
                        for block in self.windows.values())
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
        if not messagebox.askyesno("移除文字块", "移除这个文字块及其内容？", parent=parent, default="no"):
            return
        records = {block_id: data for block_id, data in self.records.items() if block_id != key}
        if self._persist(records):
            if block is not None:
                self.windows.pop(key)
                block.destroy()
            self.refresh_manager()

    def show_all(self):
        for key in self.records:
            self.get_window(key).show_overlay(focus=False)

    def hide_all(self):
        for block in self.windows.values():
            block.hide()

    def update_gears(self, x, y):
        for block in self.windows.values():
            block.update_gear(x, y)

    def block_at(self, x, y):
        return next((block for block in reversed(tuple(self.windows.values())) if block.contains_pointer(x, y)), None)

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
        self.manager.listing.focus_force()

    def close_manager(self):
        if self.manager is not None:
            manager, self.manager = self.manager, None
            manager.window.destroy()


class TextBlockManager:
    def __init__(self, collection):
        self.collection = collection
        self.window = tk.Toplevel(collection.owner.root)
        self.window.withdraw()
        self.window.title("AirNote 文字块管理")
        self.window.minsize(300, 220)
        self.window.protocol("WM_DELETE_WINDOW", collection.close_manager)
        self.window.bind("<Escape>", lambda _event: collection.close_manager())
        self.apply_styles(collection.owner.theme)
        self.panel = tk.Frame(self.window)
        self.panel.pack(fill="both", expand=True, padx=SPACE[3], pady=SPACE[3])
        self.heading = tk.Label(self.panel, text="文字块", font=(*FONT_TITLE, "bold"), bd=0)
        self.heading.pack(anchor="w")
        self.rows = tk.Frame(self.panel)
        self.rows.pack(fill="both", expand=True, pady=SPACE[2])
        self.listing = tk.Listbox(self.rows, font=FONT_BODY, borderwidth=0, highlightthickness=1,
                                  activestyle="none", selectmode="browse", exportselection=False)
        self.listing.pack(fill="both", expand=True, side="left")
        scroll = ttk.Scrollbar(self.rows, command=self.listing.yview, style="Workbench.Vertical.TScrollbar")
        scroll.pack(side="right", fill="y")
        self.listing.configure(yscrollcommand=scroll.set)
        self.listing.bind("<<ListboxSelect>>", self.update_actions)
        self.listing.bind("<Double-Button-1>", self.edit_selected)
        self.listing.bind("<Return>", self.edit_selected)
        self.actions = tk.Frame(self.panel)
        self.actions.pack(fill="x")
        ttk.Button(self.actions, text="新建文字块", style="Primary.Workbench.TButton", command=collection.add).pack(side="left")
        self.remove_button = ttk.Button(self.actions, text="移除…", style="Ghost.Workbench.TButton", command=self.remove_selected)
        self.remove_button.pack(side="right")
        self.edit_button = ttk.Button(self.actions, text="编辑", style="Workbench.TButton", command=self.edit_selected)
        self.edit_button.pack(side="right", padx=(0, SPACE[1]))
        self.keys = []
        self.refresh()
        self.apply_theme(collection.owner.theme)
        position = collection.owner.root.winfo_pointerxy()
        self.window.geometry("420x320")
        self.window.update_idletasks()
        win_api.make_overlay(self.window, activate=True, topmost=False)
        x, y = win_api.clamp_window(self.window, position[0] - 210, position[1] - 160, 436, 360, margin=8)
        win_api.place_window(self.window, x, y)
        self.window.deiconify()

    def apply_styles(self, theme):
        colors = settings_palette(theme)
        configure_settings_styles(self.collection.owner.root, colors, _png)
        return colors

    def apply_theme(self, theme):
        theme = self.apply_styles(theme)
        for widget in (self.window, self.panel, self.rows, self.actions, self.heading):
            widget.configure(bg=theme["bg"])
        self.heading.configure(fg=theme["text"])
        self.listing.configure(bg=theme["panel"], fg=theme["text"], selectbackground=theme["selected"],
                               selectforeground=theme["selection_text"], highlightbackground=theme["border"],
                               highlightcolor=theme["focus"])
        win_api.set_title_theme(self.window, theme["mode"] == "dark", background=theme["bg"], foreground=theme["text"])

    def selected(self):
        selected = self.listing.curselection()
        return self.keys[selected[0]] if selected and selected[0] < len(self.keys) else None

    def refresh(self):
        selected = self.selected()
        self.keys = list(self.collection.records)
        self.listing.delete(0, "end")
        for index, key in enumerate(self.keys, 1):
            text = " ".join(self.collection.records[key]["text"].split()) or "（空白文字块）"
            self.listing.insert("end", f"  {index}.  {text[:32]}{'…' if len(text) > 32 else ''}")
        if self.keys:
            index = self.keys.index(selected) if selected in self.keys else 0
            self.listing.selection_set(index)
            self.listing.activate(index)
            self.listing.see(index)
        else:
            self.listing.insert("end", "  暂无文字块")
        self.update_actions()

    def update_actions(self, _event=None):
        state = ("!disabled",) if self.selected() else ("disabled",)
        self.edit_button.state(state)
        self.remove_button.state(state)

    def edit_selected(self, _event=None):
        key = self.selected()
        if key is not None:
            self.collection.close_manager()
            self.collection.owner.show_overlay()
            self.collection.get_window(key).begin_edit()

    def remove_selected(self):
        key = self.selected()
        if key is not None:
            self.collection.remove(key)
