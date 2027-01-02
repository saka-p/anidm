# Ani-dm

A native Linux GTK4 / libadwaita anime discovery, streaming, and download manager that organizes your downloads into a Jellyfin-ready (or flat) library.

## Features

- **Home Discovery:** Hero Spotlight carousel with background banner pre-warming, personalized **Because You Watched** recommendations, seasonal / trending / upcoming / genre shelves, **Continue Watching** shelf, and **Plan to Watch** bookmarks shelf.
- **Filtered Browse & Search:** Search by title or actively browse the AniList catalog with **Genre**, **Season**, **Year**, **Format**, and **Sort** filters plus pagination.
- **Dual Backends with Auto-Fallback:** Switch globally in Preferences or per-show right on `EpisodePage` between **`ani-cli`** (`miruro.cx` + `yt-dlp`, fast, zero FlareSolverr, one-click streaming via `mpv`/`vlc` with softsubs) and **`animepahe`** (cached `cf_clearance` reuse and local catalog search), with automatic fallback when a show or mirror fails, **Preferred Quality** (`Best` / `1080p` / `720p` / `480p`), and 1–3 concurrent downloads.
- **Streaming-Style Episode Pages:** 16:9 episode cards with accurate per-season episode titles and TVDB screencaps via AniZip (with season-guarded AniList fallback), click-anywhere-on-bar selection with a floating **Download** toast, live per-card progress bars, related season navigation, **Plan to Watch**, and **Auto-Download** toggles.
- **Intro / Outro Auto-Skipper & Jellyfin MP4 Chapters:** Cross-episode Chromaprint (`fpcalc`) audio fingerprinting + AniSkip v2 fallback, lossless `ffmpeg` `Intro`/`Outro` MP4 chapter embedding for Jellyfin's **Chapter Segments Provider**, and a bundled `mpv` Lua script (`anidm_skip.lua`) with a clickable / `[Tab]` Skip Intro pill and optional Auto-Skip mode.
- **Interactive Download Queue Popover:** Native GNOME header queue popover showing active progress (`%`, speed, ETA), Up Next queue, failed jobs with error reason and per-item Retry, completed downloads, and Pause / Stop / Clear / per-item Cancel controls.
- **Continue Watching, MPRIS, Jellyfin & AniList Sync:** Background session D-Bus MPRIS monitor tracks local files and `ani-cli` streams with timestamp resume, two-way **Jellyfin Server Sync** keeps watch history synchronized with TV/Jellyfin clients, and optional **AniList Account Sync** pushes watched progress and syncs **Plan to Watch** bookmarks.
- **Library, New Episode Alerts & One-Click Auto-Download Sync:** Jellyfin-compatible or flat library scanning, **Plan to Watch** bookmark grid, batched AniList **`+N new`** badges, headless sync CLI (`python3 -m anidm.sync`), and a one-click **Hourly background sync (systemd)** toggle right in Preferences.
- **Keyboard Shortcuts:** `Ctrl+F` (Search), `Ctrl+1..4` (Tabs), `Alt+Left` / `Esc` (Back), `F5` / `Ctrl+R` (Refresh), `Ctrl+,` (Preferences), and `Ctrl+?` (Shortcuts overlay).

## Running & Installing

Run from source:

```bash
python3 -m anidm.gui
```

Install locally on Linux (installs CLI entrypoints, `.desktop` launcher, and icon):

```bash
./packaging/install.sh
```

Or build an Arch / CachyOS package:

```bash
cd packaging && makepkg -si
```

Headless sync for tracked shows:

```bash
python3 -m anidm.sync --dry-run
python3 -m anidm.sync --print-systemd
```

## Dependencies

- Python 3.11+ with PyGObject (`Gtk 4.0`, `Adw 1`)
- `curl_cffi`, `yt-dlp`, `pycryptodomex`, `numpy`
- Optional: `ffmpeg` / `ffprobe` / `fpcalc` (Chromaprint) for intro fingerprinting & lossless MP4 chapters, `mpv` or `vlc` for streaming/playback, `podman` for FlareSolverr when using `animepahe`

## Tests

Run the offline unit test suite (no display server or network required):

```bash
python3 -m unittest discover -s tests -v
```
