# AGENTS.md

Shared engineering guide for AI agents maintaining `anidm` (GTK4/libadwaita anime browse-and-download manager for Linux).

## Quick Commands

- Run app: `python3 -m anidm.gui`
- Run offline test suite: `python3 -m unittest discover -s tests -v`
- Dry-run library migration (never run `--apply` without explicit user confirmation): `python3 remigrate.py`

## Architecture Map

- `anidm/gui.py`: Entrypoint for `python3 -m anidm.gui` (re-exports UI classes from `anidm/ui/`).
- `anidm/ui/`: GTK4/Adw UI package (`window.py`, `home_view.py`, `continue_view.py`, `search_view.py`, `library_view.py`, `episode_page.py`, `picker_page.py`, `queue_popover.py`, `preferences.py`, `widgets.py`).
- `anidm/data/style.css`: External GTK4/libadwaita stylesheet loaded at startup.
- `anidm/config.py`: Atomic JSON app settings (`~/.config/ani-dm/config.json`) for library dir, layout (`jellyfin` | `flat`), audio/quality defaults, backend fallback, concurrency, intro skipper, Jellyfin sync, player mode/command, and delete confirmation.
- `anidm/library.py`: Single source of truth for library paths (`library_root`, `library_path`, `season_episode_number`), `.anidm.json` sidecar read/write, and read-only `scan_library()` (supports both `jellyfin` and `flat` layouts).
- `anidm/bookmarks.py`: Thread-safe atomic JSON store (`~/.local/share/ani-dm/bookmarks.json`) for "Plan to Watch" bookmarked `AnimeInfo` entries.
- `anidm/tracked.py`: Thread-safe atomic JSON store (`~/.local/share/ani-dm/tracked.json`) for shows enabled for Auto-Download New Episodes.
- `anidm/jellyfin_sync.py`: Two-way Jellyfin REST watch-state sync client (`test_connection`, `pull_watch_state`, `push_entry`, `trigger_library_scan`).
- `anidm/sync.py`: Headless auto-download sync engine & CLI (`python3 -m anidm.sync`, `--dry-run`, `--print-systemd`).
- `anidm/chapters.py`: Lossless `ffmpeg` MP4 chapter reader/embedder writing Jellyfin-compatible `Intro` / `Outro` chapters (`FFMETADATA1` + `-c copy`).
- `anidm/intro_detect.py`: Cross-episode Chromaprint (`fpcalc` + NumPy) intro/outro audio fingerprinter with AniSkip v2 fallback and chapter-first `lookup_skip_times()`.
- `anidm/data/mpv/anidm_skip.lua`: Bundled `mpv` Lua script rendering a clickable / `[Tab]` Skip Intro/Outro pill or auto-skipping segments from embedded chapters or AniSkip timestamps.
- `anidm/watch_state.py`: Thread-safe JSON store (`~/.local/share/ani-dm/watch_state.json`) tracking per-file and `stream://<anilist_id>/<ep>` playback position, duration, optional stream metadata, and watched state (>= 90%).
- `anidm/mpris.py`: Background session D-Bus MPRIS2 monitor (`org.mpris.MediaPlayer2.*`) updating `WatchStore` for files inside the library directory and active registered `ani-cli` streams.
- `anidm/synopsis_fading.py`: Custom GTK widget for fading/expanding synopsis text.
- `anidm/backends/base.py`: `Backend` ABC and `Anime` / `Episode` dataclasses (the swappable-source seam with `warm_up`, `cleanup_temp`, `needs_flaresolverr`, `supports_catalog`, and library path delegation).
- `anidm/backends/animepahe.py`: Animepahe search, episode listing, download invocation, and clearance reuse.
- `anidm/backends/anicli.py`: `AniCliBackend` using `miruro.cx` (ani-cli 5.2.x protocol) over `curl_cffi` + `yt-dlp` (with softsub muxing and AniList ID matching); requires no FlareSolverr.
- `anidm/downloads.py`: `DownloadManager` threaded worker queue, pause/resume/stop (SIGTERM process group), progress updates, error draining.
- `anidm/catalog.py`: Local animepahe catalog cache (`~/.cache/ani-dm/catalog.json`, 24h TTL) for fast, cookie-free search.
- `anidm/meta.py`: Indexes baked `anidm/data/metadata.json` by session slug and normalized title (`_norm` intentionally keeps `?`), plus `get_by_tmdb_season()`.
- `anidm/metadata/anilist.py`: Live AniList GraphQL client (`search`, `browse`, `get_home_feeds`, `get_extra_home_feeds`, `get_recommendations_for`, `get_relations`, `check_airing_updates`, `resolve_info`) plus AniZip per-season episode metadata (`get_episode_metadata`).
- `anidm/clearance.py`: FlareSolverr client (`localhost:8191/v1`) and 2h `cf_clearance` cache (`~/.cache/ani-dm/clearance.json`).
- `anidm/flaresolverr.py`: Podman lifecycle for the `flaresolverr` container (`--network=host`).
- `vendor/animepahe-dl/animepahe-dl.sh`: Patched KevCui downloader (uses `cf_curl.py`, slug fallback when missing from `anime.list`, emits `ANIDM <pct>|<speed>|<eta>` progress lines).
- `vendor/animepahe-dl/cf_curl.py`: `curl_cffi`-backed curl shim (`impersonate="chrome"`).
- `map_tmdb.py`: Bakes Fribb/TMDB grouping (`tmdb_id`, `season`, `base_title`, `ep_base`) into `anidm/data/metadata.json`.
- `remigrate.py`: All-in-one library migration tool.

