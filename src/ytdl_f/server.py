"""Local FastAPI Web UI backend (`ytdl-f ui`) sharing the core ytdl_f engine."""

from __future__ import annotations

import asyncio
import errno
import ipaddress
import json
import mimetypes
import os
import platform
import re
import socket
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from ytdl_f import __version__
from ytdl_f.config import get_default_download_dir
from ytdl_f.engine import (
    DownloadCancelled,
    detect_dependencies,
    download_media,
    extract_video_info,
    resolve_save_dir,
    validate_media_url,
)

def _resolve_index_html() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "ytdl_f" / "index.html"
        if bundled.is_file():
            return bundled
    return Path(__file__).resolve().parent / "index.html"


INDEX_HTML_PATH = _resolve_index_html()
DOWNLOADED_FILES: dict[str, Path] = {}
ALLOWED_SAVE_DIRS: set[Path] = {get_default_download_dir().resolve()}

app = FastAPI(
    title="ytdl-f Local Web UI",
    version=__version__,
    docs_url=None,
    redoc_url=None,
)


class InfoRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    cookies_browser: str | None = None


class OpenFolderRequest(BaseModel):
    filepath: str | None = None
    filename: str | None = None
    save_dir: str | None = None


@app.get("/", response_class=HTMLResponse)
async def serve_index() -> HTMLResponse:
    if not INDEX_HTML_PATH.exists():
        raise HTTPException(status_code=500, detail="Bundled index.html not found.")
    return HTMLResponse(content=INDEX_HTML_PATH.read_text(encoding="utf-8"))


@app.get("/api/health")
async def api_health(refresh: bool = Query(default=False)) -> dict[str, Any]:
    return await asyncio.to_thread(detect_dependencies, refresh)


