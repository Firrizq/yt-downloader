# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "fastapi>=0.115.0",
#   "uvicorn>=0.32.0",
#   "yt-dlp>=2025.1.0",
# ]
# ///
"""
Local YouTube Video & Audio Downloader — Single-File FastAPI Backend

Run with:
    python server.py
or (with uv):
    uv run server.py

Binds exclusively to 127.0.0.1 (localhost) for local-only usage.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import mimetypes
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

try:
    import yt_dlp
except ImportError:  # pragma: no cover - surfaced via /api/health
    yt_dlp = None  # type: ignore[assignment]


APP_DIR = Path(__file__).resolve().parent
INDEX_HTML_PATH = APP_DIR / "index.html"
DEFAULT_SAVE_DIR = Path.home() / "Downloads"
HOST = os.environ.get("YTDL_HOST", "127.0.0.1")
PORT = int(os.environ.get("YTDL_PORT", "8000"))

# Standard video quality presets shown in the UI (highest -> lowest)
VIDEO_TIERS: list[tuple[int, str, str]] = [
    (2160, "2160p (4K)", "4K UHD"),
    (1440, "1440p (2K)", "2K QHD"),
    (1080, "1080p (Full HD)", "Full HD"),
    (720, "720p (HD)", "HD"),
    (480, "480p", "SD"),
    (360, "360p", "SD"),
]

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

# In-memory registry of downloaded files & allowed directories for this session
DOWNLOADED_FILES: dict[str, Path] = {}
ALLOWED_SAVE_DIRS: set[Path] = {DEFAULT_SAVE_DIR.resolve()}
_VERSION_CACHE: dict[str, str | None] = {}

app = FastAPI(
    title="Local YouTube Downloader",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
)


# ---------------------------------------------------------------------------
# Utility Helpers
# ---------------------------------------------------------------------------


def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text or "").strip()


def clean_ytdlp_error(exc: Exception | str) -> str:
    """Turn raw yt-dlp exception messages into clear, user-friendly messages."""
    raw = strip_ansi(str(exc))
    raw = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*[^:]+:\s*)?", "", raw, flags=re.IGNORECASE)
    lower = raw.lower()

    if "private video" in lower:
        return "This video is private and cannot be downloaded without authentication."
    if "video unavailable" in lower or "this video is not available" in lower:
        return "This video is unavailable, deleted, or restricted in your region."
    if "sign in to confirm your age" in lower or "age-restricted" in lower:
        return "This video is age-restricted on YouTube and requires account verification."
    if "members-only" in lower or "join this channel" in lower:
        return "This video is restricted to channel members only."
    if "is live" in lower or "live event will begin" in lower or "premieres in" in lower:
        return "Live streams and upcoming premieres cannot be downloaded until they finish."
    if "ffmpeg is not installed" in lower or "ffprobe and ffmpeg not found" in lower or "ffmpeg not found" in lower:
        return (
            "FFmpeg is required for merging high-resolution MP4 streams or extracting audio. "
            "Install FFmpeg using the command in the banner above and restart."
        )
    if "requested format is not available" in lower:
        if not shutil.which("ffmpeg"):
            return (
                "The requested quality requires FFmpeg to merge separate video and audio streams. "
                "Install FFmpeg using the command in the banner above and click Re-check."
            )
        return "The requested format is not available for this video. Try selecting another quality preset."
    if "unable to extract" in lower or "n challenge" in lower or "signature" in lower:
        return (
            f"YouTube signature/extraction error: {raw}. "
            "Make sure yt-dlp is up to date and Deno or Node.js is installed."
        )
    if "unsupported url" in lower:
        return "This URL is not supported. Please paste a valid YouTube or supported media link."
    if "timed out" in lower or "getaddrinfo failed" in lower or "name or service not known" in lower:
        return "Network error while contacting YouTube. Check your internet connection and try again."
    return raw or "An unexpected error occurred while processing the video."


def format_duration(seconds: int | float | None) -> str:
    """Format duration strictly as HH:MM:SS."""
    if seconds is None or seconds < 0:
        return "00:00:00"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_eta(seconds: int | float | None) -> str:
    """Format ETA as MM:SS (or HH:MM:SS if >= 1 hour)."""
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_speed(bytes_per_sec: float | None) -> str:
    if not bytes_per_sec or bytes_per_sec <= 0:
        return ""
    units = ["B/s", "KiB/s", "MiB/s", "GiB/s"]
    value = float(bytes_per_sec)
    unit_idx = 0
    while value >= 1024.0 and unit_idx < len(units) - 1:
        value /= 1024.0
        unit_idx += 1
    if unit_idx == 0:
        return f"{int(value)} {units[unit_idx]}"
    return f"{value:.1f} {units[unit_idx]}"


def format_bytes(num_bytes: int | float | None) -> str:
    if not num_bytes or num_bytes <= 0:
        return "Unknown size"
    mb = float(num_bytes) / (1024.0 * 1024.0)
    if mb >= 1024.0:
        return f"{mb / 1024.0:.2f} GB"
    if mb >= 100.0:
        return f"{mb:.0f} MB"
    return f"{mb:.1f} MB"


def sanitize_filename(name: str, max_length: int = 120) -> str:
    """Cross-platform filename sanitizer safe for Windows, macOS, and Linux."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", name or "")
    cleaned = re.sub(r'[<>:"/\\|?*]', " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")

    if not cleaned:
        cleaned = "youtube_download"

    stem_upper = cleaned.split(".")[0].upper()
    if stem_upper in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"

    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .")
    return cleaned or "youtube_download"


