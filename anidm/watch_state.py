"""Persistent watched/progress state for local media files."""

import dataclasses
import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

DEFAULT_WATCH_STATE_PATH = (
    Path.home() / ".local" / "share" / "ani-dm" / "watch_state.json"
)
WATCHED_THRESHOLD = 0.90

RESUME_MIN_SECONDS = 5.0


def normalize_path(path):
    """Return the canonical key used for a media path."""
    return str(Path(path).resolve(strict=False))


@dataclass
class WatchEntry:
    path: str
    position_sec: float = 0.0
    duration_sec: float = 0.0
    watched: bool = False
    updated_at: float = 0.0

    @property
    def progress(self):
        if self.duration_sec <= 0:
            return 0.0
        return max(0.0, min(1.0, self.position_sec / self.duration_sec))


class WatchStore:
    """Thread-safe JSON-backed store of per-file watch state."""

    def __init__(
        self,
        path=DEFAULT_WATCH_STATE_PATH,
        watched_threshold=WATCHED_THRESHOLD,
        resume_min_seconds=RESUME_MIN_SECONDS,
    ):
        self.path = Path(path)
        self.watched_threshold = watched_threshold
        self.resume_min_seconds = resume_min_seconds
        self._lock = threading.Lock()
        self._entries = self._load()

    def configure(self, watched_threshold=None, resume_min_seconds=None):
        """Update runtime thresholds without touching persisted entries."""
        with self._lock:
            if watched_threshold is not None:
                self.watched_threshold = watched_threshold
            if resume_min_seconds is not None:
                self.resume_min_seconds = resume_min_seconds

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if not isinstance(data, dict):
            return {}

        raw_entries = data.get("entries")
        if not isinstance(raw_entries, dict):
            # Support a flat path -> record mapping at the top level.
            raw_entries = {
                key: value
                for key, value in data.items()
                if isinstance(value, dict)
            }

        entries = {}
        for key, value in raw_entries.items():
            if not isinstance(value, dict):
                continue
            raw_path = value.get("path", key)
            if not isinstance(raw_path, str) or not raw_path:
                continue
            try:
                key_norm = normalize_path(raw_path)
                position = float(value.get("position_sec") or 0.0)
                duration = float(value.get("duration_sec") or 0.0)
                watched = bool(value.get("watched", False))
                updated = float(value.get("updated_at") or 0.0)
            except (TypeError, ValueError):
                continue
            entries[key_norm] = WatchEntry(
                path=key_norm,
                position_sec=position,
                duration_sec=duration,
                watched=watched,
                updated_at=updated,
            )
        return entries

    def _save_locked(self):
        payload = {
            entry.path: dataclasses.asdict(entry)
            for entry in self._entries.values()
        }
        tmp_path = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                dir=str(self.path.parent),
                prefix=f".{self.path.name}.",
                suffix=".tmp",
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
            tmp_path = None
        except Exception:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    @staticmethod
    def _copy(entry):
        return dataclasses.replace(entry)

    @staticmethod
    def _in_folder(entry_path, folder_norm):
        try:
            return Path(entry_path).is_relative_to(Path(folder_norm))
        except (TypeError, ValueError):
            return False

    def get(self, path):
        key = normalize_path(path)
        with self._lock:
            entry = self._entries.get(key)
            return self._copy(entry) if entry is not None else None

    def update_progress(self, path, position_sec, duration_sec):
        key = normalize_path(path)
        position = float(position_sec)
        duration = float(duration_sec)
        with self._lock:
            existing = self._entries.get(key)
            watched = existing.watched if existing is not None else False
            if duration > 0 and position / duration >= self.watched_threshold:
                watched = True
            entry = WatchEntry(
                path=key,
                position_sec=position,
                duration_sec=duration,
                watched=watched,
                updated_at=time.time(),
            )
            self._entries[key] = entry
            self._save_locked()
            return self._copy(entry)

    def set_watched(self, path, watched):
        key = normalize_path(path)
        watched = bool(watched)
        with self._lock:
            existing = self._entries.get(key)
            position = existing.position_sec if existing is not None else 0.0
            duration = existing.duration_sec if existing is not None else 0.0
            if not watched:
                position = 0.0
            entry = WatchEntry(
                path=key,
                position_sec=position,
                duration_sec=duration,
                watched=watched,
                updated_at=time.time(),
            )
            self._entries[key] = entry
            self._save_locked()
            return self._copy(entry)

    def is_watched(self, path):
        key = normalize_path(path)
        with self._lock:
            entry = self._entries.get(key)
            return bool(entry is not None and entry.watched)

    def resume_position(self, path):
        key = normalize_path(path)
        with self._lock:
            entry = self._entries.get(key)
            if (
                entry is not None
                and not entry.watched
                and entry.position_sec >= self.resume_min_seconds
            ):
                return entry.position_sec
            return 0.0

    def all_entries(self):
        with self._lock:
            entries = [self._copy(entry) for entry in self._entries.values()]
        entries.sort(key=lambda entry: entry.updated_at, reverse=True)
        return entries

    def remove(self, path):
        key = normalize_path(path)
        with self._lock:
            if key not in self._entries:
                return False
            del self._entries[key]
            self._save_locked()
            return True

    def remove_folder(self, folder):
        folder_norm = normalize_path(folder)
        with self._lock:
            doomed = [
                key
                for key, entry in self._entries.items()
                if self._in_folder(entry.path, folder_norm)
            ]
            for key in doomed:
                del self._entries[key]
            if doomed:
                self._save_locked()
            return len(doomed)

    def clear_all(self):
        with self._lock:
            self._entries.clear()
            self._save_locked()

    def watched_count_in(self, folder):
        folder_norm = normalize_path(folder)
        with self._lock:
            return sum(
                1
                for entry in self._entries.values()
                if entry.watched and self._in_folder(entry.path, folder_norm)
            )

    def latest_in(self, folder):
        folder_norm = normalize_path(folder)
        with self._lock:
            matches = [
                entry
                for entry in self._entries.values()
                if self._in_folder(entry.path, folder_norm)
            ]
            if not matches:
                return None
            latest = max(matches, key=lambda entry: entry.updated_at)
            return self._copy(latest)
