"""AniList OAuth / Bearer sync client for progress and planning lists."""

from curl_cffi import requests

from .metadata.anilist import AnimeInfo

API_URL = "https://graphql.anilist.co"

VIEWER_QUERY = "{ Viewer { id name } }"

SAVE_ENTRY_MUTATION = """
mutation ($mediaId: Int, $status: MediaListStatus, $progress: Int) {
  SaveMediaListEntry(mediaId: $mediaId, status: $status, progress: $progress) {
    id
    status
    progress
  }
}
"""

PLANNING_QUERY = """
query ($userId: Int) {
  MediaListCollection(userId: $userId, type: ANIME, status: PLANNING) {
    lists {
      entries {
        media {
          id
          title { romaji english }
          startDate { year }
          season
          episodes
          averageScore
          genres
          coverImage { large extraLarge }
          bannerImage
          format
          description
        }
      }
    }
  }
}
"""


def _media_to_info(node):
    if not isinstance(node, dict) or node.get("id") is None:
        return None
    try:
        aid = int(node.get("id"))
    except (TypeError, ValueError):
        return None
    if aid <= 0:
        return None
    title = node.get("title") or {}
    if not isinstance(title, dict):
        title = {}
    english = title.get("english")
    romaji = title.get("romaji")
    start_date = node.get("startDate") or {}
    if not isinstance(start_date, dict):
        start_date = {}
    cover = node.get("coverImage") or {}
    if not isinstance(cover, dict):
        cover = {}
    return AnimeInfo(
        anilist_id=aid,
        title=english or romaji or "",
        romaji=romaji or "",
        english=english,
        year=start_date.get("year"),
        season=node.get("season"),
        episodes=node.get("episodes"),
        score=node.get("averageScore"),
        genres=node.get("genres") or [],
        cover_url=cover.get("large"),
        cover_url_large=cover.get("extraLarge"),
        format=node.get("format"),
        description=node.get("description"),
        banner_url=node.get("bannerImage"),
    )


def _error_message(errors):
    if isinstance(errors, list) and errors:
        first = errors[0]
        if isinstance(first, dict):
            message = first.get("message")
            if message:
                return str(message)
        return str(first)
    return "AniList GraphQL error"