def validate_media_url(url: str) -> str:
    """Validate that the supplied string is a safe public http(s) URL."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Please enter a YouTube or media URL.")
    if len(cleaned) > 2048:
        raise HTTPException(status_code=400, detail="URL is too long.")

    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(
            status_code=400,
            detail="URL must start with http:// or https://",
        )
    hostname = (parsed.hostname or "").lower()
    if not hostname or "." not in hostname:
        raise HTTPException(
            status_code=400,
            detail="Please enter a valid web URL (e.g. https://www.youtube.com/watch?v=...).",
        )

    # Prevent local / SSRF targets
    if hostname in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or hostname.endswith(".local"):
        raise HTTPException(status_code=400, detail="Local or internal network URLs are not allowed.")
    try:
        ip = ipaddress.ip_address(hostname)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HTTPException(status_code=400, detail="Private or internal IP addresses are not allowed.")
    except ValueError:
        pass

    return cleaned


def resolve_save_dir(save_dir: str | None) -> Path:
    """Resolve and validate the target save directory, creating it if needed."""
    raw = (save_dir or "").strip()
    if not raw:
        target = DEFAULT_SAVE_DIR
    else:
        expanded = os.path.expanduser(os.path.expandvars(raw))
        target = Path(expanded)
        if not target.is_absolute():
            target = Path.home() / target

    resolved = target.resolve()
    try:
        resolved.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"Cannot create or access folder '{resolved}': {exc}") from exc

    if not resolved.is_dir():
        raise ValueError(f"Save path is not a directory: '{resolved}'")

    ALLOWED_SAVE_DIRS.add(resolved)
    return resolved


def _probe_command_version(binary_path: str, args: list[str]) -> str | None:
    cache_key = f"{binary_path}:{' '.join(args)}"
    if cache_key in _VERSION_CACHE:
        return _VERSION_CACHE[cache_key]
    try:
        proc = subprocess.run(
            [binary_path, *args],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        output = (proc.stdout or proc.stderr or "").strip()
        first_line = output.splitlines()[0].strip() if output else None
        _VERSION_CACHE[cache_key] = first_line
        return first_line
    except Exception:
        return None


def refresh_windows_path() -> None:
    """Merge live User & Machine PATH from the Windows Registry into os.environ['PATH'].

    Terminals spawned from long-lived IDEs (like VS Code) keep a stale PATH snapshot
    after `winget install`; refreshing from the registry lets newly installed tools
    (ffmpeg, deno, yt-dlp) work immediately without restarting the IDE.
    """
    if platform.system() != "Windows":
        return
    try:
        import winreg
    except ImportError:
        return

    current_entries = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    seen = {os.path.normcase(os.path.normpath(p)) for p in current_entries}
    additions: list[str] = []

    reg_targets = [
        (winreg.HKEY_CURRENT_USER, r"Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ]
    for root_key, subkey in reg_targets:
        try:
            with winreg.OpenKey(root_key, subkey) as key:
                raw_path, _ = winreg.QueryValueEx(key, "Path")
        except OSError:
            continue
        for entry in str(raw_path).split(os.pathsep):
            expanded = os.path.expandvars(entry.strip())
            if not expanded:
                continue
            norm = os.path.normcase(os.path.normpath(expanded))
            if norm not in seen and os.path.isdir(expanded):
                seen.add(norm)
                additions.append(expanded)

    if additions:
        os.environ["PATH"] = os.pathsep.join([*current_entries, *additions])


def detect_dependencies() -> dict[str, Any]:
    """Check yt-dlp, ffmpeg, and JS runtime (deno / node) availability."""
    refresh_windows_path()
    yt_dlp_bin = shutil.which("yt-dlp")
    yt_dlp_py_version = getattr(getattr(yt_dlp, "version", None), "__version__", None) if yt_dlp else None
    yt_dlp_bin_version = _probe_command_version(yt_dlp_bin, ["--version"]) if yt_dlp_bin else None
    yt_dlp_installed = bool(yt_dlp_py_version or yt_dlp_bin)

    ffmpeg_bin = shutil.which("ffmpeg")
    ffmpeg_raw = _probe_command_version(ffmpeg_bin, ["-version"]) if ffmpeg_bin else None
    ffmpeg_version: str | None = None
    if ffmpeg_raw:
        m = re.search(r"ffmpeg version\s+([^\s]+)", ffmpeg_raw, re.IGNORECASE)
        ffmpeg_version = m.group(1) if m else ffmpeg_raw[:48]

    deno_bin = shutil.which("deno")
    deno_raw = _probe_command_version(deno_bin, ["--version"]) if deno_bin else None
    deno_version = deno_raw.replace("deno ", "").strip() if deno_raw else None

    node_bin = shutil.which("node")
    node_version = _probe_command_version(node_bin, ["--version"]) if node_bin else None

    active_js_runtime = "deno" if deno_bin else ("node" if node_bin else None)
    js_installed = active_js_runtime is not None

    missing: list[str] = []
    warnings: list[str] = []

    if not yt_dlp_installed:
        missing.append("yt-dlp")
        warnings.append("yt-dlp is not installed. Metadata extraction and downloads cannot run.")
    if not ffmpeg_bin:
        missing.append("ffmpeg")
        warnings.append(
            "FFmpeg is not in PATH. 1080p/2K/4K MP4 merging, MP3 conversion, and thumbnail embedding require FFmpeg."
        )
    if not js_installed:
        missing.append("deno / node")
        warnings.append(
            "No JavaScript runtime (Deno or Node.js) was found in PATH. Modern YouTube EJS signature challenges may fail."
        )

    sys_platform = platform.system()
    install_commands = {
        "macos": "brew install yt-dlp ffmpeg deno",
        "windows": "winget install yt-dlp ffmpeg DenoLand.Deno",
        "linux": "sudo apt install -y ffmpeg && pip install -U yt-dlp && curl -fsSL https://deno.land/install.sh | sh",
    }
    if sys_platform == "Darwin":
        recommended = install_commands["macos"]
    elif sys_platform == "Windows":
        recommended = install_commands["windows"]
    else:
        recommended = install_commands["linux"]

    if not yt_dlp_installed:
        status = "error"
    elif missing:
        status = "degraded"
    else:
        status = "ready"

    return {
        "status": status,
        "ready": yt_dlp_installed,
        "all_ok": len(missing) == 0,
        "platform": sys_platform,
        "default_save_dir": str(DEFAULT_SAVE_DIR),
        "dependencies": {
            "yt_dlp": {
                "installed": yt_dlp_installed,
                "version": yt_dlp_py_version or yt_dlp_bin_version,
                "path": yt_dlp_bin,
                "python_api": yt_dlp_py_version is not None,
            },
            "ffmpeg": {
                "installed": bool(ffmpeg_bin),
                "version": ffmpeg_version,
                "path": ffmpeg_bin,
            },
            "js_runtime": {
                "installed": js_installed,
                "active": active_js_runtime,
                "deno": {
                    "installed": bool(deno_bin),
                    "version": deno_version,
                    "path": deno_bin,
                },
                "node": {
                    "installed": bool(node_bin),
                    "version": node_version,
                    "path": node_bin,
                },
            },
        },
        "missing": missing,
        "warnings": warnings,
        "install_commands": {
            **install_commands,
            "recommended": recommended,
        },
    }


def build_js_runtimes_option() -> dict[str, dict[str, str | None]]:
    """Build yt-dlp's js_runtimes config so both Deno and Node.js work cleanly."""
    runtimes: dict[str, dict[str, str | None]] = {}
    deno_path = shutil.which("deno")
    node_path = shutil.which("node")
    if deno_path:
        runtimes["deno"] = {"path": deno_path}
    if node_path:
        runtimes["node"] = {"path": node_path}
    return runtimes


