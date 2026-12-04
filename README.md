# ytdl-f

A fast, cross-platform **YouTube, X (Twitter) & Instagram video/audio downloader CLI** with a built-in **monochrome local Web UI**, powered by `yt-dlp`, `ffmpeg`, and `mutagen`.

Type `ytdl-f mp4 <url>` for YouTube, X/Twitter, or Instagram Reels/Posts/Carousels, pick a quality by number, and the file downloads straight to your saved folder — or run `ytdl-f ui --open` for the keyboard-first browser interface with an inline **watch-while-downloading** video player.

```text
$ ytdl-f mp4 https://www.youtube.com/watch?v=aqz-KE-bpKQ

  Big Buck Bunny 60fps 4K - Official Blender Foundation Short Film  [Youtube]
  Blender · 00:10:35 · 24.5M views
  out: C:\Users\you\Downloads

  [1]  2160p (4K)          MP4 · AV1 + AAC 60fps              ~709 MB
  [2]  1440p (2K)          MP4 · AV1 + AAC 60fps              ~327 MB
  [3]  1080p (Full HD)     MP4 · H.264 + AAC 60fps            ~275 MB ← default
  [4]  720p (HD)           MP4 · H.264 + AAC 60fps            ~173 MB
  [5]  480p                MP4 · H.264 + AAC                 ~56.2 MB
  [6]  360p                MP4 · H.264 + AAC                 ~27.2 MB

  Select quality [1-6] (Enter = 1080p (Full HD), q = cancel): 3
  [████████████████████████] 100.0%  14.2 MiB/s  ETA 00:00
  ✓ Saved C:\Users\you\Downloads\Big Buck Bunny 60fps 4K (1080p).mp4 (275.4 MB)
```

---

## Features

- **YouTube + X (Twitter) + Instagram Support:**
  - **YouTube:** `youtube.com`, `youtu.be`, Shorts, Music — resolution-first 4K/2K/1080p MP4 with direct HTTPS streams & H.264 preference.
  - **X (Twitter):** `x.com`, `twitter.com`, `mobile.twitter.com`, mirror links (`fxtwitter.com`, `vxtwitter.com`, `fixupx.com`, `fixvx.com`), multi-video posts, and silent Twitter GIFs (MP4 or palette `.gif`).
  - **Instagram:** Reels (`/reel/`), Posts (`/p/`), Carousels (multi-video posts, automatically skipping photo-only slides), Stories (`/stories/`, with `--cookies`), mobile `/share/` redirect links, and mirror links (`ddinstagram.com`, `kkinstagram.com`, `vxinstagram.com`). Clean `@handle - caption (1080p).mp4` filenames prevent collisions.
- **Multi-Clip Posts & Carousels:** Interactive clip picker (`[1]`, `[2]`, …, `[A] All`) in CLI (`--clip <N|all>`) and inline clip-switcher tabs in the Web UI.
- **High-Quality Audio & GIF Export:** `mp3` (`320` / `192` / `128` kbps) and original `m4a` with automatic JPEG thumbnail conversion, cover art embedding (`mutagen`), and metadata/chapter tagging, plus `ytdl-f gif` for crisp two-pass FFmpeg looping GIFs.
- **Optional Browser Cookies (`--cookies`):** Opt-in local cookie reading (`chrome`, `edge`, `firefox`, `brave`, `safari`, `opera`, `vivaldi`) for Instagram Stories/Posts and age-restricted/NSFW X & YouTube videos — off by default, zero credentials stored.
- **Monochrome Developer Web UI (`ytdl-f ui`):**
  - Zero external CDN dependencies, automatic + manual Dark/Light theme, live SSE progress with ASCII telemetry, and native **Show in Folder** / **Download File** actions.
  - **Watch While Downloading:** Inline `youtube-nocookie.com` embed for YouTube, direct HTML5 `<video>` for X/Twitter, and Range-proxied portrait-aware HTML5 `<video>` for Instagram Reels & Posts (avoiding Meta CORP blocking).
  - **Local Media Playback:** Play completed `.mp4`, `.mp3`, `.m4a`, and `.gif` files directly inside the UI straight from disk.
  - **Smart Port Handling:** Automatically switches to the next available port (`8001`, `8002`, …) if port `8000` is already in use.

