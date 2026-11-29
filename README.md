# ytdl-f

A fast, cross-platform **YouTube video & audio downloader CLI** with a built-in **monochrome local Web UI**, powered by `yt-dlp`, `ffmpeg`, and `mutagen`.

Type `ytdl-f mp4 <url>`, pick a quality by number, and the file downloads straight to your saved folder — or run `ytdl-f ui --open` for the keyboard-first browser interface with an inline **watch-while-downloading** video player.

```text
$ ytdl-f mp4 https://www.youtube.com/watch?v=aqz-KE-bpKQ

  Big Buck Bunny 60fps 4K - Official Blender Foundation Short Film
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

- **True 4K / 2K / 1080p MP4 Downloads:** Resolution-first stream selection (`2160p`, `1440p`, `1080p`, `720p`, `480p`, `360p`, including 2:1 ultrawide and vertical Shorts) preferring direct HTTPS streams and H.264 where available, merged losslessly with AAC/M4A via FFmpeg.
- **High-Quality Audio Extraction:** `mp3` (`320` / `192` / `128` kbps) and original `m4a` with automatic JPEG thumbnail conversion, cover art embedding (`mutagen`), and metadata/chapter tagging.
- **Modern YouTube Support:** Automatic `deno` / `node` JavaScript runtime detection and `ejs:github` support for YouTube signature challenges.
- **First-Run Persistent Config:** Prompts once for your default download folder and remembers it across sessions (`%APPDATA%\ytdl-f\config.json` on Windows, `~/.config/ytdl-f/config.json` on macOS/Linux).
- **Monochrome Developer Web UI (`ytdl-f ui`):**
  - Zero external CDN dependencies, automatic + manual Dark/Light theme, live SSE progress with ASCII telemetry, and native **Show in Folder** / **Download File** actions.
  - **Watch While Downloading:** Built-in privacy-enhanced YouTube player (`youtube-nocookie.com`) so you can watch the video uninterrupted while large 4K downloads run.
  - **Local Media Playback:** Play completed `.mp4`, `.mp3`, and `.m4a` files directly inside the UI straight from disk.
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
# Download video as MP4 (interactive numbered quality selector)
ytdl-f mp4 <url>

# Extract audio as MP3 (choose 320 / 192 / 128 kbps; embeds cover art & tags)
ytdl-f mp3 <url>

# Download original M4A audio (embeds cover art & tags)
ytdl-f m4a <url>

# Non-interactive flags: pick resolution/bitrate/index, override folder, or accept default
ytdl-f mp4 <url> -q 1080
ytdl-f mp3 <url> -q 320 -o ~/Music
ytdl-f mp4 <url> -y

# View or change your saved default download folder anytime
ytdl-f config
ytdl-f config --set ~/Videos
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

- **Watch while downloading:** Click the video thumbnail, click **`▶ watch while downloading`** during an active transfer, or press **`w`** to open the inline video player without interrupting your download.
- **Play downloaded files:** Click **`Play`** on any entry in **Session Downloads** to preview local `.mp4`, `.mp3`, or `.m4a` files directly in the browser.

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
    ├── cli.py                     # Interactive CLI (`mp4`, `mp3`, `m4a`, `config`, `doctor`, `ui`)
    ├── config.py                  # Cross-platform persistent download folder config
    ├── engine.py                  # Core yt-dlp, FFmpeg, EJS runtime & quality preset engine
    ├── server.py                  # Local FastAPI backend for `ytdl-f ui` (SSE progress, port fallback, file actions)
    └── index.html                 # Self-contained monochrome dev TUI frontend + inline media player
```

---

## Development & Releases (Maintainer Guide)

### Local Editable Install
```bash
git clone https://github.com/Firrizq/yt-downloader.git
cd yt-downloader
uv tool install --editable --force .
ytdl-f doctor
```

### Automated Releases & Homebrew Tap Sync
Pushing a `v*` tag triggers [.github/workflows/release.yml](.github/workflows/release.yml), which:
1. Builds and smoke-tests standalone binaries for **macOS (arm64 + x64)**, **Linux (x64)**, and **Windows (x64)**.
2. Generates `SHA256SUMS.txt` and publishes the GitHub Release.
3. Automatically commits the updated `Formula/ytdl-f.rb` to [`Firrizq/homebrew-tap`](https://github.com/Firrizq/homebrew-tap) when the `HOMEBREW_TAP_TOKEN` repository secret is configured (fine-grained PAT scoped to `Firrizq/homebrew-tap` with `Contents: Read and write`).

To cut a new release:
```bash
# 1. Bump version in pyproject.toml and src/ytdl_f/__init__.py
# 2. Commit, tag, and push:
git add .
git commit -m "chore: release v1.0.3"
git push origin main
git tag v1.0.3
git push origin v1.0.3
```

---

## Troubleshooting

- **macOS Homebrew says `Your Command Line Tools are too outdated`:** Update Xcode Command Line Tools (`sudo rm -rf /Library/Developer/CommandLineTools && sudo xcode-select --install`), then re-run `brew install Firrizq/tap/ytdl-f`.
- **Windows `winget` permission error (`not permitted from an administrator context`):** Run `winget install Gyan.FFmpeg DenoLand.Deno` in a regular (non-Administrator) PowerShell window.
- **FFmpeg installed on Windows but not detected:** `ytdl-f` automatically refreshes `PATH` from the Windows Registry on startup and on **Re-check** / `ytdl-f doctor`.
- **Port `8000` already in use:** `ytdl-f ui` automatically switches to the next available port (`8001+`), or you can specify one explicitly with `ytdl-f ui --port 8080`.
- **YouTube fetch/download stops working later:** YouTube changes frequently — upgrade `ytdl-f` (or `yt-dlp`) to pull the latest extractors.

> **Note:** Intended strictly for personal, local use with content you have permission to download.