def base_ydl_opts() -> dict[str, Any]:
    refresh_windows_path()
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "nocheckcertificate": False,
        "socket_timeout": 20,
        "retries": 3,
        "fragment_retries": 3,
        "windowsfilenames": True,
    }
    js_runtimes = build_js_runtimes_option()
    if js_runtimes:
        opts["js_runtimes"] = js_runtimes
        opts["remote_components"] = ["ejs:github"]
    ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path:
        opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)
    return opts


# ---------------------------------------------------------------------------
# Metadata & Format Inspection Logic
# ---------------------------------------------------------------------------


def _estimate_format_bytes(fmt: dict[str, Any], duration: float) -> int | None:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    if size and size > 0:
        return int(size)
    bitrate_kbps = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr")
    if bitrate_kbps and duration > 0:
        return int((float(bitrate_kbps) * 1000.0 / 8.0) * duration)
    return None


def _codec_label(vcodec: str | None) -> str:
    vc = (vcodec or "").lower()
    if vc.startswith("avc") or "h264" in vc:
        return "H.264"
    if vc.startswith("av01"):
        return "AV1"
    if vc.startswith("vp9") or vc.startswith("vp09"):
        return "VP9"
    if vc.startswith("hev") or vc.startswith("hvc"):
        return "HEVC"
    return "MP4"


def _classify_video_tier(width: int | None, height: int | None) -> int | None:
    """Map actual video dimensions (including 21:9 cinema & 9:16 Shorts) to standard tiers."""
    if not height or height <= 0:
        return None
    w = width or 0
    # For vertical videos (Shorts), width is the standard resolution tier (e.g. 1080x1920 -> 1080p)
    # For ultrawide cinema (e.g. 3840x1600), estimate equivalent 16:9 height
    if w > 0 and height > w:
        effective = w
    elif w > 0 and w / height > 1.9:
        effective = max(height, round(w * 9 / 16))
    else:
        effective = height

    # Map into standard tier buckets with generous tolerance for slight aspect variations
    ranges: list[tuple[int, int, int]] = [
        (2160, 1800, 2600),
        (1440, 1250, 1799),
        (1080, 900, 1249),
        (720, 600, 899),
        (480, 420, 599),
        (360, 300, 419),
    ]
    for tier, lo, hi in ranges:
        if lo <= effective <= hi:
            return tier
    return None


