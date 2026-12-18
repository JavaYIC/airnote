"""Regression tests for real Tk controllers, always isolated from the user's notes."""
import ctypes
import tempfile
import tkinter as tk
import unittest
from contextlib import ExitStack
from ctypes import wintypes
from math import cos, radians, sin
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import patch

import app
from book_clock import book_clock
from color_picker import PRESET_COLORS, ColorPicker
from hover_gear import HOLD_SECONDS, WM_CAPTURECHANGED, WM_MOUSEMOVE, GearPress
from model import initial_config, load_config, new_text_block, save_config
from pomodoro_dial import dial_limit, dial_minutes
from raster_surface import WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSEWHEEL
from settings import ApplicationPicker
from test_ui import descendants, require
from themes import THEMES
from tray import TrayIcon


class DialGeometry(unittest.TestCase):
    def test_full_sweep_and_dead_zone(self):
        for n in range(1, 1441):
            limit = ((n + 59) // 60) * 60
            self.assertEqual(dial_limit(n), limit)
            angle = radians((n / limit - .5) * 288)
            x, y = 84 + 77 * sin(angle), 84 - 77 * cos(angle)
            self.assertEqual(dial_minutes(x, y, limit, n), n)
        self.assertEqual(dial_minutes(84, 84, 60, 22), 22)
        self.assertEqual(dial_minutes(84, 161, 60, 60), 60)
        self.assertEqual(dial_minutes(84, 161, 60, 1), 1)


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
        control = stack.enter_context(patch.object(app.win_api, "VisibilityControl")).return_value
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

    def start(self, **overrides):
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

    def hover_gear(self, target):
        x, y = app.win_api.window_position(target.root)
        target.content.update_gear_at(x + 5, y + 5)
        self.root.update_idletasks()
        return require(target.content.gear)

    def test_gear_drags_only_selected_window_commits_once_then_click_edits(self):
        extra = {**new_text_block("独立"), "position": [240, 290], "text_effect": "wave"}
        h = self.start(widget="text", mode="fixed", fallback="主便签", text_blocks={"b": extra})
        b = h.blocks.windows["b"]
        center = 16 | (16 << 16)
        motion = (16 + 62) | (((16 - 28) & 0xffff) << 16)
        with patch("hover_gear.monotonic", return_value=0) as now, \
                patch.object(app.win_api.user32, "GetAsyncKeyState", return_value=0):
            for target, other in ((h, b), (b, h)):
                x, y = target.position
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
                self.assertEqual(saved["position"], list(h.position))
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
        x, y = h.position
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
            self.assertEqual(load_config(self.path)["position"], list(h.position))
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
        self.assertTrue(hint.editing)
        self.assertIn("待保存", hint.editor.get("1.0", "end-1c"))
        hint.finish_edit()
        hint.quit()
        self.closed = True
        self.assertEqual(load_config(self.path)["fallback"], "另一份配置")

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

    def test_book_clock_tracks_seconds_hover_pause_and_break_without_shifting(self):
        h = self.start(widget="pomodoro", theme="paper")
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
        h = self.start(widget="pomodoro", widget_scale=2)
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

    def test_pomodoro_dial_drag_preserves_range_and_defers_hidden_preview(self):
        h = self.start(widget="pomodoro", theme="slate", timers={"focus_seconds": 4500,
                                                                 "short_break_seconds": 600})
        h.begin_edit()
        self.root.update()
        ui = h.dial_editor
        dial = ui.dials["focus_seconds"]
        self.assertEqual(dial.entry.get(), "75")
        with patch("app.book_clock", wraps=book_clock) as render:
            dial.event_generate("<ButtonPress-1>", x=84, y=7)
            self.assertEqual(dial.entry.get(), "60")
            dial.event_generate("<B1-Motion>", x=161, y=84)
            self.assertEqual(dial.entry.get(), "98")  # The drag keeps its 120-minute range.
            dial.event_generate("<ButtonRelease-1>", x=84, y=7)
            self.assertFalse(ui.dragging)
            self.assertEqual(dial.entry.get(), "60")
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

    def test_pomodoro_dial_keyboard_wheel_and_invalid_values(self):
        h = self.start(widget="pomodoro", widget_scale=1)
        h.begin_edit()
        self.root.update()
        dial = h.dial_editor.dials["focus_seconds"]
        field = dial.entry
        field.event_generate("<ButtonPress-1>", x=24, y=20)
        field.event_generate("<ButtonRelease-1>", x=24, y=20)
        field.event_generate("<KeyPress-9>")
        self.assertEqual(field.get(), "9")
        field.event_generate("<Up>", state=1)
        self.assertEqual(field.get(), "14")
        dial.event_generate("<MouseWheel>", delta=-60)
        self.assertEqual(field.get(), "14")
        dial.event_generate("<MouseWheel>", delta=-60)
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
            ui.colors["paper"].invoke()
            h.pomodoro_picker.buttons[1].invoke()
            h.adjust_size(.15, None)
            self.assertFalse(h.timer_preview["image"])
            self.assertEqual(ui.palette["mode"], "light")
            ui.back.event_generate("<Escape>")
            self.root.update()
            self.assertFalse(ui.appearance)
            self.assertEqual((field.get(), h.pomodoro_picker.get(), h.edit_scale.get()), ("40", "书页", 1))
            self.assertEqual(ui.palette["mode"], "dark")
            ui.look.invoke()
            ui.colors["paper"].invoke()
            h.pomodoro_picker.buttons[1].invoke()
            h.adjust_size(.15, None)
            ui.done.invoke()
            self.root.update()
            self.assertEqual(load_config(self.path)["theme"], "slate")
            (h.timer_save if save else ui.cancel).invoke()
            self.root.update()
            values = load_config(self.path)
            self.assertEqual((values["theme"], values["pomodoro_style"], values["widget_scale"]),
                             ("paper", "classic", 1.15) if save else ("slate", "book", 1))
            self.assertFalse(ui.active)
            self.assertIsNone(ui.shadow)

    def test_pomodoro_long_break_reflow_steppers_and_visibility(self):
        h = self.start(widget="pomodoro", timers={})
        h.begin_edit()
        self.root.update()
        ui = h.dial_editor
        toggle = ui.options["启用长休"][1]
        length = h.timer_entries["long_break_seconds"]
        self.assertEqual((self.root.winfo_width(), self.root.winfo_height()), (398, 337))
        self.assertFalse(length.winfo_ismapped())
        toggle.invoke()
        self.root.update()
        self.assertEqual(self.root.winfo_height(), 381)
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
        self.assertEqual(self.root.winfo_height(), 337)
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
                self.root.update()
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
                clock.return_value += 20
                if save:
                    h.timer_save.invoke()
                else:
                    h.finish_edit()
                self.root.update()
                self.assertEqual(load_config(self.path)["pomodoro_style"], "book" if save else "classic")
                self.assertTrue(timer.running)
                self.assertEqual(h.display_text, "24:20" if save else "24:40")
                self.assertEqual(h.content.raster.layer.visible, save)
            h.begin_edit()
            h.pomodoro_picker.current(h.pomodoro_styles.index("classic"))
            h.timer_save.invoke()
            self.root.update()
            self.assertEqual(h.content.itemcget("clock", "text"), "24:20")
            self.assertFalse(h.content.raster.frames)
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
        self.assertFalse(layer.visible)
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
        toggles["专注结束后自动开始休息"].invoke()
        toggles["启用长休"].invoke()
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
        h = self.start()
        h.blocks.open_manager()
        manager = require(h.blocks.manager)
        manager.window.geometry("300x220")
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
