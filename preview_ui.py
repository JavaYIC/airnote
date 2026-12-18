"""Run the real Tk interface against isolated notes, with optional PNG capture."""
import argparse
import ctypes
import tempfile
import tkinter as tk
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch

import app
from model import initial_config, save_config
from themes import THEMES

NOTE = (
    "今天要完成\n"
    "写完文章初稿，核对两处引用。\n"
    "把需要补查的问题集中记下来。\n\n"
    "下午留半小时通读一遍。"
)
SHORTCUTS = (
    "空格 | 显示答案\n1 / 2 / 3 / 4 | 选择评分\nE | 编辑当前笔记\n\n"
    "Ctrl + Z | 撤销\nCtrl + Enter | 完成编辑"
)
NOTES = {
    "note": NOTE,
    "shortcuts": SHORTCUTS,
    "empty": "",
    "long": "阅读清单\n\n" + "\n\n".join(
        f"第 {number} 条\n逐字核对这一段较长的中文内容，在宽度有限的浮窗里检查自然换行、段落间距和滚动。"
        for number in range(1, 27)
    ),
}


def capture_window(widget, path):
    """Capture the mapped HWND even when the caller cannot read the desktop."""
    import win32gui
    import win32ui
    from PIL import Image, ImageChops

    child = widget.winfo_id()
    get_ancestor = ctypes.windll.user32.GetAncestor
    get_ancestor.argtypes = [wintypes.HWND, wintypes.UINT]
    get_ancestor.restype = wintypes.HWND
    hwnd = get_ancestor(child, 2) or child
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    color_key = str(widget.attributes("-transparentcolor"))
    window_handle = win32gui.GetWindowDC(hwnd)
    window_dc = win32ui.CreateDCFromHandle(window_handle)
    capture_dc = window_dc.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(window_dc, width, height)
    capture_dc.SelectObject(bitmap)
    try:
        print_window = ctypes.windll.user32.PrintWindow
        print_window.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
        print_window.restype = wintypes.BOOL
        # Capture an uncomposited color-keyed overlay, or a full framed window.
        if not print_window(hwnd, capture_dc.GetSafeHdc(), 0 if color_key else 2):
            raise OSError("Windows 未能捕获窗口")
        screenshot = Image.frombytes("RGB", (width, height), bitmap.GetBitmapBits(True), "raw", "BGRX", 0, 1)
    finally:
        capture_dc.DeleteDC()
        win32gui.DeleteObject(bitmap.GetHandle())
        win32gui.ReleaseDC(hwnd, window_handle)

    if color_key:
        rgb = tuple(value // 257 for value in widget.winfo_rgb(color_key))
        difference = ImageChops.difference(screenshot, Image.new("RGB", screenshot.size, rgb))
        red, green, blue = difference.split()
        difference = ImageChops.lighter(ImageChops.lighter(red, green), blue)
        opacity = difference.point(lambda value: 255 if value else 0)
        # Preserve legibility in viewers that ignore the alpha channel.
        matte = widget.cget("background") if isinstance(widget, tk.Tk) else "#d9dce0"
        screenshot = Image.composite(screenshot, Image.new("RGB", screenshot.size, matte), opacity)
        screenshot.putalpha(opacity)
    elif not widget.overrideredirect():
        # GetWindowRect includes the invisible DWM resize margins.
        bounds = wintypes.RECT()
        frame_bounds = ctypes.windll.dwmapi.DwmGetWindowAttribute
        frame_bounds.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        frame_bounds.restype = ctypes.c_long
        if frame_bounds(hwnd, 9, ctypes.byref(bounds), ctypes.sizeof(bounds)) == 0:
            to_logical = ctypes.windll.user32.PhysicalToLogicalPointForPerMonitorDPI
            to_logical.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
            start = wintypes.POINT(bounds.left, bounds.top)
            end = wintypes.POINT(bounds.right, bounds.bottom)
            if to_logical(hwnd, ctypes.byref(start)) and to_logical(hwnd, ctypes.byref(end)):
                crop = (max(0, start.x - left), max(0, start.y - top),
                        min(width, end.x - left), min(height, end.y - top))
                if crop[0] < crop[2] and crop[1] < crop[3]:
                    screenshot = screenshot.crop(crop)
    path.parent.mkdir(parents=True, exist_ok=True)
    screenshot.save(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--theme", choices=THEMES, default="slate")
    parser.add_argument("--scenario", choices=NOTES, default="note")
    pages = parser.add_mutually_exclusive_group()
    pages.add_argument("--settings", action="store_true", help="Open the appearance page.")
    pages.add_argument("--bindings", action="store_true", help="Open the application binding page.")
    pages.add_argument("--edit", action="store_true", help="Enter the floating window's inline editor.")
    pages.add_argument("--menu", action="store_true", help="Open the floating window's action menu.")
    parser.add_argument("--position", nargs=2, type=int, metavar=("X", "Y"), help="Place the overlay on a particular display.")
    parser.add_argument("--capture", type=Path, metavar="PNG", help="Capture the active app window and exit.")
    options = parser.parse_args()

    with tempfile.TemporaryDirectory() as directory:
        config_path = Path(directory) / "config.json"
        data = initial_config()
        data.update(theme=options.theme, fallback=NOTES[options.scenario], mode="fixed", topmost=True,
                    position=options.position or ([880, 180] if options.capture else None))
        current = None
        if options.scenario == "shortcuts":
            data["mode"] = "application"
            data["profiles"]["anki.exe"]["text"] = SHORTCUTS
            current = {"process": "anki.exe", "path": r"C:\Program Files\Anki\anki.exe"}
        save_config(config_path, data)
        with (patch.object(app, "CONFIG_PATH", config_path),
              patch.object(app.win_api, "foreground", return_value=current),
              patch.object(app.win_api, "VisibilityControl") as control):
            control.return_value.registered = True
            control.return_value.check.return_value = (False, False)
            control.return_value.edit_registered = True
            control.return_value.take_edit_request.return_value = False
            app.win_api.enable_dpi_awareness()
            root = tk.Tk()
            root.withdraw()
            hint = app.DeskHint(root)
            hint.show_overlay()
            root.update()
            target: tk.Tk | tk.Toplevel = root
            if options.settings or options.bindings:
                hint.open_settings()
                assert hint.settings is not None
                target = hint.settings
                if options.settings:
                    hint.settings.notebook.select(hint.settings.appearance_page)
                target.lift(root)
                target.focus_force()
            elif options.edit:
                hint.begin_edit()
            elif options.menu:
                hint.toggle_menu()
                assert hint.menu is not None
                target = hint.menu
            if not options.capture:
                root.mainloop()
                return

            # Let Tk map and repaint the actual interface before reading HWND pixels.
            root.update()
            root.after(350, root.quit)
            root.mainloop()
            if options.settings or options.bindings:
                target.lift(root)
                target.focus_force()
            root.update()
            root.after(300, root.quit)
            root.mainloop()
            try:
                capture_window(target, options.capture)
            finally:
                root.destroy()


if __name__ == "__main__":
    main()
