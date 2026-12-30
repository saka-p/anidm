# Ani-dm

A native Linux GTK4 / libadwaita anime discovery, streaming, and download manager that organizes your downloads into a Jellyfin-ready (or flat) library.

## Features

- **Home Discovery:** Hero Spotlight carousel with background banner pre-warming, personalized **Because You Watched** recommendations, seasonal / trending / upcoming / genre shelves, **Continue Watching** shelf, and **Plan to Watch** bookmarks shelf.
- **Filtered Browse & Search:** Search by title or actively browse the AniList catalog with **Genre**, **Season**, **Year**, **Format**, and **Sort** filters plus pagination.
- **Dual Backends:** Switch cleanly in Preferences between **`ani-cli`** (`miruro.cx` + `yt-dlp`, fast, zero FlareSolverr, supports one-click streaming via `mpv`/`vlc` with softsubs) and **`animepahe`** (with cached `cf_clearance` reuse and local catalog search).
- **Streaming-Style Episode Pages:** 16:9 episode cards with accurate per-season episode titles and TVDB screencaps via AniZip (with AniList fallback), live per-card download progress bars, related season navigation, and a quick bookmark toggle.
- **Interactive Download Queue Popover:** Native GNOME header queue popover showing active progress (`%`, speed, ETA), Up Next queue, failed jobs with error reason and per-item Retry, completed downloads, and Pause / Stop / Clear / per-item Cancel controls.
- **Continue Watching & MPRIS Sync:** Background session D-Bus MPRIS monitor tracks playback progress in `mpv`, `vlc`, Celluloid, and other players for both **local library files** and **`ani-cli` streams**, with timestamp resume and auto-watched tracking.
- **Library & New Episode Alerts:** Jellyfin-compatible (`Movies/` & `Shows/<Title> [tmdbid-N]/Season 0X/`) or flat library scanning, **Plan to Watch** bookmark grid, and batched AniList airing checks showing **`+N new`** badges when new episodes have aired.

## Running

```bash
python3 -m anidm.gui
```

## Dependencies

- Python 3.12+ with PyGObject (`Gtk 4.0`, `Adw 1`)
- `curl_cffi`, `yt-dlp`, `pycryptodomex`
- Optional: `mpv` or `vlc` for streaming/playback, `podman` for FlareSolverr when using the `animepahe` backend

## Tests

Run the offline unit test suite (no display server or network required):

```bash
python3 -m unittest discover -s tests -v
```
