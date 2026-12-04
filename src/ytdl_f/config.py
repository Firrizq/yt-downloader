"""Cross-platform persistent configuration for ytdl-f."""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path
from typing import Any

DEFAULT_DOWNLOAD_DIR = Path.home() / "Downloads"
SUPPORTED_COOKIE_BROWSERS: tuple[str, ...] = (
    "chrome",
    "edge",
    "firefox",
    "brave",
    "safari",
    "opera",
    "vivaldi",
    "chromium",
)
_UNSET = object()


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


def normalize_cookie_browser(raw: str | None) -> str | None:
    """Validate optional browser name for yt-dlp cookies-from-browser."""
    if raw is None:
        return None
    cleaned = str(raw).strip().lower()
    if not cleaned or cleaned in ("none", "off", "false", "disabled"):
        return None
    if cleaned not in SUPPORTED_COOKIE_BROWSERS:
        allowed = ", ".join(SUPPORTED_COOKIE_BROWSERS)
        raise ValueError(f"Unsupported browser '{raw}'. Choose one of: {allowed} (or 'none').")
    return cleaned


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
    try:
        cookies_browser = normalize_cookie_browser(data.get("cookies_browser"))
    except ValueError:
        cookies_browser = None

    return {
        "download_dir": str(dl_dir),
        "cookies_browser": cookies_browser,
    }


def save_config(
    download_dir: str | Path | object = _UNSET,
    cookies_browser: str | None | object = _UNSET,
) -> dict[str, Any]:
    """Validate and persist download folder and/or cookies browser settings."""
    current = load_config()

    if download_dir is _UNSET:
        resolved = normalize_dir_path(current["download_dir"])
    else:
        resolved = normalize_dir_path(download_dir)  # type: ignore[arg-type]
        resolved.mkdir(parents=True, exist_ok=True)
        if not resolved.is_dir():
            raise ValueError(f"Path is not a directory: {resolved}")

    if cookies_browser is _UNSET:
        browser = current.get("cookies_browser")
    else:
        browser = normalize_cookie_browser(cookies_browser)  # type: ignore[arg-type]

    cfg_path = get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "download_dir": str(resolved),
        "cookies_browser": browser,
    }
    cfg_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def get_default_download_dir() -> Path:
    """Return the user's configured download directory (or ~/Downloads)."""
    return normalize_dir_path(load_config().get("download_dir"))


def get_default_cookies_browser() -> str | None:
    """Return the user's configured browser for cookies, or None."""
    return load_config().get("cookies_browser")
