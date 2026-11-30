"""Native Windows notification-area icon and input forwarding."""
import ctypes
from ctypes import wintypes
from time import monotonic

from win_api import WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, kernel32, user32


WS_POPUP = 0x80000000
WM_CONTEXTMENU = 0x007B
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
NIN_SELECT = 0x0400
NIN_KEYSELECT = 0x0401
NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIM_SETVERSION = 4
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04
NIF_SHOWTIP = 0x80
NOTIFYICON_VERSION_4 = 4
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
SM_CXSMICON = 49
SM_CYSMICON = 50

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


class NotifyIconData(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("hwnd", wintypes.HWND), ("icon_id", wintypes.UINT),
        ("flags", wintypes.UINT), ("callback", wintypes.UINT), ("icon", wintypes.HICON),
        ("tip", wintypes.WCHAR * 128), ("state", wintypes.DWORD),
        ("state_mask", wintypes.DWORD), ("info", wintypes.WCHAR * 256),
        ("version", wintypes.UINT), ("info_title", wintypes.WCHAR * 64),
        ("info_flags", wintypes.DWORD), ("guid", wintypes.BYTE * 16),
        ("balloon_icon", wintypes.HICON),
    ]


class NotifyIconIdentifier(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("hwnd", wintypes.HWND),
        ("icon_id", wintypes.UINT), ("guid", wintypes.BYTE * 16),
    ]


kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
user32.RegisterClassW.argtypes = [ctypes.POINTER(WindowClass)]
user32.RegisterClassW.restype = wintypes.ATOM
user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                             ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyIcon.argtypes = [wintypes.HICON]

shell32 = ctypes.WinDLL("shell32", use_last_error=True)
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NotifyIconData)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL
shell32.Shell_NotifyIconGetRect.argtypes = [ctypes.POINTER(NotifyIconIdentifier), ctypes.POINTER(wintypes.RECT)]
shell32.Shell_NotifyIconGetRect.restype = ctypes.c_long


class TrayIcon:
    """Receive native messages and dispatch actions from the Tk polling loop."""

    CLASS_NAME = "AirNote.TrayIcon"
    ICON_ID = 1
    CALLBACK_MESSAGE = 0x8001  # WM_APP + 1

    def __init__(self, title, icon_path, on_activate, on_menu):
        self.on_activate = on_activate
        self.on_menu = on_menu
        self.hwnd = self.icon = None
        self.instance = kernel32.GetModuleHandleW(None)
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.class_registered = self.added = self.version4 = False
        self.activate_pending = self.menu_pending = False
        self.next_add = 0
        # Keep the callback alive until the hidden window has been destroyed.
        self.procedure = WNDPROC(self.window_proc)
        try:
            self.icon = user32.LoadImageW(None, str(icon_path), IMAGE_ICON,
                                          user32.GetSystemMetrics(SM_CXSMICON),
                                          user32.GetSystemMetrics(SM_CYSMICON), LR_LOADFROMFILE)
            if not self.icon:
                raise ctypes.WinError(ctypes.get_last_error())
            window_class = WindowClass(procedure=self.procedure, instance=self.instance,
                                       name=self.CLASS_NAME)
            if not user32.RegisterClassW(ctypes.byref(window_class)):
                raise ctypes.WinError(ctypes.get_last_error())
            self.class_registered = True
            # A hidden top-level HWND receives broadcasts after Explorer
            # restarts. A message-only window would miss that broadcast.
            self.hwnd = user32.CreateWindowExW(
                WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, self.CLASS_NAME, title,
                WS_POPUP, 0, 0, 0, 0, None, None, self.instance, None,
            )
            if not self.hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            self.data = NotifyIconData(
                size=ctypes.sizeof(NotifyIconData), hwnd=self.hwnd, icon_id=self.ICON_ID,
                flags=NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP,
                callback=self.CALLBACK_MESSAGE, icon=self.icon, tip=title,
                version=NOTIFYICON_VERSION_4,
            )
            self.add()
        except BaseException:
            self.close()
            raise

    def add(self):
        data = ctypes.byref(self.data)
        self.added = bool(shell32.Shell_NotifyIconW(NIM_ADD, data) or
                          shell32.Shell_NotifyIconW(NIM_MODIFY, data))
        if self.added:
            self.version4 = bool(shell32.Shell_NotifyIconW(NIM_SETVERSION, data))
        else:
            # Explorer may still be starting. Leave the shortcuts working
            # and retry registration without blocking the UI.
            self.next_add = monotonic() + 2

    def icon_rect(self):
        """Return the shell's notification icon bounds, when available."""
        identifier = NotifyIconIdentifier(
            size=ctypes.sizeof(NotifyIconIdentifier), hwnd=self.hwnd, icon_id=self.ICON_ID,
        )
        bounds = wintypes.RECT()
        if shell32.Shell_NotifyIconGetRect(ctypes.byref(identifier), ctypes.byref(bounds)) == 0:
            return bounds.left, bounds.top, bounds.right, bounds.bottom
        return None

    def window_proc(self, hwnd, message, wparam, lparam):
        # The callback can be dispatched from inside Tcl. Record requests
        # here and leave all Tk actions to poll().
        if self.taskbar_created and message == self.taskbar_created:
            self.added = False
            self.next_add = 0
            return 0
        if message == self.CALLBACK_MESSAGE:
            icon_id = (lparam >> 16) & 0xFFFF if self.version4 else wparam
            if icon_id != self.ICON_ID:
                return 0
            event = lparam & 0xFFFF
            # With version 4 the Shell may send a semantic event and a raw
            # button event for one click. Handle only one of those streams.
            selection = (NIN_SELECT, NIN_KEYSELECT) if self.version4 else (WM_LBUTTONUP,)
            if event in selection:
                self.activate_pending = True
            elif event == (WM_CONTEXTMENU if self.version4 else WM_RBUTTONUP):
                self.menu_pending = True
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def poll(self):
        if self.hwnd and not self.added and monotonic() >= self.next_add:
            self.add()
        activate, menu = self.activate_pending, self.menu_pending
        self.activate_pending = self.menu_pending = False
        if menu:
            bounds = self.icon_rect()
            if bounds:
                left, top, right, bottom = bounds
                self.on_menu((left + right) // 2, (top + bottom) // 2)
            else:
                cursor = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(cursor))
                self.on_menu(cursor.x, cursor.y)
        elif activate:
            self.on_activate()

    def close(self):
        if self.hwnd:
            if hasattr(self, "data"):
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.data))
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None
        if self.class_registered:
            user32.UnregisterClassW(self.CLASS_NAME, self.instance)
            self.class_registered = False
        if self.icon:
            user32.DestroyIcon(self.icon)
            self.icon = None
        self.added = self.activate_pending = self.menu_pending = False
