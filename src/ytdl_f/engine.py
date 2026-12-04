"""Core yt-dlp / FFmpeg media inspection and download engine for YouTube, X (Twitter) & Instagram."""

from __future__ import annotations

import ipaddress
import os
import platform
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Literal

from ytdl_f.config import (
    get_default_cookies_browser,
    get_default_download_dir,
    normalize_cookie_browser,
    normalize_dir_path,
)

try:
    import yt_dlp
except ImportError:  # pragma: no cover
    yt_dlp = None  # type: ignore[assignment]


PlatformName = Literal["youtube", "twitter", "instagram", "other"]

VIDEO_TIERS: list[tuple[int, str, str]] = [
    (2160, "2160p (4K)", "4K UHD"),
    (1440, "1440p (2K)", "2K QHD"),
    (1080, "1080p (Full HD)", "Full HD"),
    (720, "720p (HD)", "HD"),
    (480, "480p", "SD"),
    (360, "360p", "SD"),
]

MP3_TIERS: list[tuple[str, str, str, int]] = [
    ("320", "MP3 · 320 kbps", "BEST", 320),
    ("192", "MP3 · 192 kbps", "HIGH", 192),
    ("128", "MP3 · 128 kbps", "COMPACT", 128),
]

YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
}

TWITTER_HOSTS = {
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
    "vxtwitter.com",
    "www.vxtwitter.com",
    "fxtwitter.com",
    "www.fxtwitter.com",
    "fixupx.com",
    "www.fixupx.com",
    "fixvx.com",
    "www.fixvx.com",
    "twittpr.com",
    "www.twittpr.com",
}

INSTAGRAM_HOSTS = {
    "instagram.com",
    "www.instagram.com",
    "m.instagram.com",
    "ddinstagram.com",
    "www.ddinstagram.com",
    "instagramez.com",
    "www.instagramez.com",
    "kkinstagram.com",
    "www.kkinstagram.com",
    "vxinstagram.com",
    "www.vxinstagram.com",
    "eeinstagram.com",
    "www.eeinstagram.com",
}

TWITTER_TRACKING_PARAMS = {"s", "t", "ref_src", "ref_url", "cxt", "cn", "ref"}
INSTAGRAM_TRACKING_PARAMS = {"igsh", "igshid", "img_index", "fbclid"}
TCO_LINK_RE = re.compile(r"https?://t\.co/\S+", re.IGNORECASE)
HASHTAG_TAIL_RE = re.compile(r"(?:\s+#\w+){3,}\s*$")
GENERIC_IG_TITLE_RE = re.compile(r"^(?:video|reel|post|story)\s+by\s+", re.IGNORECASE)
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_VERSION_CACHE: dict[str, str | None] = {}


class DownloadCancelled(Exception):
    """Raised when a download is cancelled by the user or disconnected client."""


# ---------------------------------------------------------------------------
# Formatting, URL Normalization & Validation Helpers
# ---------------------------------------------------------------------------


def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text or "").strip()


def detect_platform(url: str) -> PlatformName:
    """Identify whether a URL targets YouTube, X/Twitter, Instagram, or another site."""
    try:
        host = (urllib.parse.urlparse((url or "").strip()).hostname or "").lower()
    except Exception:
        return "other"
    if host in YOUTUBE_HOSTS or host.endswith(".youtube.com"):
        return "youtube"
    if host in TWITTER_HOSTS or host.endswith(".twitter.com") or host.endswith(".x.com"):
        return "twitter"
    if host in INSTAGRAM_HOSTS or host.endswith(".instagram.com"):
        return "instagram"
    return "other"


def is_instagram_story_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        return detect_platform(url) == "instagram" and parsed.path.lower().startswith("/stories/")
    except Exception:
        return False


def clean_ytdlp_error(exc: Exception | str) -> str:
    """Turn raw yt-dlp exception messages into clear, user-friendly messages."""
    raw = strip_ansi(str(exc))
    raw = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*[^:]+:\s*)?", "", raw, flags=re.IGNORECASE)
    lower = raw.lower()

    # Instagram specific errors
    if "empty media response" in lower or ("instagram" in lower and ("login required" in lower or "rate-limit reached" in lower)):
        return (
            "Instagram requires login or rate-limited this request. "
            "Pass `--cookies chrome` (or firefox/edge/safari), or pick a browser in the Web UI's cookies selector."
        )
    if "there is no video in this post" in lower or ("instagram" in lower and "no video" in lower):
        return "This Instagram post contains photos only — no downloadable video stream was found."
    if "you need to log in to access this content" in lower or ("instagram" in lower and "private" in lower):
        return (
            "This Instagram post/story is private or login-gated. "
            "Pass `--cookies chrome` (or firefox/edge/safari) using an account that follows this profile."
        )

    # Twitter / X specific errors
    if "no video could be found in this tweet" in lower or "there's no video in this tweet" in lower:
        return "This X/Twitter post does not contain a video (it may be text or photos only)."
    if (
        "nsfw tweet requires authentication" in lower
        or "not authorized to see this status" in lower
        or "this tweet is from a protected account" in lower
        or "error(s) while querying api" in lower and "187" in lower
    ):
        return (
            "This X/Twitter post requires login (NSFW, age-restricted, or protected account). "
            "Try passing `--cookies chrome` (or edge/firefox/safari), or enable Cookies in the Web UI."
        )
    if "no status found with that id" in lower or "tweet is unavailable" in lower or "status has been deleted" in lower:
        return "This X/Twitter post was deleted or is unavailable."
    if "account suspended" in lower or "user has been suspended" in lower:
        return "This X/Twitter account has been suspended."
    if "http error 429" in lower or "rate limit" in lower:
        return "Rate-limited (HTTP 429). Wait a moment or pass `--cookies <browser>` and try again."
    if "could not copy" in lower and "cookie" in lower:
        return (
            "Could not read browser cookies (browser database is locked). "
            "On Windows, close the browser completely or try Firefox (`--cookies firefox`)."
        )
    if "failed to decrypt" in lower and "cookie" in lower:
        return "Could not decrypt cookies from that browser. Try `--cookies firefox` instead."

    # YouTube & general errors
    if "private video" in lower:
        return "This video is private and cannot be downloaded without authentication."
    if "video unavailable" in lower or "this video is not available" in lower:
        return "This video is unavailable, deleted, or restricted in your region."
    if "sign in to confirm your age" in lower or "age-restricted" in lower:
        return (
            "This video is age-restricted and requires account cookies. "
            "Try `--cookies chrome` (or firefox/edge/safari)."
        )
    if "members-only" in lower or "join this channel" in lower:
        return "This video is restricted to channel members only."
    if "is live" in lower or "live event will begin" in lower or "premieres in" in lower:
        return "Live streams and upcoming premieres cannot be downloaded until they finish."
    if "ffmpeg is not installed" in lower or "ffprobe and ffmpeg not found" in lower or "ffmpeg not found" in lower:
        return (
            "FFmpeg is required for merging high-resolution MP4 streams, GIF conversion, or audio extraction. "
            "Run `ytdl-f doctor` for exact install instructions."
        )
    if "requested format is not available" in lower:
        if not shutil.which("ffmpeg"):
            return (
                "The requested quality requires FFmpeg to merge separate video and audio streams. "
                "Install FFmpeg and try again (run `ytdl-f doctor` for instructions)."
            )
        return "The requested format is not available for this video. Try selecting another quality preset."
    if "unable to extract" in lower or "n challenge" in lower or "signature" in lower:
        return (
            f"Extraction error: {raw}. "
            "Make sure yt-dlp is up to date and Deno or Node.js is installed."
        )
    if "unsupported url" in lower:
        return "This URL is not supported. Please provide a valid YouTube or X/Twitter video link."
    if "timed out" in lower or "getaddrinfo failed" in lower or "name or service not known" in lower:
        return "Network error while contacting the media host. Check your internet connection and try again."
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


