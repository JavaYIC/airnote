"""Black-box Windows checks for the packaged executable, using synthetic user data."""
import ctypes
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

import win_api
from branding import APP_NAME
from desktop_layout import views
from model import load_config, new_text_block, save_config
from tools.quality import output_folder
from tray import NotifyIconIdentifier, TrayIcon, shell32

USER = ctypes.WinDLL("user32", use_last_error=True)
CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
USER.EnumWindows.argtypes = [CALLBACK, wintypes.LPARAM]
USER.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
USER.FindWindowW.restype = wintypes.HWND
USER.IsWindowVisible.argtypes = [wintypes.HWND]
USER.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
USER.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
USER.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def check(value, description):
    if not value:
        raise AssertionError(description)


def wait_for(predicate, description, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.04)
    raise AssertionError(f"Timeout: {description}")


def tray_handle():
    return USER.FindWindowW(TrayIcon.CLASS_NAME, None)


def tray_registered(hwnd):
    identity = NotifyIconIdentifier(size=ctypes.sizeof(NotifyIconIdentifier), hwnd=hwnd, icon_id=TrayIcon.ICON_ID)
    bounds = wintypes.RECT()
    return shell32.Shell_NotifyIconGetRect(ctypes.byref(identity), ctypes.byref(bounds)) == 0


def windows(pid):
    matches = []

    @CALLBACK
    def collect(hwnd, _data):
        if win_api._window_pid(hwnd) == pid and USER.IsWindowVisible(hwnd):
            name, title = ctypes.create_unicode_buffer(200), ctypes.create_unicode_buffer(100)
            USER.GetClassNameW(hwnd, name, len(name))
            USER.GetWindowTextW(hwnd, title, len(title))
            matches.append((hwnd, name.value, title.value))
        return True

    USER.EnumWindows(collect, 0)
    return matches


def rect(hwnd):
    result = wintypes.RECT()
    check(win_api.user32.GetWindowRect(hwnd, ctypes.byref(result)), "No native window bounds")
    return result.left, result.top, result.right - result.left, result.bottom - result.top


def post(pid, hwnd, message, wp=0, lp=0):
    check(hwnd and win_api._window_pid(hwnd) == pid, "Refusing to send input to a different window")
    check(USER.PostMessageW(hwnd, message, wp, lp), "Windows rejected test input")


def click(pid, hwnd):
    _, _, width, height = rect(hwnd)
    point = width // 3 | ((height // 2) << 16)
    post(pid, hwnd, 0x201, 1, point)
    post(pid, hwnd, 0x202, 0, point)


def layer_at(pid, anchor):
    x, y = rect(anchor)[:2]
    return next((hwnd for hwnd, name, _ in windows(pid)
                 if name.startswith(f"{APP_NAME}.RasterLayer.") and rect(hwnd)[:2] == (x, y)), None)


def named(pid, title):
    return next((hwnd for hwnd, _, text in windows(pid) if text == f"{APP_NAME} {title}"), None)


def at_saved_position(hwnd, point):
    x, y, width, height = rect(hwnd)
    saved_x, saved_y = point
    expected = win_api.clamp_to_area(win_api.work_area(point=point), saved_x, saved_y, width, height, margin=4)
    return (x, y) == expected


