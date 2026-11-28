# TubeVault — Local YouTube Video & Audio Downloader

A fast, private, self-hosted YouTube video & audio downloader designed to run exclusively on your local machine (`localhost`). The entire application lives in just **two files** — a single-file FastAPI backend (`server.py`) and a zero-dependency monochrome developer-style web UI (`index.html`).

## Features

- **Two-file architecture:** `server.py` (FastAPI + Uvicorn + `yt-dlp`) and `index.html` (inline HTML, CSS, vanilla JS, inline SVGs — zero build tools or CDN dependencies).
- **4K / 2K / 1080p MP4 Downloads:** Automatically merges high-resolution H.264/best compatible video + AAC/M4A audio into clean `.mp4` files using FFmpeg.
- **High-Quality Audio Extraction:** Download **MP3 (320kbps)** or **M4A (Best Original Audio)** with embedded thumbnail artwork and metadata tags.
- **Modern YouTube Support:** Built-in `deno` / `node` JavaScript runtime detection and `ejs:github` support for YouTube signature challenges.
- **Live SSE Progress:** Real-time percentage, download speed, ETA, FFmpeg merge status badge, and clean cancellation.
- **Native Integration:** Customizable download folder (persisted in `localStorage`), one-click **Show in Folder** (Explorer / Finder / Linux file manager), and direct browser **Download File**.
- **Adaptive UI:** Automatic OS dark/light theme with manual override, clipboard paste-to-fetch, skeleton shimmer states, and live engine health checks.

---

## Quick Start

### 1. Clone the repository
```bash
git clone https://github.com/Firrizq/yt-downloader.git
cd yt-downloader
```

### 2. Install FFmpeg & a JS Runtime (`deno` or `node`)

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

> **Note:** If you already have **Node.js** installed, Deno is optional — the backend automatically uses whichever JS runtime is available.

### 3. Run the app

**Option A — Using [`uv`](https://docs.astral.sh/uv/) (easiest, zero manual `pip` setup):**
```bash
uv run server.py
```

**Option B — Using standard Python 3.10+:**
```bash
python -m venv .venv

# Activate the virtual environment:
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

pip install fastapi uvicorn yt-dlp
python server.py
```

### 4. Open in your browser
Navigate to **http://127.0.0.1:8000**

---

## Configuration

| Environment Variable | Default | Description |
| --- | --- | --- |
| `YTDL_HOST` | `127.0.0.1` | Host interface to bind. Keep `127.0.0.1` for local-only use. |
| `YTDL_PORT` | `8000` | Port for the local web server. |

Example (custom port):
```bash
# macOS / Linux
YTDL_PORT=8080 uv run server.py

# Windows PowerShell
$env:YTDL_PORT="8080"; uv run server.py
```

---

## Project Structure

```text
.
├── server.py      # Single-file FastAPI backend (yt-dlp, FFmpeg muxing, SSE progress, file actions)
├── index.html     # Single-file frontend UI (inline HTML, CSS, vanilla JS — zero external CDNs)
├── README.md      # Setup & usage documentation
└── .gitignore     # Ignores Python caches, virtualenvs, and accidental media files
```

---

## Troubleshooting

- **YouTube fails to fetch or download a video:** YouTube frequently updates its player/signatures. Update `yt-dlp`:
  - With `uv`: `uv run --upgrade server.py`
  - With `pip`: `pip install -U yt-dlp`
- **Windows `winget` permission error (`not permitted from an administrator context`):** Run `winget install Gyan.FFmpeg DenoLand.Deno` in a normal (non-Administrator) PowerShell window instead of an elevated one.
- **Missing tools banner after installing FFmpeg/Deno:** Click **Re-check** in the UI. On Windows, `server.py` refreshes `PATH` directly from the Windows Registry automatically. On macOS/Linux, open a new terminal and restart `server.py`.
- **Privacy & Legal Note:** This tool is intended strictly for personal, local use with content you have permission to download.
