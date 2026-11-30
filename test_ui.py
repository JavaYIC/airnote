"""Integration smoke test of our own Tk widgets, using isolated configuration."""
from ctypes import wintypes
import tempfile
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

import app
from model import initial_config, load_config, save_config
from overlay import TEXT_KEY
from taskbar import TaskbarEntry


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class WidgetTests(unittest.TestCase):
    def test_native_taskbar_messages_are_processed_on_the_tk_loop(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            with patch.object(app, "CONFIG_PATH", config_path), patch.object(app.win_api, "foreground", return_value=None):
                root = tk.Tk()
                root.withdraw()
                hint = app.DeskHint(root)
                hint.show_overlay()
                hint.taskbar = TaskbarEntry(root, "AirNote Test", app.ICON,
                                            hint.open_from_taskbar, hint.close_from_taskbar)
                taskbar = hint.taskbar
                post_message = app.win_api.user32.PostMessageW
                post_message.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                wm_syscommand, sc_restore, wm_close = 0x0112, 0xF120, 0x0010
                opened = []

                def close_after_restore():
                    opened.append(hint.editing)
                    hint.finish_edit()
                    post_message(taskbar.hwnd, wm_close, 0, 0)

                root.after(10, lambda: post_message(taskbar.hwnd, wm_syscommand, sc_restore, 0))
                root.after(400, close_after_restore)
                timeout = root.after(1500, root.quit)
                try:
                    root.mainloop()
                    self.assertEqual(opened, [True])
                    self.assertIsNone(hint.taskbar)
                finally:
                    root.after_cancel(timeout)
                    if hint.taskbar is not None:
                        root.destroy()

    def test_taskbar_opens_editor_when_text_is_hidden_and_restores_note(self):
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

                    hint.open_from_taskbar()
                    root.update()
                    self.assertTrue(hint.editing)
                    self.assertFalse(hint.hidden)
                    self.assertTrue(root.attributes("-topmost"))
                    self.assertEqual(root.pack_slaves(), [hint.edit_panel])

                    hint.finish_edit()
                    root.update_idletasks()
                    self.assertFalse(root.attributes("-topmost"))
                    self.assertEqual(root.pack_slaves(), [hint.content])
                    self.assertEqual(list(app.win_api.window_position(root)), note_position)
                    self.assertEqual(load_config(config_path)["position"], note_position)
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
            with patch.object(app, "CONFIG_PATH", config_path), patch.object(app.win_api, "foreground", return_value=None):
                root = tk.Tk()
                root.withdraw()
                try:
                    hint = app.DeskHint(root)
                    self.assertEqual(hint.mode, "fixed")
                    self.assertEqual(root.attributes("-transparentcolor"), TEXT_KEY)
                    self.assertEqual(root.pack_slaves(), [hint.content])
                    plain = "  保留  空格 | 保留竖线\n第二行\t制表符\n"
                    hint.begin_edit()
                    self.assertEqual(root.attributes("-transparentcolor"), "")
                    self.assertEqual(root.pack_slaves(), [hint.edit_panel])
                    hint.editor.delete("1.0", "end")
                    hint.editor.insert("1.0", plain)
                    hint.save_edit()
                    self.assertEqual(root.attributes("-transparentcolor"), TEXT_KEY)
                    self.assertEqual(root.pack_slaves(), [hint.content])
                    self.assertEqual(load_config(config_path)["fallback"], plain)
                    self.assertTrue(hint.content.plain)
                    self.assertEqual(hint.content.text, plain)
                    hint.begin_edit()
                    hint.editor.delete("1.0", "end")
                    hint.finish_edit()
                    self.assertEqual(load_config(config_path)["fallback"], plain)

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


if __name__ == "__main__":
    unittest.main()
