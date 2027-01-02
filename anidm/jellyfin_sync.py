"""Two-way watch-state synchronization with a Jellyfin server."""

import re
from datetime import datetime, timezone
from pathlib import Path

from curl_cffi import requests

from anidm.watch_state import WatchEntry, is_stream_key, normalize_path

TICKS_PER_SECOND = 10_000_000
TIMESTAMP_EPSILON = 2.0


def ticks_to_seconds(ticks):
    """Convert Jellyfin ticks (100ns units) to seconds."""
    try:
        value = float(ticks or 0)
    except (TypeError, ValueError):
        value = 0.0
    return value / TICKS_PER_SECOND


def seconds_to_ticks(sec):
    """Convert seconds to Jellyfin ticks (100ns units)."""
    try:
        value = float(sec or 0)
    except (TypeError, ValueError):
        value = 0.0
    return int(round(value * TICKS_PER_SECOND))


def _parse_iso_ts(value):
    """Parse an ISO8601 timestamp into a unix timestamp, or 0.0 on failure."""
    if not isinstance(value, str):
        return 0.0
    text = value.strip()
    if not text:
        return 0.0
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    match = re.match(r"^(.*?\.)(\d+)(.*)$", text)
    if match:
        frac = (match.group(2) + "000000")[:6]
        text = match.group(1) + frac + match.group(3)
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