@app.post("/api/info")
async def api_info(payload: InfoRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            extract_video_info,
            payload.url,
            cookies_browser=payload.cookies_browser,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/thumbnail")
async def api_thumbnail(url: str = Query(..., min_length=8, max_length=2048)) -> Response:
    try:
        validated = validate_media_url(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    parsed = urllib.parse.urlparse(validated)
    if parsed.scheme != "https":
        raise HTTPException(status_code=400, detail="Only HTTPS thumbnails are supported.")

    def _fetch_image() -> tuple[bytes, str]:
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


ALLOWED_PREVIEW_HOST_SUFFIXES: tuple[str, ...] = (
    ".cdninstagram.com",
    ".fbcdn.net",
    "video.twimg.com",
)


def _is_allowed_preview_host(hostname: str) -> bool:
    host = (hostname or "").lower()
    return any(
        host == suffix.lstrip(".") or host.endswith(suffix)
        for suffix in ALLOWED_PREVIEW_HOST_SUFFIXES
    )


@app.get("/api/stream-preview")
async def api_stream_preview(
    request: Request,
    url: str = Query(..., min_length=8, max_length=4096),
) -> StreamingResponse:
    """SSRF-safe HTTP Range-forwarding media proxy for Instagram/X inline Watch-While-Downloading."""
    try:
        validated = validate_media_url(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    parsed = urllib.parse.urlparse(validated)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not _is_allowed_preview_host(hostname):
        raise HTTPException(status_code=403, detail="Host is not allowed for inline stream preview.")

    def _open_upstream():
        try:
            infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
            for info_item in infos:
                ip = ipaddress.ip_address(info_item[4][0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                    raise HTTPException(status_code=403, detail="Blocked private stream address.")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Could not resolve media stream host.") from exc

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "*/*",
        }
        range_hdr = request.headers.get("range")
        if range_hdr and re.fullmatch(r"bytes=\d*-\d*", range_hdr.strip()):
            headers["Range"] = range_hdr.strip()

        req = urllib.request.Request(validated, headers=headers)
        try:
            resp = urllib.request.urlopen(req, timeout=12)
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Could not load inline stream preview.") from exc

        content_type = (resp.headers.get("Content-Type") or "video/mp4").split(";")[0].strip()
        if not (content_type.startswith("video/") or content_type == "application/octet-stream"):
            resp.close()
            raise HTTPException(status_code=415, detail="Upstream URL is not a video stream.")

        resp_headers: dict[str, str] = {
            "Accept-Ranges": resp.headers.get("Accept-Ranges") or "bytes",
            "Cache-Control": "private, max-age=300",
        }
        if resp.headers.get("Content-Length"):
            resp_headers["Content-Length"] = resp.headers["Content-Length"]
        if resp.headers.get("Content-Range"):
            resp_headers["Content-Range"] = resp.headers["Content-Range"]
        return resp, getattr(resp, "status", 200), content_type, resp_headers

    upstream, status_code, media_type, resp_headers = await asyncio.to_thread(_open_upstream)

    async def stream_chunks():
        try:
            while True:
                if await request.is_disconnected():
                    break
                chunk = await asyncio.to_thread(upstream.read, 65536)
                if not chunk:
                    break
                yield chunk
        finally:
            try:
                upstream.close()
            except Exception:
                pass

    return StreamingResponse(
        stream_chunks(),
        status_code=status_code,
        media_type=media_type,
        headers=resp_headers,
    )


@app.get("/api/download")
async def api_download(
    request: Request,
    url: str = Query(..., min_length=1, max_length=2048),
    format_type: Literal["video", "audio", "gif"] = Query(default="video"),
    resolution: str = Query(default="1080"),
    save_dir: str | None = Query(default=None),
    clip_index: int | None = Query(default=None, ge=1, le=20),
    format_id: str | None = Query(default=None, max_length=64),
    cookies_browser: str | None = Query(default=None, max_length=32),
) -> StreamingResponse:
    def sse_encode(payload: dict[str, Any]) -> str:
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    async def event_stream():
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        cancel_event = threading.Event()

        def emit(event: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, event)

        def worker() -> None:
            try:
                result = download_media(
                    url=url,
                    format_type=format_type,
                    quality=resolution,
                    save_dir=save_dir,
                    on_event=emit,
                    cancel_event=cancel_event,
                    clip_index=clip_index,
                    format_id=format_id,
                    cookies_browser=cookies_browser,
                )
                resolved_path = Path(result["filepath"]).resolve()
                DOWNLOADED_FILES[resolved_path.name] = resolved_path
                ALLOWED_SAVE_DIRS.add(resolved_path.parent)
            except DownloadCancelled:
                emit({"status": "cancelled", "message": "Download cancelled."})
            except Exception as exc:
                emit({"status": "error", "message": str(exc)})
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        threading.Thread(target=worker, daemon=True).start()

        try:
            while True:
                if await request.is_disconnected():
                    cancel_event.set()
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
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
    if not filename or Path(filename).name != filename or "/" in filename or "\\" in filename:
        return None

    registered = DOWNLOADED_FILES.get(filename)
    if registered and registered.is_file():
        return registered

    ALLOWED_SAVE_DIRS.add(get_default_download_dir().resolve())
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
        ALLOWED_SAVE_DIRS.add(get_default_download_dir().resolve())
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
            ALLOWED_SAVE_DIRS.add(target_dir)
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
            folder = target_dir or (target_file.parent if target_file else get_default_download_dir())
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


class PortBindError(RuntimeError):
    """Raised when the requested host/port cannot be bound cleanly."""


def _can_bind(host: str, port: int) -> tuple[bool, OSError | None]:
    """Probe whether (host, port) can be bound without conflicting with an active listener."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        return False, exc

    af, socktype, proto, _, sockaddr = infos[0]
    with socket.socket(af, socktype, proto) as sock:
        try:
            sock.bind(sockaddr)
            return True, None
        except OSError as exc:
            return False, exc


def _pick_ephemeral_port(host: str) -> int | None:
    try:
        infos = socket.getaddrinfo(host, 0, type=socket.SOCK_STREAM)
        af, socktype, proto, _, sockaddr = infos[0]
        with socket.socket(af, socktype, proto) as sock:
            sock.bind(sockaddr)
            return int(sock.getsockname()[1])
    except OSError:
        return None


def find_available_port(
    host: str,
    preferred_port: int,
    allow_fallback: bool = True,
    max_tries: int = 20,
) -> tuple[int, bool]:
    """Return (port, fell_back) or raise PortBindError with an actionable message."""
    if not (1 <= preferred_port <= 65535):
        raise PortBindError(f"Invalid port {preferred_port}. Port must be between 1 and 65535.")

    ok, err = _can_bind(host, preferred_port)
    if ok:
        return preferred_port, False

    in_use_errnos = {errno.EADDRINUSE, 48, 98, 10048}
    perm_errnos = {errno.EACCES, 13, 10013}
    err_no = getattr(err, "errno", None)

    if err_no in perm_errnos:
        raise PortBindError(
            f"Permission denied binding to {host}:{preferred_port}. "
            "Try a port above 1024 (e.g. `ytdl-f ui --port 8000`)."
        )

    if err_no not in in_use_errnos:
        raise PortBindError(f"Cannot bind to {host}:{preferred_port} ({err}).")

    # Find the next available port either for automatic fallback or as a suggestion
    candidate: int | None = None
    for offset in range(1, max_tries + 1):
        p = preferred_port + offset
        if p > 65535:
            break
        if _can_bind(host, p)[0]:
            candidate = p
            break
    if candidate is None:
        candidate = _pick_ephemeral_port(host)

    if allow_fallback and candidate is not None:
        return candidate, True

    hint = f"Try another port: ytdl-f ui --port {candidate}" if candidate else "Close the app using that port or choose another with --port."
    raise PortBindError(f"Port {preferred_port} is already in use on {host}. {hint}")


def run_server(host: str = "127.0.0.1", port: int = 8000) -> None:
    print(f"\n  ytdl-f web UI running at http://{host}:{port}\n")
    health = detect_dependencies()
    if health["all_ok"]:
        deps = health["dependencies"]
        print(
            f"  [ok] yt-dlp {deps['yt_dlp']['version']} | "
            f"ffmpeg {deps['ffmpeg']['version']} | "
            f"js: {deps['js_runtime']['active']}"
        )
    else:
        print(f"  [warn] missing: {', '.join(health['missing'])}")
        print(f"  install: {health['install_commands']['recommended']}")
    print(f"  default folder: {get_default_download_dir()}\n")
    uvicorn.run(app, host=host, port=port, log_level="info")
