"""Regression tests for real Tk controllers, always isolated from the user's notes."""
import ctypes
import tempfile
import tkinter as tk
import unittest
from contextlib import ExitStack
from ctypes import wintypes
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import patch

import app
from book_clock import CLOCK_PALETTES, book_clock
from color_picker import PRESET_COLORS, ColorPicker
from hover_gear import (
    HOLD_SECONDS,
    WM_CAPTURECHANGED,
    WM_MOUSEMOVE,
    GearPress,
    HoverGear,
)
from model import initial_config, load_config, new_text_block, save_config
from mountain_clock import mountain_clock
from pomodoro_dial import fader_limit, fader_minutes
from raster_surface import WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSEWHEEL
from settings import ApplicationPicker
from test_ui import descendants, require
from themes import THEMES
from tray import WM_CONTEXTMENU, TrayIcon


class FaderGeometry(unittest.TestCase):
    def test_full_travel_ranges_and_clamped_endpoints(self):
        for rest in (False, True):
            for n in range(1, 1441):
                limit = max(15 if rest else 60, ((n + 14) // 15) * 15)
                self.assertEqual(fader_limit(n, rest=rest), limit)
                for width in (300, 338):
                    x = 65.5 + (width - 162) * (n - 1) / (limit - 1)
                    self.assertEqual(fader_minutes(x, limit, width), n)
        self.assertEqual(fader_minutes(-80, 60), 1)
        self.assertEqual(fader_minutes(390, 1440), 1440)


class GearGestures(unittest.TestCase):
    def test_hold_needs_motion_and_drag_cannot_become_a_click_again(self):
        with patch("hover_gear.monotonic", return_value=0) as now:
            click = GearPress((12, 16))
            now.return_value = HOLD_SECONDS + .01
            click.release((14, 15), True)
            self.assertEqual(click.result, "click")
            drag = GearPress((12, 16))
            drag.move((30, 16))
            self.assertFalse(drag.dragging)
            now.return_value += HOLD_SECONDS + .01
            drag.advance()
            self.assertTrue(drag.dragging)
            drag.release((12, 16), True)
            self.assertEqual(drag.result, "drop")
            drag.cancel()  # ReleaseCapture also sends WM_CAPTURECHANGED.
            self.assertEqual(drag.result, "drop")
            swipe = GearPress((12, 16))
            swipe.move((-40, 16))
            swipe.release((12, 16), True)
            self.assertEqual(swipe.result, "cancel")


class DesktopFlows(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = stack.enter_context(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "config.json"
        stack.enter_context(patch.object(app, "CONFIG_PATH", self.path))
        self.foreground = stack.enter_context(patch.object(app.win_api, "foreground", return_value=None))
        self.apps = stack.enter_context(patch.object(app.win_api, "running_apps", return_value=[]))
        self.animations = stack.enter_context(patch.object(app.win_api, "animations_enabled", return_value=False))
        control = self.control = stack.enter_context(patch.object(app.win_api, "VisibilityControl")).return_value
        control.registered = control.edit_registered = True
        control.check.return_value = (False, False)
        control.take_edit_request.return_value = False
        self.errors = []
        self.root = tk.Tk()
        self.root.withdraw()
        self.closed = False
        stack.enter_context(patch.object(self.root, "report_callback_exception", self.callback_error))
        self.addCleanup(self.cleanup_desktop)

    def callback_error(self, kind, value, tb):
        self.errors.append(value.with_traceback(tb))

    def cleanup_desktop(self):
        if not self.closed:
            self.root.update()
            self.root.destroy()
        if self.errors:
            raise self.errors[0]

    def start(self, **overrides) -> app.DeskHint:
        self.closed = False
        save_config(self.path, {**initial_config(), "position": [320, 160], **overrides})
        self.note = app.DeskHint(self.root)
        self.note.show_overlay()
        self.root.update()
        return self.note

    def settings(self):
        self.note.open_settings()
        self.root.update()
        return require(self.note.settings)

    def send_layer_input(self, layer, *messages):
        # Drive the real WNDPROC under Tcl's event loop. Calling the Python
        # method directly cannot detect illegal re-entry into _tkinter.
        post = app.win_api.user32.PostMessageW
        post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        for message, wparam, lparam in messages:
            self.assertTrue(post(layer.hwnd, message, wparam, lparam))
        self.root.after(80, self.root.quit)
        self.root.mainloop()
        self.root.update()

    def hover_gear(self, target) -> HoverGear:
        x, y = app.win_api.window_position(target.root)
        target.content.update_gear_at(x + 5, y + 5)
        self.root.update_idletasks()
        return require(target.content.gear)

    def test_pinned_timer_recovers_native_order_without_stealing_focus_or_restarting(self):
        h = self.start(widget="pomodoro")
        api = app.win_api
        owner = api._window_handle(self.root)
        layer = require(h.content.raster.layer.hwnd)
        timer = h.timers["pomodoro"]
        timer.start()
        deadline = timer._deadline
        cover = tk.Toplevel(self.root)
        cover.geometry("400x300+300+120")
        cover.update()
        cover.focus_force()
        flags = api.SWP_NOACTIVATE | api.SWP_NOSIZE | api.SWP_NOMOVE
        self.assertTrue(api.user32.SetWindowPos(owner, api.HWND_NOTOPMOST, 0, 0, 0, 0, flags))
        cover.lift()
        self.root.update_idletasks()
        self.assertFalse(api.user32.GetWindowLongW(layer, api.GWL_EXSTYLE) & api.WS_EX_TOPMOST)
        h.poll()
        self.root.update()
        for hwnd in (owner, layer):
            self.assertTrue(api.user32.GetWindowLongW(hwnd, api.GWL_EXSTYLE) & api.WS_EX_TOPMOST)
        self.assertIs(self.root.focus_get(), cover)
        self.assertEqual(timer._deadline, deadline)
        h.toggle_pin()
        with patch.object(api, "ensure_timer_topmost") as check:
            h.poll()
            check.assert_not_called()
        self.assertFalse(api.user32.GetWindowLongW(layer, api.GWL_EXSTYLE) & api.WS_EX_TOPMOST)
        h.toggle_pin()
        h.begin_edit()
        with patch.object(api, "ensure_timer_topmost") as check:
            h.poll()
            check.assert_not_called()
        h.finish_edit()
        h.toggle_hidden()
        with patch.object(api, "ensure_timer_topmost") as check:
            h.poll()
            check.assert_not_called()

    def test_clock_detects_stale_topmost_flag_but_respects_other_pinned_windows(self):
        h = self.start(widget="pomodoro", pomodoro_style="classic")
        api = app.win_api
        layer = require(h.content.raster.layer.hwnd)
        cover = tk.Toplevel(self.root)
        cover.update()
        cover_id = cover.winfo_id()
        with (patch.object(api.user32, "WindowFromPoint", return_value=cover_id) as lookup,
              patch.object(api, "make_overlay") as repair):
            h.poll()
            repair.assert_not_called()  # Other NotePop windows stay in front.
            with patch.object(api.os, "getpid", return_value=-1):
                h.poll()
                repair.assert_called_once_with(self.root, activate=False, topmost=True)
                repair.reset_mock()
                cover.attributes("-topmost", True)
                cover.update()
                h.poll()
                repair.assert_not_called()
                lookup.return_value = layer
                h.poll()
                repair.assert_not_called()

    def test_countdown_click_target_includes_empty_space_and_excludes_gear(self):
        h = self.start(widget="countdown", theme="slate", widget_scale=2, opacity=.55,
                       timers={"countdown_seconds": 5})
        c = h.content
        timer = h.timers["countdown"]
        layer = c.raster.layer
        lookup = app.win_api.user32.WindowFromPoint
        lookup.argtypes = [wintypes.POINT]
        lookup.restype = wintypes.HWND

        def click_gap():
            x, y = 5, c.timer_boxes["muted"][1] + 2
            left, top = c.winfo_rootx(), c.winfo_rooty()
            self.assertEqual(lookup(wintypes.POINT(left + x, top + y)), layer.hwnd)
            self.assertNotEqual(lookup(wintypes.POINT(left + c.winfo_width() - 12, top + 12)), layer.hwnd)
            self.send_layer_input(layer, (WM_LBUTTONDOWN, 1, x | y << 16), (WM_LBUTTONUP, 0, x | y << 16))

        with patch.object(timer, "_clock", return_value=0) as now, patch("app.winsound.MessageBeep"):
            click_gap()
            self.assertTrue(timer.running)
            now.return_value = 1
            click_gap()
            self.assertFalse(timer.running)
            self.assertIn("已暂停", c.itemcget("muted", "text"))
            now.return_value = 15
            h.poll()
            self.root.update()
            self.assertEqual(h.display_text, "00:04")
            click_gap()
            self.assertTrue(timer.running)
            now.return_value = 19
            h.poll()
            self.assertEqual(h.display_text, "00:00")
            self.assertIn("已结束", c.itemcget("muted", "text"))

    def test_countdown_coverage_changes_with_background_without_changing_theme(self):
        h = self.start(widget="countdown", theme="slate", widget_scale=2)
        for light, ink in ((True, "#171717"), (False, "#f5f5f5"), (True, "#171717")):
            h.next_background_check = 0
            with patch("app.light_background", return_value=light):
                h.poll()
            self.root.update()
            self.assertEqual(h.content.itemcget("clock", "fill"), ink)
            self.assertEqual(h.config["theme"], "slate")
            frame = h.content.raster.frames[1].frame
            self.assertEqual(frame.mode, "RGBA")
            histogram = frame.getcolors(frame.width * frame.height)
            if histogram is None:
                self.fail("The histogram should fit one entry per pixel")
            pixels = {rgba: count for count, rgba in histogram if isinstance(rgba, tuple)}
            self.assertGreater(pixels[(*bytes.fromhex(ink[1:]), 255)], 500)
            self.assertTrue(any(1 < alpha < 254 for _, _, _, alpha in pixels))
        for close in (h.finish_edit, h.save_edit):
            h.begin_edit()
            close()
            self.root.update()
            self.assertEqual(h.content.itemcget("clock", "fill"), "#171717")
            self.assertTrue(h.content.raster.layer.visible)

    def test_inline_editor_whitespace_refocuses_and_selects_only_current_note(self):
        h = self.start(mode="fixed", fallback="待办    提醒", opacity=.7,
                       text_blocks={"a": new_text_block("日程    安排")})
        for surface in (h, h.blocks.windows["a"]):
            surface.begin_edit()
            self.root.update()
            editor = surface.editor
            self.assertNotEqual(editor.cget("background"), app.TEXT_KEY)
            self.assertAlmostEqual(float(surface.root.attributes("-alpha")), 1)
            surface.focus_toolbar(None)
            self.root.update()
            self.assertIsNot(self.root.focus_get(), editor)
            for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
                editor.event_generate(event, x=editor.winfo_width() // 2, y=editor.winfo_height() // 2)
            self.root.update()
            self.assertIs(self.root.focus_get(), editor)
            editor.event_generate("<Control-a>")
            self.assertEqual(editor.get("sel.first", "sel.last"), surface.display_text)
            editor.event_generate("<KeyPress-x>")
            self.assertEqual(editor.get("1.0", "end-1c"), "x")
            surface.finish_edit()
            self.root.update()
            self.assertAlmostEqual(float(surface.root.attributes("-alpha")), surface.config["opacity"], places=2)
            self.assertNotEqual(surface.display_text, "x")

    def test_gear_drags_only_selected_window_commits_once_then_click_edits(self):
        extra = {**new_text_block("独立"), "position": [240, 290], "text_effect": "wave"}
        h = self.start(widget="text", mode="fixed", fallback="主便签", text_blocks={"b": extra})
        b = h.blocks.windows["b"]
        center = 16 | (16 << 16)
        motion = (16 + 62) | (((16 - 28) & 0xffff) << 16)
        with patch("hover_gear.monotonic", return_value=0) as now, \
                patch.object(app.win_api.user32, "GetAsyncKeyState", return_value=0):
            for target, other in ((h, b), (b, h)):
                x, y = require(target.position)
                original = self.path.read_bytes()
                other_position = other.position
                gear = self.hover_gear(target)
                layer = require(gear.layer)
                self.assertTrue(layer.visible)
                with patch.object(app, "save_config", wraps=save_config) as write:
                    self.send_layer_input(layer, (WM_LBUTTONDOWN, 1, center))
                    self.assertFalse(target.editing)
                    now.return_value += HOLD_SECONDS + .05
                    self.send_layer_input(layer, (WM_MOUSEMOVE, 1, motion))
                    self.assertEqual(app.win_api.window_position(target.root), (x + 62, y - 28))
                    self.assertTrue(layer.visible)
                    self.assertEqual(self.path.read_bytes(), original)
                    self.send_layer_input(layer, (WM_LBUTTONUP, 0, center))
                    self.assertEqual(write.call_count, 1)
                self.assertFalse(target.editing)
                self.assertEqual(target.position, (x + 62, y - 28))
                self.assertEqual(other.position, other_position)
                self.assertEqual(app.win_api.window_position(other.root), other_position)
                saved = load_config(self.path)
                self.assertEqual(saved["position"], list(require(h.position)))
                self.assertEqual(saved["text_blocks"]["b"]["position"], list(b.position))
                self.assertEqual(saved["text_blocks"]["b"]["text_effect"], "wave")
                self.hover_gear(target)
                self.send_layer_input(layer, (WM_LBUTTONDOWN, 1, center), (WM_LBUTTONUP, 0, center))
                self.assertTrue(target.editing)
                self.assertFalse(other.editing)
                target.finish_edit()
                self.root.update()

    def test_gear_finishes_when_pointer_leaves_nonactivating_surface(self):
        h = self.start(widget="text", mode="fixed", fallback="拖拽")
        gear = self.hover_gear(h)
        layer = require(gear.layer)
        x, y = require(h.position)
        cursor = [gear.winfo_rootx() + 16, gear.winfo_rooty() + 16]

        def cursor_pos(raw):
            point = ctypes.cast(raw, ctypes.POINTER(wintypes.POINT)).contents
            point.x, point.y = cursor
            return 1

        # Outside a background window Windows may send no further messages.
        with patch("hover_gear.monotonic", return_value=0) as now, \
                patch.object(app.win_api.user32, "GetCursorPos", side_effect=cursor_pos), \
                patch.object(app.win_api.user32, "GetAsyncKeyState", return_value=-32768) as key:
            layer.handle_message(layer.hwnd, WM_LBUTTONDOWN, 1, 16 | (16 << 16))
            cursor[0] += 100
            gear.handle_input()
            self.assertEqual(app.win_api.window_position(h.root), (x, y))
            now.return_value = HOLD_SECONDS + .05
            gear.handle_input()
            self.assertEqual(app.win_api.window_position(h.root), (x + 100, y))
            cursor[1] += 45
            key.return_value = 0
            gear.handle_input()
            self.assertEqual(load_config(self.path)["position"], [x + 100, y + 45])
            self.assertFalse(h.editing)
            self.assertIsNone(layer.press)
            self.assertNotEqual(app.win_api.user32.GetCapture(), layer.hwnd)

    def test_gear_capture_loss_hide_and_write_failure_restore_position(self):
        h = self.start(widget="text", mode="fixed", fallback="保留位置")
        initial = h.position
        saved = self.path.read_bytes()
        center = 16 | (16 << 16)
        with patch("hover_gear.monotonic", return_value=0) as now, \
                patch.object(app.win_api.user32, "GetAsyncKeyState", return_value=0):
            for how in ("capture", "hidden", "save_error"):
                gear = self.hover_gear(h)
                layer = require(gear.layer)
                layer.handle_message(layer.hwnd, WM_LBUTTONDOWN, 1, center)
                now.return_value += HOLD_SECONDS + .05
                layer.handle_message(layer.hwnd, WM_MOUSEMOVE, 1, center + 80)
                h.content.update_gear_at(-10000, -10000)
                self.assertTrue(layer.visible)
                self.assertNotEqual(app.win_api.window_position(h.root), initial)
                if how == "hidden":
                    h.toggle_hidden()
                    self.assertIsNone(gear.input_job)
                    self.assertFalse(layer.visible)
                    h.toggle_hidden()
                elif how == "capture":
                    layer.handle_message(layer.hwnd, WM_CAPTURECHANGED, 0, 0)
                    gear.handle_input()
                else:
                    with patch("app.save_config", side_effect=OSError("写入失败")), \
                            patch("app.messagebox.showerror") as report:
                        layer.handle_message(layer.hwnd, WM_LBUTTONUP, 0, center)
                        gear.handle_input()
                        report.assert_called_once()
                self.root.update()
                self.assertEqual(app.win_api.window_position(h.root), initial)
                self.assertEqual(h.position, initial)
                self.assertFalse(h.editing)
                self.assertEqual(self.path.read_bytes(), saved)
                self.assertIsNone(layer.press)

    def test_gear_stays_under_pointer_at_hour_boundary_without_toggling_clock(self):
        h = self.start(widget="pomodoro", widget_scale=1.5, timers={"focus_seconds": 3600})
        timer = h.timers["pomodoro"]
        with patch.object(timer, "_clock", return_value=0) as clock, \
                patch("hover_gear.monotonic", return_value=0) as now, \
                patch.object(app.win_api.user32, "GetAsyncKeyState", return_value=0):
            timer.start()
            h.poll()
            self.root.update()
            gear = self.hover_gear(h)
            layer = require(gear.layer)
            center = 16 | (16 << 16)
            layer.handle_message(layer.hwnd, WM_LBUTTONDOWN, 1, center)
            now.return_value = HOLD_SECONDS + .01
            layer.handle_message(layer.hwnd, WM_MOUSEMOVE, 1, center + 52)
            gear.handle_input()
            self.root.update()
            grip = (gear.winfo_rootx(), gear.winfo_rooty())
            clock.return_value = 1.5
            h.poll()
            self.root.update()
            self.assertEqual(h.display_text, "59:59")
            self.assertEqual((gear.winfo_rootx(), gear.winfo_rooty()), grip)
            self.assertEqual(gear.origin, grip)
            layer.handle_message(layer.hwnd, WM_LBUTTONUP, 0, center)
            gear.handle_input()
            self.assertEqual(load_config(self.path)["position"], list(require(h.position)))
            self.assertTrue(timer.running)
            self.assertEqual(timer.seconds_left, 3599)
            self.assertFalse(h.editing)

    def test_gear_fallback_drag_does_not_open_editor(self):
        with patch("win_api.paint_layered", return_value=False), \
                patch("hover_gear.monotonic", return_value=0) as now:
            h = self.start(text_blocks={"a": {**new_text_block("拖动"), "position": [120, 128]}})
            block = h.blocks.windows["a"]
            gear = self.hover_gear(block)
            x, y = block.position
            gear.event_generate("<ButtonPress-1>", x=16, y=16)
            now.return_value = HOLD_SECONDS + .01
            gear.event_generate("<B1-Motion>", x=44, y=50)
            self.root.update()
            gear.event_generate("<ButtonRelease-1>", x=16, y=16)
            self.root.update()
            self.assertFalse(block.editing)
            self.assertEqual(block.position, (x + 28, y + 34))
            self.assertEqual(load_config(self.path)["text_blocks"]["a"]["position"], list(block.position))

    def test_saved_block_positions_survive_first_map_and_unhide(self):
        left, top, _, _ = app.win_api.work_area(point=(0, 0))
        offsets = [(44, 64), (238, 170), (48, 260)]
        blocks = {key: {**new_text_block("NotePop"), "text_effect": key,
                        "position": [left + dx, top + dy]}
                  for key, (dx, dy) in zip(("plain", "tech", "wave"), offsets)}
        hint = self.start(text_blocks=blocks)
        for _ in range(2):
            for key, block in hint.blocks.windows.items():
                self.assertEqual(app.win_api.window_position(block.root), tuple(blocks[key]["position"]))
            hint.toggle_hidden()
            hint.toggle_hidden()
            self.root.update()

    def test_system_menu_dismiss_allows_next_tray_click_and_clears_preview(self):
        hint = self.start()
        hint.open_from_tray()
        self.root.update()

        def dismiss():
            menu = require(hint.menu)
            handle = app.win_api._window_handle(menu)
            self.assertTrue(app.win_api.user32.PostMessageW(handle, 0x0010, 0, 0))  # WM_CLOSE
            self.root.update()
            self.assertIsNone(hint.menu)

        dismiss()
        hint.open_tray_menu(380, 270)
        self.root.update()
        dismiss()
        hint.begin_edit()
        for name in ("style", "color"):
            bar = require(hint.format_bar)
            bar.buttons[name].invoke()
            self.root.update()
            hint.show_inline_preview("effect", "jelly")
            dismiss()
            self.assertIsNone(hint.preview_origin)
            self.assertTrue(hint.editing)

    def test_failed_save_preserves_all_drafts_and_later_retry(self):
        hint = self.start(fallback="原来的内容", text_blocks={"a": new_text_block("原来的文字块")})
        original = self.path.read_bytes()
        block = hint.blocks.windows["a"]
        block.begin_edit()
        block.editor.insert("end-1c", "A")
        hint.begin_edit()
        hint.editor.insert("end-1c", "B")
        with patch("app.save_config", side_effect=PermissionError("只读")), \
                patch("app.messagebox.showerror") as report:
            hint.save_edit()
            block.save_edit()
            self.assertEqual(report.call_count, 2)
        self.assertTrue(hint.editing and block.editing)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(hint.config["fallback"], "原来的内容")
        self.assertEqual(block.display_text, "原来的文字块")
        hint.save_edit()
        block.save_edit()
        saved = load_config(self.path)
        self.assertEqual(saved["fallback"], "原来的内容B")
        self.assertEqual(saved["text_blocks"]["a"]["text"], "原来的文字块A")

    def test_conflicting_file_can_be_closed_without_overwriting_external_change(self):
        hint = self.start()
        hint.begin_edit()
        hint.editor.insert("end-1c", "待保存")
        save_config(self.path, {**initial_config(), "fallback": "另一份配置"})
        with patch("app.messagebox.showerror") as report:
            hint.save_edit()
            self.assertIn("其他地方", report.call_args.args[1])
        draft = next((self.path.parent / "backups").glob("draft-*.json"))
        self.assertIn("待保存", load_config(draft)["fallback"])
        self.assertTrue(hint.editing)
        self.assertIn("待保存", hint.editor.get("1.0", "end-1c"))
        hint.finish_edit()
        hint.quit()
        self.closed = True
        self.assertEqual(load_config(self.path)["fallback"], "另一份配置")

    def test_manual_restore_protects_drafts_and_requires_confirmation(self):
        h = self.start(fallback="旧内容")
        h.save_appearance(fallback="新内容")
        backup = next((self.path.parent / "backups").glob("auto-*.json"))
        w = self.settings()
        pending = h.blocks.add()
        with patch("app.filedialog.askopenfilename", return_value=str(backup)) as pick, \
                patch.object(w, "_message", side_effect=[False, True]):
            h.restore_backup()
            pick.assert_not_called()
            pending.finish_edit()
            h.restore_backup()
            self.assertEqual(load_config(self.path)["fallback"], "新内容")
            h.restore_backup()
            self.closed = True
        self.assertTrue(h.closed)
        self.assertEqual(load_config(self.path)["fallback"], "旧内容")
        self.assertIn("新内容", [load_config(p)["fallback"] for p in backup.parent.glob("auto-*.json")])

    def test_dirty_switch_close_and_save_preserve_block_and_future_fields(self):
        hint = self.start(profiles={"demo.exe": {"name": "示例", "text": "内容", "extra": "保留"}})
        w = self.settings()
        w.editor.insert("end-1c", "草稿")
        w.listing.selection_set("1")
        w.select()  # Before delivery of the queued <<Modified>> event.
        self.root.update()
        self.assertTrue(w.dirty)
        with patch.object(w, "_message", return_value=False) as prompt:
            w.close()
            prompt.assert_called_once()
        self.assertTrue(w.winfo_exists())
        block = hint.blocks.add()
        block.editor.replace("1.0", "end-1c", "我也是草稿")
        block.save_edit()
        w.editor.insert("end-1c", "已编辑")
        w.name_var.set("应用名称")
        w.editor.focus_force()
        self.root.update()
        w.editor.event_generate("<Control-s>")
        self.root.update()
        self.assertFalse(w.dirty)
        saved = load_config(self.path)
        self.assertTrue(saved["fallback"].endswith("草稿"))
        self.assertEqual(saved["profiles"]["demo.exe"], {"name": "应用名称", "text": "内容已编辑", "extra": "保留"})
        self.assertEqual(saved["text_blocks"][block.key]["text"], "我也是草稿")

    def test_hidden_application_editor_targets_current_program_and_preserves_unknown_theme(self):
        h = self.start(mode="application", theme="next-version")
        h.toggle_hidden()
        self.foreground.return_value = {"path": "C:/Apps/Anki.exe", "process": "anki.exe"}
        h.begin_edit()
        self.root.update()
        self.assertEqual(h.edit_target, "anki.exe")
        h.editor.insert("end-1c", "应用专属")
        self.foreground.return_value = {"path": "C:/Test.exe", "process": "test.exe"}
        h.poll()
        h.save_edit()
        data = load_config(self.path)
        self.assertEqual(data["theme"], "next-version")
        self.assertTrue(data["profiles"]["anki.exe"]["text"].endswith("应用专属"))
        self.assertEqual(data["fallback"], initial_config()["fallback"])

    def test_edit_refreshes_a_fast_app_switch_but_does_not_retarget_the_draft(self):
        h = self.start(mode="application", fallback="通用", profiles={
            "a.exe": {"name": "A", "text": "甲"}, "b.exe": {"name": "B", "text": "乙"}})
        self.foreground.return_value = {"process": "a.exe"}
        h.poll()
        self.foreground.return_value = {"process": "b.exe"}
        self.control.take_edit_request.return_value = True
        h.poll_visibility()
        self.assertEqual((h.edit_target, h.editor.get("1.0", "end-1c")), ("b.exe", "乙"))
        self.foreground.return_value = {"process": "a.exe"}
        h.poll()
        h.editor.insert("end-1c", "改")
        h.save_edit()
        data = load_config(self.path)
        self.assertEqual(data["profiles"]["a.exe"]["text"], "甲")
        self.assertEqual(data["profiles"]["b.exe"]["text"], "乙改")
        self.foreground.return_value = None  # Our own window
        h.poll()
        self.assertEqual(h.display_text, "甲")
        self.foreground.return_value = {}  # External app with inaccessible process metadata
        h.poll()
        self.assertEqual(h.display_text, "通用")

    def test_hotkey_obeys_current_window_stack_order(self):
        h = self.start(text_blocks={name: {**new_text_block(name * 5), "position": [260, 340]}
                                    for name in ("a", "b")})
        for name in ("a", "b", "a"):
            top = h.blocks.windows[name]
            top.root.lift()
            self.root.update()
            self.assertIs(h.blocks.block_at(265, 346), top)
        h.toggle_hidden()
        self.assertIsNone(h.blocks.block_at(265, 346))

    def test_tray_context_menu_never_commits_a_pending_edit(self):
        h = self.start()
        before = self.path.read_bytes()
        for timer in (False, True):
            h.begin_edit(pomodoro=timer)
            if timer:
                h.timer_fields["focus_seconds"].set("42")
            else:
                h.editor.insert("end-1c", "未保存")
            h.open_tray_menu(400, 250)
            self.root.update()
            self.assertIsNotNone(h.menu)
            self.assertTrue(h.editing)
            self.assertEqual(self.path.read_bytes(), before)
            h.close_menu()
            h.cancel_edit()
        self.assertEqual(self.path.read_bytes(), before)

    def test_new_blocks_are_independent_until_saved_and_escape_removes_only_the_draft(self):
        h = self.start()
        before = self.path.read_bytes()
        one, two = h.blocks.add(), h.blocks.add()
        self.assertEqual(self.path.read_bytes(), before)
        one.editor.replace("1.0", "end-1c", "已确认")
        h.toggle_hidden()
        h.show_overlay()
        self.assertTrue(two.root.winfo_ismapped())
        with patch("app.save_config", side_effect=OSError("只读")), patch("app.messagebox.showerror"):
            one.save_edit()
        self.assertTrue(one.editing)
        self.assertEqual(self.path.read_bytes(), before)
        one.save_edit()
        self.assertEqual(list(load_config(self.path)["text_blocks"]), [one.key])
        two.editor.focus_force()
        self.root.update()
        two.editor.event_generate("<Escape>")
        self.root.update()
        self.assertNotIn(two.key, h.blocks.windows)
        self.assertFalse(h.blocks.drafts)
        self.assertEqual(load_config(self.path)["text_blocks"][one.key]["text"], "已确认")

    def test_preview_can_be_reset_from_keyboard_and_undo_history_is_released(self):
        h = self.start(text_effect="jelly")
        h.begin_edit()
        self.root.update()
        h.editor.insert("end-1c", " 草稿")
        h.editor.event_generate("<F6>")
        self.root.update()
        bar = require(h.format_bar)
        self.assertIs(self.root.focus_get(), bar.buttons["font"])
        bar.buttons["style"].invoke()
        self.root.update()
        menu = require(h.menu)
        menu.event_generate("<Up>")
        self.root.update()
        self.assertEqual(require(h.preview_canvas).text_effect, "plain")
        require(menu.focus_get()).event_generate("<Return>")
        self.root.update()
        self.assertEqual(h.edit_effect, "plain")
        self.assertIsNone(h.menu)
        self.assertIs(self.root.focus_get(), h.editor)
        h.editor.event_generate("<Control-s>")
        self.root.update()
        self.assertEqual(h.editor.get("1.0", "end-1c"), "")
        self.assertFalse(h.effect_tags)
        self.assertFalse(require(h.preview_canvas).raster.frames)
        self.assertEqual(load_config(self.path)["text_effect"], "plain")
        self.assertTrue(h.display_text.endswith(" 草稿"))

    def test_system_animation_changes_reach_live_notes_and_hover_preview(self):
        block = {**new_text_block("NotePop"), "text_effect": "wave"}
        h = self.start(text_blocks={"a": block}, text_effect="glitch", fallback="NotePop")
        original = self.path.read_bytes()
        other = h.blocks.windows["a"]
        for animated in (True, False, True):
            self.animations.return_value = animated
            h.next_motion_check = 0
            h.poll()
            self.root.update()
            for note in (h, other):
                self.assertEqual(note.reduce_motion, not animated)
                effect = note.content.effect_renderers[note.content.text_effect]
                self.assertEqual(effect.job is not None, animated)
        h.begin_edit()
        h.show_inline_preview("effect", "wave")
        self.root.update()
        self.animations.return_value = False
        h.next_motion_check = 0
        h.poll()
        self.root.update()
        self.assertIsNone(require(h.preview_canvas).effect_renderers["wave"].job)
        self.assertEqual(self.path.read_bytes(), original)

    def test_frame_budget_tracks_visible_animated_notes_and_preview_only(self):
        self.animations.return_value = True
        blocks = {key: {**new_text_block("Note"), "text_effect": key}
                  for key in ("jelly", "ascii", "tech", "glitch")}
        h = self.start(fallback="Note", text_effect="wave", text_blocks=blocks)
        canvases = [h.content, *(note.content for note in h.blocks.windows.values())]
        budget = h.content.frame_budget
        for _ in range(2):
            self.assertEqual(set(budget.active), set(canvases))
            self.assertGreaterEqual(budget.delay(24), 1000 * len(canvases) / budget.FRAMES_PER_SECOND)
            h.toggle_hidden()
            self.root.update()
            self.assertFalse(budget.active)
            for canvas in canvases:
                self.assertIsNone(canvas.raster.job)
                self.assertFalse(any(effect.job for effect in canvas.effect_renderers.values()))
            h.toggle_hidden()
            self.root.update()
        h.begin_edit()
        h.show_inline_preview("effect", "wave")
        self.root.update()
        preview = require(h.preview_canvas)
        self.assertIs(preview.frame_budget, budget)
        self.assertIn(preview, budget.active)
        self.assertNotIn(h.content, budget.active)
        self.animations.return_value = False
        h.next_motion_check = 0
        h.poll()
        self.root.update()
        self.assertFalse(budget.active)
        self.assertEqual(budget.delay(24), 24)

    def test_pollers_reschedule_after_transient_error_without_swallowing_it(self):
        h = self.start()
        for name, loop, timer in (("poll", h.poll_loop, "poll_timer"),
                                  ("update_visibility", h.visibility_loop, "visibility_timer")):
            current = getattr(h, timer)
            self.root.after_cancel(current)
            with patch.object(h, name, side_effect=RuntimeError("瞬时错误")), self.assertRaises(RuntimeError):
                loop()
            pending = getattr(h, timer)
            self.assertNotEqual(current, pending)
            self.assertIn(pending, self.root.tk.call("after", "info"))

    def test_tray_retries_registration_after_shell_restart_and_transient_failure(self):
        h = self.start()
        h.tray = TrayIcon("NotePop Test", app.ICON, h.open_from_tray, h.open_tray_menu)
        tray = h.tray
        self.assertTrue(tray.added)
        tray.window_proc(tray.hwnd, tray.taskbar_created, 0, 0)
        with patch("tray.shell32.Shell_NotifyIconW", return_value=0) as unavailable:
            tray.poll()
            self.assertFalse(tray.added)
            self.assertEqual(unavailable.call_count, 2)
            tray.poll()
            self.assertEqual(unavailable.call_count, 2)
        tray.next_add = 0
        tray.poll()
        self.assertTrue(tray.added)
        self.assertIsNotNone(tray.icon_rect())

    def test_tray_context_point_uses_signed_coordinates_without_waiting_for_explorer(self):
        h = self.start()
        points = []
        h.tray = TrayIcon("NotePop Test", app.ICON, h.open_from_tray, lambda x, y: points.append((x, y)))
        tray = h.tray
        tray.version4 = True
        with patch.object(tray, "icon_rect", side_effect=AssertionError("blocking shell query")):
            for x, y in ((-231, 845), (2580, -167)):
                wparam = ((y & 0xffff) << 16) | (x & 0xffff)
                tray.window_proc(tray.hwnd, tray.CALLBACK_MESSAGE, wparam, (tray.ICON_ID << 16) | WM_CONTEXTMENU)
                self.assertFalse(points)
                tray.poll()
                tray.poll()
                self.assertEqual(points, [(x, y)])
                points.clear()

    def test_layer_failure_keeps_text_gear_and_popup_usable_and_recovers(self):
        with patch("win_api.paint_layered", return_value=False):
            h = self.start(text_effect="wave", fallback="文")
            self.root.update()
            self.assertTrue(h.content.find_withtag("raster_fallback"))
            x, y = app.win_api.window_position(self.root)
            h.content.update_gear_at(x + 5, y + 5)
            self.root.update_idletasks()
            gear = require(h.content.gear)
            self.assertEqual(gear.itemcget(gear.glyph, "state"), "normal")
            gear.press(None)
            gear.release(SimpleNamespace(x=5, y=5))
            self.root.update()
            self.assertTrue(h.editing)
            require(h.format_bar).buttons["color"].invoke()
            self.root.update()
            self.assertTrue(require(h.menu).winfo_ismapped())
            h.close_menu()
        h.finish_edit()
        self.root.update()
        self.assertFalse(h.content.find_withtag("raster_fallback"))
        self.assertTrue(h.content.raster.layer.visible)

    def test_mountain_default_switching_pause_break_and_fallback(self):
        h = self.start(widget="pomodoro", theme="paper", widget_scale=2,
                       timers={"focus_seconds": 2400, "auto_start_break": True})
        self.assertEqual(h.pomodoro_style, "mountain")
        self.assertNotIn("pomodoro_style", load_config(self.path))
        timer = h.timers["pomodoro"]
        canvas = h.content
        layer = canvas.raster.layer
        bounds = h.position, h.overlay_width(), h.overlay_height()

        def check(value, phase="focus", paused=False):
            self.root.update()
            expected = mountain_clock(value, phase, dark=False, scale=2, paused=paused)
            self.assertEqual(h.display_text, value)
            self.assertEqual(len(canvas.raster.frames), 1)
            self.assertTrue(layer.visible)
            self.assertEqual(expected.tobytes(), canvas.raster.frames[0].frame.tobytes())
            self.assertEqual((h.position, h.overlay_width(), h.overlay_height()), bounds)

        def click():
            point = 134 | (42 << 16)
            self.send_layer_input(layer, (WM_LBUTTONDOWN, 1, point), (WM_LBUTTONUP, 0, point))

        with patch.object(timer, "_clock", return_value=0) as clock, patch("app.winsound.MessageBeep"):
            check("40:00")
            click()
            clock.return_value = 1
            h.poll()
            check("39:59")
            click()
            clock.return_value = 17
            h.poll()
            check("39:59", paused=True)
            self.assertIn("点击继续", canvas.itemcget("mountain_hint", "text"))
            click()
            clock.return_value += 2400
            h.poll()
            check("04:59", "short_break")
            self.assertIn("休", canvas.itemcget("mountain_hint", "text"))
            with patch("overlay.mountain_clock", side_effect=OSError):
                h.refresh_note(force=True)
                self.assertEqual(canvas.itemcget("clock", "text"), "04:59")
            h.refresh_note(force=True)
            check("04:59", "short_break")
        h.change_widget("countdown")
        self.root.update()
        self.assertFalse(canvas.find_withtag("face_hint"))
        self.assertEqual(len(canvas.raster.frames), 3)

    def test_mountain_choice_live_preview_undo_and_save_during_focus(self):
        h = self.start(widget="pomodoro", theme="paper", pomodoro_style="book", widget_scale=2)
        timer, ui = h.timers["pomodoro"], h.dial_editor
        position = h.position
        with patch.object(timer, "_clock", return_value=0) as clock:
            timer.start()
            deadline = timer._deadline
            h.begin_edit()
            ui.look.invoke()
            self.root.update()
            picker = h.pomodoro_picker
            self.assertEqual(picker.get(), "书页")
            before = h.timer_preview_photo
            for button in picker.buttons:
                self.assertTrue(button.winfo_viewable())
                self.assertLessEqual(button.winfo_x() + button.winfo_width(), picker.winfo_width())
            picker.buttons[0].focus_force()
            picker.buttons[0].event_generate("<Left>")
            self.root.update()
            self.assertEqual(picker.get(), "远山")
            self.assertIsNotNone(h.timer_preview_photo)
            self.assertIsNot(h.timer_preview_photo, before)
            self.assertEqual(require(h.timer_preview_key)[0], "mountain")
            ui.colors["berry"].event_generate("<Enter>")
            self.assertEqual(require(h.timer_preview_key)[-1], CLOCK_PALETTES["berry"])
            ui.colors["berry"].event_generate("<Leave>")
            self.assertIsNone(require(h.timer_preview_key)[-1])
            ui.back.invoke()
            self.assertEqual(picker.get(), "书页")
            ui.look.invoke()
            picker.buttons[h.pomodoro_styles.index("mountain")].invoke()
            ui.colors["lagoon"].invoke()
            h.timer_fields["focus_seconds"].set("1440")
            self.assertEqual(h.timer_preview["text"], "24:00:00")
            self.assertLessEqual(require(h.timer_preview_photo).width(), 310)
            ui.done.invoke()
            clock.return_value = 72
            h.timer_save.invoke()
            self.root.update()
            config = load_config(self.path)
            self.assertEqual((config["pomodoro_style"], config["pomodoro_color"]), ("mountain", "lagoon"))
            self.assertEqual((timer._deadline, h.position, h.display_text), (deadline, position, "23:48"))
            art = mountain_clock("23:48", "focus", dark=False, scale=2, palette=CLOCK_PALETTES["lagoon"])
            self.assertEqual(h.content.raster.frames[0].frame.tobytes(), art.tobytes())
            h.begin_edit()
            ui.look.invoke()
            self.assertEqual((picker.get(), ui.color_id.get()), ("远山", "lagoon"))

    def test_book_clock_tracks_seconds_hover_pause_and_break_without_shifting(self):
        h = self.start(widget="pomodoro", theme="paper", pomodoro_style="book")
        canvas = h.content
        layer = canvas.raster.layer
        timer = h.timers["pomodoro"]
        self.assertTrue(layer.visible)
        self.assertEqual(h.pomodoro_style, "book")
        size = (h.overlay_width(), h.overlay_height())

        def check_face(value, phase="focus", paused=False):
            self.root.update()
            self.assertEqual(h.display_text, value)
            expected = book_clock(value, phase, dark=False, scale=1, paused=paused)
            frame = canvas.raster.frames[0].frame
            self.assertEqual(frame.tobytes(), expected.tobytes())
            self.assertEqual((h.overlay_width(), h.overlay_height()), size)

        def click():
            point = 12 | (18 << 16)
            self.send_layer_input(layer, (WM_LBUTTONDOWN, 1, point), (WM_LBUTTONUP, 0, point))

        with patch.object(timer, "_clock", return_value=0) as clock, patch("app.winsound.MessageBeep"):
            check_face("25:00")
            canvas.update_gear_at(None, None)
            self.assertEqual(canvas.itemcget("book_hint", "state"), "hidden")
            canvas.update_gear_at(canvas.winfo_rootx() + 10, canvas.winfo_rooty() + 10)
            self.assertEqual(canvas.itemcget("book_hint", "state"), "normal")
            self.assertIn("点击开始", canvas.itemcget("book_hint", "text"))
            click()
            clock.return_value = 1
            h.poll()
            check_face("24:59")
            click()
            clock.return_value = 10
            check_face("24:59", paused=True)
            self.assertIn("点击继续", canvas.itemcget("book_hint", "text"))
            click()
            clock.return_value = 1510
            h.poll()
            check_face("04:59", "short_break")
            clock.return_value = 1809
            h.poll()
            check_face("25:00")
            self.assertIn("第 2 轮", canvas.itemcget("book_hint", "text"))

    def test_book_clock_reflow_resolves_its_monitor_before_moving(self):
        h = self.start(widget="pomodoro", widget_scale=2, pomodoro_style="book")
        left, top, right, bottom = app.win_api.work_area(self.root)
        h.position = (right - 4, bottom - 4)
        with patch.object(app.win_api, "place_window", wraps=app.win_api.place_window) as place:
            h.fit_monitor(*h.position, repaint=True, anchored=True, scale=.75)
            self.assertEqual(place.call_count, 1)
        self.root.update()
        x, y = app.win_api.window_position(self.root)
        self.assertTrue(left <= x <= right - 4 - h.overlay_width())
        self.assertTrue(top <= y <= bottom - 4 - h.overlay_height())
        h.begin_edit()
        self.root.update()
        h.edit_scale.set(2.)
        h.timer_save.invoke()
        self.root.update()
        self.assertEqual(app.win_api.work_area(self.root), (left, top, right, bottom))
        self.assertEqual(app.win_api.window_position(self.root),
                         (right - 4 - h.overlay_width(), bottom - 4 - h.overlay_height()))

    def test_dragging_pomodoro_panel_never_repositions_desktop_clock(self):
        h = self.start(widget="pomodoro")
        original = require(h.position)
        for action in ("save", "start", "reset", "cancel", "right_click"):
            with self.subTest(action=action):
                h.begin_edit()
                self.root.update()
                title = h.dial_editor.title
                x, y = title.winfo_rootx() + 10, title.winfo_rooty() + 10
                title.event_generate("<ButtonPress-1>", rootx=x, rooty=y)
                title.event_generate("<B1-Motion>", rootx=x+90, rooty=y+64)
                title.event_generate("<ButtonRelease-1>", rootx=x+90, rooty=y+64)
                self.root.update()
                self.assertEqual(app.win_api.window_position(self.root), (original[0]+90, original[1]+64))
                h.timer_fields["focus_seconds"].set("36")
                if action == "right_click":
                    h.save_on_right_click(None)
                elif action == "cancel":
                    h.cancel_edit()
                else:
                    getattr(h, "timer_" + action).invoke()
                self.root.update()
                self.assertFalse(h.editing)
                self.assertEqual(h.position, original)
                self.assertEqual(app.win_api.window_position(self.root), original)
                saved = load_config(self.path)
                self.assertEqual(saved["position"], list(original))
                self.assertEqual(saved["timers"]["focus_seconds"], 2160)

    def test_pomodoro_tray_panel_drag_does_not_replace_gear_position(self):
        h = self.start(widget="pomodoro")
        gear = self.hover_gear(h)
        layer = require(gear.layer)
        center = 16 | (16 << 16)
        with patch("hover_gear.monotonic", return_value=0) as now, \
                patch.object(app.win_api.user32, "GetAsyncKeyState", return_value=0):
            self.send_layer_input(layer, (WM_LBUTTONDOWN, 1, center))
            now.return_value += HOLD_SECONDS + .05
            self.send_layer_input(layer, (WM_MOUSEMOVE, 1, center+55))
            self.send_layer_input(layer, (WM_LBUTTONUP, 0, center))
        self.assertEqual(h.position, (375, 160))
        h.begin_edit(pomodoro=True)
        self.root.update()
        h.drag_start(SimpleNamespace(x_root=400, y_root=180))
        h.drag_move(SimpleNamespace(x_root=550, y_root=290))
        h.drag_end(None)
        h.dial_editor.look.invoke()
        h.dial_editor.colors["pine"].invoke()
        h.dial_editor.done.invoke()
        h.timer_save.invoke()
        self.root.update()
        self.assertEqual(app.win_api.window_position(self.root), (375, 160))
        saved = load_config(self.path)
        self.assertEqual((saved["position"], saved["pomodoro_color"]), ([375, 160], "pine"))

    def test_pomodoro_edge_clamping_and_failed_panel_save_keep_clock_anchor(self):
        h = self.start(widget="pomodoro", widget_scale=1)
        _, top, right, _ = app.win_api.work_area(self.root)
        x, y = right - h.overlay_width() - 4, top + 80
        h.fit_monitor(x, y)
        self.assertTrue(h.save_position((x, y)))
        h.save_wheel_scale(2)
        self.root.update()
        self.assertLess(require(h.position)[0], x)
        self.assertEqual(load_config(self.path)["position"], [x, y])
        clock = h.position
        h.begin_edit()
        self.root.update()
        h.drag_start(SimpleNamespace(x_root=x, y_root=y))
        h.drag_move(SimpleNamespace(x_root=x-240, y_root=y+80))
        h.drag_end(None)
        panel = h.position
        with patch("app.save_config", side_effect=OSError("磁盘写入失败")):
            h.timer_save.invoke()
        self.assertTrue(h.editing)
        self.assertEqual(h.position, panel)
        h.timer_save.invoke()
        self.root.update()
        self.assertEqual(app.win_api.window_position(self.root), clock)
        self.assertEqual(load_config(self.path)["position"], [x, y])

    def test_pomodoro_fader_drag_preserves_range_and_defers_hidden_preview(self):
        h = self.start(widget="pomodoro", theme="slate", timers={"focus_seconds": 4500,
                                                                 "short_break_seconds": 600})
        h.begin_edit()
        self.root.update()
        ui = h.dial_editor
        fader = ui.faders["focus_seconds"]
        self.assertEqual(fader.entry.get(), "75")
        with patch("overlay.mountain_clock", wraps=mountain_clock) as render:
            fader.event_generate("<ButtonPress-1>", x=206, y=31)
            self.assertEqual(fader.entry.get(), "60")
            fader.event_generate("<B1-Motion>", x=241, y=31)
            self.assertEqual(fader.entry.get(), "75")  # Dragging keeps the original range.
            fader.event_generate("<ButtonRelease-1>", x=206, y=31)
            self.assertFalse(ui.dragging)
            self.assertEqual(fader.entry.get(), "60")
            self.assertEqual(h.timer_entries["short_break_seconds"].get(), "10")
            render.assert_not_called()
        ui.look.invoke()
        self.root.update()
        self.assertEqual(h.timer_preview["text"], "1:00:00")
        self.assertTrue(h.timer_preview["image"])
        ui.done.invoke()
        h.timer_save.invoke()
        self.assertEqual(load_config(self.path)["timers"]["focus_seconds"], 3600)
        self.assertFalse(h.timers["pomodoro"].started)

    def test_pomodoro_fader_keyboard_wheel_and_invalid_values(self):
        h = self.start(widget="pomodoro", widget_scale=1)
        h.begin_edit()
        self.root.update()
        fader = h.dial_editor.faders["focus_seconds"]
        field = fader.entry
        field.event_generate("<ButtonPress-1>", x=24, y=20)
        field.event_generate("<ButtonRelease-1>", x=24, y=20)
        field.event_generate("<KeyPress-9>")
        self.assertEqual(field.get(), "9")
        field.event_generate("<Up>", state=1)
        self.assertEqual(field.get(), "14")
        fader.event_generate("<MouseWheel>", delta=-60)
        self.assertEqual(field.get(), "14")
        fader.event_generate("<MouseWheel>", delta=-60)
        self.assertEqual(field.get(), "13")
        field.event_generate("<MouseWheel>", state=4, delta=120)
        self.assertEqual((field.get(), h.edit_scale.get()), ("13", 1.05))
        h.timer_fields["focus_seconds"].set("１４４０")
        self.assertEqual(field.get(), "1440")
        field.event_generate("<Up>")
        self.assertEqual((field.get(), h.timer_preview["text"]), ("1440", "24:00:00"))
        field.event_generate("<Next>")
        self.assertEqual(field.get(), "1435")
        h.timer_fields["focus_seconds"].set("1441")
        h.timer_start.invoke()
        self.assertTrue(field.instate(["invalid"]))
        self.assertTrue(h.editing)
        field.event_generate("<Down>")
        self.assertTrue(field.instate(["!invalid"]))
        self.assertEqual(field.get(), "1440")
        h.timer_fields["focus_seconds"].set("0")
        field.event_generate("<Up>")
        self.assertEqual(field.get(), "1")
        field.event_generate("<Tab>")
        self.root.update()
        self.assertEqual(self.root.focus_get(), h.timer_entries["short_break_seconds"])
        h.finish_edit()
        self.assertEqual(load_config(self.path)["widget_scale"], 1)

    def test_pomodoro_scale_slider_steps_preserve_preexisting_fraction(self):
        h = self.start(widget="pomodoro", widget_scale=1.13)
        h.begin_edit()
        self.root.update()
        ui = h.dial_editor
        ui.look.invoke()
        self.root.update()
        self.assertEqual(h.size_label["text"], "113%")
        h.scale_slider.set(1.181)
        self.assertEqual((h.size_label["text"], h.edit_scale.get()), ("120%", 1.2))
        ui.back.invoke()
        h.timer_save.invoke()
        self.assertEqual(load_config(self.path)["widget_scale"], 1.13)

    def test_pomodoro_appearance_back_done_and_parent_cancel(self):
        h = self.start(widget="pomodoro", theme="slate", widget_scale=1, pomodoro_style="book")
        ui = h.dial_editor
        for save in (False, True):
            h.begin_edit()
            self.root.update()
            field = h.timer_entries["focus_seconds"]
            h.timer_fields["focus_seconds"].set("40")
            field.event_generate("<Alt-a>")
            self.root.update()
            self.assertTrue(ui.appearance)
            self.assertFalse(h.timer_panel.winfo_ismapped())
            self.assertTrue(h.timer_preview.winfo_ismapped())
            ui.colors["tide"].invoke()
            h.pomodoro_picker.buttons[1].invoke()
            h.adjust_size(.15, None)
            self.assertFalse(h.timer_preview["image"])
            self.assertEqual(ui.palette["mode"], "dark")
            self.assertEqual(h.timer_preview["fg"], CLOCK_PALETTES["tide"].primary)
            ui.back.event_generate("<Escape>")
            self.root.update()
            self.assertFalse(ui.appearance)
            self.assertEqual((field.get(), h.pomodoro_picker.get(), h.edit_scale.get()), ("40", "书页", 1))
            self.assertEqual(ui.color_id.get(), "auto")
            self.assertEqual(ui.palette["mode"], "dark")
            ui.look.invoke()
            ui.colors["tide"].invoke()
            h.pomodoro_picker.buttons[1].invoke()
            h.adjust_size(.15, None)
            ui.done.invoke()
            self.root.update()
            self.assertEqual(load_config(self.path)["theme"], "slate")
            (h.timer_save if save else ui.cancel).invoke()
            self.root.update()
            values = load_config(self.path)
            self.assertEqual((values["theme"], values["pomodoro_style"], values["widget_scale"]),
                             ("slate", "classic", 1.15) if save else ("slate", "book", 1))
            self.assertEqual(values.get("pomodoro_color"), "tide" if save else None)
            if save:
                self.assertEqual(h.content.itemcget("clock", "fill"), CLOCK_PALETTES["tide"].primary)
            self.assertFalse(ui.active)
            self.assertIsNone(ui.shadow)

    def test_clock_colors_preview_and_persist_without_recoloring_other_widgets(self):
        h = self.start(widget="pomodoro", theme="paper", pomodoro_style="book")
        ui = h.dial_editor
        h.begin_edit()
        ui.look.invoke()
        self.root.update()
        for key, inks in CLOCK_PALETTES.items():
            ui.colors[key].event_generate("<Enter>")
            self.assertEqual(ui.color_id.get(), "auto")
            self.assertEqual(require(h.timer_preview_key)[-1], inks)
            ui.colors[key].event_generate("<Leave>")
            self.assertIsNone(require(h.timer_preview_key)[-1])
        ui.colors["lagoon"].invoke()
        ui.done.invoke()
        h.timer_save.invoke()
        self.root.update()
        saved = load_config(self.path)
        self.assertEqual((saved["theme"], saved["pomodoro_color"]), ("paper", "lagoon"))
        palette = CLOCK_PALETTES["lagoon"]
        for phase in ("focus", "short_break", "long_break"):
            timer = h.timers["pomodoro"]
            timer.phase = phase
            timer.reset()
            h.refresh_note()
            expected = book_clock(h.display_text, phase, scale=1, dark=False, palette=palette)
            self.assertEqual(h.content.raster.frames[0].frame.tobytes(), expected.tobytes())
        h.change_widget("countdown")
        self.assertEqual(h.content.itemcget("clock", "fill"), h.theme["text"])
        h.begin_edit(pomodoro=True)
        ui.look.invoke()
        self.assertEqual(ui.color_id.get(), "lagoon")
        ui.colors["auto"].invoke()
        ui.done.invoke()
        h.timer_save.invoke()
        self.assertEqual(h.pomodoro_color, "auto")

    def test_mixer_tracks_independent_rest_and_updates_duration_without_rendering_hidden_art(self):
        h = self.start(widget="pomodoro", timers={})
        h.begin_edit()
        self.root.update()
        ui = h.dial_editor
        rest = ui.faders["short_break_seconds"]
        with patch("overlay.mountain_clock", wraps=mountain_clock) as render:
            rest.event_generate("<ButtonPress-1>", x=241, y=31)
            self.assertTrue(ui.dragging)
            self.assertEqual(rest.entry.get(), "15")
            rest.event_generate("<B1-Motion>", x=-30, y=30)
            self.assertEqual(rest.entry.get(), "1")
            rest.event_generate("<ButtonRelease-1>", x=154, y=31)
            self.assertEqual(rest.entry.get(), "8")
            self.assertFalse(ui.dragging)
            self.assertEqual(ui.faders["focus_seconds"].entry.get(), "25")
            rest.event_generate("<MouseWheel>", delta=120)
            self.assertEqual(rest.entry.get(), "9")
            ui.options["自动休息"].invoke()
            ui.options["长休"].invoke()
            render.assert_not_called()
        h.timer_save.invoke()
        timer = load_config(self.path)["timers"]
        self.assertEqual(timer["short_break_seconds"], 540)
        self.assertTrue(timer["long_break_enabled"])
        self.assertFalse(timer["auto_start_break"])

    def test_mixer_sound_page_cancel_done_and_long_name_do_not_change_running_timer(self):
        h = self.start(widget="pomodoro", timers={})
        ui = h.dial_editor
        timer = h.timers["pomodoro"]
        original = h.position
        path = str(self.path.with_name("一段非常长的铃声" * 10 + ".mp3"))
        timer.start()
        deadline = timer._deadline
        h.begin_edit()
        ui.options["长休"].invoke()
        h.timer_fields["focus_seconds"].set("30")
        ui.sound_button.invoke()
        self.root.update()
        self.assertTrue(ui.sound_page.winfo_ismapped())
        self.assertFalse(ui.body.winfo_ismapped())
        self.assertIs(self.root.focus_get(), ui.browse)
        with patch("pomodoro_panel.filedialog.askopenfilename", return_value=path):
            ui.browse.invoke()
        self.assertTrue(ui.sound_name.cget("text").endswith("….mp3"))
        self.assertLessEqual(ui.sound_name.winfo_reqwidth(), ui.sound_name.winfo_width())
        ui.browse.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(ui.sound_path)
        self.assertTrue(ui.rule.winfo_ismapped())
        self.assertEqual(ui.faders["focus_seconds"].entry.get(), "30")
        self.assertIs(self.root.focus_get(), ui.sound_button)
        ui.sound_file.invoke()
        ui.set_sound(path)
        ui.sound_done.invoke()
        self.root.update()
        self.assertTrue(ui.sound_file.cget("text").endswith("….mp3"))
        self.assertNotIn("pomodoro_mp3", load_config(self.path))
        ui.sound_button.invoke()
        ui.reset_sound.invoke()
        ui.back.invoke()
        self.assertEqual(ui.sound_path, path)
        ui.look.invoke()
        ui.back.invoke()
        h.timer_save.invoke()
        self.root.update()
        self.assertEqual(load_config(self.path)["pomodoro_mp3"], path)
        self.assertEqual(h.position, original)
        self.assertEqual(timer._deadline, deadline)

    def test_mp3_draft_restore_and_alarm_does_not_change_countdown(self):
        h = self.start(widget="pomodoro")
        ui = h.dial_editor
        path = str(self.path.with_name("我的 铃声.MP3"))
        h.begin_edit()
        with patch("pomodoro_panel.filedialog.askopenfilename", return_value=path):
            ui.browse.invoke()
        with patch.object(h.ringtone, "play") as play:
            ui.listen.invoke()
            play.assert_called_once_with(path, preview=True)
        ui.cancel.invoke()
        self.assertNotIn("pomodoro_mp3", load_config(self.path))
        h.begin_edit()
        self.assertFalse(ui.sound_path)
        ui.set_sound(path)
        h.timer_save.invoke()
        self.assertEqual(load_config(self.path)["pomodoro_mp3"], path)
        with patch.object(h.ringtone, "play") as play, patch("app.winsound.MessageBeep") as beep:
            h.poll_ringtone("countdown", None)
            beep.assert_called_once()
            play.assert_not_called()
            for phase in ("focus", "short_break", "long_break"):
                h.poll_ringtone(None, phase)
                play.assert_called_once_with(path)
                play.reset_mock()
            with patch.object(h.ringtone, "poll", return_value=(False, True)):
                h.poll_ringtone(None, None)
                self.assertEqual(beep.call_count, 2)
        h.begin_edit()
        ui.reset_sound.invoke()
        h.timer_save.invoke()
        self.assertNotIn("pomodoro_mp3", load_config(self.path))

    def test_pomodoro_long_break_reflow_steppers_and_visibility(self):
        h = self.start(widget="pomodoro", timers={})
        h.begin_edit()
        self.root.update()
        ui = h.dial_editor
        toggle = ui.options["长休"]
        length = h.timer_entries["long_break_seconds"]
        self.assertEqual((self.root.winfo_width(), self.root.winfo_height()), (380, 364))
        self.assertFalse(length.winfo_ismapped())
        toggle.invoke()
        self.root.update()
        self.assertEqual(self.root.winfo_height(), 408)
        self.assertTrue(length.winfo_ismapped())
        self.assertIsInstance(length, ttk.Spinbox)
        h.timer_fields["long_break_seconds"].set("１５")
        x = length.winfo_width() - 11
        self.assertTrue(length.identify(x, 8).endswith("uparrow"))
        length.event_generate("<ButtonPress-1>", x=x, y=8)
        length.event_generate("<ButtonRelease-1>", x=x, y=8)
        self.assertEqual(length.get(), "16")
        h.toggle_hidden()
        self.root.update()
        self.assertIsNone(ui.shadow)
        h.show_overlay()
        self.root.update()
        self.assertIsNotNone(ui.shadow)
        self.assertEqual(length.get(), "16")
        toggle.invoke()
        self.root.update()
        self.assertFalse(length.winfo_ismapped())
        self.assertTrue(length.instate(["disabled"]))
        self.assertEqual(self.root.winfo_height(), 364)
        toggle.invoke()
        h.timer_save.invoke()
        self.assertEqual(load_config(self.path)["timers"]["long_break_seconds"], 960)
        h.change_widget("countdown")
        h.begin_edit()
        self.root.update()
        self.assertEqual(set(h.timer_fields), {"minutes", "seconds"})
        self.assertFalse(ui.active)
        self.assertIsNone(ui.shadow)
        self.assertTrue(h.timer_cancel.winfo_ismapped())

    def test_pomodoro_style_preview_cancel_and_save_preserve_deadline(self):
        h = self.start(widget="pomodoro", pomodoro_style="classic")
        timer = h.timers["pomodoro"]
        with patch.object(timer, "_clock", return_value=0) as clock:
            timer.start()
            for save in (False, True):
                h.begin_edit()
                h.dial_editor.look.invoke()
                self.root.update()
                self.assertTrue(h.pomodoro_picker.winfo_ismapped())
                self.assertEqual(h.pomodoro_picker.get(), "经典")
                self.assertFalse(h.timer_preview["image"])
                h.pomodoro_picker.current(h.pomodoro_styles.index("book"))
                h.pomodoro_picker.event_generate("<<ComboboxSelected>>")
                self.root.update()
                self.assertTrue(h.timer_preview["image"])
                h.timer_fields["focus_seconds"].set("")
                self.assertEqual(h.timer_preview["text"], "--:--")
                self.assertFalse(h.timer_preview["image"])
                h.timer_fields["focus_seconds"].set("1440")
                self.assertEqual(h.timer_preview["text"], "24:00:00")
                self.assertTrue(h.timer_preview["image"])
                h.dial_editor.done.invoke()
                clock.return_value += 20
                if save:
                    h.timer_save.invoke()
                else:
                    h.finish_edit()
                self.root.update()
                self.assertEqual(load_config(self.path)["pomodoro_style"], "book" if save else "classic")
                self.assertTrue(timer.running)
                self.assertEqual(h.display_text, "24:20" if save else "24:40")
                self.assertTrue(h.content.raster.layer.visible)
                self.assertEqual(len(h.content.raster.frames), 1 if save else 3)
                self.assertEqual(bool(h.content.find_withtag("book_hint")), save)
            h.begin_edit()
            h.dial_editor.look.invoke()
            h.pomodoro_picker.current(h.pomodoro_styles.index("classic"))
            h.dial_editor.done.invoke()
            h.timer_save.invoke()
            self.root.update()
            self.assertEqual(h.content.itemcget("clock", "text"), "24:20")
            self.assertEqual(len(h.content.raster.frames), 3)
            self.assertFalse(h.content.find_withtag("book_hint"))
            self.assertEqual(load_config(self.path)["pomodoro_style"], "classic")

    def test_book_clock_scale_theme_visibility_fallback_and_switch_to_countdown(self):
        h = self.start(widget="pomodoro", theme="paper", pomodoro_style="future")
        canvas = h.content
        layer = canvas.raster.layer
        x, y = canvas.winfo_rootx() + 10, canvas.winfo_rooty() + 20
        self.send_layer_input(layer, (WM_MOUSEWHEEL, 0x08 | (120 << 16),
                                       (x & 0xffff) | ((y & 0xffff) << 16)))
        self.assertEqual(h.widget_scale, 1.05)
        h.save_appearance(theme="slate")
        self.root.update()
        expected = book_clock("25:00", "focus", dark=True, scale=1.05)
        self.assertEqual(canvas.raster.frames[0].frame.tobytes(), expected.tobytes())
        h.toggle_hidden()
        self.root.update()
        self.assertFalse(layer.visible)
        self.assertIsNone(layer.input.job)
        self.assertFalse(layer.pending)
        h.toggle_hidden()
        self.root.update()
        self.assertTrue(layer.visible)
        with patch.object(layer, "paint", return_value=False):
            h.preview_opacity(.8)
            self.root.update()
            self.assertTrue(canvas.find_withtag("raster_fallback"))
        with patch("overlay.book_clock", side_effect=OSError):
            h.refresh_note(force=True)
            self.assertEqual(canvas.itemcget("clock", "text"), "25:00")
            self.assertFalse(canvas.raster.frames)
        h.refresh_note(force=True)
        self.root.update()
        self.assertTrue(layer.visible)
        h.begin_edit()
        h.timer_save.invoke()
        self.assertEqual(load_config(self.path)["pomodoro_style"], "future")
        h.change_widget("countdown")
        self.root.update()
        self.assertTrue(layer.visible)
        self.assertFalse(canvas.find_withtag("book_hint"))
        self.assertEqual(len(canvas.raster.frames), 3)
        self.assertEqual(canvas.itemcget("clock", "text"), h.display_text)
        h.begin_edit()
        self.root.update()
        self.assertFalse(h.pomodoro_picker.winfo_ismapped())
        self.assertFalse(h.timer_preview["image"])

    def test_raster_windows_share_one_dispatcher_and_drop_hidden_input(self):
        extra = {**new_text_block("Block"), "text_effect": "ascii", "position": [540, 280]}
        h = self.start(widget="pomodoro", text_blocks={"a": extra})
        main = h.content.raster.layer
        block = h.blocks.windows["a"].content.raster.layer
        self.assertIs(main.input, block.input)
        self.assertEqual(main.input.layers, {main, block})
        self.assertIsNotNone(main.input.job)
        main.handle_message(main.hwnd, WM_LBUTTONUP, 0, 0)
        self.assertTrue(main.pending)
        h.toggle_hidden()
        self.root.update()
        self.assertFalse(main.pending)
        self.assertFalse(main.input.layers)
        self.assertIsNone(main.input.job)
        h.toggle_hidden()
        self.root.update()
        self.assertEqual(main.input.layers, {main, block})
        self.assertFalse(h.timers["pomodoro"].started)

    def test_warm_dials_reuse_controls_without_reusing_drafts_or_drawing_hidden_preview(self):
        h = self.start(widget="countdown", timers={"focus_seconds": 2100, "short_break_seconds": 420})
        original = self.path.read_bytes()
        self.root.after_cancel(h.dial_warmup)
        h.warm_dials()
        self.root.after_cancel(h.dial_warmup)
        h.warm_dials(controls=True)
        self.root.update()
        ui = h.dial_editor
        field = ui.entries["focus_seconds"]
        self.assertFalse(field.winfo_viewable())
        self.assertFalse(h.timer_entries)
        self.assertFalse(h.editing)
        with patch("overlay.mountain_clock", wraps=mountain_clock) as render, \
                patch("pomodoro_panel.MinuteFader") as create:
            h.begin_edit(pomodoro=True)
            self.root.update()
            self.assertEqual(self.root.focus_get(), field)
            self.assertEqual(field.get(), "35")
            render.assert_not_called()
            create.assert_not_called()
            ui.look.invoke()
            self.root.update()
            self.assertTrue(h.timer_preview["image"])
            render.assert_called()
        ui.done.invoke()
        h.timer_fields["focus_seconds"].set("0")
        h.timer_save.invoke()
        self.assertTrue(field.instate(["invalid"]))
        ui.faders["focus_seconds"].wheel_remainder = 60
        h.cancel_edit()
        h.begin_edit()
        self.root.update()
        self.assertEqual(set(h.timer_entries), {"minutes", "seconds"})
        self.assertFalse(field.winfo_viewable())
        h.cancel_edit()
        h.begin_edit(pomodoro=True)
        self.root.update()
        self.assertIs(field, h.timer_entries["focus_seconds"])
        self.assertEqual((field.get(), h.timer_fields["short_break_seconds"].get()), ("35", "7"))
        self.assertTrue(field.instate(["!invalid"]))
        self.assertEqual(ui.faders["focus_seconds"].wheel_remainder, 0)
        self.assertEqual(self.path.read_bytes(), original)

    def test_tray_paints_clock_before_disk_write_and_rolls_back_on_failure(self):
        h = self.start(widget="text", mode="fixed", fallback="原便签", pomodoro_style="book")
        old = self.path.read_bytes()
        position = h.position

        def failed_write(*args, **kwargs):
            self.assertEqual(h.config["widget"], "text")
            self.assertTrue(h.content.raster.layer.visible)
            self.assertEqual(h.display_text, "25:00")
            raise OSError("写入失败")

        for hidden in (False, True):
            if hidden:
                h.toggle_hidden()
            with patch("app.save_config", side_effect=failed_write), patch("app.messagebox.showerror") as alert:
                h.change_widget("pomodoro")
                self.root.update()
                alert.assert_called_once()
            self.assertEqual((h.hidden, h.position, h.widget), (hidden, position, "text"))
            self.assertEqual(h.display_text, "原便签")
            self.assertFalse(h.content.raster.layer.visible)
            self.assertEqual(self.path.read_bytes(), old)

    def test_tray_pomodoro_start_pause_and_auto_rest_use_the_saved_minutes(self):
        h = self.start(pomodoro_style="classic", fallback="原便签",
                       text_blocks={"a": new_text_block("另一块文字")})
        h.open_tray_menu(380, 270)
        self.root.update()
        button = next(w for w in descendants(require(h.menu)) if isinstance(w, tk.Button)
                      and w["text"].strip() == "番茄钟…")
        button.invoke()
        self.root.update()
        self.assertEqual(self.root.focus_get(), h.timer_entries["focus_seconds"])
        self.assertEqual(load_config(self.path)["widget"], "text")
        self.assertTrue(h.timer_entries["long_break_seconds"].instate(["disabled"]))
        h.timer_fields["focus_seconds"].set("2")
        h.timer_fields["short_break_seconds"].set("3")
        self.assertEqual(h.timer_preview.cget("text"), "02:00")
        timer = h.timers["pomodoro"]
        with patch.object(timer, "_clock", return_value=0) as clock, patch("app.winsound.MessageBeep") as beep:
            h.timer_start.invoke()
            self.root.update()
            self.assertFalse(h.editing)
            self.assertTrue(timer.running)
            self.assertEqual(h.content.itemcget("clock", "text"), "02:00")
            self.assertEqual(str(self.root.attributes("-transparentcolor")), app.TEXT_KEY)
            self.assertEqual(h.blocks.windows["a"].content.text, "另一块文字")
            saved = load_config(self.path)
            self.assertEqual((saved["widget"], saved["fallback"]), ("pomodoro", "原便签"))
            self.assertEqual((saved["timers"]["focus_seconds"], saved["timers"]["short_break_seconds"]), (120, 180))
            self.assertTrue(saved["timers"]["auto_start_break"])
            clock.return_value = 30
            h.content.event_generate("<ButtonRelease-1>", x=8, y=32)
            clock.return_value = 90
            h.poll()
            self.assertEqual(h.display_text, "01:30")
            self.assertIn("继续", h.content.itemcget("muted", "text"))
            h.content.event_generate("<ButtonRelease-1>", x=8, y=32)
            clock.return_value = 181
            h.poll()
            self.assertTrue(timer.running)
            self.assertEqual((timer.phase, h.display_text), ("short_break", "02:59"))
            self.assertIn("休息", h.name)
            clock.return_value = 360
            h.poll()
            self.assertFalse(timer.running)
            self.assertEqual((timer.phase, h.display_text), ("focus", "02:00"))
            self.assertIn("第 2 轮", h.content.itemcget("muted", "text"))
            self.assertEqual(beep.call_count, 2)
        h.change_widget("text")
        self.assertEqual(h.display_text, "原便签")

    def test_cancel_pomodoro_from_hidden_note_restores_visibility_and_running_countdown(self):
        h = self.start(widget="countdown", theme="paper")
        before = self.path.read_bytes()
        h.timers["countdown"].start()
        h.toggle_hidden()
        h.begin_edit(pomodoro=True)
        self.root.update()
        self.assertTrue(h.editing and self.root.winfo_viewable())
        h.timer_fields["focus_seconds"].set("51")
        h.timer_entries["focus_seconds"].event_generate("<Escape>")
        self.root.update()
        self.assertTrue(h.hidden)
        self.assertFalse(self.root.winfo_viewable())
        self.assertFalse(h.timers["pomodoro"].running)
        self.assertTrue(h.timers["countdown"].running)
        self.assertEqual(h.widget, "countdown")
        self.assertEqual(self.path.read_bytes(), before)
        h.show_overlay()
        h.begin_edit()
        self.root.update()
        self.assertEqual(set(h.timer_entries), {"minutes", "seconds"})
        self.assertFalse(h.timer_start.winfo_ismapped())
        self.assertTrue(h.timer_reset.winfo_ismapped())

    def test_pomodoro_invalid_rest_and_failure_do_not_switch_or_start_clock(self):
        h = self.start()
        before = self.path.read_bytes()
        h.begin_edit(pomodoro=True)
        self.root.update()
        h.timer_fields["short_break_seconds"].set("0")
        h.timer_start.invoke()
        self.root.update()
        self.assertTrue(h.timer_entries["short_break_seconds"].instate(["invalid"]))
        self.assertEqual(self.root.focus_get(), h.timer_entries["short_break_seconds"])
        h.timer_fields["short_break_seconds"].set("6")
        with patch("app.save_config", side_effect=OSError("写入失败")):
            h.timer_start.invoke()
        self.assertTrue(h.editing)
        self.assertEqual(h.config["widget"], "text")
        self.assertFalse(h.timers["pomodoro"].started)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(h.timer_fields["short_break_seconds"].get(), "6")
        h.timer_entries["short_break_seconds"].event_generate("<Return>", state=0x8)  # Num Lock
        self.root.update()
        self.assertTrue(h.timers["pomodoro"].running)
        self.assertEqual(load_config(self.path)["timers"]["short_break_seconds"], 360)

    def test_pomodoro_ctrl_enter_saves_without_starting_with_num_lock_on(self):
        h = self.start()
        h.begin_edit(pomodoro=True)
        self.root.update()
        h.timer_fields["focus_seconds"].set("35")
        h.timer_entries["focus_seconds"].event_generate("<Return>", state=0x8 | 0x4)
        self.root.update()
        self.assertFalse(h.editing)
        self.assertFalse(h.timers["pomodoro"].started)
        self.assertEqual(h.display_text, "35:00")
        h.begin_edit()
        h.timer_start.focus_force()
        self.root.update()
        h.timer_start.event_generate("<Return>", state=0x8)
        self.root.update()
        self.assertFalse(h.editing)
        self.assertTrue(h.timers["pomodoro"].running)

    def test_pomodoro_setup_preserves_unsaved_settings_and_click_at_deadline(self):
        h = self.start()
        w = self.settings()
        w.add_binding()
        self.root.update()
        picker = next(c for c in descendants(w) if isinstance(c, ApplicationPicker))
        picker.variable.set("draft.exe")
        h.begin_edit(pomodoro=True)
        self.assertTrue(picker.dialog.winfo_exists())
        self.assertEqual(picker.variable.get(), "draft.exe")
        picker.dialog.destroy()
        w.editor.insert("end-1c", "保留草稿")
        self.root.update()
        h.begin_edit(pomodoro=True)
        self.assertIs(w, h.settings)
        self.assertFalse(h.editing)
        self.assertTrue(w.editor.get("1.0", "end-1c").endswith("保留草稿"))
        w.save()
        h.begin_edit(pomodoro=True)
        self.assertTrue(h.editing)
        timer = h.timers["pomodoro"]
        with patch.object(timer, "_clock", return_value=0) as clock, patch("app.winsound.MessageBeep") as beep:
            h.timer_start.invoke()
            clock.return_value = 1500
            h.activate_content(None)
            self.assertEqual((timer.phase, timer.running, h.display_text), ("short_break", True, "05:00"))
            h.poll()
            beep.assert_called_once()
        self.assertIn("保留草稿", load_config(self.path)["fallback"])

    def test_pomodoro_optional_long_rest_and_manual_mode(self):
        h = self.start(timers={})
        h.begin_edit(pomodoro=True)
        self.root.update()
        toggles = {w.cget("text"): w for w in descendants(h.timer_panel) if isinstance(w, ttk.Checkbutton)}
        toggles["自动休息"].invoke()
        toggles["长休"].invoke()
        self.assertTrue(h.timer_entries["long_break_seconds"].instate(["!disabled"]))
        h.timer_fields["long_break_seconds"].set("0")
        h.timer_start.invoke()
        self.assertTrue(h.timer_entries["long_break_seconds"].instate(["invalid"]))
        h.timer_fields["long_break_seconds"].set("9")
        h.timer_fields["long_break_every"].set("1")
        timer = h.timers["pomodoro"]
        with patch.object(timer, "_clock", return_value=0) as clock, patch("app.winsound.MessageBeep"):
            h.timer_start.invoke()
            clock.return_value = 1501
            h.poll()
            self.assertEqual((timer.phase, timer.running, h.display_text), ("long_break", False, "09:00"))
            h.begin_edit()
            self.root.update()
            self.assertFalse(h.auto_start_break.get())
            self.assertTrue(h.long_break_enabled.get())
            self.assertEqual(h.timer_start["text"], "开始休息")
            h.timer_start.invoke()
            self.assertTrue(timer.running)
        saved = load_config(self.path)["timers"]
        self.assertEqual((saved["auto_start_break"], saved["long_break_enabled"]), (False, True))
        self.assertEqual((saved["long_break_every"], saved["long_break_seconds"]), (1, 540))

    def test_restart_after_deadline_settles_completed_round_with_or_without_poll(self):
        h = self.start(widget="pomodoro", timers={"focus_seconds": 60, "short_break_seconds": 60,
                                                "auto_start_break": True})
        timer = h.timers["pomodoro"]
        with patch.object(timer, "_clock", return_value=0) as now, patch("app.winsound.MessageBeep") as chime:
            timer.start()
            for round_number, poll_first in enumerate((False, True), start=1):
                deadline = now.return_value + 60
                now.return_value = deadline - .1
                h.begin_edit()
                now.return_value = deadline + .05
                if poll_first:
                    h.poll()
                h.timer_start.invoke()
                h.poll()
                self.assertEqual((timer.completed_focus, timer.phase, timer.running, timer.seconds_left),
                                 (round_number, "short_break", True, 60))
                self.assertEqual(chime.call_count, round_number * 2 - 1)
                now.return_value += 61
                h.poll()
                h.activate_content(None)
                self.assertEqual(timer.phase, "focus")

    def test_simultaneous_alarms_and_tray_stop_while_hidden_do_not_toggle_timers(self):
        h = self.start(pomodoro_mp3=r"D:\demo.mp3", timers={
            "countdown_seconds": 60, "focus_seconds": 60, "auto_start_break": True})
        c, p = h.timers["countdown"], h.timers["pomodoro"]
        with patch.object(c, "_clock", return_value=0) as wall, patch.object(p, "_clock", return_value=0) as now, \
                patch.object(h.alarms, "clock", return_value=0) as audio_clock, \
                patch("app.winsound.MessageBeep") as chime, \
                patch("ringtone._play", side_effect=lambda path, cancel, preview: cancel.wait(5)):
            c.start()
            p.start()
            h.toggle_hidden()
            wall.return_value = now.return_value = 60
            h.poll()
            self.assertTrue(h.alarms.active)
            self.assertFalse(h.ringtone.active)
            chime.assert_called_once()
            audio_clock.return_value = 1
            h.poll()
            self.assertTrue(h.ringtone.active)
            h.open_tray_menu(380, 270)
            self.root.update()
            stop = next(w for w in descendants(require(h.menu)) if isinstance(w, tk.Button)
                        and w["text"].strip() == "停止铃声")
            self.assertTrue(stop.cget("image"))
            self.assertIn("短休", h.tray_status["pomodoro"].get())
            now.return_value = 62
            h.poll()
            self.assertIn("04:58", h.tray_status["pomodoro"].get())
            stop.invoke()
            self.assertTrue(h.hidden)
            self.assertFalse(h.alarms.active)
            self.assertEqual((c.started, c.seconds_left), (False, 0))
            self.assertEqual((p.completed_focus, p.phase, p.running), (1, "short_break", True))
            chime.assert_called_once()

    def test_pomodoro_preview_keeps_remaining_time_and_transitions_distinct(self):
        h = self.start(widget="pomodoro")
        timer = h.timers["pomodoro"]
        with patch.object(timer, "_clock", return_value=0) as clock, patch("app.winsound.MessageBeep"):
            timer.start()
            clock.return_value = 70
            h.begin_edit()
            h.timer_fields["focus_seconds"].set("40")
            h.poll()
            self.assertIn("23:50", h.status.cget("text"))
            self.assertEqual(h.timer_preview["text"], "40:00")
            h.timer_save.invoke()
            self.assertEqual(h.display_text, "23:50")
            h.begin_edit()
            h.timer_start.invoke()
            self.assertEqual(h.display_text, "40:00")
            h.begin_edit()
            h.toggle_hidden()
            clock.return_value = 2470
            h.poll()
            h.show_overlay()
            self.assertEqual(h.timer_preview["text"], "05:00")
            self.assertIn("05:00", h.status.cget("text"))
            h.finish_edit()
            self.assertEqual(timer.phase, "short_break")

    def test_running_timer_phase_and_settings_hints_stay_in_sync(self):
        h = self.start(widget="pomodoro")
        timer = h.timers["pomodoro"]
        with patch.object(timer, "_clock", return_value=0) as clock, patch("app.winsound.MessageBeep"):
            timer.start()
            h.begin_edit()
            h.timer_fields["short_break_seconds"].set("7")
            clock.return_value = 1501
            h.poll()
            self.assertEqual(h.scope.cget("text"), "短休")
            self.assertEqual(h.timer_preview.cget("text"), "07:00")
            h.save_edit(reset_timer=True)
            self.assertEqual(timer.seconds_left, 420)
        h.change_widget("text")
        w = self.settings()
        w.editor.insert("end-1c", "未保存")
        h.change_mode("application")
        self.root.update()
        self.assertIn("快捷键", w.format_hint.cget("text"))
        self.assertTrue(w.dirty)
        self.assertTrue(w.editor.get("1.0", "end-1c").endswith("未保存"))
        h.change_mode("fixed")
        self.assertIn("保留空格", w.format_hint.cget("text"))

    def test_timer_checkpoint_on_close_then_reopen_without_per_tick_writes(self):
        h = self.start(widget="countdown", timers={"countdown_seconds": 120})
        original = self.path.read_bytes()
        with patch.object(h.timers["countdown"], "_clock", return_value=100) as now:
            h.activate_content(None)
            checkpoint = h.session.path.read_bytes()
            with patch.object(h.session, "save", wraps=h.session.save) as write:
                for second in range(101, 117):
                    now.return_value = second
                    h.poll()
                write.assert_not_called()
            self.assertEqual(checkpoint, h.session.path.read_bytes())
            h.quit()
            self.closed = True
        self.assertEqual(self.path.read_bytes(), original)
        other_root = tk.Tk()
        other_root.withdraw()
        try:
            other = app.DeskHint(other_root)
            timer = other.timers["countdown"]
            self.assertTrue(timer.started)
            self.assertFalse(timer.running)
            self.assertEqual(timer.seconds_left, 104)
            other.activate_content(None)
            self.assertTrue(timer.running)
        finally:
            other_root.destroy()

    def test_empty_main_and_block_can_be_typed_into_without_residual_read_background(self):
        hint = self.start(fallback="", text_blocks={"blank": new_text_block("")})
        for surface in (hint, hint.blocks.windows["blank"]):
            self.assertFalse(surface.content.find_all())
            surface.begin_edit()
            self.root.update()
            self.assertGreaterEqual(surface.editor.winfo_width(), 120)
            self.assertIsNotNone(surface.editor.bbox("insert"))
            surface.editor.insert("1.0", "试写")
            surface.editor.event_generate("<Control-s>")
            self.root.update()
            self.assertFalse(surface.editing)
            self.assertEqual(surface.display_text, "试写")
            self.assertEqual(str(surface.root.attributes("-transparentcolor")), app.TEXT_KEY)

    def test_picker_validation_duplicate_binding_and_remove_confirmation(self):
        h = self.start()
        self.apps.return_value = [{"path": "C:/Apps/editor.exe", "title": "笔记", "process": "editor.exe"}]
        w = self.settings()
        w.add_binding()
        self.root.update()
        picker = next(c for c in descendants(w) if isinstance(c, ApplicationPicker))
        for button in (b for b in descendants(picker.dialog) if isinstance(b, ttk.Button)):
            self.assertTrue(button.winfo_ismapped())
            self.assertGreaterEqual(button.winfo_height(), button.winfo_reqheight(), button["text"])
        bind = next(b for b in descendants(picker.dialog) if isinstance(b, ttk.Button) and b["text"] == "绑定")
        picker.variable.set("not executable")
        bind.invoke()
        self.root.update()
        self.assertTrue(picker.dialog.winfo_exists())
        self.assertFalse(w.dirty)
        picker.open()
        self.root.update()
        self.assertTrue(picker.listing.winfo_ismapped())
        picker.listing.event_generate("<Return>")
        self.root.update()
        self.assertIsNone(picker.popup)
        bind.invoke()
        self.root.update()
        key = r"c:\apps\editor.exe"
        self.assertEqual(w.selected, key)
        w.editor.insert("1.0", "Ctrl + N | 新建文档")
        w.save()
        self.assertEqual(h.config["profiles"][key]["text"], "Ctrl + N | 新建文档")
        w.add_binding()
        self.root.update()
        picker = next(c for c in descendants(w) if isinstance(c, ApplicationPicker))
        picker.variable.set("C:/APPS/EDITOR.EXE")
        next(b for b in descendants(picker.dialog) if isinstance(b, ttk.Button) and b["text"] == "绑定").invoke()
        self.root.update()
        self.assertEqual(w.editor.get("1.0", "end-1c"), "Ctrl + N | 新建文档")
        with patch.object(w, "_message", side_effect=[False, True]):
            w.remove()
            self.assertIn(key, w.draft["profiles"])
            w.remove()
            self.assertNotIn(key, w.draft["profiles"])
            self.assertIn(key, load_config(self.path)["profiles"])
        w.save()
        self.assertNotIn(key, load_config(self.path)["profiles"])

    def test_manager_empty_minimum_width_keyboard_cancel_and_removal(self):
        h = self.start(widget_layouts={})
        h.blocks.open_manager()
        manager = require(h.blocks.manager)
        manager.window.geometry("548x430")
        self.root.update()
        self.assertTrue(manager.empty.winfo_ismapped())
        self.assertTrue(manager.edit_button.instate(["disabled"]))
        self.assertTrue(manager.remove_button.instate(["disabled"]))
        for button in (manager.add_button, manager.edit_button, manager.remove_button):
            self.assertTrue(button.winfo_ismapped())
            self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth())
            self.assertGreaterEqual(button.winfo_height(), button.winfo_reqheight())
        manager.add_button.invoke()
        self.root.update()
        add = next(button for button in descendants(require(h.menu))
                   if isinstance(button, tk.Button) and button.cget("text").strip() == "新建文字块")
        add.invoke()
        self.root.update()
        block = next(iter(h.blocks.windows.values()))
        block.editor.replace("1.0", "end-1c", "文字很长 " * 60)
        block.save_edit()
        h.blocks.open_manager()
        manager = require(h.blocks.manager)
        self.root.update()
        self.assertIn("…", manager.listing.item("0", "text"))
        manager.listing.event_generate("<Return>")
        self.root.update()
        self.assertTrue(block.editing)
        self.assertIsNone(h.blocks.manager)
        block.editor.insert("end-1c", "草稿")
        h.blocks.open_manager()
        manager = require(h.blocks.manager)
        self.root.update()
        with patch("text_blocks.messagebox.askyesno", side_effect=[False, True]) as confirm:
            manager.remove_button.invoke()
            self.assertIn("未保存", confirm.call_args.args[1])
            self.assertIn(block.key, load_config(self.path)["text_blocks"])
            self.assertTrue(block.editing)
            manager.listing.event_generate("<Delete>")
            self.root.update()
        self.assertFalse(load_config(self.path)["text_blocks"])
        self.assertFalse(h.blocks.windows)
        self.assertTrue(manager.empty.winfo_ismapped())

    def test_timer_error_focus_retry_and_preview_does_not_change_live_progress(self):
        h = self.start(widget="countdown", theme="slate")
        h.timers["countdown"].start()
        h.begin_edit()
        self.root.update()
        style = ttk.Style(self.root)
        self.assertEqual(style.lookup("Timer.TEntry", "fieldbackground"), "#191919")
        h.timer_fields["seconds"].set("60")
        h.save_edit()
        self.root.update()
        entry = h.timer_entries["seconds"]
        self.assertTrue(entry.instate(["invalid"]))
        self.assertTrue(h.editing)
        self.assertEqual(h.status_role, "danger")
        self.assertTrue(h.timers["countdown"].running)
        h.timer_fields["seconds"].set("31")
        self.assertFalse(entry.instate(["invalid"]))
        self.assertEqual(h.timer_preview.cget("text"), "05:31")
        h.save_edit()
        self.assertTrue(h.timers["countdown"].running)
        self.assertLessEqual(h.timers["countdown"].seconds_left, 300)
        h.begin_edit()
        h.save_edit(reset_timer=True)
        self.assertFalse(h.timers["countdown"].running)
        self.assertEqual(h.display_text, "05:31")

    def test_return_cancels_binding_and_never_submits_a_different_focused_button(self):
        self.start()
        w = self.settings()
        w.add_binding()
        self.root.update()
        picker = next(c for c in descendants(w) if isinstance(c, ApplicationPicker))
        picker.variable.set("other.exe")
        cancel = next(c for c in descendants(picker.dialog) if isinstance(c, ttk.Button) and c["text"] == "取消")
        cancel.focus_force()
        self.root.update()
        cancel.event_generate("<Return>")
        self.root.update()
        self.assertFalse(picker.dialog.winfo_exists())
        self.assertFalse(w.dirty)
        self.assertNotIn("other.exe", w.draft["profiles"])

    def test_large_draft_is_editable_without_rebuilding_the_hidden_reading_view(self):
        draft = ("✏️ 第二行\t中文 123\n " * 240) + "\n\n"
        h = self.start(fallback=draft)
        h.begin_edit()
        self.root.update()
        with patch.object(h.content, "render", wraps=h.content.render) as render:
            h.editor.insert("end-1c", "结束")
            self.root.update()
            self.assertEqual(render.call_count, 0)
            self.assertEqual(h.overlay_height(), h.max_content)
            self.assertTrue(h.editor.winfo_ismapped())
        h.save_edit()
        self.root.update()
        self.assertEqual(load_config(self.path)["fallback"], draft + "结束")
        self.assertEqual(h.content.text, draft + "结束")
        h.begin_edit()
        h.editor.replace("1.0", "end-1c", "短句")
        self.root.update()
        self.assertLess(h.overlay_height(), h.max_content)

    def test_timer_and_settings_conflicts_leave_changes_in_editor(self):
        h = self.start(widget="pomodoro")
        h.begin_edit()
        h.timer_fields["focus_seconds"].set("38")
        save_config(self.path, {**initial_config(), "fallback": "外部写入"})
        with patch("app.messagebox.showerror") as report:
            h.save_edit(reset_timer=True)
            self.assertEqual(report.call_count, 1)
            self.assertTrue(h.editing)
            self.assertEqual(h.timer_fields["focus_seconds"].get(), "38")
            self.assertEqual(h.timers["pomodoro"].seconds_left, 1500)
            h.finish_edit()
            w = self.settings()
            w.editor.insert("end-1c", "有改动")
            w.save()
            self.assertEqual(report.call_count, 2)
            self.assertTrue(w.dirty)
            self.assertTrue(w.editor.get("1.0", "end-1c").endswith("有改动"))
        self.assertEqual(load_config(self.path)["fallback"], "外部写入")

    def test_timer_dropdown_tracks_repeated_theme_previews_without_saving(self):
        h = self.start(widget="countdown", theme="paper")
        h.begin_edit()
        self.root.update()
        picker = h.style_picker
        popup = str(picker) + ".popdown.f.l"
        for theme in ("slate", "paper", "jade", "rose"):
            picker.current(h.styles.index(theme))
            picker.event_generate("<<ComboboxSelected>>")
            picker.focus_force()
            self.root.update()
            picker.event_generate("<Down>")
            self.root.update()
            self.assertTrue(int(self.root.tk.call("winfo", "ismapped", popup)))
            colors = app.settings_palette(THEMES[theme])
            for option, role in (("-background", "panel"), ("-foreground", "text"),
                                 ("-selectbackground", "selected"), ("-selectforeground", "selection_text")):
                self.assertEqual(str(self.root.tk.call(popup, "cget", option)), colors[role])
            self.root.tk.call("event", "generate", popup, "<Escape>")
            self.root.update()
        h.finish_edit()
        self.assertEqual(load_config(self.path)["theme"], "paper")

    def test_only_renamed_binding_requires_label_remeasurement(self):
        self.start(profiles={f"app{i}.exe": {"name": f"程序 {i}", "text": "示例"} for i in range(40)})
        w = self.settings()
        self.assertTrue(w.listing.item("1", "text").strip())
        with patch.object(w, "_fit_binding_name", wraps=w._fit_binding_name) as measure:
            for key in ("1", "2", "3"):
                w.listing.selection_set(key)
                self.root.update()
            measure.assert_not_called()
            w.name_var.set("更新")
            w.listing.selection_set("1")
            self.root.update()
            measure.assert_called_once()
        self.assertEqual(w.listing.item("3", "text").strip(), "更新")

    def test_fixed_and_hidden_notes_avoid_process_queries_but_timers_still_finish(self):
        h = self.start()
        for _ in range(4):
            h.poll()
        self.foreground.assert_not_called()
        h.change_mode("application")
        self.foreground.return_value = {"path": "C:/Apps/Anki.exe", "process": "anki.exe"}
        h.poll()
        self.assertEqual(h.name, "Anki")
        h.toggle_hidden()
        self.foreground.reset_mock()
        self.foreground.return_value = {"path": "C:/demo.exe", "process": "demo.exe"}
        timer = h.timers["countdown"]
        with patch.object(timer, "_clock", side_effect=[0, 500]), patch("app.winsound.MessageBeep") as beep:
            timer.start()
            h.poll()
            h.poll()
            beep.assert_called_once()
        self.foreground.assert_not_called()
        h.show_overlay()
        self.assertEqual(h.name, "通用提示")

    def test_rapid_palette_roundtrips_focus_loss_and_keyboard_preview(self):
        h = self.start()
        for _ in range(5):
            h.begin_edit()
            bar = require(h.format_bar)
            bar.buttons["color"].invoke()
            self.root.update()
            popup = h.menu
            assert isinstance(popup, ColorPicker)
            popup.entry.focus_force()
            self.root.update()
            popup.entry.event_generate("<Down>")
            self.root.update()
            self.assertEqual(require(h.preview_canvas).text_color, PRESET_COLORS[0])
            popup.swatches[PRESET_COLORS[0]].event_generate("<Right>")
            self.root.update()
            self.assertEqual(require(h.preview_canvas).text_color, PRESET_COLORS[1])
            h.editor.focus_force()
            self.root.update()
            self.assertIsNone(h.menu)
            self.assertIsNone(h.preview_origin)
            self.assertIsNone(h.edit_color)
            h.finish_edit()
        self.assertIsNone(load_config(self.path)["text_color"])

    def test_wheel_burst_paints_immediately_then_commits_all_notes_once(self):
        h = self.start(fallback="主便签", text_blocks={"a": new_text_block("第二块")})
        block = h.blocks.windows["a"]
        data = self.path.read_bytes()
        with patch("app.save_config", wraps=save_config) as writer:
            for _ in range(10):
                h.zoom_with_wheel(SimpleNamespace(delta=120))
            for _ in range(4):
                block.zoom_with_wheel(SimpleNamespace(delta=-120))
            self.assertEqual((h.content.text_scale, block.content.text_scale), (1.5, .8))
            self.assertEqual((h.widget_scale, block.widget_scale), (1.5, .8))
            self.assertEqual(self.path.read_bytes(), data)
            self.assertEqual((h.config["widget_scale"], block.config["widget_scale"]), (1., 1.))
            writer.assert_not_called()
            self.root.after(360, self.root.quit)
            self.root.mainloop()
            writer.assert_called_once()
        self.assertFalse(h.zoom.pending)
        self.assertIsNone(h.zoom.job)
        saved = load_config(self.path)
        self.assertEqual((saved["widget_scale"], saved["text_blocks"]["a"]["widget_scale"]), (1.5, .8))

    def test_zoom_merges_with_other_changes_and_flushes_on_edit_switch_and_exit(self):
        h = self.start(fallback="主便签", text_blocks={"a": new_text_block("第二块")})
        block = h.blocks.windows["a"]
        with patch("app.save_config", wraps=save_config) as writer:
            block.save_wheel_scale(1.25)
            h.save_wheel_scale(1.35)
            self.assertTrue(h.save_appearance(topmost=False))
            writer.assert_called_once()
        saved = load_config(self.path)
        self.assertFalse(saved["topmost"])
        self.assertEqual((saved["widget_scale"], saved["text_blocks"]["a"]["widget_scale"]), (1.35, 1.25))
        block.save_wheel_scale(1.15)
        block.begin_edit()
        self.assertEqual(block.edit_scale.get(), 1.15)
        block.edit_scale.set(.85)
        block.finish_edit()
        self.assertEqual(load_config(self.path)["text_blocks"]["a"]["widget_scale"], 1.15)
        h.save_wheel_scale(1.55)
        h.change_widget("countdown")
        self.assertEqual(load_config(self.path)["widget_scale"], 1.55)
        self.assertFalse(h.zoom.pending)
        h.save_wheel_scale(.95)
        block.save_wheel_scale(1.8)
        h.quit()
        self.closed = h.closed
        self.assertTrue(self.closed)
        saved = load_config(self.path)
        self.assertEqual((saved["widget_scale"], saved["text_blocks"]["a"]["widget_scale"]), (.95, 1.8))
        self.assertEqual(saved["widget"], "countdown")

    def test_zoom_write_failure_restores_geometry_and_cannot_recreate_a_removed_block(self):
        h = self.start(fallback="主便签", text_blocks={"a": new_text_block("第二块")})
        block = h.blocks.windows["a"]
        positions = h.position, block.position
        h.save_wheel_scale(1.65)
        block.save_wheel_scale(1.55)
        with patch("app.save_config", side_effect=OSError("磁盘已满")), patch("app.messagebox.showerror") as error:
            self.assertFalse(h.flush_zoom())
            error.assert_called_once()
        self.assertEqual((h.content.text_scale, block.content.text_scale), (1, 1))
        self.assertEqual((h.position, block.position), positions)
        self.assertIsNone(h.zoom.job)
        self.assertFalse(h.zoom.pending)
        block.save_wheel_scale(1.25)
        with patch("text_blocks.messagebox.askyesno", return_value=True):
            h.blocks.remove("a")
        self.assertTrue(h.flush_zoom())
        self.assertNotIn("a", load_config(self.path)["text_blocks"])

    def test_only_one_render_per_zoom_and_preview(self):
        h = self.start(text_effect="ascii", fallback="NotePop")
        with patch.object(h.content, "render", wraps=h.content.render) as render:
            for delta in (120, -120, 240):
                h.zoom_with_wheel(SimpleNamespace(delta=delta))
            self.assertEqual(render.call_count, 3)
        h.begin_edit()
        h.show_inline_preview("color", "#cc2200")
        preview = require(h.preview_canvas)
        with patch.object(preview, "render", wraps=preview.render) as render:
            h.show_inline_preview("color", "#0022cc")
            self.assertEqual(render.call_count, 1)
        h.clear_inline_preview()
        h.finish_edit()

    def test_all_themes_and_slider_keyboard_keep_an_unsaved_draft(self):
        self.start()
        w = self.settings()
        w.editor.insert("end-1c", "未保存")
        self.root.update()
        w.notebook.select(w.appearance_page)
        self.root.update()
        for key in THEMES:
            w.choose_theme(key)
            self.root.update()
            self.assertTrue(w.dirty)
            self.assertIn("未保存", w.notice.cget("text"))
        w.scale.focus_force()
        self.root.update()
        w.scale.event_generate("<KeyPress-Left>")
        w.scale.event_generate("<KeyRelease-Left>")
        self.root.update()
        self.assertAlmostEqual(load_config(self.path)["opacity"], .99)
        self.assertNotIn("未保存", load_config(self.path)["fallback"])


if __name__ == "__main__":
    unittest.main()
