"""Interactive monochrome CLI for ytdl-f."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any

from ytdl_f import __version__
from ytdl_f.config import (
    DEFAULT_DOWNLOAD_DIR,
    config_exists,
    get_config_path,
    get_default_download_dir,
    load_config,
    save_config,
)
from ytdl_f.engine import (
    DownloadCancelled,
    detect_dependencies,
    download_media,
    extract_video_info,
    format_views,
    resolve_save_dir,
)


# ---------------------------------------------------------------------------
# Terminal Styling (Monochrome + Functional Status Colors, NO_COLOR aware)
# ---------------------------------------------------------------------------


def _enable_utf8_and_ansi() -> tuple[bool, bool]:
    """Return (use_color, use_unicode) safely across Windows/macOS/Linux terminals."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if os.name == "nt":
        # Enable ANSI virtual terminal processing on Windows 10/11 consoles
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            pass

    is_tty = sys.stdout.isatty()
    use_color = is_tty and not os.environ.get("NO_COLOR")
    enc = (getattr(sys.stdout, "encoding", None) or "").lower()
    use_unicode = "utf" in enc
    return use_color, use_unicode


USE_COLOR, USE_UNICODE = _enable_utf8_and_ansi()


def _c(code: str, text: str) -> str:
    if not USE_COLOR:
        return text
    return f"\033[{code}m{text}\033[0m"


def bold(text: str) -> str:
    return _c("1", text)


def dim(text: str) -> str:
    return _c("2", text)


def ok_text(text: str) -> str:
    return _c("32", text)


def warn_text(text: str) -> str:
    return _c("33", text)


def err_text(text: str) -> str:
    return _c("31", text)


def _ascii_bar(percent: float, width: int = 24) -> str:
    clamped = max(0.0, min(100.0, float(percent)))
    filled = int(round((clamped / 100.0) * width))
    fill_ch = "█" if USE_UNICODE else "#"
    empty_ch = "░" if USE_UNICODE else "-"
    return f"[{fill_ch * filled}{empty_ch * (width - filled)}] {clamped:5.1f}%"


def _clear_progress_line() -> None:
    cols = shutil.get_terminal_size((80, 20)).columns
    sys.stdout.write("\r" + (" " * max(1, cols - 1)) + "\r")
    sys.stdout.flush()


# ---------------------------------------------------------------------------
# First-Run Onboarding & Config Command
# ---------------------------------------------------------------------------


def _prompt_download_dir(current_default: Path) -> Path:
    while True:
        try:
            raw = input(f"  Default download folder [{current_default}]: ").strip()
        except EOFError:
            raw = ""
        target = raw or str(current_default)
        try:
            saved = save_config(target)
            return Path(saved["download_dir"])
        except (ValueError, OSError) as exc:
            print(f"  {err_text('error:')} {exc}")


def ensure_first_run_setup(skip_prompt: bool = False) -> Path:
    """Prompt the user once on first launch to pick their default download path."""
    if config_exists():
        return get_default_download_dir()

    if skip_prompt or not sys.stdin.isatty():
        saved = save_config(DEFAULT_DOWNLOAD_DIR)
        return Path(saved["download_dir"])

    print()
    print(f"  {bold('ytdl-f')} {dim(f'v{__version__} · first-time setup')}")
    print(dim("  " + ("─" * 44 if USE_UNICODE else "-" * 44)))
    chosen = _prompt_download_dir(DEFAULT_DOWNLOAD_DIR)
    check = "✓" if USE_UNICODE else "[ok]"
    print(f"  {ok_text(check)} Saved default path: {bold(str(chosen))}")
    print(f"  {dim(f'Config file: {get_config_path()}')}")

    health = detect_dependencies()
    if not health["all_ok"]:
        print()
        print(f"  {warn_text('!')} Missing tools: {', '.join(health['missing'])}")
        print(f"    Install: {bold(health['install_commands']['recommended'])}")
    print()
    return chosen