def build_quality_presets(info: dict[str, Any], ffmpeg_installed: bool) -> dict[str, list[dict[str, Any]]]:
    formats = info.get("formats") or []
    duration = float(info.get("duration") or 0)

    # Identify best audio-only stream (prefer M4A/AAC for MP4 compatibility)
    audio_only = [
        f
        for f in formats
        if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")
    ]
    m4a_audio = [f for f in audio_only if (f.get("ext") or "").lower() == "m4a"]

    def audio_sort_key(f: dict[str, Any]) -> tuple[float, float]:
        return (float(f.get("abr") or f.get("tbr") or 0), float(f.get("filesize") or f.get("filesize_approx") or 0))

    best_m4a = max(m4a_audio, key=audio_sort_key, default=None)
    best_any_audio = max(audio_only, key=audio_sort_key, default=None)
    ref_audio = best_m4a or best_any_audio
    ref_audio_bytes = _estimate_format_bytes(ref_audio, duration) if ref_audio else (
        int((128_000 / 8) * duration) if duration > 0 else 0
    )

    # Group video candidates by tier
    tier_candidates: dict[int, list[dict[str, Any]]] = {}
    for fmt in formats:
        vcodec = fmt.get("vcodec")
        if vcodec in (None, "none"):
            continue
        # Skip storyboard/mhtml image strips
        if (fmt.get("ext") or "").lower() in ("mhtml", "jpg", "jpeg", "webp"):
            continue
        tier = _classify_video_tier(fmt.get("width"), fmt.get("height"))
        if tier is None:
            continue
        tier_candidates.setdefault(tier, []).append(fmt)

    video_presets: list[dict[str, Any]] = []
    for tier, label, badge in VIDEO_TIERS:
        candidates = tier_candidates.get(tier)
        if not candidates:
            continue

        # Prefer H.264 (avc1) for widest MP4 compatibility, then mp4 container, then highest fps/bitrate
        def video_rank(f: dict[str, Any]) -> tuple[int, int, float, float]:
            vc = (f.get("vcodec") or "").lower()
            is_h264 = 1 if (vc.startswith("avc") or "h264" in vc) else 0
            is_mp4 = 1 if (f.get("ext") or "").lower() == "mp4" else 0
            fps = float(f.get("fps") or 0)
            tbr = float(f.get("vbr") or f.get("tbr") or 0)
            return (is_h264, is_mp4, fps, tbr)

        chosen = max(candidates, key=video_rank)
        has_audio = chosen.get("acodec") not in (None, "none")
        vid_bytes = _estimate_format_bytes(chosen, duration)
        if vid_bytes is not None:
            total_bytes = vid_bytes if has_audio else (vid_bytes + (ref_audio_bytes or 0))
        else:
            total_bytes = None

        fps_val = chosen.get("fps")
        fps_int = int(round(fps_val)) if fps_val and fps_val >= 48 else None
        codec_str = _codec_label(chosen.get("vcodec"))
        needs_ffmpeg = not has_audio

        video_presets.append(
            {
                "id": str(tier),
                "resolution": str(tier),
                "height": int(chosen.get("height") or tier),
                "label": label,
                "badge": badge,
                "container": "MP4",
                "codec": f"{codec_str} + AAC",
                "fps": fps_int,
                "estimated_bytes": total_bytes,
                "estimated_mb": round(total_bytes / (1024 * 1024), 1) if total_bytes else None,
                "estimated_size": f"~{format_bytes(total_bytes)}" if total_bytes else "Size varies",
                "requires_ffmpeg": needs_ffmpeg,
                "ffmpeg_ready": ffmpeg_installed or not needs_ffmpeg,
            }
        )

    # Fallback if video has only non-standard resolutions (e.g. 240p or unusual clip)
    if not video_presets:
        video_presets.append(
            {
                "id": "best",
                "resolution": "best",
                "height": info.get("height") or 0,
                "label": "Best Available",
                "badge": "AUTO",
                "container": "MP4",
                "codec": "Best Video + Audio",
                "fps": None,
                "estimated_bytes": None,
                "estimated_mb": None,
                "estimated_size": "Size varies",
                "requires_ffmpeg": True,
                "ffmpeg_ready": ffmpeg_installed,
            }
        )

    # Audio-only presets
    mp3_bytes = int((320_000 / 8) * duration) if duration > 0 else None
    m4a_source = best_m4a or best_any_audio
    m4a_bytes = _estimate_format_bytes(m4a_source, duration) if m4a_source else (
        int((128_000 / 8) * duration) if duration > 0 else None
    )
    m4a_abr = int(round(float(m4a_source.get("abr") or 0))) if m4a_source and m4a_source.get("abr") else None

    audio_presets = [
        {
            "id": "mp3",
            "resolution": "mp3",
            "label": "MP3 (320kbps)",
            "badge": "HQ MP3",
            "container": "MP3",
            "codec": "320 kbps · Cover Art + Tags",
            "estimated_bytes": mp3_bytes,
            "estimated_mb": round(mp3_bytes / (1024 * 1024), 1) if mp3_bytes else None,
            "estimated_size": f"~{format_bytes(mp3_bytes)}" if mp3_bytes else "Size varies",
            "requires_ffmpeg": True,
            "ffmpeg_ready": ffmpeg_installed,
        },
        {
            "id": "m4a",
            "resolution": "m4a",
            "label": "M4A (Best Original Audio)",
            "badge": "ORIGINAL",
            "container": "M4A",
            "codec": f"AAC {m4a_abr} kbps · Native Stream" if m4a_abr else "Best Original AAC · Cover Art",
            "estimated_bytes": m4a_bytes,
            "estimated_mb": round(m4a_bytes / (1024 * 1024), 1) if m4a_bytes else None,
            "estimated_size": f"~{format_bytes(m4a_bytes)}" if m4a_bytes else "Size varies",
            "requires_ffmpeg": True,
            "ffmpeg_ready": ffmpeg_installed,
        },
    ]

    return {"video": video_presets, "audio": audio_presets}