## Non-Negotiable Invariants

1. **Single source of truth for library layout:** Only `anidm/library.py` (`library_root`, `library_path`, `scan_library`) may construct or assume the `Movies/` and `Shows/<base_title> [tmdbid-<N>]/Season 0X/` layout. Do not scatter path logic elsewhere.
2. **Swappable download source:** Keep source-specific behavior behind `Backend` (`anidm/backends/base.py`). Avoid coupling new GUI features directly to `AnimepaheBackend` internals.
3. **Cloudflare fingerprint binding:** `cf_clearance` minted by FlareSolverr is bound to IP, User-Agent, and Chrome's TLS fingerprint. All requests to animepahe must impersonate Chrome (`curl_cffi` with `impersonate="chrome"`, `cf_curl.py`, `yt-dlp --impersonate chrome`).
4. **Reuse cached clearance on download:** `download()` must reuse the cached `cf_clearance` via `_ensure_clearance()` + `write_config()`, never force-mint a fresh cookie per download (FlareSolverr has intermittent 500s).
5. **Animepahe session rotation:** Cached slugs go stale. Always re-resolve a live anime session before listing episodes or downloading.
6. **Read-only sidecar fallback:** `.anidm.json` sidecars are written at download time. Library scanning may fall back to `meta.get_by_tmdb_season()` / `meta.get_by_title()` for display, but must never write guessed sidecars to disk.
7. **Title normalization:** `meta._norm()` intentionally preserves `?` so titles like "Kaguya-sama: Love is War" and "...War?" do not collide. Do not strip `?` there.
8. **GTK thread safety:** Never touch GTK widgets from worker threads. Always marshal UI updates back to the main loop via `GLib.idle_add()`.

## AI Maintenance Workflow & Guardrails

- **Direct edits:** Edit files directly and run `python3 -m unittest discover -s tests -v` before finishing a task. After UI or D-Bus changes, run a headless GTK4/Adw smoke test under `gtk4-broadwayd` (`GDK_BACKEND=broadway BROADWAY_DISPLAY=:77 GSK_RENDERER=cairo`, using a temp `WatchStore` and mocked FlareSolverr) so zero windows open on the user's desktop while verifying zero runtime warnings or tracebacks.
- **No external dependencies without asking:** Stick to Python stdlib + existing deps (`PyGObject`/GTK4/Adw, `curl_cffi`, `pycryptodomex`, `yt-dlp`). Tests must run offline with stdlib `unittest` and no display server required.
- **Ask before anything drastic:** Never run `remigrate.py --apply` on real user media, never modify `~/Videos/ani-dm`, never re-bake `anidm/data/metadata.json`, and never force-push without explicit user confirmation.
- **Keep `ROADMAP.md` current:** When completing a task, check it off in `ROADMAP.md` and note any new follow-up items or gotchas discovered.
- **Keep changes scoped:** Small, focused diffs make review and handoffs between models easy.
- **Communication style:** Direct and concise. Avoid em dashes. Do not put `#` comments inside copy-paste terminal commands. Explain the "why" when introducing non-obvious GTK or backend patterns.
