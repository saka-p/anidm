# anidm Roadmap

Living task list for AI-maintained development. Check off tasks as they land and keep new tasks small and testable.

## Completed Foundations

- End-to-end search (local catalog + animepahe API fallback), live session re-resolution, episode selection, and threaded download queue with pause/stop.
- Cloudflare TLS fingerprint fix (`vendor/animepahe-dl/cf_curl.py`), slug fallback in `animepahe-dl.sh`, and cached `cf_clearance` reuse on downloads.
- Jellyfin-compatible library layout (`Movies/` and `Shows/<base_title> [tmdbid-N]/Season 0X/<base_title> S0XE0Y.mp4`), title-based season folding, per-season episode numbering (`ep_base`), and `remigrate.py`.

---

## Phase 0: Stabilization & Refactor Prep

Goal: Fix known bugs from the codebase audit and create clean seams before building major features.

- [x] **0.1 Repo prep for AI maintenance:** Add `AGENTS.md`, `ROADMAP.md`, and offline `unittest` suite under `tests/`.
- [x] **0.2 Fix `_ensure_clearance` lock scope (`anidm/backends/animepahe.py`):** Keep `load_clearance()` and `fetch_clearance()` inside `with self._mint_lock:` so concurrent callers do not double-mint FlareSolverr cookies. (Good for DeepSeek)
- [x] **0.3 Fix small GUI bugs (`anidm/gui.py`):**
  - Prune popped `EpisodePage` buttons from `self._queue_btns` to avoid leaking widget references.
  - Handle non-integer episode numbers (e.g. `12.5`) safely in `_act_redownload` / `_act_delete` / `_act_play` instead of `int(...)`.
  - Fall back to URL MD5 hash in `_load_cover` and `_load_detail_cover` when `info.anilist_id` is `None`. (Good for DeepSeek)
- [x] **0.4 Extract `anidm/library.py`:** Move `LIBRARY_DIR`, `library_root`, `library_path`, `_season_episode_number`, sidecar read/write, and `scan_library()` out of `animepahe.py` and `gui.py` into one module. Keeps the 3-function single source of truth while decoupling storage layout from `AnimepaheBackend`. (Lead)
- [x] **0.5 Split `anidm/gui.py` into `anidm/ui/`:** Separate `window.py`, `library_view.py`, `episode_page.py`, `picker_page.py`, `widgets.py` (`ProgressRing`, `SynopsisFading`). Keeps `python3 -m anidm.gui` working as entrypoint. (Lead + DeepSeek)
- [x] **0.6 Repo hygiene:** Added `vendor/animepahe-dl/anime.list` and temp download dirs to `.gitignore`; removed superseded migration scripts (`migrate_library.py`, `migrate_grouped.py`, `reseason_grouped.py`) and ad hoc root `test_*.py` scripts; added custom SVG icon (`anidm/data/icons/com.saka.anidm.svg`) and refreshed `README.md` + `com.saka.anidm.desktop`.

---

## Phase 1: Watched / Progress Tracking + Resume (MPRIS)

Goal: Track what the user watches in external media players (mpv, VLC, Celluloid, etc.) via MPRIS D-Bus and allow resuming / marking watched in `anidm`.

- [x] **1.1 Watch state store (`anidm/watch_state.py`):** JSON persistence under `~/.local/share/ani-dm/watch_state.json` keyed by normalized media path or `(show, season, ep)` with `position_sec`, `duration_sec`, `watched` (>= 90%), and `updated_at`. Unit tested offline. (Good for DeepSeek)
- [x] **1.2 MPRIS monitor (`anidm/mpris.py`):** Listen on session D-Bus (`org.mpris.MediaPlayer2.*`) for playback metadata (`xesam:url`), position, and status; map local files under the library dir back to watch state updates. (Lead)
- [x] **1.3 UI integration:** Show watched checkmarks / progress bars on `EpisodePage` rows and a "Continue Watching" or resume indicator on `LibraryView` tiles, plus manual "Mark watched / unwatched" in the episode menu. (Lead + DeepSeek)

---

## Phase 2: Settings Page & Configuration

Goal: Let the user configure library layout, paths, and playback/download defaults in-app.

- [x] **2.1 Config store (`anidm/config.py`):** Load/save `~/.config/ani-dm/config.json` with typed defaults: `library_dir`, `library_layout` (`jellyfin` | `flat`), `audio_default` (`jpn` | `eng`), `player_mode` (`default` | `custom`), `player_command`, `confirm_delete`. Unit tested offline. (Good for DeepSeek)
- [x] **2.2 Support `flat` layout in `anidm/library.py`:** Add flat layout path/scan support cleanly inside the single layout module. Applies to new downloads and library scanning without moving existing files. (Lead)
- [x] **2.3 Adw.PreferencesDialog (`anidm/ui/preferences.py`):** Wire Settings button in header bar to `config.py` and refresh views/manager when settings change. (Lead)

---

## Phase 3: Season Connections (AniList Relations)

Goal: Navigate cleanly between seasons/sequels/prequels inside `EpisodePage`.

- [x] **3.1 Relations fetch & cache (`anidm/metadata/anilist.py`):** Lazy GraphQL query for `relations` (`PREQUEL`, `SEQUEL`, `SIDE_STORY`, `PARENT`) on `EpisodePage` open, cached under `~/.cache/ani-dm/relations/`. (Good for DeepSeek)
- [x] **3.2 Season switcher UI in `EpisodePage`:** Show linked seasons/sequels for one-click navigation without returning to search. (Lead + DeepSeek)

---

## Phase 4: Second Backend (`ani-cli`) + Source Toggle