class AniListSyncClient:
    """Clean AniList GraphQL client using Bearer token authentication."""

    def __init__(self, token: str, user_id: int = 0, username: str = "", timeout: int = 15):
        self.token = (token or "").strip()
        try:
            self.user_id = int(user_id or 0)
        except (TypeError, ValueError):
            self.user_id = 0
        self.username = username or ""
        self.timeout = timeout

    @property
    def headers(self):
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _execute(self, query, variables=None):
        """Post a GraphQL request and return (ok, data, error_msg)."""
        if not self.token:
            return False, {}, "Missing AniList token"
        try:
            response = requests.post(
                API_URL,
                json={"query": query, "variables": variables or {}},
                headers=self.headers,
                timeout=self.timeout,
                impersonate="chrome",
            )
        except Exception as exc:
            return False, {}, str(exc) or "AniList request failed"

        status = getattr(response, "status_code", 0)
        try:
            status = int(status)
        except (TypeError, ValueError):
            status = 0
        if status != 200:
            return False, {}, f"AniList HTTP {status}"

        try:
            payload = response.json()
        except Exception as exc:
            return False, {}, str(exc) or "Invalid AniList response"
        if not isinstance(payload, dict):
            return False, {}, "Invalid AniList response"

        errors = payload.get("errors")
        if errors:
            return False, {}, _error_message(errors)

        data = payload.get("data")
        if not isinstance(data, dict):
            return False, {}, "Missing AniList response data"
        return True, data, ""

    def test_connection(self) -> tuple[bool, str, int]:
        if not self.token:
            return False, "Missing AniList token", 0
        ok, data, error = self._execute(VIEWER_QUERY)
        if not ok:
            return False, error, 0
        viewer = data.get("Viewer")
        if not isinstance(viewer, dict):
            return False, "Missing Viewer in AniList response", 0
        try:
            user_id = int(viewer.get("id"))
        except (TypeError, ValueError):
            return False, "Invalid Viewer id in AniList response", 0
        if user_id <= 0:
            return False, "Invalid Viewer id in AniList response", 0
        name = str(viewer.get("name") or "")
        self.user_id = user_id
        self.username = name
        return True, name, user_id

    def _valid_media_id(self, anilist_id):
        if isinstance(anilist_id, bool):
            return None
        try:
            aid = int(anilist_id)
        except (TypeError, ValueError):
            return None
        return aid if aid > 0 else None

    def push_progress(
        self,
        anilist_id: int,
        episode_number: int | float,
        *,
        total_episodes: int | None = None,
    ) -> bool:
        try:
            if not self.token:
                return False
            aid = self._valid_media_id(anilist_id)
            if aid is None or isinstance(episode_number, bool):
                return False
            try:
                ep_value = float(episode_number)
            except (TypeError, ValueError):
                return False
            if ep_value != ep_value or ep_value < 1:
                return False
            progress = int(ep_value)
            if progress < 1:
                return False

            status = "CURRENT"
            if total_episodes:
                try:
                    total = int(total_episodes)
                except (TypeError, ValueError):
                    total = None
                if total is not None and progress >= total:
                    status = "COMPLETED"

            ok, _data, _error = self._execute(
                SAVE_ENTRY_MUTATION,
                {
                    "mediaId": aid,
                    "progress": progress,
                    "status": status,
                },
            )
            return bool(ok)
        except Exception:
            return False

    def push_planning(self, anilist_id: int) -> bool:
        try:
            if not self.token:
                return False
            aid = self._valid_media_id(anilist_id)
            if aid is None:
                return False
            ok, _data, _error = self._execute(
                SAVE_ENTRY_MUTATION,
                {"mediaId": aid, "status": "PLANNING"},
            )
            return bool(ok)
        except Exception:
            return False

    def sync_bookmarks(self, bookmark_store) -> tuple[int, int]:
        if not self.token or bookmark_store is None:
            return 0, 0

        if self.user_id <= 0:
            ok, _name, user_id = self.test_connection()
            if not ok or user_id <= 0:
                return 0, 0

        ok, data, _error = self._execute(
            PLANNING_QUERY, {"userId": int(self.user_id)}
        )
        if not ok:
            return 0, 0

        collection = data.get("MediaListCollection")
        if not isinstance(collection, dict):
            collection = {}

        remote_media = []
        lists = collection.get("lists")
        if isinstance(lists, list):
            for group in lists:
                if not isinstance(group, dict):
                    continue
                for entry in group.get("entries") or []:
                    if not isinstance(entry, dict):
                        continue
                    media = entry.get("media")
                    if isinstance(media, dict):
                        remote_media.append(media)

        if not remote_media:
            for entry in collection.get("entries") or []:
                if not isinstance(entry, dict):
                    continue
                media = entry.get("media")
                if isinstance(media, dict):
                    remote_media.append(media)

        remote_ids = set()
        pulled = 0
        for media in remote_media:
            aid = self._valid_media_id(media.get("id"))
            if aid is None:
                continue
            remote_ids.add(aid)
            if bookmark_store.is_bookmarked(aid):
                continue
            info = _media_to_info(media)
            if info is None:
                continue
            try:
                added = bookmark_store.add(info)
            except Exception:
                continue
            if added is not False:
                pulled += 1

        try:
            local_ids = set(bookmark_store.ids())
        except Exception:
            local_ids = set()

        pushed = 0
        for aid in sorted(local_ids):
            if aid in remote_ids:
                continue
            if self.push_planning(aid):
                pushed += 1

        return pulled, pushed