class JellyfinClient:
    """REST client for syncing watch state against Jellyfin."""

    def __init__(self, server_url, api_key, user_id="", timeout=12):
        self.server_url = (server_url or "").strip().rstrip("/")
        self.api_key = (api_key or "").strip()
        self.user_id = (user_id or "").strip()
        self.timeout = timeout
        self._path_to_item_id = {}

    @property
    def _headers(self):
        return {
            "X-Emby-Token": self.api_key,
            "Accept": "application/json",
        }

    def _configured(self):
        return bool(self.server_url and self.api_key)

    @staticmethod
    def _status_code(response):
        try:
            return int(getattr(response, "status_code", 0))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _json(response):
        try:
            data = response.json()
        except Exception:
            return None
        return data

    def _resolve_user_id(self):
        """Return the configured user id, or fetch the first user."""
        if self.user_id:
            return self.user_id
        try:
            response = requests.get(
                f"{self.server_url}/Users",
                headers=self._headers,
                timeout=self.timeout,
            )
        except Exception:
            return ""
        if self._status_code(response) != 200:
            return ""
        data = self._json(response)
        if not isinstance(data, list) or not data:
            return ""
        first = data[0]
        if not isinstance(first, dict):
            return ""
        uid = first.get("Id") or first.get("id") or ""
        if isinstance(uid, str) and uid:
            self.user_id = uid
            return uid
        return ""

    def test_connection(self):
        """Check credentials and return (ok, server_name_or_error, users)."""
        if not self._configured():
            return False, "Jellyfin server URL and API key are required", []
        try:
            info_resp = requests.get(
                f"{self.server_url}/System/Info",
                headers=self._headers,
                timeout=self.timeout,
            )
        except Exception as exc:
            return False, str(exc), []
        if self._status_code(info_resp) != 200:
            return False, f"HTTP {self._status_code(info_resp)}", []
        info = self._json(info_resp)
        server_name = ""
        if isinstance(info, dict):
            server_name = info.get("ServerName") or info.get("Name") or ""

        try:
            users_resp = requests.get(
                f"{self.server_url}/Users",
                headers=self._headers,
                timeout=self.timeout,
            )
        except Exception as exc:
            return False, str(exc), []
        if self._status_code(users_resp) != 200:
            return False, f"HTTP {self._status_code(users_resp)}", []
        users_data = self._json(users_resp)
        users = []
        if isinstance(users_data, list):
            for user in users_data:
                if not isinstance(user, dict):
                    continue
                uid = user.get("Id") or user.get("id") or ""
                name = user.get("Name") or user.get("name") or ""
                if uid:
                    users.append((str(uid), str(name)))
        return True, str(server_name), users

    def _item_params(self):
        return {
            "Recursive": "true",
            "IncludeItemTypes": "Episode,Movie",
            "Fields": "Path,UserData,RunTimeTicks",
        }

    def _fetch_items(self):
        """Fetch items for the configured (or resolved) user."""
        if not self._configured():
            return None
        user_id = self._resolve_user_id()
        if not user_id:
            return None
        try:
            response = requests.get(
                f"{self.server_url}/Users/{user_id}/Items",
                headers=self._headers,
                params=self._item_params(),
                timeout=self.timeout,
            )
        except Exception:
            return None
        if self._status_code(response) != 200:
            return None
        data = self._json(response)
        if not isinstance(data, dict):
            return None
        items = data.get("Items")
        if not isinstance(items, list):
            return None
        return items

    def _refresh_item_map(self):
        """Refresh path -> item id cache from Jellyfin, returning success."""
        items = self._fetch_items()
        if items is None:
            return False
        mapping = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_path = item.get("Path")
            item_id = item.get("Id") or item.get("id")
            if not isinstance(raw_path, str) or not raw_path or not item_id:
                continue
            resolved = normalize_path(raw_path)
            mapping[resolved] = str(item_id)
        self._path_to_item_id.update(mapping)
        return True

    def pull_watch_state(self, watch_store, library_dir):
        """Pull Jellyfin watch state into watch_store for library files."""
        if not self._configured() or watch_store is None:
            return 0
        try:
            library_root = Path(library_dir).resolve(strict=False)
        except Exception:
            return 0
        items = self._fetch_items()
        if items is None:
            return 0

        updated = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_path = item.get("Path")
            if not isinstance(raw_path, str) or not raw_path:
                continue
            resolved = normalize_path(raw_path)

            item_id = item.get("Id") or item.get("id")
            if item_id:
                self._path_to_item_id[resolved] = str(item_id)

            try:
                Path(resolved).relative_to(library_root)
            except ValueError:
                continue

            user_data = item.get("UserData")
            if not isinstance(user_data, dict):
                user_data = {}
            played = bool(user_data.get("Played", False))
            pos_sec = ticks_to_seconds(user_data.get("PlaybackPositionTicks", 0))
            runtime_ticks = item.get("RunTimeTicks")
            if runtime_ticks is None:
                runtime_ticks = user_data.get("RunTimeTicks", 0)
            dur_sec = ticks_to_seconds(runtime_ticks)
            last_played = _parse_iso_ts(user_data.get("LastPlayedDate"))

            local = watch_store.get(resolved)
            newer_remote = (
                local is None
                or last_played > (local.updated_at + TIMESTAMP_EPSILON)
                or (played and not local.watched)
            )
            if not newer_remote:
                continue

            if played:
                if local is None or last_played > (
                    local.updated_at + TIMESTAMP_EPSILON
                ):
                    watch_store.update_progress(resolved, pos_sec, dur_sec)
                watch_store.set_watched(resolved, True)
            else:
                watch_store.update_progress(resolved, pos_sec, dur_sec)
            updated += 1
        return updated

    def push_entry(self, entry):
        """Push a local WatchEntry to Jellyfin. Never raises."""
        if entry is None or not isinstance(entry, WatchEntry):
            return False
        if is_stream_key(entry.path):
            return False
        if not self._configured() or not self.user_id:
            return False
        try:
            resolved = normalize_path(entry.path)
        except Exception:
            return False
        item_id = self._path_to_item_id.get(resolved)
        if not item_id:
            try:
                self._refresh_item_map()
            except Exception:
                return False
            item_id = self._path_to_item_id.get(resolved)
        if not item_id:
            return False

        try:
            if entry.watched:
                response = requests.post(
                    f"{self.server_url}/Users/{self.user_id}/PlayedItems/{item_id}",
                    headers=self._headers,
                    timeout=self.timeout,
                )
            else:
                response = requests.post(
                    f"{self.server_url}/Users/{self.user_id}/Items/{item_id}/UserData",
                    headers=self._headers,
                    json={
                        "Played": False,
                        "PlaybackPositionTicks": seconds_to_ticks(
                            entry.position_sec
                        ),
                    },
                    timeout=self.timeout,
                )
        except Exception:
            return False
        return 200 <= self._status_code(response) < 300

    def trigger_library_scan(self):
        """Ask Jellyfin to refresh its library. Never raises."""
        if not self._configured():
            return False
        try:
            response = requests.post(
                f"{self.server_url}/Library/Refresh",
                headers=self._headers,
                timeout=self.timeout,
            )
        except Exception:
            return False
        return 200 <= self._status_code(response) < 300