Goal: Prove out the `Backend` ABC seam and add resilience when animepahe or FlareSolverr is down.

- [x] **4.1 Finalize `Backend` ABC contract (`anidm/backends/base.py`):** Align optional hooks (`warm_up`, `cleanup_temp`, `supports_catalog`, `needs_flaresolverr`) so `AniDmWindow` does not assume `AnimepaheBackend`. (Lead)
- [x] **4.2 Implement `AniCliBackend` (`anidm/backends/anicli.py`):** Search, episode list, and download via `anidb.app` (ani-cli 5.x protocol) + `yt-dlp`, emitting progress compatible with `DownloadManager`, with zero FlareSolverr dependency. (Lead)
- [x] **4.3 Source selector in Settings & `PickerPage`:** Allow choosing active backend (`animepahe` vs `ani-cli`) in Preferences and reflect the active backend in `EpisodePage` / `PickerPage`. (DeepSeek + Lead)

---

## Phase 5: Browse & Discovery

Goal: Move beyond search-only to browsing anime by genre, popularity, airing season, and trending lists.

- [x] **5.1 AniList home & recommendation queries (`anidm/metadata/anilist.py`):** Single-request batched seasonal/trending/popular query + personalized `recommendations` query seeded from watched/library shows, with 6h atomic disk caching. (DeepSeek)
- [x] **5.2 Home tab in `AniDmWindow` (`anidm/ui/home_view.py`):** Native GNOME horizontal carousels ("Because You Watched", "New This Season", "Trending Now", "Top Rated") wired into `EpisodePage` with async cover loading and refresh. (Lead)

---

## Phase 6: v1.0 Polish

- [x] **6.1 Stream Continue Watching & Resume:** Track `stream://<anilist_id>/<ep>` entries in `WatchStore` + `MprisMonitor` and resume `ani-cli` streams at saved timestamps across Continue Watching, Home, and `EpisodePage`.
- [x] **6.2 Interactive Download Queue Popover & Live Per-Card Progress:** Native GNOME `QueuePopover` with per-item cancel/retry, pause/resume/stop/clear, plus live `%` / speed / thumbnail progress on `EpisodePage` cards.
- [x] **6.3 Per-Season Episode Metadata (AniZip):** Fixed wrong-season AniList `streamingEpisodes` by using AniZip TVDB/AniDB mappings per AniList season ID (with season-guarded AniList fallback).
- [x] **6.4 Filtered Browse on Search Tab:** Genre, Season, Year, Format, and Sort dropdown filters powered by `AniListClient.browse()` with pagination ("Load More").
- [x] **6.5 Bookmarks ("Plan to Watch") & New Episode Alerts:** Persistent `BookmarkStore`, Hero + `EpisodePage` toggle buttons, Home + Library Plan to Watch shelves, and batched AniList airing updates (`+N new` badges in Library).
- [x] **6.6 Intro / Outro Auto-Skipper & Jellyfin MP4 Chapters:** Cross-episode Chromaprint (`fpcalc`) audio fingerprinting + AniSkip v2 fallback, lossless `ffmpeg` `Intro`/`Outro` MP4 chapter embedding for Jellyfin, and bundled `mpv` Lua script (`anidm_skip.lua`) with clickable / `[Tab]` skip button and Auto-Skip mode.
- [x] **6.7 Codebase Refactor & Packaging:** Extracted `anidm/data/style.css` and `anidm/ui/search_view.py` out of `window.py` and added `pyproject.toml` (`anidm` & `anidm-sync` scripts).
- [x] **6.8 Backend Resilience, Quality & Concurrency:** Added per-page source switcher on `EpisodePage`, automatic backend fallback on match/download failure, preferred quality (`best`/`1080p`/`720p`/`480p`), and 1–3 concurrent download workers.
- [x] **6.9 Two-Way Jellyfin Watch Sync:** Added `anidm/jellyfin_sync.py` + Preferences setup (Test & Connect, Sync Now, automatic pull on launch/Continue, push on watch updates, and library scan trigger on completed downloads).
- [x] **6.10 Auto-Download Tracked Shows & `anidm.sync` CLI:** Added `anidm/tracked.py`, `anidm/sync.py` (`--dry-run` & `--print-systemd`), `Auto-Download` toggle on `EpisodePage`, `Auto` badge in Library, and optional on-launch check.

---

## Phase 7: Polish, Integrations & Future Rewrite

- [x] **7.1 Keyboard Shortcuts & GNOME Polish:** Standard shortcuts (`Ctrl+F` Search, `Ctrl+,` Preferences, `Alt+Left` / `Escape` Back, `F5` / `Ctrl+R` Refresh, `Ctrl+1..4` Tabs) and native `Adw.ShortcutsDialog` (`Ctrl+?`).
- [x] **7.2 One-Click Background Sync Timer in Preferences:** Toggle `~/.config/systemd/user/anidm-sync.timer` directly from Preferences.
- [x] **7.3 AniList Account Sync (OAuth / Token):** Two-way sync of Watched progress and Plan to Watch bookmarks with AniList (`anidm/anilist_sync.py` + Preferences + window hooks).
- [x] **7.4 Release & Arch/CachyOS Packaging:** Added `packaging/PKGBUILD`, `packaging/install.sh`, and tagged `v1.0.0`.
- [ ] **7.5 Separate Rust GPU-Accelerated Rewrite (`anidm-rs`):** Keep the Python/GTK4 build stable while building a next-gen GPU-rendered Rust version (GPUI or Iced) in a separate repo sharing the same `~/.config/ani-dm` and `~/Videos/ani-dm` data formats.