def format_views(count: int | None) -> str:
    if not isinstance(count, int) or count <= 0:
        return ""
    if count >= 1_000_000_000:
        return f"{count / 1_000_000_000:.1f}B views"
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M views"
    if count >= 1_000:
        return f"{count / 1_000:.1f}K views"
    return f"{count:,} views"


def format_count_label(count: int | None, singular: str, plural: str) -> str:
    if not isinstance(count, int) or count <= 0:
        return ""
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M {plural}"
    if count >= 1_000:
        return f"{count / 1_000:.1f}K {plural}"
    return f"{count:,} {singular if count == 1 else plural}"


def sanitize_filename(name: str, max_length: int = 120) -> str:
    """Cross-platform filename sanitizer safe for Windows, macOS, and Linux."""
    cleaned = TCO_LINK_RE.sub("", name or "")
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", cleaned)
    cleaned = re.sub(r'[<>:"/\\|?*]', " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .-_")

    if not cleaned:
        cleaned = "media_download"

    stem_upper = cleaned.split(".")[0].upper()
    if stem_upper in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"

    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .-_")
    return cleaned or "media_download"


def clean_tweet_title(raw_title: str | None, uploader_id: str | None = None, tweet_id: str | None = None) -> str:
    """Strip noisy t.co URLs and collapse whitespace in X/Twitter post titles."""
    cleaned = TCO_LINK_RE.sub("", raw_title or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -–—|")
    if cleaned and not cleaned.endswith("-"):
        return cleaned
    if uploader_id and tweet_id:
        return f"@{uploader_id} - {tweet_id}"
    if uploader_id:
        return f"@{uploader_id} video"
    if tweet_id:
        return f"X post {tweet_id}"
    return "X Video"


def clean_instagram_title(
    raw_title: str | None,
    description: str | None = None,
    uploader_id: str | None = None,
    shortcode: str | None = None,
) -> str:
    """Extract a clean caption title for Instagram Reels/Posts, avoiding generic 'Video by ...' titles."""
    caption = ""
    if description:
        for line in str(description).splitlines():
            line_clean = HASHTAG_TAIL_RE.sub("", line).strip()
            line_clean = re.sub(r"\s+", " ", line_clean).strip(" -–—|·")
            if line_clean and not line_clean.startswith("#"):
                caption = line_clean
                break

    title_clean = re.sub(r"\s+", " ", raw_title or "").strip()
    if caption and (not title_clean or GENERIC_IG_TITLE_RE.match(title_clean)):
        chosen = caption
    elif title_clean and not GENERIC_IG_TITLE_RE.match(title_clean):
        chosen = HASHTAG_TAIL_RE.sub("", title_clean).strip() or title_clean
    elif caption:
        chosen = caption
    elif uploader_id and shortcode:
        chosen = f"@{uploader_id} - {shortcode}"
    elif uploader_id:
        chosen = f"@{uploader_id} reel"
    elif shortcode:
        chosen = f"Instagram {shortcode}"
    else:
        chosen = "Instagram Video"

    if len(chosen) > 90:
        chosen = chosen[:89].rstrip(" ,;:-") + "…"
    return chosen


def _resolve_instagram_share_url(url: str) -> str:
    """Safely resolve mobile Instagram `/share/reel/...` or `/share/p/...` redirects to canonical URLs."""
    parsed = urllib.parse.urlparse(url)
    if not parsed.path.lower().startswith("/share/"):
        return url

    try:
        infos = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
        for info_item in infos:
            ip = ipaddress.ip_address(info_item[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return url

        req = urllib.request.Request(
            url,
            method="HEAD",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            final_url = resp.geturl()
        final_parsed = urllib.parse.urlparse(final_url)
        if (
            final_parsed.scheme == "https"
            and (final_parsed.hostname or "").lower() in INSTAGRAM_HOSTS
            and not final_parsed.path.lower().startswith("/share/")
            and "/accounts/login" not in final_parsed.path.lower()
        ):
            return urllib.parse.urlunparse(("https", "www.instagram.com", final_parsed.path, "", "", ""))
    except Exception:
        pass
    return url


def validate_media_url(url: str, *, resolve_redirects: bool = False) -> str:
    """Validate public http(s) URL and normalize X/Twitter & Instagram mirror/share links."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Please provide a YouTube, X/Twitter, or Instagram video URL.")
    if len(cleaned) > 2048:
        raise ValueError("URL is too long.")

    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("URL must start with http:// or https://")
    hostname = (parsed.hostname or "").lower()
    if not hostname or "." not in hostname:
        raise ValueError(
            "Please provide a valid web URL (YouTube, X/Twitter, or Instagram)."
        )

    if hostname in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or hostname.endswith(".local"):
        raise ValueError("Local or internal network URLs are not allowed.")
    try:
        ip = ipaddress.ip_address(hostname)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError("Private or internal IP addresses are not allowed.")
    except ValueError:
        pass

    # Normalize Twitter/X mirror domains -> https://x.com
    if hostname in TWITTER_HOSTS:
        query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        filtered_query = [
            (k, v)
            for k, v in query_pairs
            if k.lower() not in TWITTER_TRACKING_PARAMS and not k.lower().startswith("utm_")
        ]
        return urllib.parse.urlunparse(
            (
                "https",
                "x.com",
                parsed.path,
                "",
                urllib.parse.urlencode(filtered_query),
                "",
            )
        )

    # Normalize Instagram mirror domains (ddinstagram, kkinstagram, etc.) -> https://www.instagram.com
    if hostname in INSTAGRAM_HOSTS:
        query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        filtered_query = [
            (k, v)
            for k, v in query_pairs
            if k.lower() not in INSTAGRAM_TRACKING_PARAMS and not k.lower().startswith("utm_")
        ]
        normalized = urllib.parse.urlunparse(
            (
                "https",
                "www.instagram.com",
                parsed.path,
                "",
                urllib.parse.urlencode(filtered_query),
                "",
            )
        )
        if resolve_redirects and parsed.path.lower().startswith("/share/"):
            return _resolve_instagram_share_url(normalized)
        return normalized

    return cleaned


def resolve_save_dir(save_dir: str | Path | None) -> Path:
    """Resolve and validate the target save directory, creating it if needed."""
    target = normalize_dir_path(save_dir) if save_dir else get_default_download_dir()
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"Cannot create or access folder '{target}': {exc}") from exc
    if not target.is_dir():
        raise ValueError(f"Save path is not a directory: '{target}'")
    return target


# ---------------------------------------------------------------------------
# Dependency & Environment Detection
# ---------------------------------------------------------------------------


def refresh_windows_path() -> None:
    """Merge live User & Machine PATH from the Windows Registry into os.environ['PATH']."""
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


def clear_version_cache() -> None:
    _VERSION_CACHE.clear()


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


def detect_dependencies(refresh: bool = False) -> dict[str, Any]:
    """Check yt-dlp, ffmpeg, and JS runtime (deno / node) availability."""
    if refresh:
        _VERSION_CACHE.clear()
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
            "FFmpeg is not in PATH. 1080p/2K/4K MP4 merging, GIF export, MP3 conversion, and cover art require FFmpeg."
        )
    if not js_installed:
        missing.append("deno / node")
        warnings.append(
            "No JavaScript runtime (Deno or Node.js) was found in PATH. Modern YouTube EJS signature challenges may fail."
        )

    sys_platform = platform.system()
    install_commands = {
        "macos": "brew install ffmpeg deno",
        "windows": "winget install Gyan.FFmpeg DenoLand.Deno",
        "linux": "sudo apt install -y ffmpeg && curl -fsSL https://deno.land/install.sh | sh",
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
        "default_save_dir": str(get_default_download_dir()),
        "default_cookies_browser": get_default_cookies_browser(),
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
    runtimes: dict[str, dict[str, str | None]] = {}
    deno_path = shutil.which("deno")
    node_path = shutil.which("node")
    if deno_path:
        runtimes["deno"] = {"path": deno_path}
    if node_path:
        runtimes["node"] = {"path": node_path}
    return runtimes


def resolve_cookies_browser(cookies_browser: str | None) -> str | None:
    """Resolve per-request browser override or fall back to saved config."""
    if cookies_browser is not None:
        return normalize_cookie_browser(cookies_browser)
    return get_default_cookies_browser()


def base_ydl_opts(cookies_browser: str | None = None) -> dict[str, Any]:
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
    browser = resolve_cookies_browser(cookies_browser)
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    return opts


# ---------------------------------------------------------------------------
# Metadata & Format Preset Building (YouTube + X/Twitter)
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
    if not height or height <= 0:
        return None
    w = width or 0
    if w > 0 and height > w:
        effective = w
    elif w > 0 and w / height > 1.9:
        effective = max(height, round(w * 9 / 16))
    else:
        effective = height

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


def _twitter_resolution_label(width: int | None, height: int | None) -> tuple[int, str, str]:
    """Compute a clean resolution key/label/badge for X/Twitter (supports odd sizes like 540p/270p)."""
    w = int(width or 0)
    h = int(height or 0)
    if w > 0 and h > 0:
        res = min(w, h)
    else:
        res = max(w, h)

    if res >= 1800:
        return (2160, "2160p (4K)", "4K")
    if res >= 1250:
        return (1440, "1440p (2K)", "2K")
    if res >= 980:
        return (1080, "1080p (Full HD)", "Full HD")
    if res >= 680:
        return (720, "720p (HD)", "HD")
    if res > 0:
        badge = "HD" if res >= 680 else "SD"
        return (res, f"{res}p", badge)
    return (0, "Original", "MP4")


def _is_twitter_entry(info: dict[str, Any], url: str = "") -> bool:
    ext = str(info.get("extractor_key") or info.get("extractor") or "").lower()
    return "twitter" in ext or detect_platform(info.get("webpage_url") or url) == "twitter"


def _is_instagram_entry(info: dict[str, Any], url: str = "") -> bool:
    ext = str(info.get("extractor_key") or info.get("extractor") or "").lower()
    return "instagram" in ext or detect_platform(info.get("webpage_url") or url) == "instagram"


def _instagram_content_label(info: dict[str, Any], source_url: str) -> str:
    url = (info.get("webpage_url") or source_url or "").lower()
    if "/stories/" in url:
        return "Instagram · Story"
    if "/reel/" in url or "/reels/" in url:
        return "Instagram · Reel"
    return "Instagram · Post"


def _is_portrait_entry(info: dict[str, Any]) -> bool:
    w = info.get("width")
    h = info.get("height")
    if w and h:
        return int(h) > int(w)
    for fmt in info.get("formats") or []:
        fw, fh = fmt.get("width"), fmt.get("height")
        if fw and fh:
            return int(fh) > int(fw)
    return False


def _detect_silent_gif(info: dict[str, Any], is_twitter: bool) -> tuple[bool, bool]:
    """Return (is_gif, has_audio) for a media entry."""
    formats = info.get("formats") or []
    if not formats:
        return False, True

    if is_twitter:
        urls = [str(f.get("url") or "") for f in formats]
        if any("/tweet_video/" in u for u in urls):
            return True, False

    has_audio_track = any(
        f.get("acodec") not in ("none",)
        and (
            f.get("acodec") is not None
            or ((f.get("ext") or "").lower() == "mp4" and "/tweet_video/" not in str(f.get("url") or ""))
        )
        for f in formats
    )
    if not has_audio_track:
        return is_twitter, False
    return False, True


def _pick_preview_stream_url(info: dict[str, Any], *, is_twitter: bool, is_instagram: bool) -> str | None:
    """Pick a direct progressive HTTPS MP4 stream URL for inline HTML5 Watch-While-Downloading."""
    if not (is_twitter or is_instagram):
        return None
    formats = info.get("formats") or []
    progressive_mp4 = [
        f
        for f in formats
        if (f.get("ext") or "").lower() == "mp4"
        and (f.get("protocol") or "").lower() in ("https", "http")
        and f.get("url")
        and f.get("vcodec") != "none"
        and (is_twitter or f.get("acodec") != "none")
    ]
    if not progressive_mp4:
        return None

    # Prefer a crisp <=720p direct MP4 for instant playback without eating huge bandwidth
    def rank(f: dict[str, Any]) -> tuple[int, float]:
        w = int(f.get("width") or 0)
        h = int(f.get("height") or 0)
        res = min(w, h) if (w and h) else max(w, h)
        under_720 = 1 if (0 < res <= 720) else 0
        return (under_720, float(f.get("tbr") or res or 0))

    best = max(progressive_mp4, key=rank)
    return str(best["url"])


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


def _build_twitter_video_presets(
    info: dict[str, Any],
    ffmpeg_installed: bool,
    is_gif: bool,
) -> list[dict[str, Any]]:
    formats = info.get("formats") or []
    duration = float(info.get("duration") or 0)

    # Keep progressive MP4s even when yt-dlp leaves vcodec as None on Twitter http-* streams
    tier_candidates: dict[int, list[dict[str, Any]]] = {}
    for fmt in formats:
        ext = (fmt.get("ext") or "").lower()
        if ext in ("mhtml", "jpg", "jpeg", "webp", "png"):
            continue
        if fmt.get("vcodec") == "none":
            continue
        if fmt.get("vcodec") is None and ext not in ("mp4", "mov", "webm"):
            continue

        res_key, _, _ = _twitter_resolution_label(fmt.get("width"), fmt.get("height"))
        tier_candidates.setdefault(res_key, []).append(fmt)

    presets: list[dict[str, Any]] = []
    for res_key in sorted(tier_candidates.keys(), reverse=True):
        candidates = tier_candidates[res_key]

        def tw_rank(f: dict[str, Any]) -> tuple[int, int, float, float]:
            proto = (f.get("protocol") or "").lower()
            is_https = 1 if proto in ("https", "http") else 0
            is_mp4 = 1 if (f.get("ext") or "").lower() == "mp4" else 0
            tbr = float(f.get("tbr") or f.get("vbr") or 0)
            size = float(f.get("filesize") or f.get("filesize_approx") or 0)
            return (is_https, is_mp4, tbr, size)

        chosen = max(candidates, key=tw_rank)
        _, label, badge = _twitter_resolution_label(chosen.get("width"), chosen.get("height"))
        vid_bytes = _estimate_format_bytes(chosen, duration)
        dims = (
            f"{chosen.get('width')}x{chosen.get('height')}"
            if chosen.get("width") and chosen.get("height")
            else ""
        )
        tbr_kbps = int(round(float(chosen.get("tbr") or 0))) if chosen.get("tbr") else None
        proto = (chosen.get("protocol") or "").lower()
        needs_ffmpeg = proto not in ("https", "http") or (chosen.get("acodec") == "none" and not is_gif)

        codec_parts = [_codec_label(chosen.get("vcodec"))]
        if is_gif:
            codec_parts.append("Silent GIF")
        else:
            codec_parts.append("AAC")
        if dims:
            codec_parts.append(dims)
        elif tbr_kbps:
            codec_parts.append(f"{tbr_kbps} kbps")

        preset_id = str(res_key) if res_key > 0 else "best"
        presets.append(
            {
                "id": preset_id,
                "resolution": preset_id,
                "format_id": str(chosen.get("format_id") or ""),
                "height": int(chosen.get("height") or res_key),
                "label": f"{label} (GIF)" if is_gif else label,
                "badge": "GIF MP4" if is_gif else badge,
                "container": "MP4",
                "codec": " · ".join(codec_parts),
                "fps": int(round(chosen["fps"])) if chosen.get("fps") and chosen["fps"] >= 48 else None,
                "estimated_bytes": vid_bytes,
                "estimated_mb": round(vid_bytes / (1024 * 1024), 1) if vid_bytes else None,
                "estimated_size": f"~{format_bytes(vid_bytes)}" if vid_bytes else "Size varies",
                "requires_ffmpeg": needs_ffmpeg,
                "ffmpeg_ready": ffmpeg_installed or not needs_ffmpeg,
            }
        )

    if not presets:
        presets.append(
            {
                "id": "best",
                "resolution": "best",
                "format_id": "",
                "height": info.get("height") or 0,
                "label": "Original MP4 (GIF)" if is_gif else "Best Available",
                "badge": "GIF MP4" if is_gif else "AUTO",
                "container": "MP4",
                "codec": "MP4 · Silent GIF" if is_gif else "Direct MP4",
                "fps": None,
                "estimated_bytes": None,
                "estimated_mb": None,
                "estimated_size": "Size varies",
                "requires_ffmpeg": False,
                "ffmpeg_ready": True,
            }
        )

    # Offer real animated .gif export via FFmpeg when the tweet is a Twitter GIF
    if is_gif:
        presets.append(
            {
                "id": "gif",
                "resolution": "gif",
                "format_id": "",
                "height": info.get("height") or 0,
                "label": "Animated GIF (.gif)",
                "badge": "GIF",
                "container": "GIF",
                "codec": "FFmpeg Palette GIF · Looping",
                "fps": None,
                "estimated_bytes": None,
                "estimated_mb": None,
                "estimated_size": "Converted via FFmpeg",
                "requires_ffmpeg": True,
                "ffmpeg_ready": ffmpeg_installed,
            }
        )

    return presets


def _build_instagram_video_presets(
    info: dict[str, Any],
    ffmpeg_installed: bool,
    ref_audio_bytes: int,
) -> list[dict[str, Any]]:
    """Build deduplicated video presets for Instagram Reels, Posts & Stories (DASH + progressive)."""
    formats = info.get("formats") or []
    duration = float(info.get("duration") or 0)

    tier_candidates: dict[int, list[dict[str, Any]]] = {}
    for fmt in formats:
        ext = (fmt.get("ext") or "").lower()
        if ext in ("mhtml", "jpg", "jpeg", "webp", "png"):
            continue
        if fmt.get("vcodec") == "none":
            continue
        if fmt.get("vcodec") is None and ext not in ("mp4", "mov", "webm"):
            continue
        res_key, _, _ = _twitter_resolution_label(fmt.get("width"), fmt.get("height"))
        tier_candidates.setdefault(res_key, []).append(fmt)

    presets: list[dict[str, Any]] = []
    for res_key in sorted(tier_candidates.keys(), reverse=True):
        candidates = tier_candidates[res_key]

        def ig_rank(f: dict[str, Any]) -> tuple[int, int, int, int, float]:
            proto = (f.get("protocol") or "").lower()
            is_https = 1 if proto in ("https", "http") else 0
            vc = (f.get("vcodec") or "").lower()
            is_h264 = 1 if (vc.startswith("avc") or "h264" in vc or not vc) else 0
            has_aud = 1 if f.get("acodec") not in (None, "none") else 0
            is_mp4 = 1 if (f.get("ext") or "").lower() == "mp4" else 0
            tbr = float(f.get("tbr") or f.get("vbr") or 0)
            return (is_https, is_h264, is_mp4, has_aud, tbr)

        chosen = max(candidates, key=ig_rank)
        _, label, badge = _twitter_resolution_label(chosen.get("width"), chosen.get("height"))
        fmt_has_audio = chosen.get("acodec") not in ("none",) and (
            chosen.get("acodec") is not None or (chosen.get("ext") or "").lower() == "mp4" and not ref_audio_bytes
        )
        # DASH video-only streams explicitly have acodec == "none"
        is_dash_video = chosen.get("acodec") == "none"
        vid_bytes = _estimate_format_bytes(chosen, duration)
        total_bytes = (
            (vid_bytes + (ref_audio_bytes or 0) if is_dash_video else vid_bytes)
            if vid_bytes is not None
            else None
        )
        dims = (
            f"{chosen.get('width')}x{chosen.get('height')}"
            if chosen.get("width") and chosen.get("height")
            else ""
        )
        codec_parts = [f"{_codec_label(chosen.get('vcodec'))} + AAC"]
        if dims:
            codec_parts.append(dims)

        preset_id = str(res_key) if res_key > 0 else "best"
        presets.append(
            {
                "id": preset_id,
                "resolution": preset_id,
                # For progressive muxed streams we can pin exact format_id; for DASH let resolution-sort merge cleanly
                "format_id": "" if is_dash_video else str(chosen.get("format_id") or ""),
                "height": int(chosen.get("height") or res_key),
                "label": label,
                "badge": badge,
                "container": "MP4",
                "codec": " · ".join(codec_parts),
                "fps": int(round(chosen["fps"])) if chosen.get("fps") and chosen["fps"] >= 48 else None,
                "estimated_bytes": total_bytes,
                "estimated_mb": round(total_bytes / (1024 * 1024), 1) if total_bytes else None,
                "estimated_size": f"~{format_bytes(total_bytes)}" if total_bytes else "Size varies",
                "requires_ffmpeg": is_dash_video,
                "ffmpeg_ready": ffmpeg_installed or (not is_dash_video),
            }
        )

    if not presets:
        presets.append(
            {
                "id": "best",
                "resolution": "best",
                "format_id": "",
                "height": info.get("height") or 0,
                "label": "Best Available",
                "badge": "AUTO",
                "container": "MP4",
                "codec": "H.264 + AAC",
                "fps": None,
                "estimated_bytes": None,
                "estimated_mb": None,
                "estimated_size": "Size varies",
                "requires_ffmpeg": True,
                "ffmpeg_ready": ffmpeg_installed,
            }
        )
    return presets


def build_quality_presets(
    info: dict[str, Any],
    ffmpeg_installed: bool,
    *,
    is_twitter: bool = False,
    is_instagram: bool = False,
    is_gif: bool = False,
    has_audio: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    formats = info.get("formats") or []
    duration = float(info.get("duration") or 0)

    audio_only = [
        f
        for f in formats
        if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")
    ]
    m4a_audio = [f for f in audio_only if (f.get("ext") or "").lower() == "m4a"]

    def audio_sort_key(f: dict[str, Any]) -> tuple[float, float]:
        return (
            float(f.get("abr") or f.get("tbr") or 0),
            float(f.get("filesize") or f.get("filesize_approx") or 0),
        )

    best_m4a = max(m4a_audio, key=audio_sort_key, default=None)
    best_any_audio = max(audio_only, key=audio_sort_key, default=None)
    ref_audio = best_m4a or best_any_audio
    ref_audio_bytes = (
        _estimate_format_bytes(ref_audio, duration)
        if ref_audio
        else (int((128_000 / 8) * duration) if duration > 0 else 0)
    )

    if is_twitter:
        video_presets = _build_twitter_video_presets(info, ffmpeg_installed=ffmpeg_installed, is_gif=is_gif)
    elif is_instagram:
        video_presets = _build_instagram_video_presets(
            info,
            ffmpeg_installed=ffmpeg_installed,
            ref_audio_bytes=ref_audio_bytes or 0,
        )
    else:
        tier_candidates: dict[int, list[dict[str, Any]]] = {}
        for fmt in formats:
            if fmt.get("vcodec") in (None, "none"):
                continue
            if (fmt.get("ext") or "").lower() in ("mhtml", "jpg", "jpeg", "webp"):
                continue
            tier = _classify_video_tier(fmt.get("width"), fmt.get("height"))
            if tier is not None:
                tier_candidates.setdefault(tier, []).append(fmt)

        video_presets = []
        for tier, label, badge in VIDEO_TIERS:
            candidates = tier_candidates.get(tier)
            if not candidates:
                continue

            def video_rank(f: dict[str, Any]) -> tuple[int, int, int, float, float]:
                proto = (f.get("protocol") or "").lower()
                is_https = 1 if proto in ("https", "http") else 0
                vc = (f.get("vcodec") or "").lower()
                is_h264 = 1 if (vc.startswith("avc") or "h264" in vc) else 0
                is_mp4 = 1 if (f.get("ext") or "").lower() == "mp4" else 0
                fps = float(f.get("fps") or 0)
                tbr = float(f.get("vbr") or f.get("tbr") or 0)
                return (is_https, is_h264, is_mp4, fps, tbr)

            chosen = max(candidates, key=video_rank)
            fmt_has_audio = chosen.get("acodec") not in (None, "none")
            vid_bytes = _estimate_format_bytes(chosen, duration)
            total_bytes = (
                (vid_bytes if fmt_has_audio else (vid_bytes + (ref_audio_bytes or 0)))
                if vid_bytes is not None
                else None
            )

            fps_val = chosen.get("fps")
            fps_int = int(round(fps_val)) if fps_val and fps_val >= 48 else None
            codec_str = _codec_label(chosen.get("vcodec"))
            needs_ffmpeg = not fmt_has_audio

            video_presets.append(
                {
                    "id": str(tier),
                    "resolution": str(tier),
                    "format_id": "",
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

        if not video_presets:
            video_presets.append(
                {
                    "id": "best",
                    "resolution": "best",
                    "format_id": "",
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

    # Silent GIFs have no audio track
    if not has_audio:
        return {
            "video": video_presets,
            "mp4": video_presets,
            "audio": [],
            "mp3": [],
            "m4a": [],
        }

    # MP3 presets
    mp3_presets: list[dict[str, Any]] = []
    for key, label, badge, kbps in MP3_TIERS:
        est_bytes = int((kbps * 1000 / 8) * duration) if duration > 0 else None
        mp3_presets.append(
            {
                "id": key,
                "resolution": key,
                "format_id": "",
                "label": label,
                "badge": badge,
                "container": "MP3",
                "codec": f"LAME MP3 · {kbps} kbps · Cover Art + Tags",
                "estimated_bytes": est_bytes,
                "estimated_mb": round(est_bytes / (1024 * 1024), 1) if est_bytes else None,
                "estimated_size": f"~{format_bytes(est_bytes)}" if est_bytes else "Size varies",
                "requires_ffmpeg": True,
                "ffmpeg_ready": ffmpeg_installed,
            }
        )

    # M4A presets
    m4a_presets: list[dict[str, Any]] = []
    seen_abrs: set[int] = set()
    sorted_m4a = sorted(m4a_audio, key=audio_sort_key, reverse=True)
    for idx, fmt in enumerate(sorted_m4a):
        abr = int(round(float(fmt.get("abr") or fmt.get("tbr") or 0)))
        if abr <= 0 or abr in seen_abrs:
            continue
        seen_abrs.add(abr)
        est_bytes = _estimate_format_bytes(fmt, duration)
        m4a_presets.append(
            {
                "id": "best" if idx == 0 else str(fmt.get("format_id") or abr),
                "resolution": "best" if idx == 0 else str(fmt.get("format_id") or abr),
                "format_id": str(fmt.get("format_id") or ""),
                "label": f"M4A · {abr} kbps" + (" (Best Original)" if idx == 0 else ""),
                "badge": "ORIGINAL" if idx == 0 else "COMPACT",
                "container": "M4A",
                "codec": f"AAC {abr} kbps · Native Stream + Cover Art",
                "estimated_bytes": est_bytes,
                "estimated_mb": round(est_bytes / (1024 * 1024), 1) if est_bytes else None,
                "estimated_size": f"~{format_bytes(est_bytes)}" if est_bytes else "Size varies",
                "requires_ffmpeg": True,
                "ffmpeg_ready": ffmpeg_installed,
            }
        )
        if len(m4a_presets) >= 3:
            break

    if not m4a_presets:
        m4a_source = best_m4a or best_any_audio
        m4a_bytes = (
            _estimate_format_bytes(m4a_source, duration)
            if m4a_source
            else (int((128_000 / 8) * duration) if duration > 0 else None)
        )
        m4a_presets.append(
            {
                "id": "best",
                "resolution": "best",
                "format_id": "",
                "label": "M4A · Best Original Audio",
                "badge": "ORIGINAL",
                "container": "M4A",
                "codec": "AAC · Best Original + Cover Art",
                "estimated_bytes": m4a_bytes,
                "estimated_mb": round(m4a_bytes / (1024 * 1024), 1) if m4a_bytes else None,
                "estimated_size": f"~{format_bytes(m4a_bytes)}" if m4a_bytes else "Size varies",
                "requires_ffmpeg": True,
                "ffmpeg_ready": ffmpeg_installed,
            }
        )

    top_mp3 = mp3_presets[0]
    top_m4a = m4a_presets[0]
    audio_presets = [
        {
            **top_mp3,
            "id": "mp3",
            "resolution": "mp3",
            "label": "MP3 (320kbps)",
            "badge": "HQ MP3",
            "codec": "320 kbps · Cover Art + Tags",
        },
        {
            **top_m4a,
            "id": "m4a",
            "resolution": "m4a",
            "label": "M4A (Best Original Audio)",
        },
    ]

    return {
        "video": video_presets,
        "mp4": video_presets,
        "audio": audio_presets,
        "mp3": mp3_presets,
        "m4a": m4a_presets,
    }


def _normalize_entry(
    entry: dict[str, Any],
    source_url: str,
    ffmpeg_installed: bool,
    clip_index: int = 1,
    parent_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Normalize a single yt-dlp info dict (YouTube, X/Twitter, or Instagram) into our unified schema."""
    is_twitter = _is_twitter_entry(entry, source_url) or (
        parent_info is not None and _is_twitter_entry(parent_info, source_url)
    )
    is_instagram = (not is_twitter) and (
        _is_instagram_entry(entry, source_url)
        or (parent_info is not None and _is_instagram_entry(parent_info, source_url))
    )
    if is_twitter:
        platform_name: PlatformName = "twitter"
    elif is_instagram:
        platform_name = "instagram"
    else:
        platform_name = detect_platform(entry.get("webpage_url") or source_url)

    is_gif, has_audio = _detect_silent_gif(entry, is_twitter=is_twitter)
    presets = build_quality_presets(
        entry,
        ffmpeg_installed=ffmpeg_installed,
        is_twitter=is_twitter,
        is_instagram=is_instagram,
        is_gif=is_gif,
        has_audio=has_audio,
    )

    thumbnail_url = _pick_best_thumbnail(entry) or (
        _pick_best_thumbnail(parent_info) if parent_info else None
    )
    thumbnail_proxy = (
        f"/api/thumbnail?url={urllib.parse.quote(thumbnail_url, safe='')}"
        if thumbnail_url
        else None
    )
    preview_url = _pick_preview_stream_url(entry, is_twitter=is_twitter, is_instagram=is_instagram)
    preview_proxy = (
        f"/api/stream-preview?url={urllib.parse.quote(preview_url, safe='')}"
        if preview_url
        else None
    )

    uploader = entry.get("uploader") or (parent_info or {}).get("uploader") or ""
    uploader_id = (
        entry.get("uploader_id")
        or entry.get("channel")
        or (parent_info or {}).get("uploader_id")
        or (parent_info or {}).get("channel")
        or ""
    )
    raw_title = entry.get("title") or (parent_info or {}).get("title") or ""
    description = entry.get("description") or (parent_info or {}).get("description") or ""
    item_id = str(entry.get("id") or (parent_info or {}).get("id") or "")

    if is_twitter:
        title = clean_tweet_title(raw_title, uploader_id=uploader_id, tweet_id=item_id)
        if uploader and uploader_id and uploader.lower() != uploader_id.lower():
            channel_name = f"{uploader} (@{uploader_id})"
        elif uploader_id:
            channel_name = f"@{uploader_id}"
        else:
            channel_name = uploader or "X User"
        extractor_label = "X / Twitter"
    elif is_instagram:
        handle = (
            entry.get("channel")
            or entry.get("uploader_id")
            or (parent_info or {}).get("channel")
            or (parent_info or {}).get("uploader_id")
            or ""
        ).lstrip("@")
        title = clean_instagram_title(
            raw_title,
            description=description,
            uploader_id=handle,
            shortcode=item_id,
        )
        if uploader and handle and uploader.lower() != handle.lower():
            channel_name = f"{uploader} (@{handle})"
        elif handle:
            channel_name = f"@{handle}"
        else:
            channel_name = uploader or "Instagram User"
        extractor_label = _instagram_content_label(entry, source_url)
        uploader_id = handle
    else:
        title = raw_title or "Untitled Video"
        channel_name = entry.get("channel") or uploader or "Unknown Channel"
        extractor_label = entry.get("extractor_key") or entry.get("extractor") or "YouTube"

    duration_sec = entry.get("duration")
    return {
        "clip_index": clip_index,
        "id": item_id,
        "platform": platform_name,
        "title": title,
        "channel": channel_name,
        "uploader_id": uploader_id or None,
        "channel_url": entry.get("channel_url") or entry.get("uploader_url"),
        "duration": duration_sec,
        "duration_formatted": format_duration(duration_sec),
        "view_count": entry.get("view_count"),
        "like_count": entry.get("like_count") or (parent_info or {}).get("like_count"),
        "comment_count": entry.get("comment_count") or (parent_info or {}).get("comment_count"),
        "repost_count": entry.get("repost_count") or (parent_info or {}).get("repost_count"),
        "upload_date": entry.get("upload_date") or (parent_info or {}).get("upload_date"),
        "webpage_url": entry.get("webpage_url") or (parent_info or {}).get("webpage_url") or source_url,
        "extractor": extractor_label,
        "thumbnail": thumbnail_url,
        "thumbnail_proxy": thumbnail_proxy,
        "prefer_thumbnail_proxy": is_instagram,
        "preview_url": preview_url,
        "preview_proxy": preview_proxy,
        "prefer_preview_proxy": is_instagram,
        "is_portrait": _is_portrait_entry(entry),
        "has_audio": has_audio,
        "is_gif": is_gif,
        "formats": presets,
    }


def extract_video_info(url: str, cookies_browser: str | None = None) -> dict[str, Any]:
    """Fetch metadata and deduplicated quality presets for YouTube, X/Twitter, or Instagram URLs."""
    clean_url = validate_media_url(url, resolve_redirects=True)
    if yt_dlp is None:
        raise RuntimeError("yt-dlp Python package is not installed.")

    url_platform = detect_platform(clean_url)
    effective_cookies = resolve_cookies_browser(cookies_browser)
    if is_instagram_story_url(clean_url) and not effective_cookies:
        raise RuntimeError(
            "Instagram Stories require login cookies. "
            "Pass `--cookies chrome` (or firefox/edge/safari), or pick a browser in the Web UI's cookies selector."
        )

    opts = base_ydl_opts(cookies_browser=cookies_browser)
    opts["skip_download"] = True
    # Allow multi-video tweets and Instagram carousels while keeping YouTube playlists disabled
    if url_platform in ("twitter", "instagram"):
        opts["noplaylist"] = False

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(clean_url, download=False)
    except Exception as exc:
        raise RuntimeError(clean_ytdlp_error(exc)) from exc

    if not info:
        raise RuntimeError("Could not retrieve video metadata.")

    ffmpeg_installed = bool(shutil.which("ffmpeg"))
    is_twitter = url_platform == "twitter" or _is_twitter_entry(info, clean_url)
    is_instagram = (not is_twitter) and (url_platform == "instagram" or _is_instagram_entry(info, clean_url))

    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
        if not (is_twitter or is_instagram):
            raise RuntimeError(
                "Playlist URLs are not supported in bulk mode. Please provide an individual video URL."
            )
        # Filter out photo-only slides in mixed Instagram carousels
        video_entries = [
            e
            for e in entries
            if (e.get("formats") or e.get("url"))
            and (e.get("ext") or "").lower() not in ("jpg", "jpeg", "png", "webp")
        ]
        if not video_entries:
            site = "Instagram post" if is_instagram else "X/Twitter post"
            raise RuntimeError(f"This {site} does not contain any downloadable videos.")

        clips = [
            _normalize_entry(
                entry,
                source_url=clean_url,
                ffmpeg_installed=ffmpeg_installed,
                clip_index=idx,
                parent_info=info,
            )
            for idx, entry in enumerate(video_entries, start=1)
        ]
        primary = dict(clips[0])
        primary["is_multi_clip"] = len(clips) > 1
        primary["clip_count"] = len(clips)
        primary["clips"] = clips
        return primary

    if info.get("is_live"):
        raise RuntimeError(
            "This video is currently live. Wait until the broadcast ends to download it."
        )

    primary = _normalize_entry(
        info,
        source_url=clean_url,
        ffmpeg_installed=ffmpeg_installed,
        clip_index=1,
    )
    primary["is_multi_clip"] = False
    primary["clip_count"] = 1
    primary["clips"] = [dict(primary)]
    return primary


# ---------------------------------------------------------------------------
# FFmpeg Animated GIF Export Helper
# ---------------------------------------------------------------------------


def _convert_mp4_to_gif(input_mp4: Path, output_gif: Path) -> Path:
    """Convert a short video/Twitter GIF MP4 into a crisp palette-optimized looping .gif."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("FFmpeg is required to export animated .gif files.")

    vf = "fps=15,scale='min(640,iw)':-1:flags=lanczos,split[s0][s1];[s0]palettegen=stats_mode=diff[p];[s1][p]paletteuse=dither=bayer:bayer_scale=3"
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-i",
            str(input_mp4),
            "-vf",
            vf,
            "-loop",
            "0",
            str(output_gif),
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if proc.returncode != 0 or not output_gif.is_file():
        err_tail = (proc.stderr or "").strip().splitlines()[-1:] or ["FFmpeg GIF conversion failed."]
        raise RuntimeError(f"Could not convert to animated GIF: {err_tail[0]}")
    return output_gif


# ---------------------------------------------------------------------------
# Unified Download Execution (YouTube + X/Twitter, Multi-Clip, GIF, Cookies)
# ---------------------------------------------------------------------------


def download_media(
    url: str,
    format_type: str = "mp4",
    quality: str = "1080",
    save_dir: str | Path | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
    *,
    clip_index: int | None = None,
    format_id: str | None = None,
    cookies_browser: str | None = None,
) -> dict[str, Any]:
    """Download video, audio, or animated GIF from YouTube, X/Twitter, or Instagram with live progress callbacks."""
    clean_url = validate_media_url(url, resolve_redirects=True)
    if yt_dlp is None:
        raise RuntimeError("yt-dlp is not installed.")

    dest_dir = resolve_save_dir(save_dir)
    refresh_windows_path()
    ffmpeg_installed = bool(shutil.which("ffmpeg"))
    url_platform = detect_platform(clean_url)

    if is_instagram_story_url(clean_url) and not resolve_cookies_browser(cookies_browser):
        raise RuntimeError(
            "Instagram Stories require login cookies. "
            "Pass `--cookies chrome` (or firefox/edge/safari), or pick a browser in the Web UI's cookies selector."
        )

    fmt_norm = format_type.strip().lower()
    q_clean = (quality or "").strip().lower()
    is_gif_export = fmt_norm == "gif" or q_clean == "gif"
    is_audio = (not is_gif_export) and fmt_norm in ("audio", "mp3", "m4a")

    if (is_audio or is_gif_export) and not ffmpeg_installed:
        raise RuntimeError(
            "FFmpeg is required for audio extraction and animated GIF export. "
            "Run `ytdl-f doctor` for exact install instructions."
        )

    def emit(payload: dict[str, Any]) -> None:
        if on_event is not None:
            on_event(payload)

    last_emit_time = 0.0
    stream_index = 0
    seen_files: set[str] = set()
    final_filepath: str | None = None
    max_percent_sent = 0.0

    def progress_hook(d: dict[str, Any]) -> None:
        nonlocal last_emit_time, stream_index, final_filepath, max_percent_sent

        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("Download cancelled by user.")

        status = d.get("status")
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

            if now - last_emit_time < 0.08 and (raw_pct is None or raw_pct < 99.5):
                return
            last_emit_time = now

            is_two_stream = (not is_audio) and (not is_gif_export) and url_platform != "twitter" and ffmpeg_installed
            if raw_pct is not None:
                if is_two_stream:
                    display_pct = raw_pct * 0.88 if stream_index <= 1 else (88.0 + raw_pct * 0.10)
                else:
                    display_pct = raw_pct * 0.96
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
                else ("Downloading audio stream..." if is_audio else "Downloading video stream...")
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
            if is_audio:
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
            elif is_gif_export:
                emit(
                    {
                        "status": "merging",
                        "percent": 97.0,
                        "speed": "",
                        "eta": "00:00",
                        "filename": Path(fname).name if fname else "",
                        "message": "Converting to animated GIF with FFmpeg...",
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
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("Download cancelled by user.")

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

    opts = base_ydl_opts(cookies_browser=cookies_browser)
    opts["overwrites"] = True
    opts["progress_hooks"] = [progress_hook]
    opts["postprocessor_hooks"] = [postprocessor_hook]

    # Target specific clip inside a multi-video tweet or Instagram carousel when requested
    clip_suffix = ""
    if url_platform in ("twitter", "instagram"):
        opts["noplaylist"] = False
        target_clip = clip_index if (clip_index and clip_index >= 1) else 1
        opts["playlist_items"] = str(target_clip)
        if clip_index and clip_index >= 1:
            clip_suffix = f" [clip {clip_index}]"

    expected_ext = ".mp4"
    temp_dir_obj: tempfile.TemporaryDirectory[str] | None = None
    work_dir = dest_dir

    if is_gif_export:
        temp_dir_obj = tempfile.TemporaryDirectory(prefix="ytdl_f_gif_")
        work_dir = Path(temp_dir_obj.name)
        expected_ext = ".gif"
        quality_label = "Animated GIF"
        opts["format"] = "b[ext=mp4]/bv*+ba/b"
        opts["outtmpl"] = str(work_dir / "%(title).100B.%(ext)s")
    elif is_audio:
        if fmt_norm == "m4a" or (fmt_norm == "audio" and q_clean == "m4a"):
            audio_codec = "m4a"
            expected_ext = ".m4a"
            if q_clean and q_clean not in ("best", "m4a"):
                opts["format"] = f"{q_clean}/bestaudio[ext=m4a]/bestaudio/best"
            else:
                opts["format"] = "bestaudio[ext=m4a]/bestaudio/best"
            preferred_quality = "0"
            quality_label = "M4A (Best Original Audio)"
        else:
            audio_codec = "mp3"
            expected_ext = ".mp3"
            opts["format"] = "bestaudio/best"
            if q_clean in ("320", "192", "128"):
                preferred_quality = q_clean
                quality_label = f"MP3 ({q_clean}kbps)"
            else:
                preferred_quality = "0"
                quality_label = "MP3 (320kbps)"

        opts["writethumbnail"] = True
        opts["outtmpl"] = str(dest_dir / f"%(title).110B{clip_suffix}.%(ext)s")
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": audio_codec,
                "preferredquality": preferred_quality,
                "nopostoverwrites": False,
            },
            {
                "key": "FFmpegThumbnailsConvertor",
                "format": "jpg",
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
    else:
        fmt_id_clean = (format_id or "").strip()
        if fmt_id_clean and re.fullmatch(r"[A-Za-z0-9._-]+", fmt_id_clean):
            opts["format"] = f"{fmt_id_clean}/bv*+ba[ext=m4a]/bv*+ba/b"
            res_suffix = f" ({q_clean}p)" if q_clean.isdigit() else ""
            quality_label = f"{q_clean}p MP4" if q_clean.isdigit() else "Best MP4"
        elif q_clean.isdigit():
            res_int = int(q_clean)
            if url_platform == "twitter":
                opts["format"] = f"b[ext=mp4][height<={res_int}]/bv*[height<={res_int}]+ba/b[height<={res_int}]/b"
                opts["format_sort"] = [f"res:{res_int}", "proto:https", "ext:mp4", "tbr"]
            elif ffmpeg_installed:
                opts["format"] = "bv*+ba[ext=m4a]/bv*+ba/b"
                opts["format_sort"] = [
                    f"res:{res_int}",
                    "fps",
                    "proto:https",
                    "vcodec:h264",
                    "acodec:m4a",
                    "ext:mp4:m4a",
                ]
            else:
                opts["format"] = f"b[ext=mp4][height<={res_int}]/b[height<={res_int}]/b"
                opts["format_sort"] = [f"res:{res_int}", "proto:https", "ext:mp4"]
            quality_label = f"{res_int}p MP4"
            res_suffix = f" ({res_int}p)"
        else:
            if url_platform == "twitter":
                opts["format"] = "b[ext=mp4]/bv*+ba/b"
                opts["format_sort"] = ["res", "proto:https", "ext:mp4", "tbr"]
            elif ffmpeg_installed:
                opts["format"] = "bv*+ba[ext=m4a]/bv*+ba/b"
                opts["format_sort"] = [
                    "res",
                    "fps",
                    "proto:https",
                    "vcodec:h264",
                    "acodec:m4a",
                    "ext:mp4:m4a",
                ]
            else:
                opts["format"] = "b[ext=mp4]/b"
            quality_label = "Best MP4"
            res_suffix = ""

        opts["outtmpl"] = str(dest_dir / f"%(title).100B{clip_suffix}{res_suffix}.%(ext)s")
        if ffmpeg_installed:
            opts["merge_output_format"] = "mp4"
            opts["postprocessors"] = [
                {
                    "key": "FFmpegMetadata",
                    "add_chapters": True,
                    "add_metadata": True,
                }
            ]

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            raw_info = ydl.extract_info(clean_url, download=True)
            # Unwrap single-entry playlist returned for Twitter multi-video posts
            info = raw_info
            if isinstance(raw_info, dict) and raw_info.get("_type") == "playlist":
                entries = [e for e in (raw_info.get("entries") or []) if isinstance(e, dict)]
                if entries:
                    info = entries[0]

            # Guard against audio extraction on silent Twitter GIFs
            if is_audio and isinstance(info, dict):
                is_tw = url_platform == "twitter" or _is_twitter_entry(info, clean_url)
                _, has_audio = _detect_silent_gif(info, is_twitter=is_tw)
                if not has_audio:
                    raise RuntimeError("This X/Twitter post is a silent GIF with no audio track.")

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
                for cand in (prepared.with_suffix(expected_ext), prepared):
                    if cand.exists():
                        resolved_path = cand
                        break

            if resolved_path is None or not resolved_path.exists():
                raise RuntimeError("Download finished, but the output file could not be located.")

            resolved_path = resolved_path.resolve()

            # Build clean human-readable filename (handles Twitter t.co links & Instagram @handle prefixes)
            is_tw = url_platform == "twitter" or (isinstance(info, dict) and _is_twitter_entry(info, clean_url))
            is_ig = (not is_tw) and (
                url_platform == "instagram" or (isinstance(info, dict) and _is_instagram_entry(info, clean_url))
            )
            raw_title = (info or {}).get("title") or resolved_path.stem
            if is_tw:
                display_title = clean_tweet_title(
                    raw_title,
                    uploader_id=(info or {}).get("uploader_id"),
                    tweet_id=str((info or {}).get("id") or ""),
                )
            elif is_ig:
                ig_handle = (
                    (info or {}).get("channel")
                    or (info or {}).get("uploader_id")
                    or ""
                ).lstrip("@")
                ig_caption = clean_instagram_title(
                    raw_title,
                    description=(info or {}).get("description"),
                    uploader_id=ig_handle,
                    shortcode=str((info or {}).get("id") or ""),
                )
                display_title = (
                    f"@{ig_handle} - {ig_caption}"
                    if (ig_handle and not ig_caption.lower().startswith(f"@{ig_handle.lower()}"))
                    else ig_caption
                )
            else:
                display_title = raw_title

            if is_gif_export:
                emit(
                    {
                        "status": "merging",
                        "percent": 98.5,
                        "speed": "",
                        "eta": "00:00",
                        "filename": "",
                        "message": "Encoding crisp palette GIF with FFmpeg...",
                    }
                )
                safe_stem = sanitize_filename(f"{display_title}{clip_suffix}")
                gif_dest = (dest_dir / f"{safe_stem}.gif").resolve()
                resolved_path = _convert_mp4_to_gif(resolved_path, gif_dest)
            else:
                if is_tw or is_ig:
                    res_tag = f" ({q_clean}p)" if (not is_audio and q_clean.isdigit()) else ""
                    desired_stem = sanitize_filename(f"{display_title}{clip_suffix}{res_tag}")
                else:
                    desired_stem = sanitize_filename(resolved_path.stem)
                safe_target = resolved_path.with_name(f"{desired_stem}{resolved_path.suffix}")
                if safe_target != resolved_path:
                    try:
                        if safe_target.exists():
                            safe_target.unlink()
                        resolved_path.rename(safe_target)
                        resolved_path = safe_target
                    except OSError:
                        pass

            size_bytes = resolved_path.stat().st_size
            result = {
                "status": "done",
                "percent": 100.0,
                "speed": "",
                "eta": "00:00",
                "filename": resolved_path.name,
                "filepath": str(resolved_path),
                "save_dir": str(resolved_path.parent),
                "size_bytes": size_bytes,
                "size_formatted": format_bytes(size_bytes),
                "format_type": "gif" if is_gif_export else ("audio" if is_audio else "video"),
                "quality": quality_label,
                "title": display_title,
                "platform": "twitter" if is_tw else ("instagram" if is_ig else url_platform),
                "download_url": f"/api/file/{urllib.parse.quote(resolved_path.name, safe='')}",
            }
            emit(result)
            return result
    except DownloadCancelled:
        raise
    except Exception as exc:
        raise RuntimeError(clean_ytdlp_error(exc)) from exc
    finally:
        if temp_dir_obj is not None:
            temp_dir_obj.cleanup()
