"""Typed application settings persisted as JSON."""

import dataclasses
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "ani-dm" / "config.json"
VALID_LAYOUTS = ("jellyfin", "flat")
VALID_AUDIO = ("jpn", "eng")
VALID_PLAYER_MODES = ("default", "custom")
VALID_BACKENDS = ("animepahe", "ani-cli")
VALID_INTRO_SKIP_MODES = ("prompt", "auto", "off")
VALID_QUALITIES = ("best", "1080p", "720p", "480p")

MAX_CONCURRENT_MIN = 1
MAX_CONCURRENT_MAX = 3
DEFAULT_MAX_CONCURRENT = 1

WATCHED_THRESHOLD_MIN = 50
WATCHED_THRESHOLD_MAX = 99
DEFAULT_WATCHED_THRESHOLD = 90
RESUME_MIN_SECONDS_MIN = 0
RESUME_MIN_SECONDS_MAX = 300
DEFAULT_RESUME_MIN_SECONDS = 5


@dataclass
class AppConfig:
    library_dir: str = str(Path.home() / "Videos" / "ani-dm")
    library_layout: str = "jellyfin"
    audio_default: str = "jpn"
    player_mode: str = "default"
    player_command: str = ""
    confirm_delete: bool = True
    backend: str = "animepahe"
    track_watch_history: bool = True
    watched_threshold: int = DEFAULT_WATCHED_THRESHOLD
    resume_min_seconds: int = DEFAULT_RESUME_MIN_SECONDS
    show_continue_on_home: bool = True
    intro_skip_mode: str = "prompt"
    embed_intro_chapters: bool = True
    quality_default: str = "best"
    auto_fallback_backend: bool = True
    max_concurrent_downloads: int = DEFAULT_MAX_CONCURRENT
    jellyfin_sync_enabled: bool = False
    jellyfin_url: str = ""
    jellyfin_api_key: str = ""
    jellyfin_user_id: str = ""
    auto_sync_tracked_on_launch: bool = True
    anilist_sync_enabled: bool = False
    anilist_token: str = ""
    anilist_username: str = ""
    anilist_user_id: int = 0

    def library_path_obj(self) -> Path:
        return Path(self.library_dir).expanduser()


def _defaults():
    return AppConfig()


