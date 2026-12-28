"""Local configuration and application bindings; no UI dependencies."""
import json
import math
import ntpath
import os
import tempfile
from hashlib import sha256
from pathlib import Path

from themes import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_TEXT_EFFECT,
    DEFAULT_THEME,
    normalize_font_family,
    normalize_text_effect,
)
from timers import (
    DEFAULT_TIMER_SETTINGS,
    MAX_FOCUS_ROUNDS,
    MAX_TIMER_SECONDS,
    POMODORO_OPTIONS,
    timer_preferences,
)

DEFAULT_TEXT = "悬停文字，点击齿轮编辑"
WIDGET_KINDS = ("countdown", "text", "pomodoro")
MIN_SCALE = .75
MAX_SCALE = 2.0
# Only exact defaults shipped by earlier releases are upgraded. User-written
# notes, including punctuation and spacing, must stay untouched.
LEGACY_FALLBACKS = (
    "在设置中绑定应用，填写快捷键或任意提示。\n\n拖动顶部移动窗口 · 点击 − 收起",
    "在设置中绑定应用\n每行填写一条提示\n\n空行可分隔不同组\nCtrl + Alt + H | 显示 / 隐藏",
)
LEGACY_ANKI_TEXT = "空格    显示答案\n1 / 2 / 3 / 4    选择评分\nE    编辑当前笔记\n\n示例内容，可在设置中修改。"
ANKI_TEXT = "空格 | 显示答案\n1 / 2 / 3 / 4 | 选择评分\nE | 编辑当前笔记"


class ConfigError(ValueError):
    """A configuration problem with a message safe to show in the UI."""


class ConfigConflict(ConfigError):
    """The user or another copy of the application changed the file."""


class UnsupportedConfig(ConfigError):
    """Do not offer to roll a document from a newer version back automatically."""


def initial_config():
    return {"version": 1, "position": None, "opacity": 1.0, "theme": DEFAULT_THEME,
            "font_family": DEFAULT_FONT_FAMILY,
            "text_effect": DEFAULT_TEXT_EFFECT,
            "text_color": None,
            "mode": "fixed", "topmost": True,
            "widget": "text", "widget_scale": 1.0, "timers": timer_preferences({}),
            "fallback": DEFAULT_TEXT, "text_blocks": {},
            "profiles": {"anki.exe": {"name": "Anki", "text":
                ANKI_TEXT}}}


def new_text_block(text=DEFAULT_TEXT):
    return {"text": text, "font_family": DEFAULT_FONT_FAMILY, "text_effect": DEFAULT_TEXT_EFFECT,
            "text_color": None, "widget_scale": 1.0, "position": None, "topmost": True, "opacity": 1.0}


def normalize_text_color(value):
    if isinstance(value, str):
        digits = value.strip().removeprefix("#").lower()
        if len(digits) == 6 and all(digit in "0123456789abcdef" for digit in digits):
            return f"#{digits}"
    return None


def _valid_position(position):
    return position is None or (isinstance(position, list) and len(position) == 2
                                and all(type(value) is int and -(2**31) <= value < 2**31
                                        for value in position))


def _valid_text(value):
    # Tcl cannot represent embedded NULs reliably, and an escaped lone UTF-16
    # surrogate from JSON cannot be safely displayed or written back as UTF-8.
    if not isinstance(value, str) or "\0" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _validate_view(record, label):
    scale = record.get("widget_scale", 1.0)
    if type(scale) not in (int, float) or not MIN_SCALE <= scale <= MAX_SCALE:
        raise ConfigError(f"{label}大小格式错误")
    if not _valid_position(record.get("position")):
        raise ConfigError(f"{label}位置格式错误")
    if type(record.get("topmost", True)) is not bool:
        raise ConfigError(f"{label}置顶设置格式错误")
    if type(record.get("visible", True)) is not bool:
        raise ConfigError(f"{label}显示设置格式错误")
    opacity = record.get("opacity", 1.0)
    if type(opacity) not in (int, float) or not .55 <= opacity <= 1:
        raise ConfigError(f"{label}透明度格式错误")


def _validate_text_blocks(blocks):
    if not isinstance(blocks, dict):
        raise ConfigError("文字块列表格式错误")
    for block_id, block in blocks.items():
        if not _valid_text(block_id) or not block_id or not isinstance(block, dict):
            raise ConfigError("文字块格式错误")
        if not _valid_text(block.get("text")):
            raise ConfigError("文字块内容格式错误")
        _validate_view(block, "文字块")


