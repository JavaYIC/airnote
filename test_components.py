"""Exercise independent components through real Tk and Win32 event loops."""
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import app
import test_workflows as workflows
import win_api
from book_clock import CLOCK_PALETTES
from component_page import ComponentPage
from countdown_panel import COLORS, STYLES
from desktop_layout import Builtin, views
from hover_gear import HOLD_SECONDS, WM_MOUSEMOVE
from model import ConfigError, load_config, new_text_block, validate
from raster_surface import WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSEWHEEL
from settings_controls import _ellipsize
from test_ui import descendants


class LabelSizing(unittest.TestCase):
    def test_narrow_rows_bound_text_measurements_and_preserve_filename_endings(self):
        lengths = []

        def measure(text):
            lengths.append(len(text))
            return len(text) * 8

        font = SimpleNamespace(measure=measure)
        label = "目录" * 450 + "程序.exe"
        self.assertEqual(_ellipsize(label, 88, font), label[:9] + "…")
        self.assertEqual(_ellipsize(label, 88, font, middle=True), label[:5] + "…" + label[-4:])
        self.assertLessEqual(max(lengths), 32)
        self.assertEqual(_ellipsize("短标题.exe", 88, font, middle=True), "短标题.exe")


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

    def test_reused_editor_uses_companions_monitor_before_first_resize(self):
        # Two logical work areas on one CI desktop. The reusable HWND still lives
        # in the left area when the user selects the other component's gear.
        def work_area(widget=None, *, point=None):
            if point is None:
                point = win_api.window_position(widget) if widget else (0, 0)
            return (0, 0, 512, 960) if point[0] < 512 else (512, 0, 1552, 820)

        with patch.object(win_api, "work_area", side_effect=work_area):
            h = self.start(position=[36, 80], widget_layouts={
                "text": {}, "countdown": {"position": [564, 86]}, "pomodoro": {"position": [578, 190]},
            })
            self.root.update()
            original = views(h.config)
            for kind in ("countdown", "pomodoro"):
                h.begin_edit(kind=kind)
                self.root.update()
                self.assertEqual(win_api.window_position(self.root), tuple(original[kind]["position"]))
                self.assertEqual(h.monitor_width, 1040 - 16)
                if kind == "countdown":
                    h.save_edit()
                else:
                    h.finish_edit()
                self.root.update()
                self.assertEqual(views(h.config), original)
                self.assertEqual(win_api.window_position(self.root), (36, 80))
                self.assertEqual(h.desktop.windows[kind].position, tuple(original[kind]["position"]))

    def test_timer_hint_relayout_keeps_input_until_the_next_frame(self):
        h = self.start(widget="countdown")
        layer = h.content.raster.layer
        x, y = win_api.window_position(h.root)
        location = (x + 8) | ((y + 8) << 16)
        for index in range(5):
            if index == 2:
                h.activate_timer("countdown")
                self.assertTrue(layer.visible)
                self.assertEqual(len(layer.pending), 2)
            layer.handle_message(layer.hwnd, WM_MOUSEWHEEL, 8 | (120 << 16), location)
        layer.dispatch_events()
        self.root.update()
        self.assertEqual(h.widget_scale, 1.25)
        self.assertTrue(h.flush_zoom())
        self.assertEqual(load_config(self.flow.path)["widget_scale"], 1.25)
        self.assertTrue(layer.visible)
        h.toggle_hidden()
        self.assertFalse(layer.visible)
        self.assertFalse(layer.pending)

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

    def test_default_anchor_and_quick_switch_keep_managed_windows_in_place(self):
        h = self.start(position=None, widget_scale=1.25)
        original = h.position
        h.change_widget("countdown")
        self.assertFalse(h.desktop.windows)
        h.desktop.add("text")
        note = h.desktop.windows["text"].position
        self.assertNotEqual(note, original)
        h.change_widget("text")
        self.root.update()
        self.assertEqual(h.position, note)
        other = h.desktop.windows["countdown"].position
        h.change_widget("pomodoro")
        self.root.update()
        self.assertEqual(h.content.text_scale, 1)
        self.assertEqual(h.desktop.windows["text"].position, note)
        self.assertEqual(h.desktop.windows["countdown"].position, other)
        h.desktop.set_visible("text", False)
        h.desktop.set_visible("countdown", False)
        h.change_widget("text")
        self.root.update()
        self.assertIn("pomodoro", h.desktop.windows)
        self.assertNotIn("countdown", h.desktop.windows)
        self.assertEqual(h.position, note)

    def test_tray_pomodoro_editor_keeps_default_note_and_countdown_anchors(self):
        h = self.start(position=None, opacity=.8, widget_scale=1.25)
        origin = h.position
        h.desktop.add("countdown")
        other = h.desktop.windows["countdown"].position
        h.begin_edit(pomodoro=True)
        self.root.update()
        self.assertEqual(h.desktop.windows["text"].position, origin)
        h.timer_save.invoke()
        self.root.update()
        self.assertEqual(h.desktop.windows["text"].position, origin)
        self.assertEqual(h.desktop.windows["countdown"].position, other)
        self.assertEqual(h.widget, "pomodoro")
        self.assertEqual(h.widget_scale, 1)
        self.assertEqual(len({origin, other, h.position}), 3)
        self.assertEqual(views(load_config(self.flow.path))["text"]["opacity"], .8)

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

    def test_manager_live_actions_menu_keys_and_no_stale_opacity_write(self):
        h = self.start(text_blocks={"text": new_text_block("同名键")})
        h.blocks.open_manager()
        m = h.blocks.manager
        w = h.settings
        w.geometry("548x430")
        self.root.update()
        self.assertEqual(w.notebook.select(), str(w.components_page))

        def choose(button, name):
            button.invoke()
            self.root.update()
            items = {item.cget("text").strip(): item for item in descendants(h.menu) if isinstance(item, tk.Button)}
            self.assertIn(name, items)
            items[name].invoke()
            self.root.update()

        choose(m.add_button, "番茄钟")
        choose(m.add_button, "倒计时")
        self.assertEqual(len(m.keys), 4)
        self.assertEqual(m.selected(), Builtin("countdown"))
        self.assertEqual(len(h.desktop.windows), 2)
        for button in (m.edit_button, m.pin_button, m.run_button, m.size_button, m.opacity_button,
                       m.visible_button, m.remove_button, m.add_button, m.global_button):
            self.assertTrue(button.winfo_ismapped())
            self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth())
        m.run_button.invoke()
        row = m.timer_rows["countdown"]
        self.assertIn("计时中", m.listing.set(row, "state"))
        with patch.object(m, "refresh", side_effect=AssertionError("不得重建列表")):
            h.poll()
            m.run_button.invoke()
        self.assertIn("已暂停", m.listing.set(row, "state"))
        m.focus_list()
        m.listing.event_generate("<space>")
        self.root.update()
        self.assertNotIn("countdown", h.desktop.windows)
        choose(m.add_button, "显示倒计时")
        self.assertIn("countdown", h.desktop.windows)
        choose(m.size_button, "75%")
        self.assertEqual(h.desktop.windows["countdown"].widget_scale, .75)
        for key in ("text", Builtin("text"), Builtin("countdown")):
            m.select(key)
            choose(m.size_button, "150%")
            choose(m.opacity_button, "75%")
            m.pin_button.invoke()
            self.root.update()
            self.assertEqual(m.record(key)["widget_scale"], 1.5)
            self.assertFalse(m.record(key)["topmost"])
        self.assertEqual(h.desktop.windows["pomodoro"].widget_scale, 1)
        self.assertEqual(w.opacity_var.get(), .75)
        w.notebook.select(w.appearance_page)
        self.root.update()
        h.change_widget("pomodoro")
        self.assertEqual(w.opacity_var.get(), 1)
        w.close()
        self.assertIsNone(h.blocks.manager)
        saved = load_config(self.flow.path)
        self.assertEqual(views(saved)["pomodoro"]["opacity"], 1)
        self.assertEqual(views(saved)["text"]["opacity"], .75)
        self.assertEqual(saved["text_blocks"]["text"]["opacity"], .75)

    def test_long_list_measures_visible_labels_and_invalidates_changes(self):
        blocks = {f"r{i}": {**new_text_block(str(i) + " 便签 NotePop ⭐" * 80), "visible": False}
                  for i in range(100)}
        h = self.start(text_blocks=blocks)
        with patch("component_page._ellipsize", wraps=_ellipsize) as measure:
            h.blocks.open_manager()
            self.root.update()
            m: ComponentPage = workflows.require(h.blocks.manager)
            self.assertLess(measure.call_count, len(blocks) // 2)
            m.select("r99")
            self.root.update()
            iid, = m.listing.selection()
            self.assertTrue(m.listing.bbox(iid))
            wide = m.listing.item(iid, "text")
            self.assertTrue(wide.startswith("99 ") and wide.endswith("…"))
            m.window.geometry("548x430")
            self.root.update()
            m.select("r99")
            self.root.update()
            self.assertLess(len(m.listing.item(iid, "text")), len(wide))
            measure.reset_mock()
            m.pin_button.invoke()
            self.root.update()
            self.assertFalse(any(call.args[0].startswith("99 ") for call in measure.call_args_list))
            self.assertTrue(h.blocks.update("r99", text="更新后的文字"))
            self.root.update()
            self.assertEqual(m.listing.item(iid, "text"), "更新后的文字")
            self.assertEqual(m.selected(), "r99")
            self.assertFalse(h.blocks.windows)
            self.assertFalse(any(name.startswith("99 ") for _, name in m.row_titles))

    def test_unsaved_binding_draft_survives_component_changes(self):
        h = self.start(text_blocks={"k": new_text_block("额外")})
        w = self.flow.settings()
        w.editor.replace("1.0", "end-1c", "草稿内容")
        self.root.update()
        h.blocks.open_manager()
        self.root.update()
        m = w.components
        m.add("pomodoro")
        m.edit_selected()
        self.assertFalse(h.editing)
        m.select("k")
        m.edit_selected()
        self.assertFalse(h.blocks.windows["k"].editing)
        self.assertFalse(h.blocks.add())
        self.assertTrue(w.dirty)
        self.assertEqual(load_config(self.flow.path)["fallback"], "日常提醒")
        w.save_button.invoke()
        self.root.update()
        self.assertEqual(h.display_text, "草稿内容")
        self.assertTrue(views(load_config(self.flow.path))["pomodoro"]["visible"])
        m.select(Builtin("pomodoro"))
        m.edit_button.invoke()
        self.assertTrue(h.editing)
        self.assertIsNone(h.settings)
        h.timer_fields["focus_seconds"].set("47")
        h.timer_save.invoke()
        self.root.update()
        self.assertEqual(h.widget, "text")
        self.assertEqual(h.display_text, "草稿内容")
        self.assertEqual(h.desktop.windows["pomodoro"].display_text, "47:00")
        self.assertEqual(load_config(self.flow.path)["timers"]["focus_seconds"], 47 * 60)

    def test_manager_ctrl_n_is_scoped_and_esc_discards_only_the_new_draft(self):
        h = self.start()
        h.blocks.open_manager()
        self.root.update()
        window = h.settings
        window.notebook.select(window.bindings_page)
        self.root.update()
        window.editor.focus_force()
        window.editor.event_generate("<Control-n>")
        self.root.update()
        self.assertFalse(h.blocks.drafts)
        window.show_components()
        self.root.update()
        window.components.listing.event_generate("<Control-n>")
        self.root.update()
        self.assertIsNone(h.settings)
        self.assertEqual(len(h.blocks.drafts), 1)
        block = next(iter(h.blocks.windows.values()))
        self.assertTrue(block.editing)
        block.editor.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(h.blocks.records)
        self.assertEqual(h.display_text, "日常提醒")

    def test_edit_hidden_from_manager_preserves_visibility_and_pause_runs_off_screen(self):
        h = self.start(widget="countdown")
        h.blocks.open_manager()
        self.root.update()
        m = h.blocks.manager
        m.visible_button.invoke()
        self.assertFalse(h.root.winfo_ismapped())
        m.run_button.invoke()
        self.assertTrue(h.timers["countdown"].running)
        m.edit_button.invoke()
        self.assertTrue(h.editing)
        self.assertTrue(h.root.winfo_ismapped())
        h.timer_save.invoke()
        self.root.update()
        self.assertFalse(h.root.winfo_ismapped())
        self.assertFalse(views(h.config)["countdown"]["visible"])
        self.assertTrue(h.timers["countdown"].running)
        h.hotkey.check.return_value = (False, True)
        h.poll_visibility()
        self.root.update()
        self.assertIsNotNone(h.blocks.manager)
        h.blocks.manager.run_button.invoke()
        self.assertFalse(h.timers["countdown"].running)
        h.blocks.manager.visible_button.invoke()
        self.assertTrue(self.root.winfo_ismapped())

    def test_countdown_appearance_cancel_save_and_compact_pause_hit_surface(self):
        h = self.start(pomodoro_color="peach", theme="slate")
        h.desktop.add("pomodoro")
        h.desktop.add("countdown")
        previous = self.flow.path.read_bytes()
        h.desktop.windows["countdown"].begin_edit()
        self.root.update()
        pickers = h.countdown_editor.pickers
        pickers["countdown_style"].current(tuple(STYLES).index("compact"))
        for key, palette in CLOCK_PALETTES.items():
            pickers["countdown_color"].current(tuple(COLORS).index(key))
            pickers["countdown_color"].event_generate("<<ComboboxSelected>>")
            self.root.update()
            self.assertEqual(h.timer_preview["fg"], palette.primary)
            self.assertTrue(h.timer_preview["image"])
        self.assertGreaterEqual(h.footer.winfo_height(), h.footer.winfo_reqheight())
        h.finish_edit()
        self.assertEqual(self.flow.path.read_bytes(), previous)
        h.desktop.windows["countdown"].begin_edit()
        pickers["countdown_style"].current(tuple(STYLES).index("compact"))
        pickers["countdown_color"].current(tuple(COLORS).index("tide"))
        h.timer_save.invoke()
        self.root.update()
        saved = load_config(self.flow.path)
        self.assertEqual(saved["countdown_color"], "tide")
        self.assertEqual(saved["pomodoro_color"], "peach")
        self.assertEqual(saved["theme"], "slate")
        c = h.desktop.windows["countdown"]
        self.assertEqual(c.content.timer_content[3], "compact")
        self.assertEqual(c.content.timer_content[-2], CLOCK_PALETTES["tide"])
        self.assertEqual(len(c.content.raster.frames), 1)
        bounds = c.position, c.overlay_width(), c.overlay_height()
        with patch.object(h.timers["countdown"], "_clock", return_value=0):
            self.click(c.content.raster.layer)
            before = c.content.raster.frames[0].frame.tobytes()
            self.click(c.content.raster.layer)
            self.assertTrue(c.content.timer_content[4])
            self.assertNotEqual(before, c.content.raster.frames[0].frame.tobytes())
            self.assertEqual(bounds, (c.position, c.overlay_width(), c.overlay_height()))
            h.change_widget("countdown")
            self.root.update()
            self.assertEqual(h.content.timer_content[-2], CLOCK_PALETTES["tide"])
            h.begin_edit()
            h.countdown_editor.pickers["countdown_style"].current(0)
            h.timer_save.invoke()
            self.root.update()
            self.assertEqual(h.content.itemcget("clock", "fill"), CLOCK_PALETTES["tide"].primary)
            self.assertEqual(h.desktop.windows["pomodoro"].content.timer_content[-2], CLOCK_PALETTES["peach"])

    def test_unrecognised_countdown_presets_are_preserved_but_invalid_types_rejected(self):
        h = self.start(widget="countdown", countdown_color="future_color", countdown_style="future_style")
        self.assertEqual(h.content.timer_content[3], "classic")
        self.assertIsNone(h.content.timer_content[-2])
        h.begin_edit()
        h.timer_fields["seconds"].set("21")
        h.timer_save.invoke()
        saved = load_config(self.flow.path)
        self.assertEqual(saved["countdown_color"], "future_color")
        self.assertEqual(saved["countdown_style"], "future_style")
        for field in ("countdown_color", "countdown_style"):
            with self.assertRaises(ConfigError):
                validate({**saved, field: []})
