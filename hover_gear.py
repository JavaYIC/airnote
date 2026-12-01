"""The borderless edit control shown next to the desktop widget."""
import ctypes
from ctypes import wintypes
from functools import lru_cache
import tkinter as tk

from PIL import Image, ImageFilter, ImageTk

import win_api

GEAR_SIZE = 32
GEAR_ICON_SIZE = 20
GEAR_ICON_INSET = (GEAR_SIZE - GEAR_ICON_SIZE) // 2
GEAR_INK = "#3a414b"
GEAR_HOVER_INK = "#303b49"
GEAR_PRESSED_INK = "#242d38"
GEAR_EDGE = "#d0d6df"
GEAR_SHADOW = "#161b24"

# Antialiased coverage for the selected rounded six-tooth outline.
GEAR_MASK = (
    "0000006bb6000000",
    "000001fccf100000",
    "00112bf22fb21100",
    "04fefe6006efef40",
    "0dc7810000187cd0",
    "3f700016610007f3",
    "0af301dffd103fa0",
    "03f506f22f605f30",
    "03f506f22f605f30",
    "0af301dffd103fa0",
    "3f700016610007f3",
    "0dc7810000187cd0",
    "04fefe6006efef40",
    "00112bf22fb21100",
    "000001fccf100000",
    "0000006bb6000000",
)

WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_CAPTURECHANGED = 0x0215
IDC_HAND = 32649
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4

user32 = win_api.user32
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetCapture.argtypes = [wintypes.HWND]
user32.SetCapture.restype = wintypes.HWND
user32.GetCapture.restype = wintypes.HWND


def _tint(color, coverage):
    image = Image.new("RGBA", coverage.size, color)
    image.putalpha(coverage)
    return image


@lru_cache(maxsize=3)
def gear_image(color):
    size = len(GEAR_MASK)
    glyph = Image.frombytes("L", (size, size), bytes(int(value, 16) * 17 for row in GEAR_MASK for value in row))
    glyph = glyph.resize((GEAR_ICON_SIZE, GEAR_ICON_SIZE), Image.Resampling.LANCZOS)
    coverage = Image.new("L", (GEAR_SIZE, GEAR_SIZE))
    coverage.paste(glyph, (GEAR_ICON_INSET, GEAR_ICON_INSET))
    edge = coverage.filter(ImageFilter.MaxFilter(3)).point(lambda alpha: round(alpha * .86))
    shadow = Image.new("L", coverage.size)
    shadow.paste(glyph, (GEAR_ICON_INSET, GEAR_ICON_INSET + 2))
    shadow = shadow.filter(ImageFilter.GaussianBlur(1.7)).point(lambda alpha: round(alpha * .62))
    image = Image.alpha_composite(_tint(GEAR_SHADOW, shadow), _tint(GEAR_EDGE, edge))
    return Image.alpha_composite(image, _tint(color, coverage))


@lru_cache(maxsize=24)
def gear_pixels(color, opacity):
    image = gear_image(color).copy()
    # A one-level alpha floor keeps the hollow center and padding clickable.
    image.putalpha(image.getchannel("A").point(lambda alpha: max(1, round(alpha * opacity))))
    return image.convert("RGBa").tobytes("raw", "BGRa")


@lru_cache(maxsize=3)
def fallback_gear_image(color):
    # Tk blends partial alpha into the window's color key and leaves a halo.
    image = gear_image(color).copy()
    image.putalpha(image.getchannel("A").point(lambda alpha: 255 if alpha >= 55 else 0))
    return image