def _pick_best_thumbnail(info: dict[str, Any]) -> str | None:
    thumb = info.get("thumbnail")
    if thumb and isinstance(thumb, str):
        return thumb
    thumbs = info.get("thumbnails") or []
    if thumbs:
        best = max(
            thumbs,
            key=lambda t: (int(t.get("preference") or 0), int(t.get("width") or 0)),
        )
        return best.get("url")
    return None


def _extract_info_sync(url: str) -> dict[str, Any]:
    if yt_dlp is None:
        raise RuntimeError("yt-dlp Python package is not installed.")
    opts = base_ydl_opts()
    opts["skip_download"] = True
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not info:
            raise RuntimeError("Could not retrieve video metadata.")
        if info.get("_type") == "playlist":
            entries = [e for e in (info.get("entries") or []) if e]
            if not entries:
                raise RuntimeError("This playlist contains no downloadable videos.")
            # If user pasted a bare playlist URL, inform cleanly or extract first entry
            raise RuntimeError(
                "Playlist URLs are not supported in bulk mode. Please paste an individual video URL."
            )
        return info


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------


class InfoRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)


class OpenFolderRequest(BaseModel):
    filepath: str | None = None
    filename: str | None = None
    save_dir: str | None = None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
async def serve_index() -> HTMLResponse:
    if not INDEX_HTML_PATH.exists():
        raise HTTPException(status_code=500, detail="index.html not found next to server.py.")
    return HTMLResponse(content=INDEX_HTML_PATH.read_text(encoding="utf-8"))


@app.get("/api/health")
async def api_health(refresh: bool = Query(default=False)) -> dict[str, Any]:
    if refresh:
        _VERSION_CACHE.clear()
    return await asyncio.to_thread(detect_dependencies)


@app.post("/api/info")
async def api_info(payload: InfoRequest) -> dict[str, Any]:
    url = validate_media_url(payload.url)
    if yt_dlp is None:
        raise HTTPException(
            status_code=503,
            detail="yt-dlp is not installed. Run `pip install yt-dlp` and restart the server.",
        )

    try:
        info = await asyncio.to_thread(_extract_info_sync, url)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=clean_ytdlp_error(exc)) from exc

    if info.get("is_live"):
        raise HTTPException(
            status_code=400,
            detail="This video is currently live. Wait until the broadcast ends to download it.",
        )

    ffmpeg_installed = bool(shutil.which("ffmpeg"))
    presets = build_quality_presets(info, ffmpeg_installed=ffmpeg_installed)
    thumbnail_url = _pick_best_thumbnail(info)
    thumbnail_proxy = (
        f"/api/thumbnail?url={urllib.parse.quote(thumbnail_url, safe='')}"
        if thumbnail_url
        else None
    )

    duration_sec = info.get("duration")
    channel_name = info.get("channel") or info.get("uploader") or "Unknown Channel"

    return {
        "id": info.get("id") or "",
        "title": info.get("title") or "Untitled Video",
        "channel": channel_name,
        "channel_url": info.get("channel_url") or info.get("uploader_url"),
        "duration": duration_sec,
        "duration_formatted": format_duration(duration_sec),
        "view_count": info.get("view_count"),
        "upload_date": info.get("upload_date"),
        "webpage_url": info.get("webpage_url") or url,
        "extractor": info.get("extractor_key") or info.get("extractor") or "YouTube",
        "thumbnail": thumbnail_url,
        "thumbnail_proxy": thumbnail_proxy,
        "formats": presets,
    }


