"""A placement belongs to one component, including after a legacy upgrade."""
import copy
import unittest

from desktop_layout import (
    Builtin,
    add_view,
    primary,
    remove_view,
    select_view,
    update_view,
    views,
    visible,
)
from model import (
    ConfigError,
    decode_config,
    encode_config,
    initial_config,
    new_text_block,
)
from wheel_zoom import WheelZoom, Zoom


class LayoutTests(unittest.TestCase):
    def test_old_files_load_one_view_without_modifying_input(self):
        for kind in ("text", "countdown", "pomodoro"):
            original = {**initial_config(), "widget": kind, "position": [-620, 56],
                        "widget_scale": 1.45, "opacity": .75, "topmost": False}
            data = copy.deepcopy(original)
            self.assertEqual(list(views(data)), [kind])
            self.assertTrue(visible(data, kind))
            changed = select_view(data, "text" if kind != "text" else "countdown")
            self.assertFalse(visible(changed, kind))
            self.assertEqual(changed["position"], [-620, 56])
            back = select_view({**changed, "widget_scale": .85, "position": [17, 26]}, kind)
            self.assertEqual(views(back)[kind], views(original)[kind])
            self.assertEqual(data, original)
        self.assertEqual(list(views({"version": 1})), ["text"])

    def test_concurrent_views_preserve_visibility_and_independent_geometry_after_reload(self):
        data = {**initial_config(), "position": [18, 72], "widget_scale": .95}
        data = add_view(data, "countdown", (18, 215))
        data = add_view(data, "pomodoro", (-360, 186))
        data = update_view(data, "pomodoro", opacity=.66, topmost=False, widget_scale=1.7, extra="保留")
        initial = views(data)
        for kind in ("pomodoro", "text", "countdown"):
            data = decode_config(encode_config(select_view(data, kind)))
            self.assertEqual(views(data), initial)
            self.assertEqual(primary(data), kind)
            self.assertEqual(data["position"], initial[kind]["position"])
            self.assertNotIn("position", data["widget_layouts"][kind])
        data = update_view(data, "countdown", visible=False)
        data = add_view(data, "countdown", (99, 55))
        self.assertEqual(views(data), initial)

    def test_last_removal_never_erases_notes_or_timer_settings(self):
        original = {**initial_config(), "fallback": "记录", "widget": "pomodoro"}
        data = add_view(original, "text", (180, 21))
        data = remove_view(data, "pomodoro")
        self.assertEqual(primary(data), "text")
        data = decode_config(encode_config(remove_view(data, "text")))
        self.assertEqual(views(data), {})
        self.assertEqual(data["fallback"], original["fallback"])
        self.assertEqual(data["profiles"], original["profiles"])
        self.assertEqual(data["timers"], original["timers"])
        self.assertEqual(list(views(add_view(data, "countdown", (10, 22)))), ["countdown"])

    def test_multi_window_policy_survives_hiding_and_reload_until_removal(self):
        original = {**initial_config(), "widget_scale": 1.55}
        combined = add_view(original, "countdown", (72, 206))
        hidden = update_view(combined, "countdown", visible=False)
        loaded = decode_config(encode_config(hidden))
        selected = select_view(loaded, "pomodoro", origin=(72, 70), spare=(300, 80))
        slots = views(selected)
        self.assertEqual(slots["text"]["position"], [72, 70])
        self.assertTrue(slots["text"]["visible"])
        self.assertFalse(slots["countdown"]["visible"])
        self.assertEqual(slots["pomodoro"]["position"], [300, 80])
        self.assertEqual(slots["pomodoro"]["widget_scale"], 1)
        single = remove_view(remove_view(selected, "countdown"), "text")
        self.assertNotIn("multiple_widgets", single)
        self.assertFalse(visible(select_view(single, "text"), "pomodoro"))
        with self.assertRaises(ConfigError):
            encode_config({**original, "multiple_widgets": 1})

    def test_block_name_cannot_collide_with_timer_and_pending_zoom_cannot_revive_a_removed_view(self):
        saved = add_view(initial_config(), "countdown", (180, 21))
        saved["text_blocks"] = {"countdown": new_text_block("x")}
        edits = {Builtin("countdown"): Zoom((180, 21), 1.15, (170, 21)),
                 "countdown": Zoom((16, 33), 1.5, (17, 34))}
        changed = WheelZoom.merge(edits, saved, saved)
        self.assertEqual(views(changed)["countdown"]["widget_scale"], 1.15)
        self.assertEqual(changed["text_blocks"]["countdown"]["widget_scale"], 1.5)
        self.assertEqual(views(saved)["countdown"]["widget_scale"], 1.)
        removed = WheelZoom.merge(edits, saved, remove_view(saved, "countdown"))
        self.assertNotIn("countdown", views(removed))

    def test_reject_invalid_layouts_before_saving(self):
        bad: object
        for bad in (None, [], {"wrong": {}}, {"text": True}, {"text": {"position": [1, 2.5]}},
                    {"pomodoro": {"widget_scale": True}}, {"countdown": {"opacity": .25}},
                    {"text": {"topmost": 1}}, {"text": {"visible": 0}}):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                encode_config({**initial_config(), "widget_layouts": bad})
        with self.assertRaises(ConfigError):
            encode_config({**initial_config(), "text_blocks": {"a": {"text": "x", "visible": "0"}}})
