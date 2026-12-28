"""Integration smoke test of our own Tk widgets, using isolated configuration."""
import tempfile
import tkinter as tk
import unittest
from ctypes import wintypes
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace
from typing import TypeVar
from unittest.mock import patch

from PIL import Image

import app
from ascii_text import AsciiText
from color_picker import PRESET_COLORS
from glyph_bitmap import Mask
from hover_gear import (
    GEAR_ICON_INSET,
    GEAR_ICON_SIZE,
    GEAR_INK,
    GEAR_SIZE,
    WM_LBUTTONDOWN,
    fallback_gear_image,
    gear_pixels,
)
from hover_gear import WM_LBUTTONUP as GEAR_BUTTON_UP
from model import initial_config, load_config, save_config
from overlay import TEXT_KEY
from raster_surface import WM_MOUSEWHEEL, WM_RBUTTONDOWN
from tech_raster import build_glyph
from tech_text import TechText
from text_effects import JellyText, WaveText
from themes import (
    DEFAULT_FONT_FAMILY,
    TEXT_EFFECT_NAMES,
    font_options,
    get_theme,
    resolve_font_family,
)
from tray import NIN_SELECT, WM_CONTEXTMENU, WM_LBUTTONUP, WM_RBUTTONUP, TrayIcon

T = TypeVar("T")


