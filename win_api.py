"""Windows foreground detection, monitor geometry and overlay behavior."""
import ctypes
import os
import queue
import struct
import threading
from contextlib import contextmanager
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
user32.MonitorFromRect.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
get_system_dpi = getattr(user32, "GetDpiForSystem", None)
get_dpi_context = getattr(user32, "GetThreadDpiAwarenessContext", None)
context_awareness = getattr(user32, "GetAwarenessFromDpiAwarenessContext", None)
if get_system_dpi:
    get_system_dpi.restype = wintypes.UINT
if get_dpi_context and context_awareness:
    get_dpi_context.restype = ctypes.c_void_p
    context_awareness.argtypes = [ctypes.c_void_p]
    context_awareness.restype = ctypes.c_int
shcore = ctypes.WinDLL("shcore")
shcore.GetScaleFactorForMonitor.argtypes = [wintypes.HMONITOR, ctypes.POINTER(ctypes.c_int)]

GA_ROOT = 2
GWL_EXSTYLE = -20
GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WS_POPUP = 0x80000000
HWND_TOPMOST = wintypes.HWND(-1)
HWND_NOTOPMOST = wintypes.HWND(-2)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
MONITOR_DEFAULTTONEAREST = 2
DPI_AWARENESS_PER_MONITOR_AWARE = 2
SPI_GETWORKAREA = 0x0030
SPI_GETCLIENTAREAANIMATION = 0x1042
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWCP_ROUND = 2
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WindowClass(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT), ("procedure", WNDPROC),
        ("class_extra", ctypes.c_int), ("window_extra", ctypes.c_int),
        ("instance", wintypes.HINSTANCE), ("icon", wintypes.HICON),
        ("cursor", wintypes.HANDLE), ("background", wintypes.HBRUSH),
        ("menu", wintypes.LPCWSTR), ("name", wintypes.LPCWSTR),
    ]


kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
user32.RegisterClassW.argtypes = [ctypes.POINTER(WindowClass)]
user32.RegisterClassW.restype = wintypes.ATOM
user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT

dwmapi = ctypes.WinDLL("dwmapi")
dwmapi.DwmSetWindowAttribute.argtypes = [
    wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
]
dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                  ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
gdi32.SelectObject.restype = wintypes.HANDLE
gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
    wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF, ctypes.c_void_p, wintypes.DWORD,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL


class MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("monitor", wintypes.RECT),
        ("work", wintypes.RECT),
        ("flags", wintypes.DWORD),
    ]


def enable_dpi_awareness():
    # Tk 8.6 uses the system DPI; Windows scales it on other displays.
    shcore.SetProcessDpiAwareness(1)


def open_instance_mutex():
    # Keep the shared instance identity through upgrades from DeskHint and AirNote.
    handle = kernel32.CreateMutexW(None, False, "Local\\DeskHint.Desktop.v1")
    already_running = ctypes.get_last_error() == 183
    return handle, already_running


