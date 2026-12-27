"""Local history for successfully read notes, pending edits and damaged originals."""
import re
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from model import (
    ConfigError,
    UnsupportedConfig,
    atomic_write,
    decode_config,
    encode_config,
    read_config,
)

HISTORY_LIMIT = 5
_AUTOMATIC = re.compile(r"auto-\d{8}-\d{12}-([0-9a-f]{16})\.json")


def history_dir(path):
    return Path(path).parent / "backups"


def _history(path):
    folder = history_dir(path)
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if _AUTOMATIC.fullmatch(p.name) and p.is_file()
                   and not p.is_symlink()), reverse=True)


def _snapshot(path, kind, raw):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S%f")
    digest = sha256(raw).hexdigest()[:16]
    extension = "bin" if kind == "damaged" else "json"
    dest = history_dir(path) / f"{kind}-{stamp}-{digest}.{extension}"
    atomic_write(dest, raw, expected_revision=None)
    return dest


def _verified(path):
    raw = path.read_bytes()
    expected = _AUTOMATIC.fullmatch(path.name)
    if expected is None or sha256(raw).hexdigest()[:16] != expected.group(1):
        raise ConfigError("备份校验不一致")
    return raw


def save_previous(path, raw):
    """Called only after the on-disk bytes match the last validated revision."""
    previous = _history(path)
    if previous and previous[0].name.endswith(f"-{sha256(raw).hexdigest()[:16]}.json"):
        try:
            if _verified(previous[0]) == raw:
                return
        except (ConfigError, OSError):
            pass
    _snapshot(path, "auto", raw)
    # Never remove a user-edited backup, a conflict draft or a damaged original.
    for obsolete in previous[HISTORY_LIMIT - 1:]:
        try:
            _verified(obsolete)
            obsolete.unlink()
        except (ConfigError, OSError):
            continue


def save_conflict(path, draft):
    raw = encode_config(draft)
    folder = history_dir(path)
    digest = sha256(raw).hexdigest()[:16]
    for candidate in folder.glob(f"draft-*-{digest}.json"):
        if not candidate.is_symlink() and candidate.read_bytes() == raw:
            return candidate
    return _snapshot(path, "draft", raw)


def read_or_recover(path, confirm):
    """Offer the newest intact automatic backup only for a damaged document."""
    try:
        return read_config(path)
    except UnsupportedConfig:
        raise
    except ConfigError as error:
        original = Path(path).read_bytes()
        try:
            decode_config(original)
        except UnsupportedConfig:
            raise
        except ConfigError:
            pass
        else:
            return read_config(path)  # Corrected by another writer while opening.
        for candidate in _history(path):
            try:
                raw = _verified(candidate)
                data = decode_config(raw)
            except (OSError, ConfigError):
                continue
            if not confirm(error, candidate):
                return None
            _snapshot(path, "damaged", original)
            atomic_write(path, raw, expected_revision=sha256(original).digest())
            return data, sha256(raw).digest()
        raise
