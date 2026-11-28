"""Cross-platform persistent configuration for ytdl-f."""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path
from typing import Any

DEFAULT_DOWNLOAD_DIR = Path.home() / "Downloads"


def get_config_dir() -> Path:
    """Return the OS-standard config directory for ytdl-f."""
    override = os.environ.get("YTDL_F_CONFIG_DIR", "").strip()
    if override:
        return Path(os.path.expanduser(os.path.expandvars(override))).resolve()

    if platform.system() == "Windows":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "ytdl-f"

    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(os.path.expanduser(xdg)) / "ytdl-f"
    return Path.home() / ".config" / "ytdl-f"


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def config_exists() -> bool:
    return get_config_path().is_file()


def normalize_dir_path(raw: str | Path | None) -> Path:
    """Expand ~ and environment variables and resolve to an absolute Path."""
    if raw is None or not str(raw).strip():
        return DEFAULT_DOWNLOAD_DIR.resolve()
    expanded = os.path.expanduser(os.path.expandvars(str(raw).strip()))
    path = Path(expanded)
    if not path.is_absolute():
        path = Path.home() / path
    return path.resolve()


def load_config() -> dict[str, Any]:
    """Load saved configuration, falling back to sensible defaults."""
    path = get_config_path()
    data: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            data = {}

    dl_dir = normalize_dir_path(data.get("download_dir"))
    return {
        "download_dir": str(dl_dir),
    }


def save_config(download_dir: str | Path) -> dict[str, Any]:
    """Validate, create if needed, and persist the default download folder."""
    resolved = normalize_dir_path(download_dir)
    resolved.mkdir(parents=True, exist_ok=True)
    if not resolved.is_dir():
        raise ValueError(f"Path is not a directory: {resolved}")

    cfg_path = get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"download_dir": str(resolved)}
    cfg_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def get_default_download_dir() -> Path:
    """Return the user's configured download directory (or ~/Downloads)."""
    return normalize_dir_path(load_config().get("download_dir"))