def cmd_config(args: argparse.Namespace) -> int:
    if args.reset:
        saved = save_config(DEFAULT_DOWNLOAD_DIR)
        print(f"{ok_text('ok')} Default download folder reset to: {bold(saved['download_dir'])}")
        return 0

    if args.set_dir:
        try:
            saved = save_config(args.set_dir)
        except (ValueError, OSError) as exc:
            print(f"{err_text('error:')} {exc}", file=sys.stderr)
            return 1
        print(f"{ok_text('ok')} Default download folder set to: {bold(saved['download_dir'])}")
        return 0

    if args.show or not sys.stdin.isatty():
        cfg = load_config()
        print(f"download_dir : {cfg['download_dir']}")
        print(f"config_file  : {get_config_path()}")
        return 0

    current = get_default_download_dir()
    print()
    print(f"  {bold('ytdl-f config')}")
    print(f"  {dim(f'Config file: {get_config_path()}')}")
    chosen = _prompt_download_dir(current)
    check = "✓" if USE_UNICODE else "[ok]"
    print(f"  {ok_text(check)} Updated default folder: {bold(str(chosen))}")
    print()
    return 0


# ---------------------------------------------------------------------------
# Doctor Command
# ---------------------------------------------------------------------------


def cmd_doctor(_args: argparse.Namespace) -> int:
    health = detect_dependencies(refresh=True)
    deps = health["dependencies"]
    cfg = load_config()

    plat = health["platform"]
    print()
    print(f"  {bold('ytdl-f doctor')} {dim(f'v{__version__} · {plat}')}")
    print(dim("  " + ("─" * 48 if USE_UNICODE else "-" * 48)))

    def _row(name: str, ok: bool, detail: str, path: str | None) -> None:
        mark = ok_text("[ok] ") if ok else err_text("[err]")
        loc = f"  {dim(path)}" if path else ""
        print(f"  {mark} {name:<10} {detail}{loc}")

    yt = deps["yt_dlp"]
    _row("yt-dlp", yt["installed"], yt["version"] or "not installed", yt["path"])

    ff = deps["ffmpeg"]
    _row("ffmpeg", ff["installed"], ff["version"] or "not found in PATH", ff["path"])

    js = deps["js_runtime"]
    if js["installed"]:
        active = js["active"]
        _row("js-runtime", True, f"{active} {js[active]['version'] or ''}".strip(), js[active]["path"])
    else:
        _row("js-runtime", False, "no deno or node found in PATH", None)

    print()
    print(f"  {dim('download_dir :')} {cfg['download_dir']}")
    print(f"  {dim('config_file  :')} {get_config_path()}")

    if not health["all_ok"]:
        print()
        for w in health["warnings"]:
            print(f"  {warn_text('!')} {w}")
        print(f"  Install command: {bold(health['install_commands']['recommended'])}")
        print()
        return 1

    print()
    print(f"  {ok_text('All engine dependencies are ready.')}")
    print()
    return 0


# ---------------------------------------------------------------------------
# Interactive Download Command: `ytdl-f [mp4|mp3|m4a] <url>`
# ---------------------------------------------------------------------------


def _select_preset(
    presets: list[dict[str, Any]],
    mode: str,
    requested_quality: str | None,
    auto_yes: bool,
) -> dict[str, Any] | None:
    if not presets:
        return None

    # Default index: 1080p for mp4 if available, else first option (highest quality)
    default_idx = 0
    if mode == "mp4":
        for i, p in enumerate(presets):
            if p["id"] == "1080":
                default_idx = i
                break

    # Non-interactive override via -q / --quality
    if requested_quality:
        q = requested_quality.strip().lower().rstrip("p")
        if q.isdigit():
            q_num = int(q)
            # Match exact resolution id first (e.g. 1080, 720, 320), else 1-based index
            for p in presets:
                if p["id"].lower() == q:
                    return p
            if 1 <= q_num <= len(presets):
                return presets[q_num - 1]
        for p in presets:
            if p["id"].lower() == q or q in p["label"].lower():
                return p
        raise ValueError(
            f"Quality '{requested_quality}' not found. Available: "
            + ", ".join(p["id"] for p in presets)
        )

    if auto_yes or not sys.stdin.isatty():
        return presets[default_idx]

    # Print clean numbered quality table
    print()
    for i, p in enumerate(presets, start=1):
        num = bold(f"[{i}]")
        label = f"{p['label']:<18}"
        fps = f" {p['fps']}fps" if p.get("fps") else ""
        spec = dim(f"{p['container']} · {p['codec']}{fps}")
        size = p.get("estimated_size") or ""
        warn = warn_text(" [needs ffmpeg]") if (p.get("requires_ffmpeg") and not p.get("ffmpeg_ready")) else ""
        marker = ok_text(" ← default") if (i - 1 == default_idx) else ""
        print(f"  {num}  {label}  {spec:<38}  {size:>10}{warn}{marker}")

    print()
    default_label = presets[default_idx]["label"]
    while True:
        try:
            choice = input(
                f"  Select quality [1-{len(presets)}] (Enter = {default_label}, q = cancel): "
            ).strip().lower()
        except EOFError:
            return presets[default_idx]

        if choice == "":
            return presets[default_idx]
        if choice in ("q", "quit", "exit"):
            return None
        if choice.isdigit():
            idx = int(choice)
            if 1 <= idx <= len(presets):
                return presets[idx - 1]
        print(f"  {err_text('Invalid choice.')} Enter a number between 1 and {len(presets)}, or 'q' to cancel.")