def require(value: T | None) -> T:
    if value is None:
        raise AssertionError("Expected the widget or state to be present")
    return value


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class WidgetTests(unittest.TestCase):
    def test_hover_gear_has_contrast_and_transparent_padding(self):
        size = (GEAR_SIZE, GEAR_SIZE)
        pixels = gear_pixels(GEAR_INK, .55)
        glyph = Image.frombytes("RGBa", size, pixels, "raw", "BGRa").convert("RGBA")
        light = Image.alpha_composite(Image.new("RGBA", size, "white"), glyph)
        dark = Image.alpha_composite(Image.new("RGBA", size, "#171719"), glyph)
        self.assertGreater(sum(max(pixel) <= 180 for pixel in zip(*[c.tobytes() for c in light.split()[:3]])), 25)
        self.assertGreater(sum(min(pixel) >= 85 for pixel in zip(*[c.tobytes() for c in dark.split()[:3]])), 25)
        shadow = light.getpixel((GEAR_SIZE // 2, GEAR_ICON_INSET + GEAR_ICON_SIZE + 2))
        assert isinstance(shadow, tuple)
        self.assertLess(max(shadow[:3]), 246)
        self.assertEqual(glyph.getchannel("A").getpixel((0, 0)), 1)
        self.assertEqual(set(fallback_gear_image(GEAR_INK).getchannel("A").tobytes()), {0, 255})

    def test_read_window_and_hover_gear_follow_note_width(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            save_config(config_path, {**initial_config(), "fallback": "短句", "position": [180, 120]})
            with patch.object(app, "CONFIG_PATH", config_path), patch.object(app.win_api, "foreground", return_value=None):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()
                    root.update_idletasks()
                    short_width = root.winfo_width()
                    short_height = root.winfo_height()

                    for text in ("一段不需要换行的文字", "达到当前宽度后会自动换行。" * 20, "短句"):
                        hint.config["fallback"] = text
                        hint.refresh_note()
                        root.update_idletasks()
                        width = root.winfo_width()
                        self.assertEqual(width, hint.content.fitted_width)
                        self.assertLessEqual(width, hint.width)
                        if text == "短句":
                            self.assertEqual(width, short_width)
                        else:
                            self.assertGreater(width, short_width)
                        if text == "一段不需要换行的文字":
                            self.assertEqual(root.winfo_height(), short_height)

                        hint.content.update_gear_at(root.winfo_rootx() + 5, root.winfo_rooty() + 5)
                        root.update_idletasks()
                        self.assertTrue(require(hint.content.gear).winfo_ismapped())
                        gap = require(hint.content.gear).winfo_x() + GEAR_ICON_INSET - hint.content.bbox("all")[2]
                        self.assertGreaterEqual(gap, 4)
                        self.assertLessEqual(gap, 12)
                        hint.content.update_gear_at(None, None)
                        self.assertFalse(require(hint.content.gear).winfo_manager())

                    # The actual native surface receives clicks in the hollow center.
                    hint.content.update_gear_at(root.winfo_rootx() + 5, root.winfo_rooty() + 5)
                    gear = require(hint.content.gear)
                    layer = require(gear.layer)
                    self.assertTrue(layer.visible)
                    center = GEAR_SIZE // 2
                    point = center | (center << 16)
                    layer.handle_message(layer.hwnd, WM_LBUTTONDOWN, 1, point)
                    layer.handle_message(layer.hwnd, GEAR_BUTTON_UP, 0, point)
                    hint.content.update_gear_at(root.winfo_rootx() + 5, root.winfo_rooty() + 5)
                    self.assertTrue(hint.editing)
                    self.assertFalse(layer.visible)
                finally:
                    root.destroy()

    def test_native_tray_messages_open_mode_chooser_and_menu_on_the_tk_loop(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            with patch.object(app, "CONFIG_PATH", config_path), patch.object(app.win_api, "foreground", return_value=None):
                root = tk.Tk()
                root.withdraw()
                hint = app.DeskHint(root)
                hint.show_overlay()
                observed = []

                def exit_from_menu(x, y):
                    hint.open_tray_menu(x, y)
                    menu = hint.menu
                    observed.append(hint.hidden and menu is not None)
                    if menu:
                        headings = {widget.cget("text") for widget in descendants(menu) if isinstance(widget, tk.Label)}
                        buttons = {widget.cget("text").strip(): widget for widget in descendants(menu)
                                   if isinstance(widget, tk.Button)}
                        observed.append(headings == {"组件", "倒计时"}
                                        and set(buttons) == {"窗口置顶", "显示组件", "番茄钟…", "新建文字块",
                                                             "桌面组件…", "设置…", "退出"}
                                        and all(button.cget("image") for button in buttons.values()))
                        observed.append(any(item and item.title == "编辑组件"
                                            for item in hint.context_menu_items(tray=False)))
                        buttons["退出"].invoke()

                def choose_countdown():
                    hint.open_from_tray()
                    choices = {widget.cget("text").strip("✓ "): widget for widget in descendants(hint.menu)
                               if isinstance(widget, tk.Button)} if hint.menu else {}
                    observed.append(set(choices) == {"倒计时", "自定义文字", "番茄钟"} and not hint.editing)
                    if "倒计时" in choices:
                        choices["倒计时"].invoke()
                    observed.append(hint.widget == "countdown" and not hint.editing)
                    hint.toggle_hidden()
                    send_tray_message(WM_CONTEXTMENU if tray.version4 else WM_RBUTTONUP)

                hint.tray = TrayIcon(f"{app.APP_NAME} Test", app.ICON, choose_countdown, exit_from_menu)
                tray = hint.tray
                post_message = app.win_api.user32.PostMessageW
                post_message.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

                def send_tray_message(event):
                    wparam, lparam = (0, event | (tray.ICON_ID << 16)) if tray.version4 else (tray.ICON_ID, event)
                    post_message(tray.hwnd, tray.CALLBACK_MESSAGE, wparam, lparam)

                root.after(10, lambda: send_tray_message(NIN_SELECT if tray.version4 else WM_LBUTTONUP))
                timeout = root.after(8000, root.quit)
                try:
                    root.mainloop()
                    self.assertEqual(observed, [True, True, True, True, True])
                    self.assertIsNone(hint.tray)
                finally:
                    root.after_cancel(timeout)
                    if hint.tray is not None:
                        root.destroy()

    def test_separate_text_blocks_keep_independent_drafts_and_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            save_config(config_path, {**initial_config(), "fallback": "主便签", "position": [180, 120]})
            with patch.object(app, "CONFIG_PATH", config_path), patch.object(app.win_api, "foreground", return_value=None):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()
                    root.update()
                    first = hint.blocks.add()
                    self.assertEqual(first.root.title(), f"{app.APP_NAME} 文字块")
                    first.editor.replace("1.0", "end-1c", "第一块")
                    first.set_inline_option("font", "SimHei")
                    first.set_inline_option("effect", "wave")
                    first.set_inline_option("color", "#23aa88")
                    first.edit_scale.set(1.35)
                    first.fit_monitor(310, 245, repaint=True)
                    first.save_edit()
                    first.begin_edit()
                    first.editor.insert("end-1c", "未保存")

                    second = hint.blocks.add()
                    second.editor.replace("1.0", "end-1c", "第二块")
                    second.set_inline_option("effect", "comic")
                    second.set_inline_option("color", "#f27838")
                    second.fit_monitor(555, 360, repaint=True)
                    second.save_edit()
                    second.toggle_pin()
                    second.set_opacity(.70)
                    self.assertEqual(first.editor.get("1.0", "end-1c"), "第一块未保存")
                    first.finish_edit()
                    saved = load_config(config_path)
                    one, two = saved["text_blocks"][first.key], saved["text_blocks"][second.key]
                    self.assertEqual(saved["fallback"], "主便签")
                    self.assertEqual((one["text"], one["font_family"], one["text_effect"], one["text_color"],
                                      one["widget_scale"], one["position"], one["opacity"], one["topmost"]),
                                     ("第一块", "SimHei", "wave", "#23aa88", 1.35, [310, 245], 1.0, True))
                    self.assertEqual((two["text"], two["text_effect"], two["text_color"], two["position"],
                                      two["opacity"], two["topmost"]),
                                     ("第二块", "comic", "#f27838", [555, 360], .70, False))
                    hint.change_widget("countdown")
                    root.update()
                    self.assertTrue(all(block.root.winfo_ismapped() for block in hint.blocks.windows.values()))
                    hint.toggle_hidden()
                    root.update()
                    self.assertTrue(all(not block.root.winfo_ismapped() for block in hint.blocks.windows.values()))
                finally:
                    root.destroy()

                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()
                    root.update()
                    self.assertEqual(set(hint.blocks.windows), set(saved["text_blocks"]))
                    self.assertEqual(hint.blocks.windows[first.key].display_text, "第一块")
                    self.assertEqual(hint.blocks.windows[second.key].position, (555, 360))
                    self.assertEqual(hint.widget, "countdown")
                finally:
                    root.destroy()

    def test_opening_editor_when_hidden_restores_note_after_cancel(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            note_position = [180, 120]
            save_config(config_path, {**initial_config(), "position": note_position, "topmost": False})
            with patch.object(app, "CONFIG_PATH", config_path), patch.object(app.win_api, "foreground", return_value=None):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()
                    hint.toggle_hidden()
                    self.assertTrue(hint.hidden)

                    hint.begin_edit()
                    root.update()
                    self.assertTrue(hint.editing)
                    self.assertFalse(hint.hidden)
                    self.assertTrue(root.attributes("-topmost"))
                    self.assertEqual(root.pack_slaves(), [hint.editor])
                    self.assertTrue(require(hint.format_bar).winfo_ismapped())

                    hint.finish_edit()
                    root.update_idletasks()
                    self.assertFalse(root.attributes("-topmost"))
                    self.assertEqual(root.pack_slaves(), [hint.content])
                    self.assertEqual(list(app.win_api.window_position(root)), note_position)
                    self.assertEqual(load_config(config_path)["position"], note_position)
                finally:
                    root.destroy()

    def test_timer_edit_saves_size_style_and_position_with_right_click(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            with patch.object(app, "CONFIG_PATH", config_path), patch.object(app.win_api, "foreground", return_value=None):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()
                    hint.change_widget("countdown")
                    width = hint.width
                    hint.begin_edit()
                    hint.timer_fields["minutes"].set("0")
                    hint.timer_fields["seconds"].set("9")
                    hint.edit_scale.set(1.25)
                    hint.style_picker.current(hint.styles.index("paper"))
                    hint.preview_edit_style()
                    hint.drag_start(SimpleNamespace(x_root=300, y_root=120))
                    hint.drag_move(SimpleNamespace(x_root=160, y_root=180))
                    hint.drag_end(None)
                    hint.save_on_right_click(None)
                    saved = load_config(config_path)
                    self.assertFalse(hint.editing)
                    self.assertEqual(saved["timers"]["countdown_seconds"], 9)
                    self.assertEqual(saved["widget_scale"], 1.25)
                    self.assertEqual(saved["theme"], "paper")
                    self.assertEqual(saved["position"], list(require(hint.position)))
                    self.assertGreater(hint.width, width)
                    self.assertEqual(hint.display_text, "00:09")
                    root.update_idletasks()
                    hint.content.event_generate("<ButtonPress-1>", x=8, y=32)
                    self.assertFalse(hint.timers["countdown"].running)
                    hint.content.event_generate("<ButtonRelease-1>", x=8, y=32)
                    self.assertTrue(hint.timers["countdown"].running)
                    hint.change_widget("pomodoro")
                    self.assertIn("专注", hint.name)
                    self.assertTrue(hint.timers["countdown"].running)
                    self.assertEqual(hint.display_text, "25:00")
                finally:
                    root.destroy()

    def test_switch_edit_save_and_restore_visibility(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            save_config(config_path, {**initial_config(), "mode": "application"})
            with patch.object(app, "CONFIG_PATH", config_path), patch.object(app.win_api, "foreground", return_value=None):
                root = tk.Tk()
                try:
                    root.withdraw()
                    hint = app.DeskHint(root)
                    hint.current = {"process": "anki.exe", "path": r"C:\Anki\anki.exe"}
                    hint.poll()
                    self.assertEqual(hint.scope.cget("text"), "Anki")
                    self.assertIn("显示答案", hint.display_text)
                    hint.current = {"process": "other.exe", "path": r"C:\other.exe"}
                    hint.poll()
                    self.assertEqual(hint.scope.cget("text"), "通用提示")
                    hint.open_settings()
                    root.update()
                    editor = next(w for w in descendants(hint.settings) if isinstance(w, tk.Text))
                    editor.delete("1.0", "end")
                    editor.insert("1.0", "测试通用提示\nCtrl + A")
                    save = next(w for w in descendants(hint.settings)
                                if isinstance(w, ttk.Button) and w.cget("text") == "保存")
                    save.invoke()
                    root.update()
                    self.assertEqual(load_config(config_path)["fallback"], "测试通用提示\nCtrl + A")
                    require(hint.settings).close()
                    hint.poll()
                    self.assertEqual(hint.display_text, "测试通用提示\nCtrl + A")
                    hint.toggle_hidden()
                    root.update()
                    self.assertTrue(hint.hidden)
                    self.assertEqual(root.state(), "withdrawn")
                    app.win_api.VisibilityControl.request_show()
                    hint.poll_visibility()
                    root.update()
                    self.assertFalse(hint.hidden)
                    self.assertNotEqual(root.state(), "withdrawn")
                finally:
                    root.destroy()

    def test_inline_edit_saves_plain_text_and_freezes_the_active_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            save_config(config_path, {**initial_config(), "theme": "paper"})
            with patch.object(app, "CONFIG_PATH", config_path), patch.object(app.win_api, "foreground", return_value=None):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    self.assertEqual(hint.mode, "fixed")
                    self.assertEqual(str(root.attributes("-transparentcolor")), TEXT_KEY)
                    self.assertEqual(root.pack_slaves(), [hint.content])
                    plain = "  保留  空格 | 保留竖线\n第二行\t制表符\n"
                    hint.begin_edit()
                    self.assertEqual(str(root.attributes("-transparentcolor")), TEXT_KEY)
                    self.assertEqual(root.pack_slaves(), [hint.editor])
                    self.assertEqual(hint.editor.cget("font"), str(hint.content.font))
                    bar = require(hint.format_bar)
                    self.assertEqual(tuple(bar.buttons), ("font", "style", "color"))
                    fonts = font_options(root)
                    family = next((name for name in fonts if name != DEFAULT_FONT_FAMILY), DEFAULT_FONT_FAMILY)
                    bar.buttons["font"].invoke()
                    item = next(widget for widget in descendants(hint.menu)
                                if isinstance(widget, tk.Button) and widget.cget("text").strip().endswith(fonts[family]))
                    item.invoke()
                    self.assertIsNone(hint.menu)
                    root.update()
                    hint.editor.event_generate("<Control-MouseWheel>", delta=480)
                    bar.buttons["style"].event_generate("<Control-MouseWheel>", delta=120)
                    self.assertEqual(hint.edit_scale.get(), 1.25)
                    self.assertEqual(load_config(config_path)["widget_scale"], 1.0)
                    hint.editor.delete("1.0", "end")
                    hint.editor.insert("1.0", plain)
                    hint.save_on_right_click(None)
                    self.assertEqual(str(root.attributes("-transparentcolor")), TEXT_KEY)
                    self.assertEqual(root.pack_slaves(), [hint.content])
                    self.assertIsNone(hint.format_bar)
                    saved = load_config(config_path)
                    self.assertEqual(saved["fallback"], plain)
                    self.assertEqual(saved["font_family"], family)
                    self.assertEqual(saved["theme"], "paper")
                    self.assertEqual(saved["widget_scale"], 1.25)
                    self.assertTrue(hint.content.plain)
                    self.assertEqual(hint.content.text, plain)
                    root.update()
                    hint.content.event_generate("<MouseWheel>", delta=120)
                    hint.content.event_generate("<Control-MouseWheel>", delta=60)
                    self.assertEqual(hint.widget_scale, 1.25)
                    hint.content.event_generate("<Control-MouseWheel>", delta=60)
                    self.assertEqual(hint.widget_scale, 1.30)
                    self.assertEqual(load_config(config_path)["widget_scale"], 1.25)
                    hint.begin_edit()
                    self.assertEqual(load_config(config_path)["widget_scale"], 1.30)
                    root.update()
                    hint.editor.delete("1.0", "end")
                    hint.editor.event_generate("<Control-MouseWheel>", delta=-120)
                    self.assertEqual(hint.edit_scale.get(), 1.25)
                    hint.finish_edit()
                    self.assertEqual(load_config(config_path)["fallback"], plain)
                    self.assertEqual(load_config(config_path)["widget_scale"], 1.30)
                    self.assertEqual(hint.visual_theme["name"], "纸白")

                    hint.current = {"process": "anki.exe", "path": r"C:\Anki\anki.exe"}
                    hint.change_mode("application")
                    hint.begin_edit()
                    hint.current = {"process": "other.exe", "path": r"C:\other.exe"}
                    hint.refresh_note()
                    hint.editor.delete("1.0", "end")
                    hint.editor.insert("1.0", "E | 修改")
                    hint.save_edit()
                    saved = load_config(config_path)
                    self.assertEqual(saved["profiles"]["anki.exe"]["text"], "E | 修改")
                    self.assertEqual(saved["fallback"], plain)
                    self.assertEqual(hint.content.text, plain)

                    hint.toggle_pin()
                    self.assertFalse(load_config(config_path)["topmost"])

                    hint.begin_edit()
                    hint.editor.delete("1.0", "end")
                    hint.save_edit()
                    self.assertEqual(hint.content.find_all(), ())
                    with patch.object(hint.hotkey, "take_edit_request", return_value=True):
                        hint.poll_visibility()
                    self.assertTrue(hint.editing)
                finally:
                    root.destroy()

    def test_text_effect_selection_previews_and_saves_separately_from_theme(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            save_config(config_path, {**initial_config(), "fallback": "BOOM！ 彩色文字", "theme": "paper"})
            with (patch.object(app, "CONFIG_PATH", config_path),
                  patch.object(app.win_api, "foreground", return_value=None),
                  patch.object(app.win_api, "animations_enabled", return_value=False)):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()
                    self.assertEqual(set(TEXT_EFFECT_NAMES), {"comic", "wave", "jelly", "ascii", "tech", "glitch"})
                    for effect, label in TEXT_EFFECT_NAMES.items():
                        hint.begin_edit()
                        require(hint.format_bar).buttons["style"].invoke()
                        choices = {widget.cget("text").strip("✓ "): widget for widget in descendants(hint.menu)
                                   if isinstance(widget, tk.Button)}
                        expected = set(TEXT_EFFECT_NAMES.values())
                        if hint.edit_effect != "plain":
                            expected.add("恢复普通文字")
                        self.assertEqual(set(choices), expected)
                        choices[label].invoke()
                        if effect in ("comic", "wave", "jelly"):
                            self.assertTrue(any(hint.editor.tag_ranges(tag) for tag in hint.effect_tags))
                        self.assertEqual(str(root.attributes("-transparentcolor")), TEXT_KEY)
                        self.assertIsNotNone(hint.format_bar)
                        hint.save_on_right_click(None)
                        self.assertEqual(load_config(config_path)["text_effect"], effect)
                        self.assertEqual(load_config(config_path)["theme"], "paper")
                        self.assertFalse(hint.editing)
                        self.assertEqual(hint.content.text, "BOOM！ 彩色文字")
                        if effect in ("wave", "jelly", "tech", "glitch"):
                            root.update_idletasks()
                            self.assertTrue(hint.content.raster.layer.visible)
                        else:
                            self.assertGreater(len(hint.content.find_all()), 1)
                    hint.begin_edit()
                    require(hint.format_bar).buttons["style"].invoke()
                    reset = next(w for w in descendants(hint.menu)
                                 if isinstance(w, tk.Button) and "恢复普通文字" in w.cget("text"))
                    reset.invoke()
                    self.assertEqual(hint.edit_effect, "plain")
                    self.assertFalse(any(hint.editor.tag_ranges(tag) for tag in hint.effect_tags))
                    hint.finish_edit()
                    self.assertEqual(load_config(config_path)["text_effect"], "glitch")
                    hint.change_widget("countdown")
                    self.assertEqual(hint.display_text, "05:00")
                    self.assertEqual(len(hint.content.find_withtag("clock")), 1)
                finally:
                    root.destroy()

    def test_color_picker_previews_commits_and_restores_the_default(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            original = {**initial_config(), "fallback": "给文字上色", "theme": "paper", "position": [180, 120]}
            save_config(config_path, original)
            with (patch.object(app, "CONFIG_PATH", config_path),
                  patch.object(app.win_api, "foreground", return_value=None),
                  patch.object(app.win_api, "animations_enabled", return_value=False)):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()

                    def pick():
                        hint.begin_edit()
                        require(hint.format_bar).buttons["color"].invoke()
                        root.update()
                        return hint.menu

                    picker = pick()
                    preset = PRESET_COLORS[5]
                    swatch = picker.swatches[preset]
                    swatch.event_generate("<Enter>")
                    root.update_idletasks()
                    self.assertEqual(require(hint.preview_canvas).text_color, preset)
                    self.assertEqual(load_config(config_path), original)
                    swatch.event_generate("<Leave>")
                    root.update_idletasks()
                    self.assertIsNone(hint.preview_origin)

                    picker.hex_value.set("#88GG88")
                    self.assertEqual(picker.apply_button.cget("state"), "disabled")
                    picker.hex_value.set(" 888888 ")
                    root.update_idletasks()
                    self.assertEqual(require(hint.preview_canvas).itemcget("note_ink", "fill"), "#898989")
                    picker.apply_button.invoke()
                    self.assertIsNone(hint.menu)
                    self.assertEqual(hint.edit_color, "#888888")
                    self.assertEqual(load_config(config_path), original)
                    require(hint.format_bar).done.invoke()
                    self.assertEqual(load_config(config_path)["text_color"], "#888888")
                    self.assertEqual(hint.content.itemcget("note_ink", "fill"), "#898989")

                    pick().default_button.invoke()
                    self.assertIsNone(hint.edit_color)
                    hint.finish_edit()
                    self.assertEqual(hint.content.text_color, "#888888")
                    pick().default_button.invoke()
                    require(hint.format_bar).done.invoke()
                    self.assertIsNone(load_config(config_path)["text_color"])
                    self.assertEqual(hint.content.itemcget("note_ink", "fill"), get_theme("paper")["text"])
                finally:
                    root.destroy()

    def test_wave_and_jelly_move_inside_stable_window_bounds(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            text = "Wave 波浪"
            save_config(config_path, {**initial_config(), "fallback": text, "theme": "paper",
                                      "widget_scale": 2.0, "position": [180, 120]})
            with (patch.object(app, "CONFIG_PATH", config_path),
                  patch.object(app.win_api, "foreground", return_value=None),
                  patch.object(app.win_api, "animations_enabled", return_value=True)):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()
                    canvas = hint.content

                    def settle(milliseconds):
                        tick = tk.BooleanVar(root)
                        root.after(milliseconds, tick.set, True)
                        root.wait_variable(tick)
                        root.update_idletasks()

                    settle(100)
                    for effect in ("wave", "jelly"):
                        with self.subTest(effect=effect):
                            hint.begin_edit()
                            hint.set_inline_option("effect", effect)
                            hint.save_edit()
                            settle(100)
                            renderer = canvas.effect_renderers[effect]

                            assert isinstance(renderer, (JellyText, WaveText))

                            def positions(renderer=renderer):
                                return tuple((frame.x, frame.y, frame.frame.size) for frame in renderer.frames)

                            geometry = root.geometry()
                            before = positions()
                            self.assertGreaterEqual(len(before), 6)
                            self.assertTrue(canvas.raster.layer.visible)
                            for _ in range(8):
                                settle(80)
                                self.assertEqual(root.geometry(), geometry)
                                if positions() != before:
                                    break
                            self.assertNotEqual(positions(), before)

                            canvas.set_text_effect(effect, animate=False)
                            settle(80)
                            still = positions()
                            settle(160)
                            self.assertEqual(positions(), still)
                            self.assertIsNone(renderer.job)
                            self.assertEqual(load_config(config_path)["fallback"], text)
                finally:
                    root.destroy()

    def test_glitch_animates_inside_fixed_bounds_and_stops_when_hidden(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            save_config(config_path, {**initial_config(), "fallback": "Glitch 故障",
                                      "text_effect": "glitch", "text_color": "#325874", "position": [180, 120]})
            with (patch.object(app, "CONFIG_PATH", config_path),
                  patch.object(app.win_api, "foreground", return_value=None),
                  patch.object(app.win_api, "animations_enabled", return_value=True)):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()
                    root.update()
                    canvas = hint.content

                    def settle(milliseconds):
                        ready = tk.BooleanVar(root)
                        root.after(milliseconds, ready.set, True)
                        root.wait_variable(ready)
                        root.update_idletasks()

                    def frames():
                        return tuple((tile.x, tile.y, tile.frame.size, tile.frame.tobytes())
                                     for tile in canvas.raster.frames)

                    settle(70)
                    geometry, start = root.geometry(), frames()
                    self.assertTrue(start and canvas.raster.layer.visible)
                    for _ in range(8):
                        settle(70)
                        self.assertEqual(root.geometry(), geometry)
                        if frames() != start:
                            break
                    self.assertNotEqual(frames(), start)
                    hint.toggle_hidden()
                    root.update_idletasks()
                    self.assertIsNone(canvas.effect_renderers["glitch"].job)
                    self.assertFalse(canvas.raster.layer.visible)
                finally:
                    root.destroy()

    def test_ascii_wave_and_pointer_keep_the_window_fixed(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            original = {**initial_config(), "fallback": "AirNote 浮字", "theme": "paper",
                        "widget_scale": 2.0, "position": [180, 120]}
            save_config(config_path, original)
            with (patch.object(app, "CONFIG_PATH", config_path),
                  patch.object(app.win_api, "foreground", return_value=None),
                  patch.object(app.win_api, "animations_enabled", return_value=True)):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()

                    def wait_frame(milliseconds=80):
                        tick = tk.BooleanVar(root)
                        root.after(milliseconds, tick.set, True)
                        root.wait_variable(tick)

                    def snapshot(canvas):
                        items = canvas.find_withtag("ascii_text")
                        self.assertTrue(items)
                        lines = canvas.effect_renderers["ascii"].lines
                        return (tuple(tuple(canvas.coords(item)) for item in items),
                                tuple(line.frame.tobytes() for line in lines))

                    def assert_animated(canvas):
                        root.update_idletasks()
                        geometry = root.geometry()
                        positions, pixels = snapshot(canvas)
                        for _ in range(8):
                            wait_frame()
                            current_positions, current_pixels = snapshot(canvas)
                            self.assertEqual(current_positions, positions)
                            self.assertEqual(root.geometry(), geometry)
                            self.assertLessEqual(canvas.bbox("ascii_text")[2], canvas.fitted_width)
                            if current_pixels != pixels:
                                return
                        self.fail("The ASCII raster stayed static")

                    hint.begin_edit()
                    require(hint.format_bar).buttons["style"].invoke()
                    root.update()
                    row = next(widget for widget in descendants(hint.menu)
                               if isinstance(widget, tk.Button) and TEXT_EFFECT_NAMES["ascii"] in widget.cget("text"))
                    row.event_generate("<Enter>")
                    assert_animated(hint.preview_canvas)
                    self.assertEqual(load_config(config_path), original)
                    row.invoke()
                    hint.save_edit()
                    canvas = hint.content
                    renderer = canvas.effect_renderers["ascii"]
                    assert isinstance(renderer, AsciiText)
                    outside = (-100000, -100000)
                    with patch.object(canvas, "winfo_pointerxy", return_value=outside) as mouse:
                        assert_animated(canvas)
                        geometry = root.geometry()
                        self.assertEqual(canvas.text, original["fallback"])
                        self.assertTrue(canvas.raster.layer.visible)
                        self.assertFalse(canvas.find_withtag("raster_fallback"))
                        line = renderer.lines[0]
                        raster = line.raster
                        width, height = raster.width, raster.height
                        cursor = (-width * .38, 0)
                        idle = raster.render(1.3, light=True)
                        interactive = raster.render(1.3, light=True, pointer=cursor, hover=1)
                        self.assertNotEqual(idle.crop((0, 0, width // 2, height)).tobytes(),
                                            interactive.crop((0, 0, width // 2, height)).tobytes())
                        far_edge = (width * 3 // 4, 0, width, height)
                        self.assertEqual(idle.crop(far_edge).tobytes(), interactive.crop(far_edge).tobytes())
                        self.assertEqual(idle.getpixel((0, 0))[3], 0)

                        local_x = round(line.x + width * .12 - canvas.canvasx(0))
                        local_y = round(line.y + height * .5 - canvas.canvasy(0))
                        mouse.return_value = (canvas.winfo_rootx() + local_x, canvas.winfo_rooty() + local_y)
                        wait_frame(160)
                        self.assertGreater(renderer.hover, .2)
                        self.assertIsNotNone(renderer.pointer)
                        pressed = local_x | (local_y << 16)
                        layer = canvas.raster.layer
                        layer.handle_message(layer.hwnd, WM_LBUTTONDOWN, 1, pressed)
                        layer.handle_message(layer.hwnd, WM_LBUTTONUP, 0, pressed)
                        wait_frame()
                        self.assertTrue(renderer.ripples)
                        mouse.return_value = outside
                        wait_frame(800)
                        self.assertLess(renderer.hover, .1)
                        self.assertEqual(root.geometry(), geometry)

                    hint.toggle_hidden()
                    root.update_idletasks()
                    self.assertIsNone(renderer.job)
                    self.assertFalse(canvas.raster.layer.visible)
                    hint.show_overlay()
                    assert_animated(hint.content)

                    hint.content.set_text_effect("ascii", animate=False)
                    rest = snapshot(hint.content)
                    wait_frame()
                    self.assertEqual(snapshot(hint.content), rest)
                    self.assertIsNone(renderer.job)
                    self.assertTrue(canvas.raster.layer.visible)

                    with patch.object(canvas.raster.layer, "paint", return_value=False):
                        renderer.resume()
                        root.update_idletasks()
                        self.assertFalse(canvas.raster.layer.visible)
                        self.assertTrue(canvas.find_withtag("raster_fallback"))
                    renderer.resume()
                    root.update_idletasks()
                    self.assertTrue(canvas.raster.layer.visible)
                    self.assertFalse(canvas.find_withtag("raster_fallback"))

                    layer = canvas.raster.layer
                    layer.handle_message(layer.hwnd, WM_RBUTTONDOWN, 0x02, 8 | (12 << 16))
                    wait_frame()
                    self.assertIsNotNone(hint.menu)
                    hint.close_menu()

                    with patch.object(layer, "paint", wraps=layer.paint) as painted:
                        hint.preview_opacity(.7)
                        root.update_idletasks()
                        self.assertAlmostEqual(painted.call_args.kwargs["opacity"], .7, places=2)
                        hint.preview_opacity(1.0)
                    x, y = canvas.winfo_rootx() + 8, canvas.winfo_rooty() + 12
                    screen_point = (x & 0xffff) | ((y & 0xffff) << 16)
                    ctrl_wheel_down = 0x08 | ((-120 & 0xffff) << 16)
                    layer.handle_message(layer.hwnd, WM_MOUSEWHEEL, ctrl_wheel_down, screen_point)
                    wait_frame(320)
                    self.assertEqual(hint.widget_scale, 1.95)
                    self.assertEqual(load_config(config_path)["widget_scale"], 1.95)
                    root.update_idletasks()
                    self.assertTrue(canvas.raster.layer.visible)
                finally:
                    root.destroy()

    def test_tech_fine_dashes_have_visible_cores_and_clear_gaps(self):
        width, height = 24, 48
        pixels = bytes(255 if 7 <= x < 17 and 5 <= y < 43 else 0
                       for y in range(height) for x in range(width))
        mask = Mask(width, height, pixels)
        background = Image.new("RGBA", (width, height), "#fcfcfc")
        for size in (20, 40):
            with self.subTest(size=size):
                glyph = build_glyph(mask, "#f5f5f5", "#f5f5f5", font_px=size)
                outline = glyph.outline.getchannel("A")
                vertical = [max(outline.getpixel((x, y)) for x in range(4, 10)) for y in range(10, 38)]
                self.assertGreaterEqual(sum(coverage >= 220 for coverage in vertical), 5)
                self.assertGreaterEqual(sum(coverage <= 8 for coverage in vertical), 4)
                self.assertEqual(outline.getpixel((12, 24)), 0)
                composed = Image.alpha_composite(background, glyph.outline).convert("L")
                self.assertLess(min(composed.tobytes()), 214)

    def test_tech_outlines_one_glyph_and_returns_it_after_a_drag(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            save_config(config_path, {**initial_config(), "fallback": "React Bits", "theme": "paper",
                                      "text_effect": "tech", "widget_scale": 2.0, "position": [180, 120]})
            with (patch.object(app, "CONFIG_PATH", config_path),
                  patch.object(app.win_api, "foreground", return_value=None),
                  patch.object(app.win_api, "animations_enabled", return_value=True)):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()
                    canvas = hint.content
                    renderer = canvas.effect_renderers["tech"]
                    assert isinstance(renderer, TechText)
                    layer = canvas.raster.layer

                    def settle(milliseconds):
                        tick = tk.BooleanVar(root)
                        root.after(milliseconds, tick.set, True)
                        root.wait_variable(tick)

                    settle(100)
                    glyph = renderer.glyphs[3]
                    left, top, right, bottom = glyph.slot
                    x = round((left + right) / 2 - canvas.canvasx(0))
                    y = round((top + bottom) / 2 - canvas.canvasy(0))
                    screen = canvas.winfo_rootx() + x, canvas.winfo_rooty() + y
                    with patch.object(canvas, "winfo_pointerxy", return_value=screen) as pointer:
                        settle(400)
                        geometry = root.geometry()
                        self.assertTrue(layer.visible)
                        self.assertEqual(renderer.selection, 3)
                        self.assertGreater(glyph.reveal, .9)
                        self.assertTrue(all(other.reveal < .1 for other in renderer.glyphs if other is not glyph))
                        self.assertLess(glyph.art.outline.getchannel("A").histogram()[255],
                                        glyph.art.solid.getchannel("A").histogram()[255])

                        layer.handle_message(layer.hwnd, WM_LBUTTONDOWN, 1, x | (y << 16))
                        settle(60)
                        pointer.return_value = screen[0] + 6, screen[1] - 5
                        settle(100)
                        self.assertEqual((glyph.x, glyph.y), (glyph.home[0] + 6, glyph.home[1] - 5))
                        layer.handle_message(layer.hwnd, WM_LBUTTONUP, 0, (x + 6) | ((y - 5) << 16))
                        settle(800)
                        self.assertIsNone(renderer.grab)
                        self.assertEqual((glyph.x, glyph.y), glyph.home)
                        self.assertEqual(root.geometry(), geometry)

                        layer.handle_message(layer.hwnd, WM_LBUTTONDOWN, 1, x | (y << 16))
                        layer.handle_message(layer.hwnd, WM_LBUTTONUP, 0, x | (y << 16))
                        settle(65)
                        self.assertLess(glyph.y, glyph.home[1])

                    hint.toggle_hidden()
                    root.update_idletasks()
                    self.assertFalse(layer.visible)
                    hint.show_overlay()
                    canvas.set_text_effect("tech", animate=False)
                    settle(60)
                    self.assertTrue(layer.visible)
                    self.assertIsNone(renderer.job)
                    self.assertTrue(all(glyph.frame is glyph.art.solid for glyph in renderer.glyphs))
                finally:
                    root.destroy()

    def test_inline_format_hover_previews_without_committing_or_editing_draft(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            original = {**initial_config(), "fallback": "原来的桌面文字", "theme": "paper",
                        "position": [180, 120]}
            save_config(config_path, original)
            with (patch.object(app, "CONFIG_PATH", config_path),
                  patch.object(app.win_api, "foreground", return_value=None),
                  patch.object(app.win_api, "animations_enabled", return_value=False)):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    hint.show_overlay()
                    hint.begin_edit()
                    draft = "临时草稿 BOOM！"
                    hint.editor.delete("1.0", "end")
                    hint.editor.insert("1.0", draft)
                    hint.editor.mark_set("insert", "1.2")
                    hint.editor.tag_add("sel", "1.1", "1.3")
                    root.update_idletasks()
                    initial_family = hint.edit_font
                    initial_position = hint.position

                    def open_menu(kind):
                        require(hint.format_bar).buttons[kind].invoke()
                        root.update()

                    def row(label):
                        return next(widget for widget in descendants(hint.menu)
                                    if isinstance(widget, tk.Button)
                                    and widget.cget("text").strip("✓ ") == label)

                    def assert_editor_unchanged():
                        self.assertEqual(hint.editor.get("1.0", "end-1c"), draft)
                        self.assertEqual(hint.editor.index("insert"), "1.2")
                        self.assertEqual(tuple(map(str, hint.editor.tag_ranges("sel"))), ("1.1", "1.3"))
                        self.assertEqual(hint.position, initial_position)
                        self.assertEqual(load_config(config_path), original)

                    fonts = font_options(root)
                    candidate = next((family for family in fonts if family != initial_family), initial_family)
                    open_menu("font")
                    font_row = row(fonts[candidate])
                    font_row.event_generate("<Enter>")
                    root.update_idletasks()
                    preview = require(hint.preview_canvas)
                    self.assertTrue(preview.winfo_ismapped())
                    self.assertEqual(preview.text, draft)
                    self.assertEqual(preview.font.cget("family"), resolve_font_family(root, candidate))
                    self.assertEqual(hint.edit_font, initial_family)
                    assert_editor_unchanged()
                    font_row.event_generate("<Leave>")
                    root.update_idletasks()
                    self.assertIsNone(hint.preview_origin)
                    self.assertFalse(preview.winfo_ismapped())
                    self.assertTrue(hint.editor.winfo_ismapped())
                    hint.close_menu()

                    open_menu("style")
                    for effect in TEXT_EFFECT_NAMES:
                        item = row(TEXT_EFFECT_NAMES[effect])
                        item.event_generate("<Enter>")
                        root.update_idletasks()
                        self.assertEqual(preview.text_effect, effect)
                        self.assertEqual(preview.theme, get_theme("paper"))
                        if effect == "tech":
                            renderer = preview.effect_renderers[effect]
                            assert isinstance(renderer, TechText)
                            self.assertTrue(renderer.glyphs)
                        else:
                            self.assertTrue(preview.find_withtag(f"{effect}_text"))
                        item.event_generate("<Leave>")
                    self.assertFalse(preview.find_withtag("comic_text"))
                    self.assertEqual(hint.edit_effect, "plain")
                    assert_editor_unchanged()
                    hint.close_menu()
                    root.update_idletasks()
                    self.assertIsNone(hint.preview_origin)
                    self.assertTrue(hint.editor.winfo_ismapped())
                    assert_editor_unchanged()

                    open_menu("style")
                    comic = row("漫画风格文字")
                    comic.event_generate("<Enter>")
                    comic.invoke()
                    self.assertEqual(hint.edit_effect, "comic")
                    self.assertIsNone(hint.preview_origin)
                    assert_editor_unchanged()
                    open_menu("style")
                    row("果冻拉伸文字").event_generate("<Enter>")
                    require(hint.menu).event_generate("<Button-3>", x=2, y=2)
                    root.update_idletasks()
                    self.assertFalse(hint.editing)
                    self.assertIsNone(hint.preview_origin)
                    saved = load_config(config_path)
                    self.assertEqual(saved["fallback"], draft)
                    self.assertEqual(saved["theme"], "paper")
                    self.assertEqual(saved["text_effect"], "comic")
                finally:
                    root.destroy()


if __name__ == "__main__":
    unittest.main()