class GearLayer:
    """An owned, non-activating Windows surface with a per-pixel alpha hit area."""

    def __init__(self, owner):
        self.hwnd = None
        self.visible = self.pressed = self.clicked = False
        self.name = f"AirNote.HoverGear.{id(self)}"
        self.instance = win_api.kernel32.GetModuleHandleW(None)
        self.callback = win_api.WNDPROC(self.handle_message)
        window_class = win_api.WindowClass(
            procedure=self.callback, instance=self.instance, name=self.name,
            cursor=user32.LoadCursorW(None, IDC_HAND),
        )
        self.registered = bool(user32.RegisterClassW(ctypes.byref(window_class)))
        if self.registered:
            self.hwnd = user32.CreateWindowExW(
                win_api.WS_EX_LAYERED | win_api.WS_EX_NOACTIVATE | win_api.WS_EX_TOOLWINDOW,
                self.name, "", win_api.WS_POPUP, 0, 0, GEAR_SIZE, GEAR_SIZE,
                owner, None, self.instance, None,
            )

    def handle_message(self, hwnd, message, wparam, lparam):
        if message == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        if message == WM_LBUTTONDOWN:
            user32.SetCapture(hwnd)
            self.pressed = True
            return 0
        if message == WM_LBUTTONUP:
            x, y = lparam & 0xffff, (lparam >> 16) & 0xffff
            self.clicked = self.clicked or (self.pressed and x < GEAR_SIZE and y < GEAR_SIZE)
            self.pressed = False
            self.release_capture()
            return 0
        if message == WM_CAPTURECHANGED:
            self.pressed = False
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def show(self, x, y, color, opacity):
        if not self.hwnd or not win_api.paint_layered(self.hwnd, x, y, GEAR_SIZE, gear_pixels(color, opacity)):
            self.hide()
            return False
        if not self.visible:
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self.visible = True
        return True

    def release_capture(self):
        if self.hwnd and user32.GetCapture() == self.hwnd:
            user32.ReleaseCapture()

    def hide(self):
        self.release_capture()
        if self.visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
        self.visible = self.pressed = self.clicked = False

    def close(self):
        self.hide()
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None
        if self.registered:
            user32.UnregisterClassW(self.name, self.instance)
            self.registered = False


class HoverGear(tk.Canvas):
    """Keep the Tk layout slot and fall back to a transparent Tk image."""

    def __init__(self, parent, command):
        super().__init__(parent, bg=parent.cget("bg"), borderwidth=0, highlightthickness=0,
                         width=GEAR_SIZE, height=GEAR_SIZE, cursor="hand2")
        self.command = command
        self.layer = self.origin = self.surface = self.image = None
        self.hovered = self.pressed = False
        self.glyph = self.create_image(0, 0, anchor="nw", state="hidden")
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<Destroy>", self.close)

    def show_at(self, left, top, pointer_x, pointer_y):
        self.origin = (left, top)
        self.hovered = 0 <= pointer_x - left < GEAR_SIZE and 0 <= pointer_y - top < GEAR_SIZE
        if self.layer is None:
            self.layer = GearLayer(win_api._window_handle(self))
        self.paint()

    def click_pending(self):
        if self.layer is None or not self.layer.clicked:
            return False
        self.layer.clicked = False
        self.command(None)
        return True

    def paint(self):
        if self.origin is None:
            return
        pressed = self.pressed or self.layer.pressed
        color = GEAR_PRESSED_INK if pressed else GEAR_HOVER_INK if self.hovered else GEAR_INK
        opacity = float(self.winfo_toplevel().attributes("-alpha"))
        surface = (*self.origin, color, opacity)
        if surface == self.surface:
            return
        self.surface = surface
        if self.layer.show(*surface):
            self.itemconfigure(self.glyph, state="hidden")
            return
        self.image = ImageTk.PhotoImage(fallback_gear_image(color), master=self)
        self.itemconfigure(self.glyph, image=self.image, state="normal")

    def press(self, _event):
        self.pressed = True
        self.paint()
        return "break"

    def release(self, event):
        clicked = self.pressed and 0 <= event.x < GEAR_SIZE and 0 <= event.y < GEAR_SIZE
        self.pressed = False
        self.paint()
        if clicked:
            self.command(event)
        return "break"

    def hide(self):
        if self.layer is not None:
            self.layer.hide()
        self.place_forget()
        self.origin = self.surface = None
        self.pressed = self.hovered = False
        self.itemconfigure(self.glyph, state="hidden")

    def close(self, _event):
        if self.layer is not None:
            self.layer.close()