def _window_pid(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _process_info(hwnd, pid, include_title):
    if not pid or pid == os.getpid():
        return None
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            return None
        title = ""
        if include_title:
            # Only the opt-in application picker needs a short window title.
            buffer = ctypes.create_unicode_buffer(128)
            user32.GetWindowTextW(hwnd, buffer, len(buffer))
            title = buffer.value.encode("utf-8", "replace").decode("utf-8")
        return {"process": os.path.basename(path.value).casefold(), "path": path.value,
                "title": title, "pid": pid}
    finally:
        kernel32.CloseHandle(handle)


def foreground():
    """None keeps the previous binding while our own editor has focus.

    Unknown external processes must never inherit another application's note.
    """
    hwnd = user32.GetForegroundWindow()
    pid = _window_pid(hwnd)
    if pid == os.getpid():
        return None
    return _process_info(hwnd, pid, False) or {}


def running_apps():
    result = {}
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    @callback_type
    def collect(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            app = _process_info(hwnd, _window_pid(hwnd), True)
            if app:
                result[app["path"].casefold()] = app
        return True
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumWindows(collect, 0)
    return sorted(result.values(), key=lambda app: app["process"])


def _window_handle(widget):
    inner = widget.winfo_toplevel().winfo_id()
    # Tk widgets sit inside a native wrapper. GA_ROOT walks parents only,
    # which matters for transient dialogs with an owner on another monitor.
    return user32.GetAncestor(inner, GA_ROOT) or inner


def _work_area(monitor):
    info = MonitorInfo()
    info.size = ctypes.sizeof(info)
    if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return _logical_work_area(monitor, info)
    area = wintypes.RECT()
    if not user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(area), 0):
        area.right, area.bottom = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    return area.left, area.top, area.right, area.bottom


def _logical_work_area(monitor, info):
    area = info.work
    if get_dpi_context and context_awareness and context_awareness(get_dpi_context()) == DPI_AWARENESS_PER_MONITOR_AWARE:
        return area.left, area.top, area.right, area.bottom
    monitor_scale = ctypes.c_int()
    shcore.GetScaleFactorForMonitor(monitor, ctypes.byref(monitor_scale))
    if not monitor_scale.value:
        return area.left, area.top, area.right, area.bottom

    # Monitor rectangles are physical. A legacy Tk window uses system DPI,
    # and DWM scales it about the destination monitor's top-left origin.
    # Round inwards so the final rendered pixels still fit the work area.
    app_dpi = get_system_dpi() if get_system_dpi else 96
    numerator, denominator = app_dpi * 100, 96 * monitor_scale.value
    x, y = info.monitor.left, info.monitor.top
    left = x - ((x - area.left) * numerator // denominator)
    top = y - ((y - area.top) * numerator // denominator)
    right = x + ((area.right - x) * numerator // denominator)
    bottom = y + ((area.bottom - y) * numerator // denominator)
    return left, top, right, bottom


def work_area(widget=None, *, point=None):
    """Return the working bounds of the anchor's nearest display."""
    if point is not None:
        x, y = point
        target = wintypes.RECT(x, y, x + 1, y + 1)
        monitor = user32.MonitorFromRect(ctypes.byref(target), MONITOR_DEFAULTTONEAREST)
    else:
        handle = _window_handle(widget) if widget is not None else user32.GetForegroundWindow()
        monitor = user32.MonitorFromWindow(handle, MONITOR_DEFAULTTONEAREST)
    return _work_area(monitor)


def clamp_window(widget, x, y, width, height, *, margin=0, anchored=False) -> tuple[int, int]:
    """Fit a rectangle to its destination or an anchored popup to its owner."""
    if anchored:
        left, top, right, bottom = work_area(widget)
    else:
        target = wintypes.RECT(x, y, x + width, y + height)
        monitor = user32.MonitorFromRect(ctypes.byref(target), MONITOR_DEFAULTTONEAREST)
        left, top, right, bottom = _work_area(monitor) if monitor else work_area(widget)
    return clamp_to_area((left, top, right, bottom), x, y, width, height, margin=margin)


def clamp_to_area(area, x, y, width, height, *, margin=0) -> tuple[int, int]:
    """Fit a window to a previously chosen monitor, even if its dimensions change."""
    left, top, right, bottom = area
    x = max(left + margin, min(x, right - width - margin))
    y = max(top + margin, min(y, bottom - height - margin))
    return x, y


def place_window(widget, x, y):
    """Move a mapped Tk window in signed virtual desktop coordinates."""
    # Tk geometry interprets a negative offset as distance from the far edge.
    return bool(user32.SetWindowPos(
        _window_handle(widget), None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
    ))


def window_position(widget):
    """Read the actual top-left frame origin in virtual desktop coordinates."""
    bounds = wintypes.RECT()
    if user32.GetWindowRect(_window_handle(widget), ctypes.byref(bounds)):
        return bounds.left, bounds.top
    return widget.winfo_x(), widget.winfo_y()


def anchor_position(widget):
    """Combine native frame position with Tk offsets after a cross-DPI move."""
    owner = widget.winfo_toplevel()
    x, y = window_position(owner)
    return (x + widget.winfo_rootx() - owner.winfo_rootx(),
            y + widget.winfo_rooty() - owner.winfo_rooty())


def show_popup(window, x, y, focus, on_blur):
    """Place before showing. Windows may deliver an old FocusOut before Map."""
    def mapped(event):
        if event.widget is window:
            window.bind("<FocusOut>", on_blur)

    window.bind("<Map>", mapped, add="+")
    window.update_idletasks()
    place_window(window, x, y)
    window.deiconify()
    window.update_idletasks()
    place_window(window, x, y)
    make_overlay(window, activate=True)
    focus.focus_force()


def popup_has_focus(window):
    """Tk's native combobox list has no Python widget for focus_get()."""
    focused = str(window.tk.call("focus", "-displayof", window))
    return bool(focused) and str(window.tk.call("winfo", "toplevel", focused)) == str(window)


def prepare_settings_frame(widget):
    """Use a custom caption and size grip with the Windows window shadow."""
    hwnd = _window_handle(widget)
    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    # Captionless thick frames leave an unpainted light strip at the top.
    user32.SetWindowLongW(hwnd, GWL_STYLE, style & ~(WS_CAPTION | WS_THICKFRAME))
    extended = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (extended | WS_EX_TOOLWINDOW) & ~WS_EX_NOACTIVATE)
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                        SWP_NOACTIVATE | SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_FRAMECHANGED)
    corner = wintypes.DWORD(DWMWCP_ROUND)
    dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(corner), ctypes.sizeof(corner))
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.right - rect.left, rect.bottom - rect.top


def make_overlay(widget, *, activate=False, topmost=True):
    """Keep the overlay out of Alt+Tab and enable activation while editing."""
    window = widget.winfo_toplevel()
    if bool(window.attributes("-topmost")) != topmost:
        window.attributes("-topmost", topmost)
    hwnd = _window_handle(widget)
    previous = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    style = previous | WS_EX_TOOLWINDOW
    style = style & ~WS_EX_NOACTIVATE if activate else style | WS_EX_NOACTIVATE
    if style != previous:
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
    user32.SetWindowPos(hwnd, HWND_TOPMOST if topmost else HWND_NOTOPMOST, 0, 0, 0, 0,
                        SWP_NOACTIVATE | SWP_NOSIZE | SWP_NOMOVE | SWP_FRAMECHANGED)


def ensure_timer_topmost(widget, layer, hit_width):
    """Repair a pinned clock without activating it or fighting other pinned windows."""
    owner = _window_handle(widget)
    if not user32.IsWindowVisible(owner):
        return
    pinned = user32.GetWindowLongW(owner, GWL_EXSTYLE) & WS_EX_TOPMOST
    if pinned and layer:
        pinned = user32.GetWindowLongW(layer, GWL_EXSTYLE) & WS_EX_TOPMOST
    if pinned:
        # The topmost bit can survive a Z-order change. Probe only the solid
        # hit area, never the transparent gutter where the gear appears.
        rect = wintypes.RECT()
        if not layer or not hit_width or not user32.GetWindowRect(layer, ctypes.byref(rect)):
            return
        width = min(hit_width, rect.right - rect.left)
        y = (rect.top + rect.bottom) // 2
        for x in (width // 2, width // 8, width * 7 // 8):
            hit = user32.WindowFromPoint(wintypes.POINT(rect.left + x, y))
            if not hit or hit == layer:
                continue
            other = user32.GetAncestor(hit, GA_ROOT)
            if not other or user32.GetWindowLongW(other, GWL_EXSTYLE) & WS_EX_TOPMOST:
                continue
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(other, ctypes.byref(pid))
            if pid.value and pid.value != os.getpid():
                break
        else:
            return
    # Raising the owner also brings its clock and hover gear along, in order.
    make_overlay(widget, activate=False, topmost=True)


@contextmanager
def dib_surface(width, height):
    """Temporarily select a top-down, 32-bit bitmap into a memory DC."""
    if width <= 0 or height <= 0:
        raise ValueError("Invalid drawing surface dimensions")
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    dc = gdi32.CreateCompatibleDC(None)
    if not dc:
        raise OSError("Could not create a drawing context")
    bitmap = previous_bitmap = None
    try:
        bitmap = gdi32.CreateDIBSection(dc, header, 0, ctypes.byref(bits), None, 0)
        if not bitmap or not bits.value:
            raise OSError("Could not create a drawing surface")
        previous_bitmap = gdi32.SelectObject(dc, bitmap)
        if not previous_bitmap:
            raise OSError("Could not select the drawing surface")
        yield dc, bits
    finally:
        if previous_bitmap:
            gdi32.SelectObject(dc, previous_bitmap)
        if bitmap:
            gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(dc)


def paint_layered(hwnd, x, y, size, pixels):
    """Position a small overlay and paint a premultiplied BGRA surface."""
    width, height = (size, size) if isinstance(size, int) else size
    if width <= 0 or height <= 0 or len(pixels) != width * height * 4:
        return False
    try:
        with dib_surface(width, height) as (dc, bits):
            ctypes.memmove(bits, pixels, len(pixels))
            return bool(user32.UpdateLayeredWindow(
                hwnd, None, ctypes.byref(wintypes.POINT(x, y)), ctypes.byref(wintypes.SIZE(width, height)),
                dc, ctypes.byref(wintypes.POINT()), 0, b"\x00\x00\xff\x01", 2,
            ))
    except OSError:
        # RasterSurface can display the same frame through Tk when GDI is unavailable.
        return False


def animations_enabled():
    enabled = wintypes.BOOL()
    result = user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(enabled), 0)
    return bool(result and enabled.value)


def _colorref(color):
    red, green, blue = bytes.fromhex(color.removeprefix("#"))
    return red | green << 8 | blue << 16


def set_title_theme(widget, dark, *, background=None, foreground=None, border=None):
    """Theme a native caption on Windows versions that expose DWM overrides."""
    hwnd = _window_handle(widget)
    values = [(DWMWA_USE_IMMERSIVE_DARK_MODE, int(dark))]
    if background:
        values.append((DWMWA_CAPTION_COLOR, _colorref(background)))
    if foreground:
        values.append((DWMWA_TEXT_COLOR, _colorref(foreground)))
    if border:
        values.append((DWMWA_BORDER_COLOR, _colorref(border)))
    for attribute, value in values:
        data = wintypes.DWORD(value)
        dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))