def cmd_download(args: argparse.Namespace) -> int:
    mode: str = args.mode.lower()
    url: str = args.url

    default_dir = ensure_first_run_setup(skip_prompt=bool(args.out or args.yes))
    try:
        dest_dir = resolve_save_dir(args.out or default_dir)
    except ValueError as exc:
        print(f"{err_text('error:')} {exc}", file=sys.stderr)
        return 1

    # Warn early if audio mode and FFmpeg is missing
    health = detect_dependencies()
    if mode in ("mp3", "m4a") and not health["dependencies"]["ffmpeg"]["installed"]:
        print(f"{err_text('error:')} FFmpeg is required for {mode.upper()} extraction.", file=sys.stderr)
        print(f"Install: {bold(health['install_commands']['recommended'])}", file=sys.stderr)
        return 1

    sys.stdout.write(dim("  Fetching stream info..."))
    sys.stdout.flush()
    try:
        info = extract_video_info(url)
    except (ValueError, RuntimeError) as exc:
        _clear_progress_line()
        print(f"{err_text('error:')} {exc}", file=sys.stderr)
        return 1

    _clear_progress_line()
    print()
    print(f"  {bold(info['title'])}")
    meta_parts = [info["channel"], info["duration_formatted"]]
    views = format_views(info.get("view_count"))
    if views:
        meta_parts.append(views)
    print(f"  {dim(' · '.join(meta_parts))}")
    print(f"  {dim('out:')} {dest_dir}")

    presets = info["formats"].get(mode) or []
    try:
        chosen = _select_preset(presets, mode=mode, requested_quality=args.quality, auto_yes=args.yes)
    except ValueError as exc:
        print(f"{err_text('error:')} {exc}", file=sys.stderr)
        return 1

    if chosen is None:
        print(dim("  Cancelled."))
        return 0

    print()
    cancel_event = threading.Event()
    is_tty = sys.stdout.isatty()

    def on_event(ev: dict[str, Any]) -> None:
        status = ev.get("status")
        if not is_tty:
            if status == "merging":
                print(f"  {ev.get('message') or 'Merging with FFmpeg...'}")
            return

        if status == "downloading":
            bar = _ascii_bar(ev.get("percent") or 0.0)
            speed = ev.get("speed") or "--"
            eta = ev.get("eta") or "--:--"
            line = f"  {bar}  {speed:<12}  ETA {eta:<8}"
            sys.stdout.write("\r" + line)
            sys.stdout.flush()
        elif status == "merging":
            bar = _ascii_bar(ev.get("percent") or 99.0)
            msg = ev.get("message") or "Merging with FFmpeg..."
            _clear_progress_line()
            sys.stdout.write(f"\r  {warn_text(bar)}  {warn_text(msg)}")
            sys.stdout.flush()

    try:
        result = download_media(
            url=info.get("webpage_url") or url,
            format_type=mode,
            quality=chosen["resolution"],
            save_dir=dest_dir,
            on_event=on_event,
            cancel_event=cancel_event,
        )
    except KeyboardInterrupt:
        cancel_event.set()
        if is_tty:
            _clear_progress_line()
        print(f"\n  {warn_text('Cancelled.')}", file=sys.stderr)
        return 130
    except DownloadCancelled:
        if is_tty:
            _clear_progress_line()
        print(f"  {warn_text('Cancelled.')}", file=sys.stderr)
        return 130
    except (ValueError, RuntimeError) as exc:
        if is_tty:
            _clear_progress_line()
        print(f"\n{err_text('error:')} {exc}", file=sys.stderr)
        return 1

    if is_tty:
        _clear_progress_line()
    check = "✓" if USE_UNICODE else "[ok]"
    size_label = f"({result['size_formatted']})"
    print(f"  {ok_text(check)} Saved {bold(result['filepath'])} {dim(size_label)}")
    print()
    return 0


