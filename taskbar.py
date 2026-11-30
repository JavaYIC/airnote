"""Keep a real Windows taskbar button for the transparent desktop note."""
import ctypes
from ctypes import wintypes

from win_api import dwmapi, kernel32, user32


WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MINIMIZE = 0x20000000
SW_SHOWMINNOACTIVE = 7
LWA_ALPHA = 2
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
WM_SIZE = 0x0005
WM_ACTIVATE = 0x0006
WM_CLOSE = 0x0010
WM_SETICON = 0x0080
SIZE_RESTORED = 0
WA_INACTIVE = 0
DWMWA_FORCE_ICONIC_REPRESENTATION = 7
DWMWA_DISALLOW_PEEK = 11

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
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.BYTE, wintypes.DWORD]
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                             ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = LRESULT
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyIcon.argtypes = [wintypes.HICON]


class TaskbarEntry:
    """An unowned iconic HWND that forwards taskbar actions to Tk."""

    CLASS_NAME = "AirNote.TaskbarEntry"

    def __init__(self, root, title, icon_path, on_activate, on_close):
        self.on_activate = on_activate
        self.on_close = on_close
        self.hwnd = None
        self.instance = kernel32.GetModuleHandleW(None)
        self.icons = []
        self.registered = False
        self.ready = False
        self.activate_pending = self.close_pending = False
        self.handling_request = False
        # The callback must stay alive for as long as Windows owns the HWND.
        self.procedure = WNDPROC(self.window_proc)
        try:
            for x_metric, y_metric in ((11, 12), (49, 50)):
                icon = user32.LoadImageW(None, str(icon_path), IMAGE_ICON,
                                         user32.GetSystemMetrics(x_metric),
                                         user32.GetSystemMetrics(y_metric), LR_LOADFROMFILE)
                if not icon:
                    raise ctypes.WinError(ctypes.get_last_error())
                self.icons.append(icon)
            window_class = WindowClass(procedure=self.procedure, instance=self.instance,
                                       icon=self.icons[0], name=self.CLASS_NAME)
            if not user32.RegisterClassW(ctypes.byref(window_class)):
                raise ctypes.WinError(ctypes.get_last_error())
            self.registered = True
            self.hwnd = user32.CreateWindowExW(
                WS_EX_APPWINDOW | WS_EX_LAYERED, self.CLASS_NAME, title,
                WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_MINIMIZE,
                0, 0, 160, 80, None, None, self.instance, None,
            )
            if not self.hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            for size, icon in enumerate(reversed(self.icons)):
                user32.SendMessageW(self.hwnd, WM_SETICON, size, icon)
            # A taskbar restore gives the process foreground access. The proxy
            # itself stays invisible during that brief native transition.
            if not user32.SetLayeredWindowAttributes(self.hwnd, 0, 0, LWA_ALPHA):
                raise ctypes.WinError(ctypes.get_last_error())
            enabled = wintypes.BOOL(True)
            for attribute in (DWMWA_FORCE_ICONIC_REPRESENTATION, DWMWA_DISALLOW_PEEK):
                dwmapi.DwmSetWindowAttribute(self.hwnd, attribute, ctypes.byref(enabled), ctypes.sizeof(enabled))
            user32.ShowWindow(self.hwnd, SW_SHOWMINNOACTIVE)
            if not user32.IsIconic(self.hwnd) or not user32.IsWindowVisible(self.hwnd):
                user32.ShowWindow(self.hwnd, SW_SHOWMINNOACTIVE)
            self.ready = True
        except BaseException:
            self.close()
            raise

    def window_proc(self, hwnd, message, wparam, lparam):
        # Tcl may be dispatching a Win32 message here. Entering Tk via this
        # ctypes callback would overwrite Tcl's saved Python thread state.
        if self.ready:
            if message == WM_CLOSE:
                self.close_pending = True
                return 0
            restored = message == WM_SIZE and wparam == SIZE_RESTORED
            activated = message == WM_ACTIVATE and (wparam & 0xFFFF) != WA_INACTIVE
            if (restored or activated) and not self.handling_request:
                self.activate_pending = True
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def poll(self):
        """Run requests from a Tk event callback, outside the native procedure."""
        activate, close = self.activate_pending, self.close_pending
        self.activate_pending = self.close_pending = False
        if not (activate or close):
            return
        self.handling_request = True
        try:
            (self.on_close if close else self.on_activate)()
        finally:
            if self.hwnd and not user32.IsIconic(self.hwnd):
                user32.ShowWindow(self.hwnd, SW_SHOWMINNOACTIVE)
            self.handling_request = False

    def close(self):
        self.ready = False
        self.activate_pending = self.close_pending = False
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None
        if self.registered:
            user32.UnregisterClassW(self.CLASS_NAME, self.instance)
            self.registered = False
        for icon in self.icons:
            user32.DestroyIcon(icon)
        self.icons.clear()