---

## Install (Windows, macOS, Linux)

### macOS & Linux — Homebrew (Recommended)
Automatically installs `ytdl-f` along with **FFmpeg** and **Deno**:
```bash
brew install Firrizq/tap/ytdl-f
```

### Windows, macOS & Linux — `uv` / `pipx` / `pip`
1. Install `ytdl-f`:
   ```bash
   # With uv (recommended)
   uv tool install git+https://github.com/Firrizq/yt-downloader.git

   # Or with pipx / pip
   pipx install git+https://github.com/Firrizq/yt-downloader.git
   pip install git+https://github.com/Firrizq/yt-downloader.git
   ```
   *(Standalone prebuilt binaries for Windows, macOS, and Linux are also attached to every [GitHub Release](https://github.com/Firrizq/yt-downloader/releases/latest).)*

2. Install **FFmpeg** and a JS runtime (**Deno** or **Node.js**) if you didn't install via Homebrew:
   - **Windows** *(run in a regular, **non-Administrator** PowerShell)*:
     ```powershell
     winget install Gyan.FFmpeg DenoLand.Deno
     ```
   - **macOS**:
     ```bash
     brew install ffmpeg deno
     ```
   - **Linux (Ubuntu / Debian)**:
     ```bash
     sudo apt install -y ffmpeg && curl -fsSL https://deno.land/install.sh | sh
     ```

> If you already have **Node.js** installed, Deno is optional — `ytdl-f` detects either automatically.

### Upgrading
- **Homebrew:** `brew update && brew upgrade ytdl-f`
- **`uv`:** `uv tool install --force git+https://github.com/Firrizq/yt-downloader.git`
- **`pipx`:** `pipx upgrade ytdl-f`

---

## CLI Usage

```bash
# Download YouTube, X/Twitter, or Instagram Reel/Post as MP4 (interactive numbered quality picker)
ytdl-f mp4 https://www.youtube.com/watch?v=aqz-KE-bpKQ
ytdl-f mp4 https://x.com/user/status/1234567890
ytdl-f mp4 https://www.instagram.com/reel/CODE/
ytdl-f mp4 https://ddinstagram.com/reel/CODE/

# Multi-video tweet or Instagram Carousel: pick interactively or specify clip / all
ytdl-f mp4 https://www.instagram.com/p/CODE/ --clip 2
ytdl-f mp4 https://www.instagram.com/p/CODE/ --clip all

# Instagram Stories or login-gated / NSFW posts using local browser cookies
ytdl-f mp4 https://www.instagram.com/stories/user/123456/ --cookies chrome
ytdl-f mp4 https://x.com/user/status/1234567890 --cookies firefox

# Export a Twitter GIF or short Reel/clip as a looping animated .gif
ytdl-f gif https://x.com/user/status/1234567890

# Extract audio as MP3 (320 / 192 / 128 kbps) or original M4A (with cover art & tags)
ytdl-f mp3 https://www.instagram.com/reel/CODE/
ytdl-f m4a https://youtu.be/dQw4w9WgXcQ

# Non-interactive flags: pick resolution/bitrate/index, override folder, or accept default
ytdl-f mp4 <url> -q 1080
ytdl-f mp3 <url> -q 320 -o ~/Music
ytdl-f mp4 <url> -y

# View or change saved default download folder & browser cookies anytime
ytdl-f config
ytdl-f config --set ~/Videos
ytdl-f config --cookies firefox
ytdl-f config --clear-cookies
ytdl-f config --show
ytdl-f config --reset

# Verify yt-dlp, FFmpeg, Deno/Node, and config paths
ytdl-f doctor

# Launch the local monochrome Web UI (auto-picks next free port if 8000 is busy)
ytdl-f ui --open
ytdl-f ui --port 8080
```

---

## Local Web UI (`ytdl-f ui`)

Run `ytdl-f ui --open` to launch the local web interface on `127.0.0.1` (default port `8000`, automatically falling back to `8001+` if busy):

- **Watch while downloading:** Click the thumbnail, click **`▶ watch while downloading`** during a transfer, or press **`w`** to play YouTube (`youtube-nocookie.com`), X/Twitter (direct HTML5 `<video>`), or Instagram Reels/Posts (Range-proxied portrait-aware HTML5 `<video>`) uninterrupted while downloading.
- **Multi-clip switcher:** Multi-video tweets & Instagram Carousels show compact `clip 1`, `clip 2`, … chips right inside the Stream Inspector.
- **Play downloaded files:** Click **`Play`** on any entry in **Session Downloads** to preview local `.mp4`, `.mp3`, `.m4a`, or `.gif` files directly in the browser.
- **Cookies selector:** Optional `cookies:` dropdown in the `out:` strip (`off` by default) for Instagram Stories/Posts and age-restricted X & YouTube videos.

### Keyboard Shortcuts *(outside text inputs)*

| Key | Action |
| --- | --- |
| `/` | Focus URL input |
| `v` / `a` | Switch between `video/mp4` and `audio/mp3·m4a` |
| `1`–`6` | Select quality preset |
| `d` | Start download |
| `w` | Toggle inline video player |
| `Esc` | Blur input or dismiss error |

### Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `YTDL_HOST` | `127.0.0.1` | Host interface for `ytdl-f ui` (keep `127.0.0.1` for local-only use) |
| `YTDL_PORT` | `8000` | Explicit port for `ytdl-f ui` |
| `YTDL_F_CONFIG_DIR` | OS default | Override directory for `config.json` |

---

## Project Structure

```text
.
├── .github/workflows/release.yml  # Builds macOS/Linux/Windows binaries, publishes Releases & updates Homebrew Tap
├── pyproject.toml                 # Package metadata, dependencies, and `ytdl-f` CLI entry point
├── README.md
└── src/ytdl_f/
    ├── __init__.py                # Package version
    ├── __main__.py                # `python -m ytdl_f` entrypoint
    ├── cli.py                     # Interactive CLI (`mp4`, `mp3`, `m4a`, `gif`, `config`, `doctor`, `ui`)
    ├── config.py                  # Cross-platform persistent download folder & cookies config
    ├── engine.py                  # Core YouTube + X/Twitter + Instagram engine, presets, GIF & EJS runtime
    ├── server.py                  # Local FastAPI backend (SSE progress, Range stream proxy, port fallback, file actions)
    └── index.html                 # Self-contained monochrome dev TUI frontend + portrait-aware media player
```

---

## Troubleshooting

- **Instagram says `login required` or `empty media response` (or when downloading Stories):** Instagram aggressively limits anonymous requests. Pass `--cookies chrome` (or `firefox`/`edge`/`safari`) in CLI, or pick a browser in the `cookies:` dropdown in `ytdl-f ui`. On Windows, if Chrome locks its cookie database, close Chrome completely or use `--cookies firefox`.
- **X/Twitter says post requires login (NSFW / age-restricted):** Pass `--cookies chrome` (or `firefox`/`edge`/`safari`) or enable Cookies in the Web UI.
- **macOS Homebrew says `Your Command Line Tools are too outdated`:** Update Xcode Command Line Tools (`sudo rm -rf /Library/Developer/CommandLineTools && sudo xcode-select --install`), then re-run `brew install Firrizq/tap/ytdl-f`.
- **Windows `winget` permission error (`not permitted from an administrator context`):** Run `winget install Gyan.FFmpeg DenoLand.Deno` in a regular (non-Administrator) PowerShell window.
- **Port `8000` already in use:** `ytdl-f ui` automatically switches to the next available port (`8001+`), or pass `--port 8080`.
- **A platform stops extracting later:** YouTube, X, and Instagram change frequently — upgrade `ytdl-f` to pull the latest `yt-dlp` extractors.

> **Note:** Intended strictly for personal, local use with content you have permission to download.
