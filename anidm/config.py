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


@dataclass
class AppConfig:
    library_dir: str = str(Path.home() / "Videos" / "ani-dm")
    library_layout: str = "jellyfin"
    audio_default: str = "jpn"
    player_mode: str = "default"
    player_command: str = ""
    confirm_delete: bool = True
    backend: str = "animepahe"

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

    return AppConfig(
        library_dir=library_dir,
        library_layout=library_layout,
        audio_default=audio_default,
        player_mode=player_mode,
        player_command=player_command,
        confirm_delete=confirm_delete,
        backend=backend,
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
