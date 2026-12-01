"""Local configuration and application bindings; no UI dependencies."""
import json
import os
from pathlib import Path
from themes import (DEFAULT_FONT_FAMILY, DEFAULT_TEXT_EFFECT, DEFAULT_THEME,
                    normalize_font_family, normalize_text_effect)
from timers import DEFAULT_TIMER_SETTINGS

DEFAULT_TEXT = "悬停文字，点击齿轮编辑"
WIDGET_KINDS = ("countdown", "text", "pomodoro")
MIN_SCALE = .75
MAX_SCALE = 2.0
MAX_TIMER_SECONDS = 86400
MAX_FOCUS_ROUNDS = 99
# Only exact defaults shipped by earlier releases are upgraded. User-written
# notes, including punctuation and spacing, must stay untouched.
LEGACY_FALLBACKS = (
    "在设置中绑定应用，填写快捷键或任意提示。\n\n拖动顶部移动窗口 · 点击 − 收起",
    "在设置中绑定应用\n每行填写一条提示\n\n空行可分隔不同组\nCtrl + Alt + H | 显示 / 隐藏",
)
LEGACY_ANKI_TEXT = "空格    显示答案\n1 / 2 / 3 / 4    选择评分\nE    编辑当前笔记\n\n示例内容，可在设置中修改。"
ANKI_TEXT = "空格 | 显示答案\n1 / 2 / 3 / 4 | 选择评分\nE | 编辑当前笔记"


def initial_config():
    return {"version": 1, "position": None, "opacity": 1.0, "theme": DEFAULT_THEME,
            "font_family": DEFAULT_FONT_FAMILY,
            "text_effect": DEFAULT_TEXT_EFFECT,
            "text_color": None,
            "mode": "fixed", "topmost": True,
            "widget": "text", "widget_scale": 1.0, "timers": DEFAULT_TIMER_SETTINGS.copy(),
            "fallback": DEFAULT_TEXT,
            "profiles": {"anki.exe": {"name": "Anki", "text":
                ANKI_TEXT}}}


def normalize_text_color(value):
    if isinstance(value, str):
        digits = value.strip().removeprefix("#").lower()
        if len(digits) == 6 and all(digit in "0123456789abcdef" for digit in digits):
            return f"#{digits}"
    return None


def validate(data):
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("不支持的配置格式")
    if not isinstance(data.get("fallback"), str):
        raise ValueError("通用内容格式错误")
    if not isinstance(data.get("theme", DEFAULT_THEME), str):
        raise ValueError("皮肤格式错误")
    if data.get("mode", "application") not in ("fixed", "application"):
        raise ValueError("显示模式格式错误")
    if type(data.get("topmost", True)) is not bool:
        raise ValueError("置顶设置格式错误")
    if data.get("widget", "text") not in WIDGET_KINDS:
        raise ValueError("组件类型格式错误")
    scale = data.get("widget_scale", 1.0)
    if type(scale) not in (int, float) or not MIN_SCALE <= scale <= MAX_SCALE:
        raise ValueError("组件大小格式错误")
    timers = data.get("timers", {})
    if not isinstance(timers, dict) or any(
            type(timers.get(key, default)) is not int or timers.get(key, default) < 1
            for key, default in DEFAULT_TIMER_SETTINGS.items()):
        raise ValueError("计时器设置格式错误")
    durations = {**DEFAULT_TIMER_SETTINGS, **timers}
    if durations["countdown_seconds"] > MAX_TIMER_SECONDS or durations["long_break_every"] > MAX_FOCUS_ROUNDS:
        raise ValueError("计时器设置超出范围")
    for key in ("focus_seconds", "short_break_seconds", "long_break_seconds"):
        if durations[key] > MAX_TIMER_SECONDS or durations[key] % 60:
            raise ValueError("番茄钟时长须为有效的整分钟")
    profiles = data.get("profiles")
    if not isinstance(profiles, dict):
        raise ValueError("应用绑定格式错误")
    for key, value in profiles.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            raise ValueError("应用绑定格式错误")
        if not all(isinstance(value.get(k), str) for k in ("name", "text")):
            raise ValueError("应用内容格式错误")
    opacity = data.get("opacity", .94)
    if not isinstance(opacity, (int, float)) or not .55 <= opacity <= 1:
        raise ValueError("透明度格式错误")
    position = data.get("position")
    if position is not None and (not isinstance(position, list) or len(position) != 2
                                 or not all(type(v) is int for v in position)):
        raise ValueError("窗口位置格式错误")
    return data


def load_config(path):
    path = Path(path)
    if not path.exists():
        return initial_config()
    data = validate(json.loads(path.read_text(encoding="utf-8")))
    data["font_family"] = normalize_font_family(data.get("font_family"))
    data["text_effect"] = normalize_text_effect(data.get("text_effect"))
    data["text_color"] = normalize_text_color(data.get("text_color"))
    if "widget" not in data and data["fallback"] == "双击这行文字开始编辑":
        data["fallback"] = DEFAULT_TEXT
    if "mode" not in data:
        if data["fallback"] in LEGACY_FALLBACKS:
            data["fallback"] = DEFAULT_TEXT
        for profile in data["profiles"].values():
            if profile["text"] == LEGACY_ANKI_TEXT:
                profile["text"] = ANKI_TEXT
    return data


def save_config(path, data):
    validate(data)
    data = {**data, "font_family": normalize_font_family(data.get("font_family")),
            "text_effect": normalize_text_effect(data.get("text_effect")),
            "text_color": normalize_text_color(data.get("text_color"))}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def profile_key(data, process, path=""):
    profiles = data["profiles"]
    path, process = path.replace("/", "\\").casefold(), process.casefold()
    if path in profiles:
        return path
    return process if process in profiles else ""


def resolve(data, process, path=""):
    profile = data["profiles"].get(profile_key(data, process, path))
    if profile is not None:
        return profile["name"], profile["text"], True
    return "通用提示", data["fallback"], False