@app.get("/api/thumbnail")
async def api_thumbnail(url: str = Query(..., min_length=8, max_length=2048)) -> Response:
    """SSRF-safe thumbnail proxy fallback in case direct image loading is blocked."""
    validated = validate_media_url(url)
    parsed = urllib.parse.urlparse(validated)
    if parsed.scheme != "https":
        raise HTTPException(status_code=400, detail="Only HTTPS thumbnails are supported.")

    def _fetch_image() -> tuple[bytes, str]:
        # Verify resolved IP is not private/loopback
        try:
            infos = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
            for info_item in infos:
                ip = ipaddress.ip_address(info_item[4][0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                    raise HTTPException(status_code=403, detail="Blocked private thumbnail address.")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Could not resolve thumbnail host.") from exc

        req = urllib.request.Request(
            validated,
            headers={"User-Agent": "Mozilla/5.0", "Accept": "image/*"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            content_type = (resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
            if not content_type.startswith("image/"):
                raise HTTPException(status_code=415, detail="URL did not return an image.")
            data = resp.read(10 * 1024 * 1024 + 1)
            if len(data) > 10 * 1024 * 1024:
                raise HTTPException(status_code=413, detail="Thumbnail too large.")
            return data, content_type

    try:
        data, media_type = await asyncio.to_thread(_fetch_image)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Failed to fetch thumbnail.") from exc

    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=3600"},
    )


class _DownloadCancelled(Exception):
    pass


@app.get("/api/download")
async def api_download(
    request: Request,
    url: str = Query(..., min_length=1, max_length=2048),
    format_type: Literal["video", "audio"] = Query(default="video"),
    resolution: str = Query(default="1080"),
    save_dir: str | None = Query(default=None),
) -> StreamingResponse:
    """Stream real-time yt-dlp download & FFmpeg merge progress via SSE."""

    def sse_encode(payload: dict[str, Any]) -> str:
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    async def event_stream():
        # Validate inputs inside stream so EventSource receives structured JSON error events
        try:
            clean_url = validate_media_url(url)
        except HTTPException as exc:
            yield sse_encode({"status": "error", "message": str(exc.detail)})
            return

        if yt_dlp is None:
            yield sse_encode(
                {
                    "status": "error",
                    "message": "yt-dlp is not installed. Run `pip install yt-dlp` and restart the server.",
                }
            )
            return

        try:
            dest_dir = resolve_save_dir(save_dir)
        except ValueError as exc:
            yield sse_encode({"status": "error", "message": str(exc)})
            return

        ffmpeg_installed = bool(shutil.which("ffmpeg"))
        if format_type == "audio" and not ffmpeg_installed:
            yield sse_encode(
                {
                    "status": "error",
                    "message": (
                        "FFmpeg is required for MP3/M4A audio extraction and thumbnail embedding. "
                        "Install FFmpeg and click Re-check."
                    ),
                }
            )
            return

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        cancel_event = threading.Event()

        def emit(event: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, event)

        def download_worker() -> None:
            last_emit_time = 0.0
            stream_index = 0
            seen_files: set[str] = set()
            final_filepath: str | None = None
            max_percent_sent = 0.0

            def progress_hook(d: dict[str, Any]) -> None:
                nonlocal last_emit_time, stream_index, final_filepath, max_percent_sent

                if cancel_event.is_set():
                    raise _DownloadCancelled("Download cancelled by user.")

                status = d.get("status")
                info_dict = d.get("info_dict") or {}
                fname = d.get("filename") or ""
                if fname and fname not in seen_files:
                    seen_files.add(fname)
                    stream_index = len(seen_files)

                if status == "downloading":
                    now = time.monotonic()
                    total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                    downloaded = d.get("downloaded_bytes") or 0
                    raw_pct: float | None = None
                    if total > 0:
                        raw_pct = min(100.0, max(0.0, (downloaded / total) * 100.0))
                    else:
                        pct_str = strip_ansi(str(d.get("_percent_str") or "")).replace("%", "").strip()
                        try:
                            raw_pct = min(100.0, max(0.0, float(pct_str)))
                        except ValueError:
                            raw_pct = None

                    # Throttle to ~10 Hz unless close to completion
                    if now - last_emit_time < 0.1 and (raw_pct is None or raw_pct < 99.5):
                        return
                    last_emit_time = now

                    # Smoothly map 2-stream downloads (video + audio) so progress feels continuous
                    is_two_stream = format_type == "video" and ffmpeg_installed
                    if raw_pct is not None:
                        if is_two_stream:
                            if stream_index <= 1:
                                display_pct = raw_pct * 0.88
                            else:
                                display_pct = 88.0 + (raw_pct * 0.10)
                        else:
                            display_pct = raw_pct * 0.98
                        display_pct = max(max_percent_sent, min(99.0, round(display_pct, 1)))
                        max_percent_sent = display_pct
                    else:
                        display_pct = max_percent_sent

                    speed_str = format_speed(d.get("speed")) or strip_ansi(str(d.get("_speed_str") or ""))
                    eta_str = (
                        format_eta(d.get("eta"))
                        if d.get("eta") is not None
                        else strip_ansi(str(d.get("_eta_str") or "--:--"))
                    )
                    phase_msg = (
                        "Downloading audio track..."
                        if (is_two_stream and stream_index >= 2)
                        else ("Downloading audio stream..." if format_type == "audio" else "Downloading video stream...")
                    )

                    emit(
                        {
                            "status": "downloading",
                            "percent": display_pct,
                            "speed": speed_str,
                            "eta": eta_str,
                            "filename": Path(fname).name if fname else "",
                            "message": phase_msg,
                        }
                    )

                elif status == "finished":
                    if fname:
                        final_filepath = fname
                    if format_type == "audio":
                        emit(
                            {
                                "status": "merging",
                                "percent": 98.5,
                                "speed": "",
                                "eta": "00:00",
                                "filename": Path(fname).name if fname else "",
                                "message": "Converting audio & embedding cover art with FFmpeg...",
                            }
                        )
                    elif stream_index >= 2:
                        emit(
                            {
                                "status": "merging",
                                "percent": 99.0,
                                "speed": "",
                                "eta": "00:00",
                                "filename": Path(fname).name if fname else "",
                                "message": "Merging video + audio with FFmpeg...",
                            }
                        )

            def postprocessor_hook(d: dict[str, Any]) -> None:
                nonlocal final_filepath
                if cancel_event.is_set():
                    raise _DownloadCancelled("Download cancelled by user.")

                pp_status = d.get("status")
                pp_name = d.get("postprocessor") or ""
                info_dict = d.get("info_dict") or {}

                if pp_status in ("started", "processing"):
                    if "ExtractAudio" in pp_name:
                        msg = "Extracting high-quality audio with FFmpeg..."
                    elif "Thumbnail" in pp_name:
                        msg = "Embedding thumbnail artwork..."
                    elif "Metadata" in pp_name:
                        msg = "Writing media metadata & chapters..."
                    else:
                        msg = "Merging video + audio with FFmpeg..."
                    emit(
                        {
                            "status": "merging",
                            "percent": 99.0,
                            "speed": "",
                            "eta": "00:00",
                            "filename": Path(final_filepath).name if final_filepath else "",
                            "message": msg,
                        }
                    )
                elif pp_status == "finished":
                    candidate = info_dict.get("filepath") or info_dict.get("_filename")
                    if candidate:
                        final_filepath = str(candidate)

            try:
                emit(
                    {
                        "status": "downloading",
                        "percent": 0.0,
                        "speed": "",
                        "eta": "--:--",
                        "filename": "",
                        "message": "Preparing download streams...",
                    }
                )

                opts = base_ydl_opts()
                opts["overwrites"] = True
                opts["progress_hooks"] = [progress_hook]
                opts["postprocessor_hooks"] = [postprocessor_hook]

                # Build format & postprocessor options
                if format_type == "audio":
                    audio_codec = "m4a" if resolution.lower() == "m4a" else "mp3"
                    if audio_codec == "m4a":
                        opts["format"] = "bestaudio[ext=m4a]/bestaudio/best"
                    else:
                        opts["format"] = "bestaudio/best"
                    opts["writethumbnail"] = True
                    opts["outtmpl"] = str(dest_dir / "%(title).120B.%(ext)s")
                    opts["postprocessors"] = [
                        {
                            "key": "FFmpegExtractAudio",
                            "preferredcodec": audio_codec,
                            "preferredquality": "0",
                            "nopostoverwrites": False,
                        },
                        {
                            "key": "FFmpegMetadata",
                            "add_chapters": True,
                            "add_metadata": True,
                        },
                        {
                            "key": "EmbedThumbnail",
                            "already_have_thumbnail": False,
                        },
                    ]
                    quality_label = "M4A (Best Original Audio)" if audio_codec == "m4a" else "MP3 (320kbps)"
                else:
                    res_clean = resolution.strip().lower()
                    if res_clean.isdigit():
                        res_int = int(res_clean)
                        if ffmpeg_installed:
                            # Prefer H.264 + M4A for universal MP4 playback; fall back cleanly for 2K/4K (VP9/AV1)
                            opts["format"] = (
                                f"bv*[height<={res_int}][vcodec^=avc1]+ba[ext=m4a]/"
                                f"bv*[height<={res_int}]+ba/b[height<={res_int}]"
                            )
                        else:
                            opts["format"] = f"b[ext=mp4][height<={res_int}]/b[height<={res_int}]/b"
                        quality_label = f"{res_int}p MP4"
                    else:
                        if ffmpeg_installed:
                            opts["format"] = "bv*[vcodec^=avc1]+ba[ext=m4a]/bv*+ba/b"
                        else:
                            opts["format"] = "b[ext=mp4]/b"
                        quality_label = "Best MP4"

                    res_suffix = f" ({res_int}p)" if res_clean.isdigit() else ""
                    opts["outtmpl"] = str(dest_dir / f"%(title).110B{res_suffix}.%(ext)s")
                    if ffmpeg_installed:
                        opts["merge_output_format"] = "mp4"
                        opts["postprocessors"] = [
                            {
                                "key": "FFmpegMetadata",
                                "add_chapters": True,
                                "add_metadata": True,
                            }
                        ]

                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(clean_url, download=True)

                    # Resolve the exact final path on disk
                    resolved_path: Path | None = None
                    requested = (info or {}).get("requested_downloads") or []
                    if requested and requested[0].get("filepath"):
                        cand = Path(requested[0]["filepath"])
                        if cand.exists():
                            resolved_path = cand

                    if resolved_path is None and final_filepath:
                        cand = Path(final_filepath)
                        if cand.exists():
                            resolved_path = cand

                    if resolved_path is None and info:
                        prepared = Path(ydl.prepare_filename(info))
                        expected_ext = (
                            (".m4a" if resolution.lower() == "m4a" else ".mp3")
                            if format_type == "audio"
                            else ".mp4"
                        )
                        for cand in (prepared.with_suffix(expected_ext), prepared):
                            if cand.exists():
                                resolved_path = cand
                                break

                    if resolved_path is None or not resolved_path.exists():
                        raise RuntimeError("Download finished, but the output file could not be located.")

                    resolved_path = resolved_path.resolve()

                    # Ensure sanitized basename if needed while keeping extension
                    safe_stem = sanitize_filename(resolved_path.stem)
                    safe_target = resolved_path.with_name(f"{safe_stem}{resolved_path.suffix}")
                    if safe_target != resolved_path:
                        try:
                            if safe_target.exists():
                                safe_target.unlink()
                            resolved_path.rename(safe_target)
                            resolved_path = safe_target
                        except OSError:
                            pass

                    # Register in session registry for secure /api/file & /api/open-folder access
                    DOWNLOADED_FILES[resolved_path.name] = resolved_path
                    ALLOWED_SAVE_DIRS.add(resolved_path.parent)

                    size_bytes = resolved_path.stat().st_size
                    emit(
                        {
                            "status": "done",
                            "percent": 100.0,
                            "speed": "",
                            "eta": "00:00",
                            "filename": resolved_path.name,
                            "filepath": str(resolved_path),
                            "save_dir": str(resolved_path.parent),
                            "size_bytes": size_bytes,
                            "size_formatted": format_bytes(size_bytes),
                            "format_type": format_type,
                            "quality": quality_label,
                            "title": (info or {}).get("title") or resolved_path.stem,
                            "download_url": f"/api/file/{urllib.parse.quote(resolved_path.name, safe='')}",
                        }
                    )

            except _DownloadCancelled:
                emit({"status": "cancelled", "message": "Download cancelled."})
            except Exception as exc:
                emit({"status": "error", "message": clean_ytdlp_error(exc)})
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        worker = threading.Thread(target=download_worker, daemon=True)
        worker.start()

        try:
            while True:
                if await request.is_disconnected():
                    cancel_event.set()
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    # SSE keepalive comment to prevent idle disconnects during long FFmpeg merges
                    yield ": keepalive\n\n"
                    continue

                if event is None:
                    break
                yield sse_encode(event)
                if event.get("status") in ("done", "error", "cancelled"):
                    break
        except asyncio.CancelledError:
            cancel_event.set()
            raise
        finally:
            cancel_event.set()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _locate_allowed_file(filename: str, save_dir: str | None = None) -> Path | None:
    """Safely locate a downloaded file without allowing path traversal."""
    if not filename or Path(filename).name != filename or "/" in filename or "\\" in filename:
        return None

    registered = DOWNLOADED_FILES.get(filename)
    if registered and registered.is_file():
        return registered

    search_dirs: list[Path] = []
    if save_dir:
        try:
            expanded = Path(os.path.expanduser(os.path.expandvars(save_dir))).resolve()
            if expanded in ALLOWED_SAVE_DIRS:
                search_dirs.append(expanded)
        except Exception:
            pass
    search_dirs.extend(ALLOWED_SAVE_DIRS)

    for base in search_dirs:
        candidate = (base / filename).resolve()
        if candidate.parent == base and candidate.is_file():
            return candidate
    return None


@app.get("/api/file/{filename}")
async def api_get_file(filename: str, save_dir: str | None = Query(default=None)) -> FileResponse:
    target = _locate_allowed_file(filename, save_dir=save_dir)
    if target is None:
        raise HTTPException(status_code=404, detail="Downloaded file not found.")

    media_type, _ = mimetypes.guess_type(str(target))
    return FileResponse(
        path=str(target),
        filename=target.name,
        media_type=media_type or "application/octet-stream",
    )


@app.post("/api/open-folder")
async def api_open_folder(payload: OpenFolderRequest) -> dict[str, Any]:
    target_file: Path | None = None
    target_dir: Path | None = None

    if payload.filename:
        target_file = _locate_allowed_file(payload.filename, save_dir=payload.save_dir)

    if target_file is None and payload.filepath:
        cand = Path(os.path.expanduser(payload.filepath)).resolve()
        # Allow opening files/dirs within known allowed download directories or registered files
        if cand in DOWNLOADED_FILES.values() or any(
            cand == d or cand.parent == d for d in ALLOWED_SAVE_DIRS
        ):
            if cand.is_file():
                target_file = cand
            elif cand.is_dir():
                target_dir = cand

    if target_file is None and target_dir is None and payload.save_dir:
        try:
            target_dir = resolve_save_dir(payload.save_dir)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if target_file is None and target_dir is None:
        raise HTTPException(status_code=404, detail="File or folder could not be found on disk.")

    sys_platform = platform.system()
    try:
        if target_file and target_file.exists():
            if sys_platform == "Darwin":
                subprocess.Popen(["open", "-R", str(target_file)])
            elif sys_platform == "Windows":
                subprocess.Popen(["explorer", f"/select,{target_file}"])
            else:
                subprocess.Popen(["xdg-open", str(target_file.parent)])
            opened_path = str(target_file)
        else:
            folder = target_dir or (target_file.parent if target_file else DEFAULT_SAVE_DIR)
            if not folder.exists():
                raise HTTPException(status_code=404, detail="Target folder does not exist.")
            if sys_platform == "Darwin":
                subprocess.Popen(["open", str(folder)])
            elif sys_platform == "Windows":
                subprocess.Popen(["explorer", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
            opened_path = str(folder)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not open file manager: {exc}") from exc

    return {"ok": True, "opened": opened_path}


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


def main() -> None:
    print(f"\n  Local YouTube Downloader running at http://{HOST}:{PORT}\n")
    health = detect_dependencies()
    if health["all_ok"]:
        deps = health["dependencies"]
        print(
            f"  [OK] yt-dlp {deps['yt_dlp']['version']} | "
            f"ffmpeg {deps['ffmpeg']['version']} | "
            f"JS runtime: {deps['js_runtime']['active']}"
        )
    else:
        print(f"  [WARN] Missing dependencies: {', '.join(health['missing'])}")
        print(f"  Install: {health['install_commands']['recommended']}")
    print(f"  Default folder: {DEFAULT_SAVE_DIR}\n")

    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
