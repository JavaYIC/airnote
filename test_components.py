"""Exercise independent components through real Tk and Win32 event loops."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import app
import test_workflows as workflows
import win_api
from desktop_layout import views
from hover_gear import HOLD_SECONDS, WM_MOUSEMOVE
from model import load_config, new_text_block
from raster_surface import WM_LBUTTONDOWN, WM_LBUTTONUP


class ComponentWindows(unittest.TestCase):
    def setUp(self):
        self.flow = workflows.DesktopFlows()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.root = self.flow.root

    def start(self, **options):
        return self.flow.start(mode="fixed", fallback="日常提醒", **options)

    def click(self, layer):
        point = 16 | (16 << 16)
        self.flow.send_layer_input(layer, (WM_LBUTTONDOWN, 1, point), (WM_LBUTTONUP, 0, point))

    def test_native_pause_and_hidden_timer_share_no_state(self):
        h = self.start()
        for kind in ("countdown", "pomodoro"):
            self.assertTrue(h.desktop.add(kind))
        self.root.update()
        countdown, pomodoro = h.timers["countdown"], h.timers["pomodoro"]
        c, p = h.desktop.windows["countdown"], h.desktop.windows["pomodoro"]
        self.assertIs(c.content.frame_budget, h.content.frame_budget)
        self.assertEqual(len({h.position, p.position, c.position}), 3)
        with patch.object(countdown, "_clock", return_value=0) as clock, patch.object(
                pomodoro, "_clock", side_effect=lambda: clock.return_value):
            self.click(c.content.raster.layer)
            self.click(p.content.raster.layer)
            self.assertTrue(pomodoro.running and countdown.running)
            clock.return_value = 3
            self.click(c.content.raster.layer)
            self.assertFalse(countdown.running)
            self.assertTrue(pomodoro.running)
            remaining = countdown.seconds_left, pomodoro.seconds_left
            self.assertTrue(h.desktop.set_visible("pomodoro", False))
            self.assertFalse(p.root.winfo_exists())
            clock.return_value += 8
            h.poll()
            self.assertEqual(countdown.seconds_left, remaining[0])
            self.assertEqual(pomodoro.seconds_left, remaining[1] - 8)
            self.assertTrue(h.desktop.set_visible("pomodoro", True))
            self.assertEqual(h.desktop.windows["pomodoro"].position, p.position)
            self.assertEqual(h.display_text, "日常提醒")

    def test_stacked_hotkey_gear_drag_click_and_cancel_restore_original(self):
        h = self.start()
        h.desktop.add("pomodoro")
        p = h.desktop.windows["pomodoro"]
        self.root.update()
        x, y = p.position
        self.assertIs(h.blocks.block_at(x + 8, y + 8), p)
        center = 16 | (16 << 16)
        with patch("hover_gear.monotonic", return_value=0) as now, patch.object(
                win_api.user32, "GetAsyncKeyState", return_value=0):
            layer = self.flow.hover_gear(p).layer
            self.flow.send_layer_input(layer, (WM_LBUTTONDOWN, 1, center))
            now.return_value = HOLD_SECONDS + .1
            self.flow.send_layer_input(layer, (WM_MOUSEMOVE, 1, center + 34))
            self.flow.send_layer_input(layer, (WM_LBUTTONUP, 0, center))
            self.assertEqual(p.position, (x + 34, y))
            self.assertEqual(h.position, (320, 160))
            self.assertFalse(h.editing)
            self.click(self.flow.hover_gear(p).layer)
        self.assertTrue(h.editing)
        self.assertEqual(h.widget, "pomodoro")
        self.assertEqual(h.desktop.windows["text"].display_text, "日常提醒")
        h.finish_edit()
        self.root.update()
        self.assertEqual(h.widget, "text")
        self.assertEqual(h.position, (320, 160))
        self.assertEqual(h.desktop.windows["pomodoro"].position, (x + 34, y))
        self.assertEqual(h.display_text, "日常提醒")
        self.assertEqual(views(load_config(self.flow.path))["pomodoro"]["position"], [x + 34, y])

    def test_independent_scale_pin_opacity_and_saved_text_after_promotion(self):
        h = self.start(text_blocks={"countdown": new_text_block("另一个")})
        h.desktop.add("countdown")
        c, b = h.desktop.windows["countdown"], h.blocks.windows["countdown"]
        c.zoom_with_wheel(SimpleNamespace(delta=240))
        b.zoom_with_wheel(SimpleNamespace(delta=-120))
        self.assertTrue(h.flush_zoom())
        h.desktop.update("countdown", topmost=False, opacity=.75)
        self.assertEqual((c.widget_scale, b.widget_scale, h.widget_scale), (1.1, .95, 1))
        self.assertAlmostEqual(float(c.root.attributes("-alpha")), .75, places=2)
        self.assertTrue(b.topmost and h.topmost)
        self.assertFalse(c.topmost)
        h.change_widget("countdown")
        self.root.update()
        self.assertEqual(h.widget_scale, 1.1)
        self.assertFalse(h.topmost)
        self.assertEqual(h.position, c.position)
        h.desktop.windows["text"].begin_edit()
        h.editor.replace("1.0", "end-1c", "独立保存")
        h.save_edit()
        self.root.update()
        self.assertEqual(h.widget, "countdown")
        self.assertEqual(h.desktop.windows["text"].display_text, "独立保存")
        self.assertEqual(b.display_text, "另一个")
        self.assertEqual(views(h.config), views(load_config(self.flow.path)))

    def test_hidden_records_no_ghost_windows_and_global_toggle_keeps_preferences(self):
        extra = {**new_text_block("保留"), "visible": False}
        h = self.start(text_blocks={"b": extra})
        self.assertNotIn("b", h.blocks.windows)
        h.change_widget("countdown")
        h.desktop.add("text")
        self.assertNotEqual(h.position, h.desktop.windows["text"].position)
        self.assertTrue(h.blocks.set_visible("b", True))
        b = h.blocks.windows["b"]
        self.assertTrue(h.blocks.set_visible("b", False))
        self.assertTrue(h.desktop.set_visible("countdown", False))
        h.toggle_hidden()
        h.toggle_hidden()
        self.root.update()
        self.assertFalse(b.root.winfo_ismapped())
        self.assertFalse(self.root.winfo_ismapped())
        self.assertTrue(h.desktop.windows["text"].root.winfo_ismapped())
        b.begin_edit()
        b.finish_edit()
        self.assertTrue(b.hidden)
        self.assertFalse(load_config(self.flow.path)["text_blocks"]["b"]["visible"])

    def test_remove_pauses_only_confirmed_timer_and_reconciles_even_if_globally_hidden(self):
        h = self.start(widget="countdown")
        h.desktop.add("pomodoro")
        p = h.desktop.windows["pomodoro"]
        h.activate_timer("countdown")
        h.activate_timer("pomodoro")
        h.toggle_hidden()
        with patch("desktop_windows.messagebox.askyesno", return_value=False):
            self.assertFalse(h.desktop.remove("countdown"))
        with patch("desktop_windows.messagebox.askyesno", return_value=True):
            with patch.object(app, "save_config", side_effect=OSError("磁盘空间不足")), patch(
                    "app.messagebox.showerror") as error:
                self.assertFalse(h.desktop.remove("countdown"))
                error.assert_called_once()
            self.assertTrue(h.timers["countdown"].running)
            self.assertTrue(h.desktop.remove("countdown"))
            self.assertFalse(h.timers["countdown"].running)
            self.assertTrue(h.timers["pomodoro"].running)
            h.toggle_hidden()
            self.root.update()
            self.assertEqual(h.widget, "pomodoro")
            self.assertEqual(h.position, p.position)
            self.assertFalse(h.desktop.windows)
            self.assertTrue(h.desktop.remove("pomodoro"))
            self.assertFalse(self.root.winfo_ismapped())
            self.assertEqual(views(h.config), {})
            self.assertTrue(h.desktop.add("text"))
            self.root.update()
            self.assertTrue(self.root.winfo_ismapped())
            self.assertEqual(h.display_text, "日常提醒")