def _normalize_text_blocks(blocks):
    return {
        block_id: {**new_text_block(), **block,
                   "font_family": normalize_font_family(block.get("font_family")),
                   "text_effect": normalize_text_effect(block.get("text_effect")),
                   "text_color": normalize_text_color(block.get("text_color"))}
        for block_id, block in blocks.items()
    }


def _check_json(value, field="配置"):
    """Unknown fields must also survive a strict UTF-8 JSON round trip."""
    if isinstance(value, dict):
        for key, item in value.items():
            if not _valid_text(key):
                raise ConfigError(f"{field} 中有无效字段名")
            _check_json(item, f"{field}.{key[:60]}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _check_json(item, f"{field}[{index}]")
    elif isinstance(value, str):
        if not _valid_text(value):
            raise ConfigError(f"{field} 中有无效字符")
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ConfigError(f"{field} 中的数值超出范围")
    elif value is not None and type(value) not in (bool, int):
        raise ConfigError(f"{field} 的值无法保存")


def validate(data):
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        if isinstance(data, dict) and type(data.get("version")) is int and data["version"] > 1:
            raise UnsupportedConfig("配置来自更新的版本，请使用相应版本打开")
        raise ConfigError("不支持的配置格式")
    try:
        _check_json(data)
    except RecursionError as error:
        raise ConfigError("配置嵌套层级过多") from error
    if data.get("pomodoro_mp3") is not None and not isinstance(data["pomodoro_mp3"], str):
        raise ConfigError("pomodoro_mp3 应为铃声路径")
    if not _valid_text(data.get("fallback")):
        raise ConfigError("通用内容格式错误")
    if not _valid_text(data.get("theme", DEFAULT_THEME)):
        raise ConfigError("皮肤格式错误")
    for key in ("countdown_style", "countdown_color"):
        if key in data and not _valid_text(data[key]):
            raise ConfigError("倒计时外观格式错误")
    if data.get("mode", "application") not in ("fixed", "application"):
        raise ConfigError("显示模式格式错误")
    if type(data.get("topmost", True)) is not bool:
        raise ConfigError("置顶设置格式错误")
    if data.get("widget", "text") not in WIDGET_KINDS:
        raise ConfigError("组件类型格式错误")
    scale = data.get("widget_scale", 1.0)
    if type(scale) not in (int, float) or not MIN_SCALE <= scale <= MAX_SCALE:
        raise ConfigError("组件大小格式错误")
    timers = data.get("timers", {})
    if not isinstance(timers, dict) or any(
            type(timers.get(key, default)) is not int or timers.get(key, default) < 1
            for key, default in DEFAULT_TIMER_SETTINGS.items()):
        raise ConfigError("计时器设置格式错误")
    if any(type(timers.get(key, default)) is not bool for key, default in POMODORO_OPTIONS.items()):
        raise ConfigError("番茄钟选项格式错误")
    durations = {**DEFAULT_TIMER_SETTINGS, **timers}
    if durations["countdown_seconds"] > MAX_TIMER_SECONDS or durations["long_break_every"] > MAX_FOCUS_ROUNDS:
        raise ConfigError("计时器设置超出范围")
    for key in ("focus_seconds", "short_break_seconds", "long_break_seconds"):
        if durations[key] > MAX_TIMER_SECONDS or durations[key] % 60:
            raise ConfigError("番茄钟时长须为有效的整分钟")
    profiles = data.get("profiles")
    if not isinstance(profiles, dict):
        raise ConfigError("应用绑定格式错误")
    for key, value in profiles.items():
        if not _valid_text(key) or not key.strip() or not isinstance(value, dict):
            raise ConfigError("应用绑定格式错误")
        if not all(_valid_text(value.get(k)) for k in ("name", "text")):
            raise ConfigError("应用内容格式错误")
    opacity = data.get("opacity", .94)
    if type(opacity) not in (int, float) or not .55 <= opacity <= 1:
        raise ConfigError("透明度格式错误")
    if not _valid_position(data.get("position")):
        raise ConfigError("窗口位置格式错误")
    _validate_text_blocks(data.get("text_blocks", {}))
    if type(data.get("multiple_widgets", False)) is not bool:
        raise ConfigError("多组件显示设置格式错误")
    layouts = data.get("widget_layouts", {})
    if not isinstance(layouts, dict):
        raise ConfigError("桌面组件列表格式错误")
    for kind, record in layouts.items():
        if kind not in WIDGET_KINDS or not isinstance(record, dict):
            raise ConfigError("无法识别的桌面组件")
        _validate_view(record, "桌面组件")
    return data


def _unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ConfigError("配置中存在重复字段，请保留一份后重试")
        fields[key] = value
    return fields


def _read_bytes(path):
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None


def _revision(raw):
    return None if raw is None else sha256(raw).digest()


def read_config(path):
    """Read the bytes and their revision together, before any legacy migration."""
    raw = _read_bytes(path)
    if raw is None:
        return initial_config(), None
    return decode_config(raw), _revision(raw)


def decode_config(raw):
    try:
        data = validate(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_fields))
    except UnicodeDecodeError as error:
        raise ConfigError("配置文件需要使用 UTF-8 编码") from error
    except json.JSONDecodeError as error:
        raise ConfigError(f"配置格式错误，请检查第 {error.lineno} 行第 {error.colno} 列") from error
    except RecursionError as error:
        raise ConfigError("配置嵌套层级过多") from error
    except ConfigError:
        raise
    except ValueError as error:
        raise ConfigError("配置包含无法读取的数值") from error
    data["font_family"] = normalize_font_family(data.get("font_family"))
    data["text_effect"] = normalize_text_effect(data.get("text_effect"))
    data["text_color"] = normalize_text_color(data.get("text_color"))
    data["text_blocks"] = _normalize_text_blocks(data.get("text_blocks", {}))
    if "widget" not in data and data["fallback"] == "双击这行文字开始编辑":
        data["fallback"] = DEFAULT_TEXT
    if "mode" not in data:
        if data["fallback"] in LEGACY_FALLBACKS:
            data["fallback"] = DEFAULT_TEXT
        for profile in data["profiles"].values():
            if profile["text"] == LEGACY_ANKI_TEXT:
                profile["text"] = ANKI_TEXT
    return data


