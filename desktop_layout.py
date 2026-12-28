"""State transitions for desktop placements. No Tk windows or disk writes."""
from dataclasses import dataclass

from model import WIDGET_KINDS

WIDGET_NAMES = {"text": "自定义文字", "countdown": "倒计时", "pomodoro": "番茄钟"}
DEFAULT_VIEW = {"position": None, "widget_scale": 1.0, "opacity": 1.0, "topmost": True}


@dataclass(frozen=True, slots=True)
class Builtin:
    """Differentiate built-in views from arbitrary user text block IDs."""

    kind: str


def primary(config):
    return config.get("widget", "text")


def views(config):
    """Older files have just one view. Reading them must never write a migration."""
    current = primary(config)
    slots = config.get("widget_layouts", {current: {}})
    result = {key: {**DEFAULT_VIEW, "visible": True, **record} for key, record in slots.items()}
    if current in result:
        # Keep the old top-level keys authoritative for the primary view.
        result[current].update({key: config[key] for key in DEFAULT_VIEW if key in config})
    return result


def visible(config, kind):
    return views(config).get(kind, {}).get("visible", False)


def multiple(config):
    """Once the user combines built-ins, hiding one must not restore single-slot switching."""
    return config.get("multiple_widgets", False) or sum(v["visible"] for v in views(config).values()) > 1


def _write(config, slots, current):
    # Never store two copies of the same geometry. Older versions can still
    # read and move the primary view without invalidating any secondary views.
    result = {**config, "widget": current, "widget_layouts": slots}
    if len(slots) < 2:
        result.pop("multiple_widgets", None)
    elif multiple(config) or sum(record["visible"] for record in slots.values()) > 1:
        result["multiple_widgets"] = True
    if current in slots:
        record = slots[current]
        result.update({key: record[key] for key in DEFAULT_VIEW})
        slots[current] = {key: value for key, value in record.items() if key not in DEFAULT_VIEW}
    return result


def update_view(config, kind, **changes):
    slots = views(config)
    if kind not in slots:
        raise KeyError(kind)
    slots[kind].update(changes)
    return _write(config, slots, primary(config))


def add_view(config, kind, position):
    """Explicitly add to the desktop without replacing any other component."""
    if kind not in WIDGET_KINDS:
        raise ValueError("未知桌面组件")
    slots = views(config)
    if kind not in slots:
        slots[kind] = {**DEFAULT_VIEW, "visible": True, "position": list(position)}
    else:
        slots[kind]["visible"] = True
    return _write(config, slots, primary(config) if primary(config) in slots else kind)


def remove_view(config, kind):
    """Remove a placement. The user's note and timer preferences stay intact."""
    slots = views(config)
    del slots[kind]
    current = primary(config)
    if current == kind:
        current = next((key for key, item in slots.items() if item["visible"]), next(iter(slots), kind))
    return _write(config, slots, current)


def select_view(config, kind, *, origin=None, spare=None):
    """Quick-switch a single slot, or promote an already visible companion."""
    if kind not in WIDGET_KINDS:
        raise ValueError("未知桌面组件")
    current = primary(config)
    slots = views(config)
    keep_current = multiple(config)
    if current in slots and not slots[current]["position"] and origin is not None:
        slots[current]["position"] = list(origin)
    was_visible = slots.get(kind, {}).get("visible", False)
    if kind not in slots:
        # Seed a first quick switch with the user's established single-window
        # settings. Further edits always target the chosen component alone.
        slots[kind] = (dict(DEFAULT_VIEW) if keep_current else
                       {key: config.get(key, value) for key, value in DEFAULT_VIEW.items()})
        if not keep_current and slots[kind]["position"] is None and origin is not None:
            slots[kind]["position"] = list(origin)
    if keep_current and not was_visible and spare is not None:
        position = slots[kind]["position"]
        occupied = any(other.get("visible") and other.get("position") == position for other in slots.values())
        if position is None or occupied:
            slots[kind]["position"] = list(spare)
    if not keep_current and not was_visible and current in slots and current != kind:
        slots[current]["visible"] = False
    slots[kind]["visible"] = True
    return _write(config, slots, kind)
