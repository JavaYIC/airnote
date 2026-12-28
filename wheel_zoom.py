"""Coalesce read-mode zooms without modifying the committed configuration."""
from dataclasses import dataclass

from desktop_layout import Builtin, update_view, views
from model import MAX_SCALE, MIN_SCALE

SAVE_DELAY_MS = 200


def next_scale(current, remainder, delta):
    """Preserve high-resolution wheel deltas separately for each component."""
    total = remainder + delta
    steps, rest = divmod(abs(total), 120)
    direction = -1 if total < 0 else 1
    scale = max(MIN_SCALE, min(MAX_SCALE, current + direction * steps * .05))
    return (round(scale, 2) if steps else current), direction * rest


@dataclass(frozen=True, slots=True)
class Zoom:
    original: tuple[int, int] | None
    scale: float
    fitted: tuple[int, int] | None

    def apply(self, saved, updated):
        result = {**updated, "widget_scale": self.scale}
        # A newer explicit drag wins over the position fitted during zoom.
        if (self.fitted is not None and self.fitted != self.original
                and updated.get("position") == saved.get("position")):
            result["position"] = list(self.fitted)
        return result


class WheelZoom:
    """One pending write for the main overlay (None) and all independent notes."""

    def __init__(self, root, flush):
        self.root = root
        self.flush = flush
        self.job = None
        self.pending: dict[str | Builtin | None, Zoom] = {}

    def scale(self, key, saved):
        change = self.pending.get(key)
        return change.scale if change else saved

    def queue(self, key, scale, previous, fitted):
        if key in self.pending:
            previous = self.pending[key].original
        self.pending[key] = Zoom(previous, scale, fitted)
        self._cancel()
        self.job = self.root.after(SAVE_DELAY_MS, self.flush)

    def _cancel(self):
        if self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None

    def take(self):
        self._cancel()
        changes, self.pending = self.pending, {}
        return changes

    @staticmethod
    def merge(changes, saved, updated):
        if None in changes:
            updated = changes[None].apply(saved, updated)
        for key, change in changes.items():
            if isinstance(key, Builtin) and key.kind in views(updated):
                record = change.apply(views(saved)[key.kind], views(updated)[key.kind])
                updated = update_view(updated, key.kind, **record)
        if any(isinstance(key, str) for key in changes):
            blocks = updated["text_blocks"].copy()
            for key, change in changes.items():
                if isinstance(key, str) and key in blocks:
                    blocks[key] = change.apply(saved["text_blocks"][key], blocks[key])
            updated = {**updated, "text_blocks": blocks}
        return updated