# ---------------------------------------------------------------------------
# Web UI Subcommand: `ytdl-f ui`
# ---------------------------------------------------------------------------


def cmd_ui(args: argparse.Namespace) -> int:
    ensure_first_run_setup(skip_prompt=True)
    try:
        from ytdl_f.server import PortBindError, find_available_port, run_server
    except ImportError as exc:
        print(
            f"{err_text('error:')} Web UI requires fastapi and uvicorn ({exc}).",
            file=sys.stderr,
        )
        return 1

    env_port_raw = os.environ.get("YTDL_PORT", "").strip()
    if args.port is not None:
        preferred_port = args.port
        allow_fallback = False
    elif env_port_raw.isdigit():
        preferred_port = int(env_port_raw)
        allow_fallback = False
    else:
        preferred_port = 8000
        allow_fallback = True

    try:
        actual_port, fell_back = find_available_port(
            host=args.host,
            preferred_port=preferred_port,
            allow_fallback=allow_fallback,
        )
    except PortBindError as exc:
        print(f"{err_text('error:')} {exc}", file=sys.stderr)
        return 1

    if fell_back:
        print(
            f"\n  {warn_text('note:')} Port {preferred_port} is already in use — "
            f"using port {bold(str(actual_port))} instead."
        )

    if args.open_browser:
        url = f"http://{args.host}:{actual_port}"
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    run_server(host=args.host, port=actual_port)
    return 0


# ---------------------------------------------------------------------------
# Argument Parser & Entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ytdl-f",
        description="Fast local YouTube video & audio downloader CLI (+ optional local web UI).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  ytdl-f mp4 https://www.youtube.com/watch?v=aqz-KE-bpKQ\n"
            "  ytdl-f mp3 https://youtu.be/dQw4w9WgXcQ\n"
            "  ytdl-f m4a https://youtu.be/dQw4w9WgXcQ -o ~/Music\n"
            "  ytdl-f config\n"
            "  ytdl-f doctor\n"
            "  ytdl-f ui --open\n"
        ),
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    sub = parser.add_subparsers(dest="command", metavar="<command>")

    for mode, help_text in (
        ("mp4", "Download video as MP4 (interactive quality picker)"),
        ("mp3", "Extract audio as MP3 with cover art & metadata"),
        ("m4a", "Download original M4A audio with cover art & metadata"),
    ):
        p = sub.add_parser(mode, help=help_text)
        p.add_argument("url", help="YouTube or supported media URL")
        p.add_argument("-o", "--out", help="Override output folder for this download")
        p.add_argument(
            "-q",
            "--quality",
            help="Skip prompt by specifying resolution/bitrate (e.g. 1080, 720, 320) or option number (1-6)",
        )
        p.add_argument(
            "-y",
            "--yes",
            action="store_true",
            help="Skip interactive prompts and use default quality/path",
        )
        p.set_defaults(mode=mode, func=cmd_download)

    p_cfg = sub.add_parser("config", help="View or change the default download folder")
    p_cfg.add_argument("--set", dest="set_dir", help="Set default download folder non-interactively")
    p_cfg.add_argument("--reset", action="store_true", help="Reset download folder to ~/Downloads")
    p_cfg.add_argument("--show", action="store_true", help="Print current config and exit")
    p_cfg.set_defaults(func=cmd_config)

    p_doc = sub.add_parser("doctor", help="Check yt-dlp, FFmpeg, and JS runtime (Deno/Node) status")
    p_doc.set_defaults(func=cmd_doctor)

    p_ui = sub.add_parser("ui", help="Launch the local monochrome web interface on localhost")
    p_ui.add_argument("--host", default=os.environ.get("YTDL_HOST", "127.0.0.1"), help="Bind host (default: 127.0.0.1)")
    p_ui.add_argument("--port", type=int, default=None, help="Port (default: 8000, auto-switches if busy)")
    p_ui.add_argument("--open", dest="open_browser", action="store_true", help="Open web UI in default browser")
    p_ui.set_defaults(func=cmd_ui)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not getattr(args, "func", None):
        if not config_exists() and sys.stdin.isatty():
            ensure_first_run_setup()
        parser.print_help()
        return 0

    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print(f"\n  {warn_text('Cancelled.')}", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
