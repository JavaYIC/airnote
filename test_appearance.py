"""Appearance integration checks against isolated config and real Tk widgets."""
import gc
import json
import tempfile
import tkinter as tk
import tkinter.font as tkfont
import unittest
import weakref
from contextlib import ExitStack
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import app
from model import initial_config, load_config, save_config
from overlay import TEXT_KEY
from settings_controls import settings_palette
from themes import DEFAULT_THEME, THEMES, get_theme


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def contrast(first, second):
    def luminance(color):
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        channels = [n / 12.92 if n <= .04045 else ((n + .055) / 1.055) ** 2.4
                    for n in channels]
        return sum(n * weight for n, weight in zip(channels, (.2126, .7152, .0722)))
    lo, hi = sorted((luminance(first), luminance(second)))
    return (hi + .05) / (lo + .05)


class AppearanceTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        folder = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "config.json"
        self.stack.enter_context(patch.object(app, "CONFIG_PATH", self.path))
        self.stack.enter_context(patch.object(app.win_api, "foreground", return_value=None))
        hotkey = self.stack.enter_context(patch.object(app.win_api, "VisibilityControl"))
        hotkey.return_value.registered = True
        hotkey.return_value.check.return_value = (False, False)
        hotkey.return_value.take_edit_request.return_value = False
        self.stack.enter_context(patch.object(app.win_api, "make_overlay"))
        self.root = tk.Tk()
        self.addCleanup(self.destroy_root)
        self.root.withdraw()

    def destroy_root(self):
        if self.root.winfo_exists():
            # Multiple independent Tk roots share Tcl's pending timer registry
            # in this test process; remove test timers before the next root.
            for timer in self.root.tk.splitlist(self.root.tk.call("after", "info")):
                self.root.tk.call("after", "cancel", timer)
            self.root.destroy()

    def start(self):
        self.hint = app.DeskHint(self.root)
        self.hint.open_settings()
        assert self.hint.settings is not None
        self.window = self.hint.settings
        self.root.update()

    def test_each_skin_saves_immediately_and_updates_all_surfaces(self):
        self.start()
        original_text = self.hint.config["fallback"]
        for theme_id in THEMES:
            with self.subTest(theme=theme_id):
                self.window.choose_theme(theme_id)
                self.root.update()
                expected = get_theme(theme_id)
                workbench = settings_palette(expected)
                self.assertEqual(load_config(self.path)["theme"], theme_id)
                self.assertEqual(self.hint.theme, expected)
                self.assertEqual(self.root.cget("bg"), TEXT_KEY)
                self.assertEqual(self.hint.header.cget("bg"), expected["toolbar"])
                self.assertEqual(self.hint.content.cget("bg"), TEXT_KEY)
                self.assertEqual(self.hint.content.theme, expected)
                self.assertEqual(self.window.cget("bg"), workbench["bg"])
                self.assertEqual(self.window.editor.cget("bg"), workbench["panel"])
                self.assertEqual(ttk.Style(self.root).lookup("Workbench.TEntry", "fieldbackground"),
                                 workbench["input"])
                self.assertEqual(self.window.editor.cget("fg"), workbench["text"])
                self.assertEqual(self.window.theme, expected)
                self.assertEqual(load_config(self.path)["fallback"], original_text)

    def test_skin_and_opacity_do_not_save_or_discard_unsaved_content(self):
        self.start()
        original_text = self.hint.config["fallback"]
        pending = "Ctrl + Shift + A | 未保存的提示\n\n第二组"
        self.window.editor.delete("1.0", "end")
        self.window.editor.insert("1.0", pending)
        self.root.update()
        self.assertTrue(self.window.dirty)
        self.window.choose_theme("jade")
        self.window.opacity_var.set(.91)
        self.window.preview_opacity()
        self.window.commit_opacity()
        self.window.choose_theme("rose")
        self.window.theme_buttons["paper"].invoke()
        self.root.update()
        saved = load_config(self.path)
        self.assertEqual(saved["fallback"], original_text)
        self.assertEqual(saved["theme"], "paper")
        self.assertEqual(self.window.theme_buttons["paper"].cget("style"), "Selected.Segment.Workbench.TButton")
        self.assertEqual(saved["opacity"], .91)
        self.assertEqual(self.window.editor.get("1.0", "end-1c"), pending)
        self.assertTrue(self.window.dirty)
        self.window.save()
        self.root.update()
        saved = load_config(self.path)
        self.assertEqual(saved["fallback"], pending)
        self.assertEqual(saved["theme"], "paper")
        self.assertEqual(saved["opacity"], .91)
        self.assertEqual(get_theme(saved["theme"]), self.hint.theme)

    def test_previously_saved_theme_is_loaded_and_old_config_remains_valid(self):
        old = initial_config()
        old.pop("theme")
        self.path.write_text(json.dumps(old), encoding="utf-8")
        self.assertNotIn("theme", load_config(self.path))
        old["theme"] = "iris"
        save_config(self.path, old)
        self.start()
        self.assertEqual(self.hint.theme, get_theme("iris"))
        self.assertEqual(self.window.theme, get_theme("iris"))
        self.assertEqual(self.hint.content.cget("bg"), TEXT_KEY)
        self.assertEqual(get_theme("future-unknown-skin"), get_theme(DEFAULT_THEME))
        old["theme"] = "future-unknown-skin"
        save_config(self.path, old)
        self.assertEqual(load_config(self.path)["theme"], "future-unknown-skin")

    def test_legacy_config_without_theme_uses_default_skin(self):
        old = initial_config()
        old.pop("theme")
        save_config(self.path, old)
        self.start()
        self.assertEqual(self.hint.theme, get_theme(DEFAULT_THEME))
        self.assertEqual(self.window.theme, get_theme(DEFAULT_THEME))
        self.assertEqual(self.hint.config["profiles"], old["profiles"])

    def test_unknown_saved_theme_uses_default_skin(self):
        data = initial_config()
        data["theme"] = "future-unknown-skin"
        save_config(self.path, data)
        self.start()
        self.assertEqual(self.hint.theme, get_theme(DEFAULT_THEME))
        self.assertEqual(self.window.theme, get_theme(DEFAULT_THEME))

    def test_text_roles_have_readable_contrast_in_all_skins(self):
        # Only opaque controls have a known background.
        pairs = (("text", "panel"), ("muted", "toolbar"),
                 ("accent_ink", "panel"), ("selection_text", "selected"),
                 ("text", "control"), ("text", "hover"), ("text", "chip"),
                 ("accent_ink", "chip"), ("accent_ink", "pressed"), ("muted", "hover"),
                 ("accent_text", "accent"), ("accent_text", "accent_hover"))
        for theme_id in THEMES:
            theme = get_theme(theme_id)
            for foreground, background in pairs:
                with self.subTest(theme=theme_id, pair=(foreground, background)):
                    self.assertGreaterEqual(contrast(theme[foreground], theme[background]), 4.5)
            panel = settings_palette(theme)
            for fg, bg in (("text", "selected"), ("muted", "sidebar"), ("primary_ink", "primary"),
                           ("primary_ink", "primary_hover"), ("primary_ink", "primary_pressed"),
                           ("success", "bg"), ("danger", "bg")):
                with self.subTest(theme=theme_id, pair=(fg, bg)):
                    self.assertGreaterEqual(contrast(panel[fg], panel[bg]), 4.5)
            for tokens in (theme, panel):
                for bg in ("input", "panel", "selected"):
                    with self.subTest(theme=theme_id, focus=bg):
                        self.assertGreaterEqual(contrast(tokens["focus"], tokens[bg]), 3)

    def test_appearance_radio_keyboard_and_failed_write_restore_selection(self):
        self.start()
        w = self.window
        w.notebook.select(w.appearance_page)
        self.root.update()
        paper = w.skin_cards["paper"]
        paper.focus_force()
        self.root.update()
        paper.event_generate("<Return>")
        self.root.update()
        self.assertTrue(paper.instate(["selected"]))
        self.assertEqual(load_config(self.path)["theme"], "paper")
        paper.event_generate("<Right>")
        self.root.update()
        slate = w.skin_cards["slate"]
        self.assertIs(w.focus_get(), slate)
        with patch("app.save_config", side_effect=PermissionError("只读")), patch("app.messagebox.showerror"):
            slate.event_generate("<space>")
            self.root.update()
            self.assertTrue(paper.instate(["selected"]))
            self.assertTrue(slate.instate(["!selected"]))
            self.assertEqual(load_config(self.path)["theme"], "paper")

    def test_destroy_releases_the_window_and_its_tcl_traces(self):
        self.start()
        refs = []
        for _ in range(6):
            window = self.hint.settings
            if window is None:
                self.fail("Settings did not open")
            refs.append(weakref.ref(window))
            name_var = window.name_var
            self.assertTrue(name_var.trace_info())
            window.close()
            self.assertFalse(name_var.trace_info())
            self.hint.open_settings()
            self.root.update()
        del window, name_var, self.window
        gc.collect()
        self.assertTrue(all(ref() is None for ref in refs))

    def test_minimum_settings_size_keeps_actions_visible_and_fonts_readable(self):
        self.start()
        self.assertFalse(self.window.skin_cards)
        width, height = self.window.minsize()
        self.window.geometry(f"{width}x{height}")
        used_sizes = set()
        for page in (self.window.bindings_page, self.window.appearance_page):
            self.window.notebook.select(page)
            self.root.update()
            if page == self.window.appearance_page:
                self.assertEqual(self.window.scale.winfo_height(), self.window.scale.winfo_reqheight())
                self.assertTrue(self.window.scale.winfo_ismapped())
            buttons = [w for w in descendants(self.window)
                       if isinstance(w, ttk.Button) and w.winfo_ismapped()]
            self.assertTrue({"保存", "关闭"}.issubset({w.cget("text") for w in buttons}))
            for button in buttons:
                x = button.winfo_rootx() - self.window.winfo_rootx()
                y = button.winfo_rooty() - self.window.winfo_rooty()
                self.assertGreaterEqual(x, 0, button.cget("text"))
                self.assertGreaterEqual(y, 0, button.cget("text"))
                self.assertLessEqual(x + button.winfo_width(), self.window.winfo_width(), button.cget("text"))
                self.assertLessEqual(y + button.winfo_height(), self.window.winfo_height(), button.cget("text"))
            style = ttk.Style(self.root)
            for widget in descendants(self.window):
                if not widget.winfo_ismapped():
                    continue
                value = None
                if isinstance(widget, (tk.Label, tk.Text, tk.Listbox, ttk.Entry)):
                    value = widget.cget("font")
                elif isinstance(widget, ttk.Button):
                    value = style.lookup(widget.cget("style") or "TButton", "font")
                if value:
                    font = tkfont.Font(root=self.root, font=value)
                    # actual("size") rounds to integer points, losing up to a
                    # pixel at high DPI. Keep the original negative pixel size
                    # and also ensure the control fits the rendered line box.
                    spec = self.root.tk.splitlist(value)
                    size = int(spec[1]) if len(spec) > 1 else tkfont.nametofont(str(value), root=self.root).cget("size")
                    pixels = abs(size) if size < 0 else size * self.root.winfo_fpixels("1p")
                    self.assertGreaterEqual(pixels, 12)
                    self.assertGreaterEqual(font.metrics("linespace"), 12)
                    self.assertGreaterEqual(widget.winfo_height(), font.metrics("linespace"), str(widget))
                    used_sizes.add(round(pixels))
        self.assertLessEqual(len(used_sizes), 3)
        self.assertEqual(set(self.window.skin_cards), set(THEMES))


if __name__ == "__main__":
    unittest.main()
