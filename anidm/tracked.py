"""Persistent records of shows tracked for automatic new-episode downloads."""

import dataclasses
import json
import os
import tempfile
import threading
import time
from pathlib import Path

from anidm.metadata.anilist import AnimeInfo

DEFAULT_TRACKED_PATH = (
    Path.home() / ".local" / "share" / "ani-dm" / "tracked.json"
)


class TrackedStore:
    """Thread-safe JSON-backed store of tracked AnimeInfo records."""

    def __init__(self, path=DEFAULT_TRACKED_PATH):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._entries = self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if not isinstance(data, dict):
            return {}
        raw = data.get("tracked")
        if not isinstance(raw, dict):
            return {}

        entries = {}
        for key, value in raw.items():
            if not isinstance(value, dict):
                continue
            info_data = value.get("info")
            if not isinstance(info_data, dict):
                continue
            try:
                info = AnimeInfo(**info_data)
                if info.anilist_id is None:
                    continue
                aid = int(info.anilist_id)
                added_at = float(value.get("added_at") or 0.0)
                last_checked_at = float(value.get("last_checked_at") or 0.0)
            except Exception:
                continue
            if aid <= 0:
                continue
            info = dataclasses.replace(info, anilist_id=aid)
            entries[str(aid)] = {
                "added_at": added_at,
                "last_checked_at": last_checked_at,
                "info": info,
            }
        return entries

    def _save_locked(self):
        payload = {
            "tracked": {
                key: {
                    "added_at": record["added_at"],
                    "last_checked_at": record["last_checked_at"],
                    "info": dataclasses.asdict(record["info"]),
                }
                for key, record in self._entries.items()
            }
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
    def _key(anilist_id):
        try:
            aid = int(anilist_id)
        except (TypeError, ValueError):
            return None
        if aid <= 0:
            return None
        return str(aid)

    def is_tracked(self, anilist_id):
        key = self._key(anilist_id)
        if key is None:
            return False
        with self._lock:
            return key in self._entries

    def add(self, info):
        if info is None or info.anilist_id is None:
            return False
        key = self._key(info.anilist_id)
        if key is None:
            return False
        aid = int(key)
        normalized = dataclasses.replace(info, anilist_id=aid)
        with self._lock:
            existing = self._entries.get(key)
            if existing is not None:
                added_at = existing["added_at"]
                last_checked_at = existing["last_checked_at"]
                newly_added = False
            else:
                added_at = time.time()
                last_checked_at = 0.0
                newly_added = True
            self._entries[key] = {
                "added_at": added_at,
                "last_checked_at": last_checked_at,
                "info": normalized,
            }
            self._save_locked()
            return newly_added

    def remove(self, anilist_id):
        key = self._key(anilist_id)
        if key is None:
            return False
        with self._lock:
            if key not in self._entries:
                return False
            del self._entries[key]
            self._save_locked()
            return True

    def toggle(self, info):
        if info is None or info.anilist_id is None:
            return False
        key = self._key(info.anilist_id)
        if key is None:
            return False
        aid = int(key)
        normalized = dataclasses.replace(info, anilist_id=aid)
        with self._lock:
            if key in self._entries:
                del self._entries[key]
                self._save_locked()
                return False
            self._entries[key] = {
                "added_at": time.time(),
                "last_checked_at": 0.0,
                "info": normalized,
            }
            self._save_locked()
            return True

    def all_items(self):
        with self._lock:
            records = [
                (record["added_at"], dataclasses.replace(record["info"]))
                for record in self._entries.values()
            ]
        records.sort(key=lambda item: item[0], reverse=True)
        return [info for _, info in records]

    def ids(self):
        with self._lock:
            return {int(key) for key in self._entries}

    def count(self):
        with self._lock:
            return len(self._entries)

    def mark_checked(self, anilist_id, ts=None):
        key = self._key(anilist_id)
        if key is None:
            return False
        checked_at = time.time() if ts is None else float(ts)
        with self._lock:
            record = self._entries.get(key)
            if record is None:
                return False
            record["last_checked_at"] = checked_at
            self._save_locked()
            return True
