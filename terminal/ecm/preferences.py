"""Per-user interface language; no machine-wide terminal settings."""
import json
from pathlib import Path
from .common import atomic_json

DEFAULT_LANGUAGE = "en"


def preference_path():
    return Path.home() / ".config/transcend-ecm/preferences.json"


def load_language(path=None):
    try:
        target = Path(path) if path else preference_path()
        if target.is_symlink() or target.stat().st_size > 4096:
            return DEFAULT_LANGUAGE
        value = json.loads(target.read_text(encoding="utf-8")).get("language")
        return value if value in ("zh-TW", "en") else DEFAULT_LANGUAGE
    except (OSError, ValueError, AttributeError):
        return DEFAULT_LANGUAGE


def save_language(language, path=None):
    if language not in ("zh-TW", "en"):
        raise ValueError("Unsupported interface language")
    target = Path(path) if path else preference_path()
    if any(p.is_symlink() for p in (target, *target.parents)):
        raise ValueError("Preferences path cannot contain symlinks")
    atomic_json(target, {"language": language})
