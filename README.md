# ytdl-f

A fast, cross-platform **YouTube video & audio downloader CLI** (with an optional local monochrome web UI) powered by `yt-dlp` and `ffmpeg`.

Type `ytdl-f mp4 <url>`, pick a quality by number, and the file downloads straight to your configured folder.

```text
$ ytdl-f mp4 https://www.youtube.com/watch?v=aqz-KE-bpKQ

  Big Buck Bunny 60fps 4K - Official Blender Foundation Short Film
  Blender · 00:10:35 · 24.5M views
  out: C:\Users\you\Downloads

  [1]  2160p (4K)          MP4 · AV1 + AAC 60fps             ~2.10 GB
  [2]  1440p (2K)          MP4 · VP9 + AAC 60fps             ~1.07 GB
  [3]  1080p (Full HD)     MP4 · H.264 + AAC 60fps            ~591 MB ← default
  [4]  720p (HD)           MP4 · H.264 + AAC 60fps            ~374 MB
  [5]  480p                MP4 · H.264 + AAC                  ~127 MB
  [6]  360p                MP4 · H.264 + AAC                 ~90.9 MB

  Select quality [1-6] (Enter = 1080p (Full HD), q = cancel): 3
  [████████████████████████] 100.0%  14.2 MiB/s  ETA 00:00
  ✓ Saved C:\Users\you\Downloads\Big Buck Bunny 60fps 4K (1080p).mp4 (584.2 MB)
```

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
   *(You can also download the standalone `ytdl-f-windows-x64.zip` from [GitHub Releases](https://github.com/Firrizq/yt-downloader/releases/latest).)*

2. Install FFmpeg & a JS Runtime (`deno` or `node`) if you didn't install via Homebrew:
   - **Windows** *(in a regular, non-Administrator PowerShell)*:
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

---

## Usage

On the **first time** you run `ytdl-f`, it prompts you once for your default download folder and saves it to:
- **Windows:** `%APPDATA%\ytdl-f\config.json`
- **macOS / Linux:** `~/.config/ytdl-f/config.json`

### Commands

```bash
# Download video as MP4 (interactive numbered quality selector)
ytdl-f mp4 <url>

# Extract audio as MP3 (choose 320 / 192 / 128 kbps; embeds cover art & tags)
ytdl-f mp3 <url>

# Download original M4A audio (embeds cover art & tags)
ytdl-f m4a <url>

# Skip interactive prompt (specify resolution, bitrate, or option number)
ytdl-f mp4 <url> -q 1080
ytdl-f mp3 <url> -q 320 -o ~/Music
ytdl-f mp4 <url> -y

# Change or view default download folder anytime
ytdl-f config
ytdl-f config --set ~/Videos
ytdl-f config --reset

# Check yt-dlp, FFmpeg, and Deno/Node status
ytdl-f doctor

# Launch the optional local monochrome Web UI (http://127.0.0.1:8000)
ytdl-f ui --open
```

---

## Publishing to Package Managers (Maintainer Guide)

### PyPI (`uv tool install ytdl-f` / `pipx install ytdl-f`)
```bash
uv build
uv publish
```

### Homebrew Tap (`brew install Firrizq/tap/ytdl-f`)
1. Create a repo named `Firrizq/homebrew-tap` with `Formula/ytdl-f.rb`:
   ```ruby
   class YtdlF < Formula
     include Language::Python::Virtualenv

     desc "Fast local YouTube video & audio downloader CLI"
     homepage "https://github.com/Firrizq/yt-downloader"
     url "https://github.com/Firrizq/yt-downloader/archive/refs/tags/v1.0.0.tar.gz"
     sha256 "<TARBALL_SHA256>"
     license "MIT"

     depends_on "python@3.13"
     depends_on "ffmpeg"
     depends_on "deno"

     def install
       virtualenv_install_with_resources
     end

     test do
       assert_match "ytdl-f", shell_output("#{bin}/ytdl-f --version")
     end
   end
   ```
2. Users on macOS/Linux install with `brew install Firrizq/tap/ytdl-f` (FFmpeg & Deno install automatically!).

---

## Development

```bash
git clone https://github.com/Firrizq/yt-downloader.git
cd yt-downloader
uv tool install --editable .
ytdl-f doctor
```

### Updating `yt-dlp`
YouTube changes frequently — upgrade anytime with:
```bash
uv tool upgrade ytdl-f
```
