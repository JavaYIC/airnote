"""The borderless edit control shown next to the desktop widget."""
import ctypes
import tkinter as tk
from ctypes import wintypes
from functools import lru_cache
from time import monotonic

from PIL import Image, ImageFilter, ImageTk

import win_api
from branding import APP_NAME

GEAR_SIZE = 32
GEAR_ICON_SIZE = 20
GEAR_ICON_INSET = (GEAR_SIZE - GEAR_ICON_SIZE) // 2
GEAR_INK = "#3a414b"
GEAR_HOVER_INK = "#303b49"
GEAR_PRESSED_INK = "#242d38"
GEAR_MOVE_INK = "#285f89"
GEAR_EDGE = "#d0d6df"
GEAR_SHADOW = "#161b24"
HOLD_SECONDS = .20
DRAG_DISTANCE = 4
INPUT_MS = 12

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
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_CANCELMODE = 0x001F
WM_CAPTURECHANGED = 0x0215
WM_SETCURSOR = 0x0020
IDC_HAND = 32649
IDC_SIZEALL = 32646
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4

user32 = win_api.user32
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetCapture.argtypes = [wintypes.HWND]
user32.SetCapture.restype = wintypes.HWND
user32.GetCapture.restype = wintypes.HWND
user32.SetCursor.argtypes = [wintypes.HANDLE]
user32.SetCursor.restype = wintypes.HANDLE
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]


class GearPress:
    """Shared by the Win32 surface and Tk fallback. No Tcl calls in native input."""

    def __init__(self, point):
        self.start = point
        self.started = monotonic()
        self.delta = (0, 0)
        self.moved = self.dragging = False
        self.result: str | None = None

    @property
    def held(self):
        return monotonic() - self.started >= HOLD_SECONDS

    def move(self, point):
        if self.result is not None:
            return
        if self.start is None:
            self.start = point
        dx, dy = point[0] - self.start[0], point[1] - self.start[1]
        self.delta = (dx, dy)
        if max(abs(dx), abs(dy)) >= DRAG_DISTANCE:
            self.moved = True
            self.dragging = self.dragging or self.held

    def advance(self):
        # A small move may arrive before the hold threshold. No further
        # WM_MOUSEMOVE is guaranteed while the pointer stays still.
        if self.result is None and self.moved and not self.dragging and self.held:
            self.dragging = max(map(abs, self.delta)) >= DRAG_DISTANCE

    def release(self, point, inside):
        if self.result is not None:
            return
        self.move(point)
        if self.dragging:
            self.result = "drop"
        elif inside and not self.moved:
            self.result = "click"
        else:
            self.result = "cancel"

    def cancel(self):
        if self.result is None:
            self.result = "cancel"


def _tint(color, coverage):
    image = Image.new("RGBA", coverage.size, color)
    image.putalpha(coverage)
    return image


@lru_cache(maxsize=4)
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


@lru_cache(maxsize=4)
def fallback_gear_image(color):
    # Tk blends partial alpha into the window's color key and leaves a halo.
    image = gear_image(color).copy()
    image.putalpha(image.getchannel("A").point(lambda alpha: 255 if alpha >= 55 else 0))
    return image