def _coerce(data):
    """Build an AppConfig from raw JSON data, falling back per field."""
    defaults = _defaults()
    if not isinstance(data, dict):
        return defaults

    library_dir = data.get("library_dir", defaults.library_dir)
    if not isinstance(library_dir, str):
        library_dir = defaults.library_dir

    library_layout = data.get("library_layout", defaults.library_layout)
    if library_layout not in VALID_LAYOUTS:
        library_layout = defaults.library_layout

    audio_default = data.get("audio_default", defaults.audio_default)
    if audio_default not in VALID_AUDIO:
        audio_default = defaults.audio_default

    player_mode = data.get("player_mode", defaults.player_mode)
    if player_mode not in VALID_PLAYER_MODES:
        player_mode = defaults.player_mode

    player_command = data.get("player_command", defaults.player_command)
    if not isinstance(player_command, str):
        player_command = defaults.player_command

    confirm_delete = data.get("confirm_delete", defaults.confirm_delete)
    if not isinstance(confirm_delete, bool):
        confirm_delete = defaults.confirm_delete

    backend = data.get("backend", defaults.backend)
    if backend not in VALID_BACKENDS:
        backend = defaults.backend

    track_watch_history = data.get(
        "track_watch_history", defaults.track_watch_history
    )
    if not isinstance(track_watch_history, bool):
        track_watch_history = defaults.track_watch_history

    show_continue_on_home = data.get(
        "show_continue_on_home", defaults.show_continue_on_home
    )
    if not isinstance(show_continue_on_home, bool):
        show_continue_on_home = defaults.show_continue_on_home

    intro_skip_mode = data.get("intro_skip_mode", defaults.intro_skip_mode)
    if intro_skip_mode not in VALID_INTRO_SKIP_MODES:
        intro_skip_mode = defaults.intro_skip_mode

    embed_intro_chapters = data.get(
        "embed_intro_chapters", defaults.embed_intro_chapters
    )
    if not isinstance(embed_intro_chapters, bool):
        embed_intro_chapters = defaults.embed_intro_chapters

    quality_default = data.get("quality_default", defaults.quality_default)
    if quality_default not in VALID_QUALITIES:
        quality_default = defaults.quality_default

    auto_fallback_backend = data.get(
        "auto_fallback_backend", defaults.auto_fallback_backend
    )
    if not isinstance(auto_fallback_backend, bool):
        auto_fallback_backend = defaults.auto_fallback_backend

    max_concurrent_downloads = data.get(
        "max_concurrent_downloads", defaults.max_concurrent_downloads
    )
    if not isinstance(max_concurrent_downloads, int) or isinstance(
        max_concurrent_downloads, bool
    ):
        max_concurrent_downloads = defaults.max_concurrent_downloads
    else:
        max_concurrent_downloads = max(
            MAX_CONCURRENT_MIN, min(MAX_CONCURRENT_MAX, max_concurrent_downloads)
        )

    jellyfin_sync_enabled = data.get(
        "jellyfin_sync_enabled", defaults.jellyfin_sync_enabled
    )
    if not isinstance(jellyfin_sync_enabled, bool):
        jellyfin_sync_enabled = defaults.jellyfin_sync_enabled

    jellyfin_url = data.get("jellyfin_url", defaults.jellyfin_url)
    if not isinstance(jellyfin_url, str):
        jellyfin_url = defaults.jellyfin_url

    jellyfin_api_key = data.get("jellyfin_api_key", defaults.jellyfin_api_key)
    if not isinstance(jellyfin_api_key, str):
        jellyfin_api_key = defaults.jellyfin_api_key

    jellyfin_user_id = data.get("jellyfin_user_id", defaults.jellyfin_user_id)
    if not isinstance(jellyfin_user_id, str):
        jellyfin_user_id = defaults.jellyfin_user_id

    auto_sync_tracked_on_launch = data.get(
        "auto_sync_tracked_on_launch", defaults.auto_sync_tracked_on_launch
    )
    if not isinstance(auto_sync_tracked_on_launch, bool):
        auto_sync_tracked_on_launch = defaults.auto_sync_tracked_on_launch

    anilist_sync_enabled = data.get(
        "anilist_sync_enabled", defaults.anilist_sync_enabled
    )
    if not isinstance(anilist_sync_enabled, bool):
        anilist_sync_enabled = defaults.anilist_sync_enabled

    anilist_token = data.get("anilist_token", defaults.anilist_token)
    if not isinstance(anilist_token, str):
        anilist_token = defaults.anilist_token

    anilist_username = data.get("anilist_username", defaults.anilist_username)
    if not isinstance(anilist_username, str):
        anilist_username = defaults.anilist_username

    anilist_user_id = data.get("anilist_user_id", defaults.anilist_user_id)
    if not isinstance(anilist_user_id, int) or isinstance(anilist_user_id, bool) or anilist_user_id < 0:
        anilist_user_id = defaults.anilist_user_id

    watched_threshold = data.get("watched_threshold", defaults.watched_threshold)
    if not isinstance(watched_threshold, int) or isinstance(
        watched_threshold, bool
    ):
        watched_threshold = defaults.watched_threshold
    else:
        watched_threshold = max(
            WATCHED_THRESHOLD_MIN, min(WATCHED_THRESHOLD_MAX, watched_threshold)
        )

    resume_min_seconds = data.get(
        "resume_min_seconds", defaults.resume_min_seconds
    )
    if not isinstance(resume_min_seconds, int) or isinstance(
        resume_min_seconds, bool
    ):
        resume_min_seconds = defaults.resume_min_seconds
    else:
        resume_min_seconds = max(
            RESUME_MIN_SECONDS_MIN, min(RESUME_MIN_SECONDS_MAX, resume_min_seconds)
        )

    return AppConfig(
        library_dir=library_dir,
        library_layout=library_layout,
        audio_default=audio_default,
        player_mode=player_mode,
        player_command=player_command,
        confirm_delete=confirm_delete,
        backend=backend,
        track_watch_history=track_watch_history,
        watched_threshold=watched_threshold,
        resume_min_seconds=resume_min_seconds,
        show_continue_on_home=show_continue_on_home,
        intro_skip_mode=intro_skip_mode,
        embed_intro_chapters=embed_intro_chapters,
        quality_default=quality_default,
        auto_fallback_backend=auto_fallback_backend,
        max_concurrent_downloads=max_concurrent_downloads,
        jellyfin_sync_enabled=jellyfin_sync_enabled,
        jellyfin_url=jellyfin_url,
        jellyfin_api_key=jellyfin_api_key,
        jellyfin_user_id=jellyfin_user_id,
        auto_sync_tracked_on_launch=auto_sync_tracked_on_launch,
        anilist_sync_enabled=anilist_sync_enabled,
        anilist_token=anilist_token,
        anilist_username=anilist_username,
        anilist_user_id=anilist_user_id,
    )


