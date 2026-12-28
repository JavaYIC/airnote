"""One presentation path for the primary and companion desktop views."""
from typing import NamedTuple

import win_api
from book_clock import clock_palette
from model import resolve
from timers import format_time

TIMER_WIDTH = 248
PHASE_NAMES = {"countdown": "倒计时", "focus": "专注", "short_break": "短休", "long_break": "长休"}


class ClockFace(NamedTuple):
    title: str
    value: str
    hint: str
    style: str
    paused: bool
    palette: object
    phase: str


def clock_face(app, kind):
    timer = app.timers[kind]
    name = PHASE_NAMES[timer.phase]
    paused = timer.started and not timer.running
    remaining = timer.seconds_left
    text = format_time(remaining)
    hint = "点击暂停" if timer.running else "点击开始"
    if kind == "countdown":
        if remaining == 0:
            hint = "已结束 · 点击重新开始"
        elif paused:
            hint = "已暂停 · 点击继续"
        style = "compact" if app.config.get("countdown_style") == "compact" else "classic"
        return ClockFace(name, text, hint, style, paused, clock_palette(app.config.get("countdown_color")), timer.phase)

    if timer.phase == "short_break" and not timer.long_break_enabled:
        name = "休息"
    if paused:
        hint = "点击继续"
    if timer.started or timer.completed_focus:
        number = timer.completed_focus + int(timer.phase == "focus")
        hint = f"第 {number} 轮 · {hint}"
    else:
        hint = "点击开始 · 齿轮设置"
    if app.pomodoro_style == "mountain":
        hint = f"{name} · {hint}"
    if app.alarms.active:
        hint = "点击停止铃声"
    return ClockFace("番茄钟 · " + name, text, hint, app.pomodoro_style, paused,
                     clock_palette(app.pomodoro_color), timer.phase)


def refresh_view(app, view, *, force=False, resize=True):
    """Reuse the same timer snapshots, text binding and render cache on every HWND."""
    kind = view.widget
    fixed = app.mode == "fixed"
    rendered: tuple
    face = clock_face(app, kind) if kind in app.timers else None
    if face:
        name, text = face.title, face.value
        rendered = (kind, face, view.content.light_backdrop)
    else:
        current = app.current or {}
        name, text, bound = (("桌面便签", app.config["fallback"], False) if fixed else
                             resolve(app.config, current.get("process", ""), current.get("path", "")))
        rendered = (kind, app.mode, name, text, bound)
    if not force and rendered == view.last_render:
        return False
    view.name, view.display_text = name, text
    previous_width = view.content.fitted_width
    view.content.set_view(view.width, view.max_content)
    height = view.content.render_timer(*face) if face else view.content.render(text, plain=fixed)
    if (view.last_render is None or force or height != view.content_height
            or view.content.fitted_width != previous_width):
        view.content_height = height
        if resize:
            view.resize_overlay()
    view.last_render = rendered
    return True


def maintain_clock(app, view, now, sample_background):
    if view.widget not in app.timers or not view.content.winfo_ismapped():
        return
    canvas = view.content
    surface = canvas.raster
    if view.topmost and app.menu is None and not canvas.dragging_gear:
        layer = surface.layer.hwnd if surface.layer.visible else None
        win_api.ensure_timer_topmost(view.root, layer, surface.hit_width)
    if (view.widget == "countdown" and now >= view.next_background_check
            and not clock_palette(app.config.get("countdown_color"))):
        view.next_background_check = now + 1
        canvas.light_backdrop = sample_background(canvas.winfo_rootx(), canvas.winfo_rooty(),
                                                 surface.hit_width, canvas.light_backdrop)