def launch(exe, folder):
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    env = {**os.environ, "APPDATA": str(folder / "roaming"), "LOCALAPPDATA": str(folder / "local"),
           "PYINSTALLER_RESET_ENVIRONMENT": "1", "TMP": str(folder), "TEMP": str(folder), "TMPDIR": str(folder)}
    return subprocess.Popen([str(exe)], env=env, cwd=exe.parent, startupinfo=startup,
                            creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@contextmanager
def application(exe, folder, shell):
    # PyInstaller onefile uses a child process. Check the actual HWND owner's path
    # and PID, never send a close request to a window matched by its title alone.
    mutex, existing = win_api.open_instance_mutex()
    check(mutex, "Could not check single-instance ownership")
    win_api.kernel32.CloseHandle(mutex)
    check(not existing and not tray_handle(), "NotePop is already open. Close it before running the EXE check.")
    start = time.perf_counter()
    proc = launch(exe, folder)
    pid = main = 0
    try:
        icon = wait_for(tray_handle, "tray window", 30)
        pid = win_api._window_pid(icon)
        info = win_api._process_info(icon, pid, False)
        check(info and Path(info["path"]).samefile(exe) and proc.poll() is None, "Unexpected EXE owner")
        main = wait_for(lambda: named(pid, "桌面便签"), "visible application root")
        point = load_config(folder / "roaming" / "DeskHint" / "config.json")["position"]
        wait_for(lambda: at_saved_position(main, point), "saved root position")
        if shell == "native":
            wait_for(lambda: tray_registered(icon), "Explorer notification area icon")
        print(f"Ready in {time.perf_counter() - start:.2f}s, tray: {shell}, root: {rect(main)}", flush=True)
        yield pid, main, icon
    finally:
        if main and win_api._window_pid(main) == pid:
            post(pid, main, 0x10)
        check(proc.wait(timeout=15) == 0, "Non-zero exit code")
        check(not tray_handle(), "Tray window remained after exit")


def smoke(exe, shell, folder):
    win_api.enable_dpi_awareness()
    profile = folder / "roaming" / "DeskHint"
    profile.mkdir(parents=True)
    (folder / "local").mkdir()
    config = profile / "config.json"
    session = profile / "timer-session.json"

    def state(kind):
        if not session.is_file():
            return {}
        return json.loads(session.read_bytes())["clocks"].get(kind, {})

    legacy = {"version": 1, "fallback": "NotePop QA", "profiles": {}, "mode": "fixed",
              "widget": "countdown", "position": [58, 82], "timers": {"countdown_seconds": 300},
              "extension": {"name": "兼容"}}
    raw = json.dumps(legacy, ensure_ascii=False).encode("utf-8-sig")
    config.write_bytes(raw)
    with application(exe, folder, shell) as (pid, main, icon):
        layer = wait_for(lambda: layer_at(pid, main), "old file countdown")
        check(config.read_bytes() == raw and not session.exists(), "A read-only launch rewrote the profile")
        click(pid, layer)
        wait_for(lambda: state("countdown").get("running"), "start countdown")
        time.sleep(.35)
        click(pid, layer)
        wait_for(lambda: state("countdown").get("running") is False, "pause countdown")
        remaining = state("countdown")["remaining"]
        check(270 < remaining < 300, f"Unexpected remaining time: {remaining}")
        x, y, width, height = rect(layer)
        point = (x + width // 3) & 0xffff | (((y + height // 2) & 0xffff) << 16)
        for _ in range(5):
            post(pid, layer, 0x20a, 8 | (120 << 16), point)
        wait_for(lambda: load_config(config).get("widget_scale") == 1.25, "save native wheel burst")
        backups = list((profile / "backups").glob("auto-*.json"))
        check(len(backups) == 1 and backups[0].read_bytes() == raw, "Expected one exact backup")
        check(load_config(config)["extension"] == legacy["extension"], "Lost unknown preferences")
        check(launch(exe, folder).wait(timeout=30) == 0, "Second launch failed")
        check(tray_handle() == icon and win_api._window_pid(icon) == pid, "Duplicate instance")
    print("Legacy config, pause, Ctrl+wheel, backup and single-instance check passed")

    saved = load_config(config)
    saved["widget_layouts"] = {"countdown": {"visible": True}, "pomodoro": {"position": [410, 82]},
                               "text": {"position": [58, 320]}}
    saved["countdown_style"] = "compact"
    saved["text_blocks"] = {"a": {**new_text_block("独立便签"), "position": [410, 320]},
                            "b": {**new_text_block("隐藏"), "visible": False}}
    save_config(config, saved)
    unchanged = config.read_bytes()
    with application(exe, folder, shell) as (pid, main, _icon):
        p = wait_for(lambda: named(pid, "番茄钟"), "pomodoro window")
        note = wait_for(lambda: named(pid, "自定义文字"), "note window")
        extra = wait_for(lambda: named(pid, "文字块"), "extra block")
        for window, point in ((p, (410, 82)), (note, (58, 320)), (extra, (410, 320))):
            wait_for(lambda: at_saved_position(window, point), "saved component position")
        check(sum(t == f"{APP_NAME} 文字块" for _, _, t in windows(pid)) == 1, "Hidden block appeared")
        check(len({rect(w)[:2] for w in (p, main, note, extra)}) == 4, "Overlapping anchors")
        countdown = wait_for(lambda: layer_at(pid, main), "compact countdown")
        pomodoro = wait_for(lambda: layer_at(pid, p), "secondary pomodoro")
        check(state("countdown")["remaining"] == remaining, "Paused time changed on reopen")
        click(pid, countdown)
        wait_for(lambda: state("countdown").get("running"), "resume")
        click(pid, pomodoro)
        wait_for(lambda: state("pomodoro").get("running"), "start secondary clock")
        click(pid, countdown)
        wait_for(lambda: state("countdown").get("running") is False, "pause only the primary")
        check(state("pomodoro")["running"], "Pausing the countdown stopped the pomodoro")
        check(views(load_config(config))["countdown"]["widget_scale"] == 1.25, "Scale changed")
    check(not state("pomodoro")["running"] and not state("countdown")["running"], "Exit left clocks running")
    check(config.read_bytes() == unchanged, "Timer activity rewrote component preferences")
    print("Four native windows, hidden block, independent clocks, session restore and clean exit passed")


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve(strict=True)
    smoke(binary, sys.argv[2], output_folder(Path(sys.argv[3]) if len(sys.argv) > 3 else None))
