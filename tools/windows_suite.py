"""Run all discovered tests once, with an isolated Tk desktop and an explicit tray lane."""
import ctypes
import json
import os
import runpy
import sys
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SHELL_TESTS = {
    "test_workflows.DesktopFlows.test_tray_retries_registration_after_shell_restart_and_transient_failure",
    "test_workflows.DesktopFlows.test_tray_context_point_uses_signed_coordinates_without_waiting_for_explorer",
    "test_ui.WidgetTests.test_native_tray_messages_open_mode_chooser_and_menu_on_the_tk_loop",
}


def private_desktop():
    # Attach before importing Tk or creating Windows handles. The handle is owned
    # by this short-lived process, not by Explorer. Never switch the input desktop.
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.CreateDesktopW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p)
    user.CreateDesktopW.restype = wintypes.HANDLE
    user.SetThreadDesktop.argtypes = [wintypes.HANDLE]
    desktop = user.CreateDesktopW(f"NotePopQA{os.getpid()}", None, None, 0, 0x10000000, None)
    if not desktop or not user.SetThreadDesktop(desktop):
        raise ctypes.WinError(ctypes.get_last_error())


def explorer_available():
    find = ctypes.windll.user32.FindWindowW
    find.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    find.restype = wintypes.HWND
    return bool(find("Shell_TrayWnd", None))


def simulate_tray():
    """Only CI without Explorer uses a shell stub. The actual WNDPROC still runs."""
    import tray

    def bounds(_identifier, address):
        rect = ctypes.cast(address, ctypes.POINTER(wintypes.RECT)).contents
        rect.left, rect.top, rect.right, rect.bottom = 484, 524, 500, 540
        return 0

    patch.object(tray.shell32, "Shell_NotifyIconW", return_value=1).start()
    patch.object(tray.shell32, "Shell_NotifyIconGetRect", side_effect=bounds).start()


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def run_suite(lane, folder):
    tests = list(flatten(unittest.defaultTestLoader.discover(str(ROOT))))
    names = {test.id() for test in tests}
    if len(tests) != len(names) or not SHELL_TESTS <= names:
        raise AssertionError(f"Duplicate or missing test IDs: {SHELL_TESTS - names}")
    selected = [test for test in tests if (test.id() in SHELL_TESTS) == (lane == "tray")]
    print(f"{lane}: selected {len(selected)} of {len(tests)} tests", flush=True)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(selected))
    if not result.wasSuccessful() or result.skipped or result.expectedFailures or result.testsRun != len(selected):
        raise SystemExit(f"{lane} must run cleanly with no skips or expected failures")
    stats = {"cases": [case.id() for case in selected], "discovered": sorted(names)}
    (folder / f"{lane}.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")


def main(lane, shell, output):
    if lane != "tray" or shell == "simulated":
        private_desktop()
    from tkinter import messagebox

    import win_api

    win_api.enable_dpi_awareness()
    win_api.VisibilityControl.EVENT_NAME = rf"Local\NotePopQAVisibility{os.getpid()}"
    for name in ("showerror", "showwarning", "showinfo", "askyesno", "askyesnocancel"):
        patch.object(messagebox, name, side_effect=AssertionError(f"Unexpected dialog {name}")).start()
    if lane == "tray" and shell == "simulated":
        print("NOTICE: Simulating shell registration and icon bounds. This is not a native tray test.")
        simulate_tray()
    if lane == "performance":
        from tools.regression import check_desktop
        report = check_desktop()
        (output / "performance.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    elif lane == "gallery":
        runpy.run_path(str(ROOT / "previews/clock/check_preview.py"), run_name="__main__")
    elif lane in ("desktop", "tray"):
        run_suite(lane, output)
    else:
        raise ValueError(lane)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
