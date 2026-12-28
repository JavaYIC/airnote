"""Present raster text through a non-activating Windows surface."""

import ctypes
from collections import deque
from collections.abc import Sequence
from ctypes import wintypes
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageTk

import win_api
from branding import APP_NAME

WM_MOUSEACTIVATE = 0x0021
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
WM_CAPTURECHANGED = 0x0215
MA_NOACTIVATE = 3
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
IDC_ARROW = 32512

MOUSE_EVENTS = {
    WM_LBUTTONDOWN: "<ButtonPress-1>",
    WM_LBUTTONUP: "<ButtonRelease-1>",
    WM_RBUTTONDOWN: "<ButtonPress-3>",
    WM_RBUTTONUP: "<ButtonRelease-3>",
    WM_MOUSEWHEEL: "<MouseWheel>",
}
# Windows MK_* flags use different bit positions than Tk's event state.
STATE_MASKS = ((0x04, 0x01), (0x08, 0x04), (0x01, 0x100), (0x10, 0x200), (0x02, 0x400))

user32 = win_api.user32
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.SetCapture.argtypes = [wintypes.HWND]
user32.SetCapture.restype = wintypes.HWND
user32.GetCapture.restype = wintypes.HWND


@lru_cache(maxsize=16)
def _opacity_table(opacity):
    return [round(value * opacity) for value in range(256)] * 4


class _RasterInput:
    """One Tk timer per interpreter, only while native surfaces are visible."""

    def __init__(self, root):
        self.root = root
        self.layers = set()
        self.job = None

    def add(self, layer):
        self.layers.add(layer)
        if self.job is None:
            self.job = self.root.after(20, self.poll)

    def remove(self, layer):
        self.layers.discard(layer)
        if not self.layers and self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None

    def poll(self):
        self.job = None
        try:
            for layer in tuple(self.layers):
                if layer.pending:
                    layer.dispatch_events()
        finally:
            if self.layers and self.job is None:
                self.job = self.root.after(20, self.poll)


class RasterLayer:
    """Keep the glyphs and their input above the Tk owner without a color key."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.name = f"{APP_NAME}.RasterLayer.{id(self)}"
        self.instance = win_api.kernel32.GetModuleHandleW(None)
        self.callback = win_api.WNDPROC(self.handle_message)
        self.registered = False
        self.hwnd: int | None = None
        self.visible = False
        self.pending: deque[tuple[str, dict[str, int]]] = deque()
        root = canvas.nametowidget(".")
        if not hasattr(root, "_notepop_raster_input"):
            root._notepop_raster_input = _RasterInput(root)
        self.input = root._notepop_raster_input

    def _open(self):
        window_class = win_api.WindowClass(
            procedure=self.callback, instance=self.instance, name=self.name,
            cursor=user32.LoadCursorW(None, IDC_ARROW),
        )
        self.registered = bool(user32.RegisterClassW(ctypes.byref(window_class)))
        if self.registered:
            self.hwnd = user32.CreateWindowExW(
                win_api.WS_EX_LAYERED | win_api.WS_EX_NOACTIVATE | win_api.WS_EX_TOOLWINDOW,
                self.name, "", win_api.WS_POPUP, 0, 0, 0, 0,
                win_api._window_handle(self.canvas), None, self.instance, None,
            )
        if not self.hwnd:
            self.close()
        return bool(self.hwnd)

    def paint(self, image, x, y, *, opacity=1.0):
        """Paint an RGBA image at the canvas's current screen coordinates."""
        if not self.canvas.winfo_ismapped() or (not self.hwnd and not self._open()):
            self.hide()
            return False
        frame = image.convert("RGBa")
        if opacity < 1:
            frame = frame.point(_opacity_table(max(0, opacity)))
        # Preserve zero-alpha pixels so Windows can pass clicks through them.
        pixels = frame.tobytes("raw", "BGRa")
        if not win_api.paint_layered(self.hwnd, x, y, image.size, pixels):
            self.hide()
            return False
        if not self.visible:
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self.visible = True
            self.input.add(self)
        return True

    def handle_message(self, hwnd, message, wparam, lparam):
        # Windows can dispatch this procedure while Tcl is waiting for events.
        # Even winfo_* or after() here would re-enter _tkinter and can abort
        # the interpreter. Only touch native state and the Python queue.
        if message == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        if self.visible and message == WM_CAPTURECHANGED:
            self.pending.append(("<<RasterCaptureLost>>", {}))
        if self.visible and message in MOUSE_EVENTS:
            if message == WM_LBUTTONDOWN:
                user32.SetCapture(hwnd)
            self._queue_event(hwnd, message, wparam, lparam)
            if message == WM_LBUTTONUP:
                self._release_capture()
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _queue_event(self, hwnd, message, wparam, lparam):
        point = wintypes.POINT(ctypes.c_short(lparam & 0xffff).value,
                               ctypes.c_short((lparam >> 16) & 0xffff).value)
        state = sum(tk_mask for flag, tk_mask in STATE_MASKS if wparam & flag)
        options = {}
        # WM_MOUSEWHEEL carries screen coordinates and a signed delta.
        if message == WM_MOUSEWHEEL:
            options["delta"] = ctypes.c_short((wparam >> 16) & 0xffff).value
        elif not user32.ClientToScreen(hwnd, ctypes.byref(point)):
            return
        if message == WM_LBUTTONDOWN:
            state &= ~0x100
        elif message == WM_RBUTTONDOWN:
            state &= ~0x400
        elif message == WM_LBUTTONUP:
            state |= 0x100
        elif message == WM_RBUTTONUP:
            state |= 0x400
        options.update(rootx=point.x, rooty=point.y, state=state)
        self.pending.append((MOUSE_EVENTS[message], options))

    def dispatch_events(self):
        while self.pending:
            sequence, options = self.pending.popleft()
            if "rootx" in options:
                options["x"] = options["rootx"] - self.canvas.winfo_rootx()
                options["y"] = options["rooty"] - self.canvas.winfo_rooty()
            self.canvas.event_generate(sequence, when="tail", **options)

    def _release_capture(self):
        if self.hwnd and user32.GetCapture() == self.hwnd:
            user32.ReleaseCapture()

    def hide(self):
        self._release_capture()
        if self.visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self.visible = False
            self.input.remove(self)
        self.pending.clear()

    def close(self):
        self.hide()
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None
        if self.registered:
            user32.UnregisterClassW(self.name, self.instance)
            self.registered = False