def load_config(path):
    return read_config(path)[0]


def encode_config(data):
    validate(data)
    data = {**data, "font_family": normalize_font_family(data.get("font_family")),
            "text_effect": normalize_text_effect(data.get("text_effect")),
            "text_color": normalize_text_color(data.get("text_color")),
            "text_blocks": _normalize_text_blocks(data.get("text_blocks", {}))}
    try:
        return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError) as error:
        raise ConfigError("配置内容超出可保存范围") from error


def save_config(path, data, *, expected_revision=..., before_replace=None):
    """Verify the revision before taking a backup, and again before publishing."""
    raw = encode_config(data)
    revision = _revision(raw)
    if expected_revision is not ...:
        previous = _read_bytes(path)
        if _revision(previous) != expected_revision:
            raise ConfigConflict("配置文件已在其他地方更改。原文件未覆盖。")
        if expected_revision == revision:
            return revision
        if previous is not None and before_replace:
            before_replace(path, previous)
    atomic_write(path, raw, expected_revision=expected_revision)
    return revision


def atomic_write(path, raw, *, expected_revision=...):
    """Replace a complete, flushed document. Never truncate the current file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp",
                                         delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if expected_revision is not ... and _revision(_read_bytes(path)) != expected_revision:
            raise ConfigConflict("配置文件已在其他地方更改。原文件未覆盖。")
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def binding_key(raw):
    """Accept a process name or a full Windows path. Never run or open it."""
    value = raw.strip().replace("/", "\\")
    if len(value) > 1 and value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    drive, tail = ntpath.splitdrive(value)
    name = ntpath.basename(tail)
    if drive.startswith("\\\\"):
        # Require both a server and a share, excluding device paths.
        parts = drive[2:].split("\\")
        valid_drive = len(parts) == 2 and all(p.strip() not in ("", ".", "..") and ":" not in p for p in parts)
    else:
        valid_drive = not drive or (len(drive) == 2 and drive[1] == ":" and drive[0].isascii()
                                    and drive[0].isalpha())
    if (not name.casefold().endswith(".exe") or not name[:-4].strip() or not valid_drive
            or any(ord(c) < 32 or c in '*?"<>|' for c in value) or ":" in tail
            or (drive and not tail.startswith("\\"))
            or (not drive and "\\" in tail)):
        raise ValueError("请填写程序名或完整路径，例如 anki.exe")
    return ntpath.normpath(value).casefold()


def profile_key(data, process, path=""):
    profiles = data["profiles"]
    for candidate in (path, process):
        if not candidate:
            continue
        candidate = candidate.replace("/", "\\").casefold()
        if candidate in profiles:
            return candidate
        # Keep the original key in older or manually edited documents.
        for stored in profiles:
            if stored.replace("/", "\\").casefold() == candidate:
                return stored
    return ""


def resolve(data, process, path=""):
    profile = data["profiles"].get(profile_key(data, process, path))
    if profile is not None:
        return profile["name"], profile["text"], True
    return "通用提示", data["fallback"], False