def load_config(path=DEFAULT_CONFIG_PATH) -> AppConfig:
    """Load config from JSON, falling back to defaults on any problem."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
        data = json.loads(raw)
    except Exception:
        return _defaults()
    try:
        return _coerce(data)
    except Exception:
        return _defaults()


def save_config(cfg: AppConfig, path=DEFAULT_CONFIG_PATH) -> None:
    """Validate and atomically write the config to disk."""
    if cfg.library_layout not in VALID_LAYOUTS:
        raise ValueError(f"invalid library_layout: {cfg.library_layout!r}")
    if cfg.audio_default not in VALID_AUDIO:
        raise ValueError(f"invalid audio_default: {cfg.audio_default!r}")
    if cfg.player_mode not in VALID_PLAYER_MODES:
        raise ValueError(f"invalid player_mode: {cfg.player_mode!r}")
    if cfg.backend not in VALID_BACKENDS:
        raise ValueError(f"invalid backend: {cfg.backend!r}")
    if not isinstance(cfg.track_watch_history, bool):
        raise ValueError(
            f"invalid track_watch_history: {cfg.track_watch_history!r}"
        )
    if not isinstance(cfg.show_continue_on_home, bool):
        raise ValueError(
            f"invalid show_continue_on_home: {cfg.show_continue_on_home!r}"
        )
    if cfg.intro_skip_mode not in VALID_INTRO_SKIP_MODES:
        raise ValueError(f"invalid intro_skip_mode: {cfg.intro_skip_mode!r}")
    if not isinstance(cfg.embed_intro_chapters, bool):
        raise ValueError(
            f"invalid embed_intro_chapters: {cfg.embed_intro_chapters!r}"
        )
    if cfg.quality_default not in VALID_QUALITIES:
        raise ValueError(f"invalid quality_default: {cfg.quality_default!r}")
    if not isinstance(cfg.auto_fallback_backend, bool):
        raise ValueError(
            f"invalid auto_fallback_backend: {cfg.auto_fallback_backend!r}"
        )
    if (
        not isinstance(cfg.max_concurrent_downloads, int)
        or isinstance(cfg.max_concurrent_downloads, bool)
        or not (
            MAX_CONCURRENT_MIN
            <= cfg.max_concurrent_downloads
            <= MAX_CONCURRENT_MAX
        )
    ):
        raise ValueError(
            f"invalid max_concurrent_downloads: {cfg.max_concurrent_downloads!r}"
        )
    if not isinstance(cfg.jellyfin_sync_enabled, bool):
        raise ValueError(
            f"invalid jellyfin_sync_enabled: {cfg.jellyfin_sync_enabled!r}"
        )
    if not isinstance(cfg.auto_sync_tracked_on_launch, bool):
        raise ValueError(
            f"invalid auto_sync_tracked_on_launch: {cfg.auto_sync_tracked_on_launch!r}"
        )
    if not isinstance(cfg.anilist_sync_enabled, bool):
        raise ValueError(
            f"invalid anilist_sync_enabled: {cfg.anilist_sync_enabled!r}"
        )
    if not isinstance(cfg.anilist_user_id, int) or isinstance(cfg.anilist_user_id, bool) or cfg.anilist_user_id < 0:
        raise ValueError(f"invalid anilist_user_id: {cfg.anilist_user_id!r}")
    if (
        not isinstance(cfg.watched_threshold, int)
        or isinstance(cfg.watched_threshold, bool)
        or not (
            WATCHED_THRESHOLD_MIN
            <= cfg.watched_threshold
            <= WATCHED_THRESHOLD_MAX
        )
    ):
        raise ValueError(
            f"invalid watched_threshold: {cfg.watched_threshold!r}"
        )
    if (
        not isinstance(cfg.resume_min_seconds, int)
        or isinstance(cfg.resume_min_seconds, bool)
        or not (
            RESUME_MIN_SECONDS_MIN
            <= cfg.resume_min_seconds
            <= RESUME_MIN_SECONDS_MAX
        )
    ):
        raise ValueError(
            f"invalid resume_min_seconds: {cfg.resume_min_seconds!r}"
        )

    target = Path(path)
    payload = dataclasses.asdict(cfg)
    tmp_path = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
        )
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