class VisibilityControl:
    EVENT_NAME = "Local\\DeskHint.Show.v1"
    HOTKEY_ID = 0x4448
    EDIT_HOTKEY_ID = 0x4449
    MODIFIERS = 0x4000 | 0x1 | 0x2  # MOD_NOREPEAT | MOD_ALT | MOD_CONTROL

    def __init__(self):
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.registered = False
        self.edit_registered = False
        self.thread_id = None
        self.messages: queue.SimpleQueue[bool] = queue.SimpleQueue()
        self.edit_messages: queue.SimpleQueue[bool] = queue.SimpleQueue()
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self.listen, daemon=True)
        self.thread.start()
        self.ready.wait(1)
        self.event = kernel32.CreateEventW(None, False, False, self.EVENT_NAME)

    def listen(self):
        self.thread_id = kernel32.GetCurrentThreadId()
        self.registered = bool(user32.RegisterHotKey(None, self.HOTKEY_ID, self.MODIFIERS, ord("H")))
        self.edit_registered = bool(user32.RegisterHotKey(None, self.EDIT_HOTKEY_ID, self.MODIFIERS, ord("E")))
        self.ready.set()
        if not (self.registered or self.edit_registered):
            return
        message = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message != 0x0312:
                    continue
                if message.wParam == self.HOTKEY_ID:
                    self.messages.put(True)
                elif message.wParam == self.EDIT_HOTKEY_ID:
                    self.edit_messages.put(True)
        finally:
            if self.registered:
                user32.UnregisterHotKey(None, self.HOTKEY_ID)
                self.registered = False
            if self.edit_registered:
                user32.UnregisterHotKey(None, self.EDIT_HOTKEY_ID)
                self.edit_registered = False

    def check(self):
        toggle = False
        while True:
            try:
                self.messages.get_nowait()
                toggle = not toggle
            except queue.Empty:
                break
        show = bool(self.event and kernel32.WaitForSingleObject(self.event, 0) == 0)
        return toggle, show

    def take_edit_request(self):
        """Consume pending requests to open the editor."""
        requested = False
        while True:
            try:
                self.edit_messages.get_nowait()
                requested = True
            except queue.Empty:
                return requested

    def close(self):
        if self.thread.is_alive():
            user32.PostThreadMessageW(self.thread_id, 0x0012, 0, 0)
            self.thread.join(timeout=1)
        if self.event:
            kernel32.CloseHandle(self.event)
            self.event = None

    @classmethod
    def request_show(cls):
        kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.OpenEventW.restype = wintypes.HANDLE
        kernel32.SetEvent.argtypes = [wintypes.HANDLE]
        handle = kernel32.OpenEventW(2, False, cls.EVENT_NAME)
        if handle:
            kernel32.SetEvent(handle)
            kernel32.CloseHandle(handle)