@dataclass
class RasterFrame:
    x: int
    y: int
    frame: Image.Image


class RasterSurface:
    """Composite an effect inside its scrolling canvas and follow owner geometry."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.owner = canvas.winfo_toplevel()
        self.layer = RasterLayer(canvas)
        self.frames: Sequence[RasterFrame] = ()
        self.hit_width = 0
        self.job = None
        self.fallback_item = self.fallback_photo = None
        self.owner_binding = self.owner.bind("<Configure>", self._owner_moved, add="+")
        canvas.bind("<Configure>", self._viewport_changed, add="+")
        # A first frame can arrive while Tk is still mapping the canvas, or
        # while a hidden surface keeps the same geometry. Neither guarantees a resize.
        canvas.bind("<Map>", self._viewport_changed, add="+")
        canvas.bind("<Unmap>", lambda _event: self.hide(), add="+")
        canvas.bind("<Destroy>", self._destroy, add="+")

    def present(self, frames=None, *, hit_width=0):
        if frames is not None:
            self.frames = frames
            self.hit_width = hit_width
        if self.job is None and self.frames and self.canvas.winfo_ismapped():
            self.job = self.canvas.after_idle(self._paint)

    def hide(self):
        if self.job is not None:
            self.canvas.after_cancel(self.job)
            self.job = None
        self.layer.hide()

    def clear(self):
        self.hide()
        self.frames = ()
        self.hit_width = 0
        self._delete_fallback()

    def _delete_fallback(self):
        if self.fallback_item is not None:
            self.canvas.delete(self.fallback_item)
        self.fallback_item = self.fallback_photo = None

    def _destroy(self, _event):
        self.hide()
        self.frames = ()
        self.fallback_item = self.fallback_photo = None
        self.layer.close()
        self.owner.unbind("<Configure>", self.owner_binding)

    def _owner_moved(self, event):
        if event.widget is self.owner:
            self.present()

    def _viewport_changed(self, *_args):
        self.present()

    def _paint(self):
        self.job = None
        if not self.frames or not self.canvas.winfo_ismapped():
            return
        left, top = round(self.canvas.canvasx(0)), round(self.canvas.canvasy(0))
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        right, bottom = left + width, top + height
        image = Image.new("RGBA", (width, height))
        for tile in self.frames:
            if (tile.x < right and tile.x + tile.frame.width > left and
                    tile.y < bottom and tile.y + tile.frame.height > top):
                image.alpha_composite(tile.frame, (tile.x - left, tile.y - top))

        opacity = float(self.owner.attributes("-alpha"))
        native = image
        if self.hit_width:
            # Windows ignores alpha-zero pixels. Alpha 1 survives even at 55%
            # opacity. Keep the gear gutter and all ordinary notes click-through.
            native = Image.new("RGBA", image.size)
            native.paste((128, 128, 128, 1), (0, 0, min(width, self.hit_width), height))
            native.alpha_composite(image)
        if self.layer.paint(native, self.canvas.winfo_rootx(), self.canvas.winfo_rooty(), opacity=opacity):
            self._delete_fallback()
            return

        self.layer.hide()
        if self.fallback_photo and (self.fallback_photo.width(), self.fallback_photo.height()) == image.size:
            self.fallback_photo.paste(image)
            self.canvas.coords(self.fallback_item, left, top)
        else:
            self._delete_fallback()
            self.fallback_photo = ImageTk.PhotoImage(image, master=self.canvas)
            self.fallback_item = self.canvas.create_image(left, top, image=self.fallback_photo, anchor="nw",
                                                          tags=("raster_fallback",))