class GearLayer:
    """An owned, non-activating Windows surface with a per-pixel alpha hit area."""

    def __init__(self, owner):
        self.hwnd: int | None = None
        self.visible = False
        self.press: GearPress | None = None
        self.watch_button = False
        self.button = 2 if user32.GetSystemMetrics(23) else 1  # SM_SWAPBUTTON
        self.name = f"{APP_NAME}.HoverGear.{id(self)}"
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
        # This callback can run inside Tcl's event pump. Move the Tk owner and
        # dispatch clicks only from HoverGear's scheduled input handler.
        if message == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        press = self.press
        if self.visible and (message == WM_LBUTTONDOWN or
                             (press is not None and message in (WM_MOUSEMOVE, WM_LBUTTONUP))):
            point = wintypes.POINT(ctypes.c_short(lparam).value, ctypes.c_short(lparam >> 16).value)
            inside = 0 <= point.x < GEAR_SIZE and 0 <= point.y < GEAR_SIZE
            if not user32.ClientToScreen(hwnd, ctypes.byref(point)):
                if press is not None:
                    press.cancel()
                self.release_capture()
                return 0
            screen = point.x, point.y
            if message == WM_LBUTTONDOWN and press is None:
                self.press = GearPress(screen)
                self.watch_button = bool(user32.GetAsyncKeyState(self.button) & 0x8000)
                user32.SetCapture(hwnd)
            elif message == WM_LBUTTONUP and press is not None:
                press.release(screen, inside)
                self.release_capture()
            elif message == WM_MOUSEMOVE and press is not None and wparam & 1:
                press.move(screen)
            return 0
        if press is not None:
            if message in (WM_CAPTURECHANGED, WM_CANCELMODE):
                press.cancel()
            elif message == WM_SETCURSOR and press.held and press.result is None:
                user32.SetCursor(user32.LoadCursorW(None, IDC_SIZEALL))
                return 1
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def sample_pointer(self):
        # Non-activating windows can miss motion or button-up outside their
        # bounds. Only sample the primary button during a real physical press.
        press = self.press
        if not self.watch_button or press is None or press.result is not None:
            return
        point = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            press.cancel()
            self.release_capture()
            return
        screen = point.x, point.y
        if user32.GetAsyncKeyState(self.button) & 0x8000:
            press.move(screen)
        else:
            bounds = wintypes.RECT()
            inside = (user32.GetWindowRect(self.hwnd, ctypes.byref(bounds))
                      and bounds.left <= point.x < bounds.right and bounds.top <= point.y < bounds.bottom)
            press.release(screen, inside)
            self.release_capture()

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
        if self.press is not None:
            self.press.cancel()
        self.release_capture()
        if self.visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
        self.visible = False
        self.watch_button = False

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

    def __init__(self, parent, command, on_drop):
        super().__init__(parent, bg=parent.cget("bg"), borderwidth=0, highlightthickness=0,
                         width=GEAR_SIZE, height=GEAR_SIZE, cursor="hand2")
        self.command = command
        self.on_drop = on_drop
        self.layer: GearLayer | None = None
        self.origin = self.surface = self.image = None
        self.hovered = False
        self.tk_press: GearPress | None = None
        self.input_job = self.drag_origin = self.grip = None
        self.glyph = self.create_image(0, 0, anchor="nw", state="hidden")
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<B1-Motion>", self.motion)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<Configure>", self._reflow, add="+")
        self.bind("<Destroy>", self.close)

    def show_at(self, left, top, pointer_x, pointer_y):
        self.origin = (left, top)
        self.hovered = 0 <= pointer_x - left < GEAR_SIZE and 0 <= pointer_y - top < GEAR_SIZE
        if self.layer is None:
            self.layer = GearLayer(win_api._window_handle(self))
        self.paint()
        self._schedule()

    def _schedule(self):
        if self.origin is None or self.input_job is not None or self.layer is None:
            return
        if self.layer.visible or self.tk_press:
            delay = INPUT_MS if self.layer.press or self.tk_press else 24
            self.input_job = self.after(delay, self._poll)

    def _poll(self):
        self.input_job = None
        try:
            self.handle_input()
        finally:
            self._schedule()

    def _reflow(self, _event):
        if self.drag_origin is not None:
            self.handle_input()

    def _follow_pointer(self, press):
        # Anchor the gear, not the left edge. A clock crossing the one-hour
        # mark or an app-specific note switching text can change window width.
        owner = self.winfo_toplevel()
        position = win_api.window_position(owner)
        if self.drag_origin is None:
            self.drag_origin = position
            self.grip = self.origin
        if self.grip is None:
            return
        left = self.grip[0] + press.delta[0]
        top = self.grip[1] + press.delta[1]
        target = left - self.winfo_x(), top - self.winfo_y()
        if target != position and not win_api.place_window(owner, *target):
            press.result = "cancel"
            return
        self.origin = left, top

    def handle_input(self, event=None):
        """Keep the gear attached during a grab, even outside the old hover box."""
        if self.layer is None or self.origin is None:
            return False
        press = self.tk_press or self.layer.press
        if press is None:
            return False
        self.layer.sample_pointer()
        press.advance()
        if press.dragging and press.result != "cancel":
            self._follow_pointer(press)
        if press.result is None:
            if self.tk_press and press.held and self.cget("cursor") != "fleur":
                self.configure(cursor="fleur")
            self.paint()
            return True

        # Clear the grab before an edit or save can enter a nested Tk event loop.
        start = self.drag_origin
        self.drag_origin = self.grip = None
        self.tk_press = self.layer.press = None
        self.layer.release_capture()
        self.configure(cursor="hand2")
        if press.result == "click":
            self.command(event)
        elif start is not None:
            if press.result == "drop":
                self.on_drop(start)
            else:
                win_api.place_window(self.winfo_toplevel(), *start)
            if self.origin is not None:
                x, y = win_api.window_position(self.winfo_toplevel())
                self.origin = x + self.winfo_x(), y + self.winfo_y()
        self.paint()
        return True

    def paint(self):
        if self.origin is None or self.layer is None:
            return
        press = self.tk_press or self.layer.press
        color = GEAR_HOVER_INK if self.hovered else GEAR_INK
        if press:
            color = GEAR_MOVE_INK if press.held else GEAR_PRESSED_INK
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

    def _point(self, event):
        if event is None or self.origin is None:
            return None
        if hasattr(event, "x_root"):
            return event.x_root, event.y_root
        return self.origin[0] + event.x, self.origin[1] + event.y

    def press(self, event):
        if self.origin is not None:
            self.tk_press = GearPress(self._point(event))
            self._schedule()
        self.paint()
        return "break"

    def motion(self, event):
        if self.tk_press is not None:
            self.tk_press.move(self._point(event))
            self.handle_input(event)
        return "break"

    def release(self, event):
        if self.tk_press is not None:
            self.tk_press.release(self._point(event), 0 <= event.x < GEAR_SIZE and 0 <= event.y < GEAR_SIZE)
            self.handle_input(event)
        return "break"

    def _stop(self):
        if self.input_job is not None:
            self.after_cancel(self.input_job)
            self.input_job = None
        self.tk_press = self.grip = None
        if self.layer is not None:
            self.layer.hide()
            self.layer.press = None
        self.origin = self.surface = None

    def hide(self):
        self._stop()
        if self.drag_origin is not None:
            win_api.place_window(self.winfo_toplevel(), *self.drag_origin)
            self.drag_origin = None
        self.place_forget()
        self.hovered = False
        self.configure(cursor="hand2")
        self.itemconfigure(self.glyph, state="hidden")

    def close(self, _event):
        self._stop()
        if self.layer is not None:
            self.layer.close()
