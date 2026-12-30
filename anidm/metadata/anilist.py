import datetime
import json
import os
import re
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path

from curl_cffi import requests

API_URL = "https://graphql.anilist.co"
ANIZIP_URL = "https://api.ani.zip/mappings"

RELATIONS_CACHE_DIR = Path.home() / ".cache" / "ani-dm" / "relations"
EPISODE_META_CACHE_DIR = Path.home() / ".cache" / "ani-dm" / "episode_meta"
EPISODE_META_CACHE_VERSION = 2
EPISODE_META_EMPTY_MAX_AGE = 6 * 3600
RELATIONS_MAX_AGE = 7 * 24 * 3600
ALLOWED_RELATIONS = ("PREQUEL", "SEQUEL", "PARENT", "SIDE_STORY")

HOME_CACHE_PATH = Path.home() / ".cache" / "ani-dm" / "home.json"
HOME_EXTRA_CACHE_PATH = Path.home() / ".cache" / "ani-dm" / "home_extra.json"
HOME_RECS_CACHE_PATH = Path.home() / ".cache" / "ani-dm" / "home_recs.json"
HOME_CACHE_MAX_AGE = 6 * 3600
TITLE_CACHE_PATH = Path.home() / ".cache" / "ani-dm" / "anilist_titles.json"
TITLE_CACHE_MAX_AGE = 14 * 24 * 3600
TITLE_MISS_MAX_AGE = 24 * 3600
EXTRA_HOME_FEEDS = ("upcoming", "movies", "action", "comedy", "fantasy")
BROWSE_GENRES = (
    "Action",
    "Adventure",
    "Comedy",
    "Drama",
    "Fantasy",
    "Horror",
    "Mecha",
    "Mystery",
    "Psychological",
    "Romance",
    "Sci-Fi",
    "Slice of Life",
    "Sports",
    "Supernatural",
    "Thriller",
)
BROWSE_FORMATS = ("TV", "MOVIE", "OVA", "ONA", "SPECIAL")
BROWSE_SORTS = (
    "POPULARITY_DESC",
    "SCORE_DESC",
    "TRENDING_DESC",
    "START_DATE_DESC",
)
AIRING_CACHE_PATH = Path.home() / ".cache" / "ani-dm" / "airing_status.json"
AIRING_CACHE_MAX_AGE = 30 * 60

_HOME_MEDIA_FIELDS = """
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
"""

HOME_QUERY = f"""
query ($season: MediaSeason, $seasonYear: Int) {{
  seasonal: Page(page: 1, perPage: 16) {{
    media(season: $season, seasonYear: $seasonYear, type: ANIME, sort: POPULARITY_DESC, isAdult: false) {{
{_HOME_MEDIA_FIELDS}
    }}
  }}
  trending: Page(page: 1, perPage: 16) {{
    media(type: ANIME, sort: TRENDING_DESC, isAdult: false) {{
{_HOME_MEDIA_FIELDS}
    }}
  }}
  popular: Page(page: 1, perPage: 16) {{
    media(type: ANIME, sort: SCORE_DESC, popularity_greater: 30000, isAdult: false) {{
{_HOME_MEDIA_FIELDS}
    }}
  }}
}}
"""

HOME_EXTRA_QUERY = f"""
query ($nextSeason: MediaSeason, $nextYear: Int) {{
  upcoming: Page(page: 1, perPage: 16) {{
    media(season: $nextSeason, seasonYear: $nextYear, type: ANIME, sort: POPULARITY_DESC, isAdult: false) {{
{_HOME_MEDIA_FIELDS}
    }}
  }}
  movies: Page(page: 1, perPage: 16) {{
    media(type: ANIME, format: MOVIE, sort: POPULARITY_DESC, isAdult: false) {{
{_HOME_MEDIA_FIELDS}
    }}
  }}
  action: Page(page: 1, perPage: 16) {{
    media(type: ANIME, genre: "Action", sort: POPULARITY_DESC, isAdult: false) {{
{_HOME_MEDIA_FIELDS}
    }}
  }}
  comedy: Page(page: 1, perPage: 16) {{
    media(type: ANIME, genre: "Comedy", sort: SCORE_DESC, popularity_greater: 25000, isAdult: false) {{
{_HOME_MEDIA_FIELDS}
    }}
  }}
  fantasy: Page(page: 1, perPage: 16) {{
    media(type: ANIME, genre: "Fantasy", sort: SCORE_DESC, popularity_greater: 25000, isAdult: false) {{
{_HOME_MEDIA_FIELDS}
    }}
  }}
}}
"""

BROWSE_QUERY = f"""
query (
  $page: Int,
  $perPage: Int,
  $search: String,
  $genre: String,
  $season: MediaSeason,
  $seasonYear: Int,
  $format: MediaFormat,
  $sort: [MediaSort]
) {{
  Page(page: $page, perPage: $perPage) {{
    pageInfo {{ hasNextPage }}
    media(
      type: ANIME,
      search: $search,
      genre: $genre,
      season: $season,
      seasonYear: $seasonYear,
      format: $format,
      sort: $sort,
      isAdult: false
    ) {{
{_HOME_MEDIA_FIELDS}
    }}
  }}
}}
"""

AIRING_QUERY = """
query ($ids: [Int]) {
  Page(page: 1, perPage: 50) {
    media(id_in: $ids, type: ANIME) {
      id
      status
      episodes
      nextAiringEpisode {
        episode
        airingAt
      }
    }
  }
}
"""

RECOMMENDATIONS_QUERY = """
query ($ids: [Int]) {
  Page(page: 1, perPage: 6) {
    media(id_in: $ids, type: ANIME) {
      id
      recommendations(perPage: 8, sort: RATING_DESC) {
        nodes {
          rating
          mediaRecommendation {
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
}
"""


def current_anime_season(dt=None):
    if dt is None:
        dt = datetime.date.today()
    month = dt.month
    if month <= 3:
        season = "WINTER"
    elif month <= 6:
        season = "SPRING"
    elif month <= 9:
        season = "SUMMER"
    else:
        season = "FALL"
    return season, dt.year


def next_anime_season(dt=None):
    season, year = current_anime_season(dt)
    order = ("WINTER", "SPRING", "SUMMER", "FALL")
    idx = order.index(season)
    if idx == 3:
        return "WINTER", year + 1
    return order[idx + 1], year


def _norm_title_key(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _atomic_write_json(cache_path, payload):
    cache_path = Path(cache_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        dir=cache_path.parent,
        prefix=f".{cache_path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(payload, fh)
        os.replace(tmp_path, cache_path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise

SEARCH_QUERY = """
query ($search: String) {
  Page(page: 1, perPage: 20) {
    media(search: $search, type: ANIME, sort: SEARCH_MATCH) {
      id
      title { romaji english }
      startDate { year }
      season
      seasonYear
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
"""

EPISODE_META_QUERY = """
query ($id: Int) {
  Media(id: $id, type: ANIME) {
    episodes
    streamingEpisodes {
      title
      thumbnail
    }
  }
}
"""

RELATIONS_QUERY = """
query ($id: Int) {
  Media(id: $id, type: ANIME) {
    relations {
      edges {
        relationType
        node {
          id
          type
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


@dataclass
class AnimeInfo:
    anilist_id: int
    title: str
    romaji: str
    english: str | None
    year: int | None
    season: str | None
    episodes: int | None
    score: int | None
    genres: list
    cover_url: str | None
    cover_url_large: str | None
    format: str | None
    description: str | None
    banner_url: str | None = None


@dataclass
class AiringStatus:
    anilist_id: int
    status: str
    total_episodes: int | None = None
    next_episode: int | None = None
    next_airing_at: int | None = None
    aired_episodes: int | None = None


@dataclass
class RelationItem:
    relation_type: str
    info: AnimeInfo


@dataclass
class EpisodeMeta:
    number: int
    title: str
    thumbnail: str | None = None


_EP_TITLE_RE = re.compile(r"^\s*(?:Episode|Ep\.?)\s*(\d+)\s*[-:–—]?\s*(.*)$", re.IGNORECASE)


def _clean_ep_title(raw):
    text = (raw or "").strip().replace("`", "'")
    return text


def _parse_anizip_episodes(payload):
    """Parse AniZip /mappings response into dict[int, EpisodeMeta] for regular episodes."""
    if not isinstance(payload, dict):
        return {}
    raw_eps = payload.get("episodes")
    if not isinstance(raw_eps, dict):
        return {}

    out = {}
    for key, item in raw_eps.items():
        if not isinstance(item, dict):
            continue
        key_str = str(key).strip()
        if not key_str.isdigit():
            continue
        num = int(key_str)
        if num < 1:
            continue
        titles = item.get("title") or {}
        if isinstance(titles, dict):
            title = _clean_ep_title(
                titles.get("en") or titles.get("x-jat") or titles.get("ja")
            )
        else:
            title = _clean_ep_title(str(titles))
        thumb = item.get("image") or None
        out[num] = EpisodeMeta(
            number=num,
            title=title or f"Episode {num}",
            thumbnail=thumb,
        )
    return out


def _parse_streaming_episodes(raw_list, expected_episodes=None):
    """Parse AniList streamingEpisodes into dict[int, EpisodeMeta].

    Rejects mismatched multi-season feeds (Crunchyroll attaches the latest
    season's episodes to older AniList season entries under the same series).
    """
    numbered = {}
    unnumbered = []
    for item in raw_list or []:
        if not isinstance(item, dict):
            continue
        raw_title = _clean_ep_title(item.get("title"))
        thumb = item.get("thumbnail") or None
        m = _EP_TITLE_RE.match(raw_title)
        if m:
            num = int(m.group(1))
            clean_title = m.group(2).strip() or f"Episode {num}"
            numbered[num] = EpisodeMeta(number=num, title=clean_title, thumbnail=thumb)
        elif raw_title or thumb:
            unnumbered.append((raw_title, thumb))

    if numbered:
        out = numbered
    else:
        out = {
            idx: EpisodeMeta(number=idx, title=title or f"Episode {idx}", thumbnail=thumb)
            for idx, (title, thumb) in enumerate(unnumbered, start=1)
        }

    if out and expected_episodes and expected_episodes > 0:
        if min(out) > 2 or max(out) > expected_episodes:
            return {}
    return out


def _node_to_anime_info(node):
    english = (node.get("title") or {}).get("english")
    romaji = (node.get("title") or {}).get("romaji")
    return AnimeInfo(
        anilist_id=node["id"],
        title=english or romaji,
        romaji=romaji,
        english=english,
        year=(node.get("startDate") or {}).get("year"),
        season=node.get("season"),
        episodes=node.get("episodes"),
        score=node.get("averageScore"),
        genres=node.get("genres") or [],
        cover_url=(node.get("coverImage") or {}).get("large"),
        cover_url_large=(node.get("coverImage") or {}).get("extraLarge"),
        format=node.get("format"),
        description=node.get("description"),
        banner_url=node.get("bannerImage"),
    )


class AniListClient:
    def __init__(self):
        self._title_lock = threading.Lock()
        self._title_cache = None
        self._title_cache_path = None

    def search(self, query):
        resp = requests.post(
            API_URL,
            json={"query": SEARCH_QUERY, "variables": {"search": query}},
            impersonate="chrome",
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()

        results = []
        for m in data["data"]["Page"]["media"]:
            english = m["title"].get("english")
            romaji = m["title"].get("romaji")
            results.append(AnimeInfo(
                anilist_id=m["id"],
                title=english or romaji,
                romaji=romaji,
                english=english,
                year=(m["startDate"] or {}).get("year"),
                season=m.get("season"),
                episodes=m.get("episodes"),
                score=m.get("averageScore"),
                genres=m.get("genres") or [],
                cover_url=(m["coverImage"] or {}).get("large"),
                cover_url_large=(m["coverImage"] or {}).get("extraLarge"),
                format=m.get("format"),
                description=m.get("description"),
                banner_url=m.get("bannerImage"),
            ))
        return results

    def browse(
        self,
        *,
        search=None,
        genre=None,
        season=None,
        year=None,
        fmt=None,
        sort="POPULARITY_DESC",
        page=1,
        per_page=24,
    ):
        variables = {
            "page": int(page),
            "perPage": int(per_page),
        }
        if isinstance(search, str) and search.strip():
            variables["search"] = search.strip()
        if isinstance(genre, str) and genre.strip():
            variables["genre"] = genre.strip()
        if isinstance(season, str) and season.strip():
            variables["season"] = season.strip()
        if year is not None:
            variables["seasonYear"] = int(year)
        if isinstance(fmt, str) and fmt.strip():
            variables["format"] = fmt.strip()

        if isinstance(sort, str) and sort in BROWSE_SORTS:
            variables["sort"] = [sort]
        elif isinstance(sort, (list, tuple)):
            valid_sorts = [item for item in sort if item in BROWSE_SORTS]
            variables["sort"] = valid_sorts or ["POPULARITY_DESC"]
        else:
            variables["sort"] = ["POPULARITY_DESC"]

        resp = requests.post(
            API_URL,
            json={"query": BROWSE_QUERY, "variables": variables},
            impersonate="chrome",
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()

        page_data = (data.get("data") or {}).get("Page") or {}
        media_list = page_data.get("media") or []
        items = [
            _node_to_anime_info(m)
            for m in media_list
            if m and m.get("id") is not None
        ]
        has_next_page = bool(
            (page_data.get("pageInfo") or {}).get("hasNextPage", False)
        )
        return items, has_next_page

    def check_airing_updates(
        self,
        anilist_ids,
        cache_path=AIRING_CACHE_PATH,
        force_refresh=False,
    ):
        clean_ids = set()
        for value in anilist_ids or []:
            try:
                aid = int(value)
            except (TypeError, ValueError):
                continue
            if aid > 0:
                clean_ids.add(aid)
        clean_ids = sorted(clean_ids)[:50]
        if not clean_ids:
            return {}

        if not force_refresh:
            cached = self._load_airing_cache(cache_path, clean_ids)
            if cached is not None:
                return cached

        resp = requests.post(
            API_URL,
            json={"query": AIRING_QUERY, "variables": {"ids": clean_ids}},
            impersonate="chrome",
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()

        media_list = (
            ((data.get("data") or {}).get("Page") or {}).get("media") or []
        )
        result = {}
        for media in media_list:
            if not isinstance(media, dict):
                continue
            raw_id = media.get("id")
            try:
                aid = int(raw_id)
            except (TypeError, ValueError):
                continue
            if aid <= 0:
                continue
            status = media.get("status")
            if not isinstance(status, str):
                status = ""

            raw_episodes = media.get("episodes")
            total_episodes = None
            if raw_episodes is not None and not isinstance(raw_episodes, bool):
                try:
                    total_episodes = int(raw_episodes)
                except (TypeError, ValueError):
                    total_episodes = None
                if total_episodes is not None and total_episodes <= 0:
                    total_episodes = None

            next_airing = media.get("nextAiringEpisode")
            if not isinstance(next_airing, dict):
                next_airing = {}
            raw_next_ep = next_airing.get("episode")
            next_episode = None
            if (
                isinstance(raw_next_ep, int)
                and not isinstance(raw_next_ep, bool)
                and raw_next_ep >= 1
            ):
                next_episode = raw_next_ep
            raw_airing_at = next_airing.get("airingAt")
            next_airing_at = None
            if raw_airing_at is not None and not isinstance(raw_airing_at, bool):
                try:
                    next_airing_at = int(raw_airing_at)
                except (TypeError, ValueError):
                    next_airing_at = None

            if next_episode is not None:
                aired_episodes = next_episode - 1
            elif status == "FINISHED" and total_episodes:
                aired_episodes = total_episodes
            else:
                aired_episodes = None

            result[aid] = AiringStatus(
                anilist_id=aid,
                status=status,
                total_episodes=total_episodes,
                next_episode=next_episode,
                next_airing_at=next_airing_at,
                aired_episodes=aired_episodes,
            )

        self._save_airing_cache(cache_path, clean_ids, result)
        return result

    def _load_airing_cache(self, cache_path, ids):
        try:
            data = json.loads(Path(cache_path).read_text())
            saved = float(data["saved"])
            if time.time() - saved >= AIRING_CACHE_MAX_AGE:
                return None
            if data.get("ids") != ids:
                return None
            items = data.get("items")
            if not isinstance(items, dict):
                return None
            result = {}
            for key, entry in items.items():
                status = AiringStatus(**entry)
                result[int(key)] = status
            return result
        except Exception:
            return None

    def _save_airing_cache(self, cache_path, ids, result):
        try:
            payload = {
                "saved": time.time(),
                "ids": ids,
                "items": {
                    str(aid): asdict(status)
                    for aid, status in result.items()
                },
            }
            _atomic_write_json(cache_path, payload)
        except Exception:
            pass

    def get_relations(self, anilist_id, cache_dir=RELATIONS_CACHE_DIR):
        if not anilist_id:
            return []

        cache_dir = Path(cache_dir)
        cache_path = cache_dir / f"{int(anilist_id)}.json"

        cached = self._load_relations_cache(cache_path)
        if cached is not None:
            return cached

        resp = requests.post(
            API_URL,
            json={
                "query": RELATIONS_QUERY,
                "variables": {"id": int(anilist_id)},
            },
            impersonate="chrome",
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()

        edges = (
            (data.get("data", {}).get("Media") or {})
            .get("relations", {})
            .get("edges", [])
            or []
        )

        items = []
        for edge in edges:
            relation_type = edge.get("relationType")
            node = edge.get("node") or {}
            if node.get("type") != "ANIME":
                continue
            if relation_type not in ALLOWED_RELATIONS:
                continue
            items.append(RelationItem(
                relation_type=relation_type,
                info=_node_to_anime_info(node),
            ))

        items.sort(key=lambda item: (
            ALLOWED_RELATIONS.index(item.relation_type),
            item.info.year or 9999,
            item.info.title or "",
        ))

        self._save_relations_cache(cache_path, items)
        return items

    def get_episode_metadata(self, anilist_id, cache_dir=EPISODE_META_CACHE_DIR):
        """Fetch per-season episode titles and 16:9 thumbnails.

        Uses AniZip (TVDB/TMDB/AniDB mapped per AniList season ID) as primary
        because AniList's Crunchyroll streamingEpisodes often attach the latest
        season to older season entries. Falls back to AniList streamingEpisodes
        only when AniZip has no entries for this show.
        """
        if not anilist_id:
            return {}
        aid = int(anilist_id)
        cache_path = Path(cache_dir) / f"{aid}.json"
        cached = self._load_episode_meta_cache(cache_path)
        if cached is not None:
            return cached

        parsed = {}
        try:
            az_resp = requests.get(
                ANIZIP_URL,
                params={"anilist_id": aid},
                impersonate="chrome",
                timeout=10,
            )
            if az_resp.status_code == 200:
                parsed = _parse_anizip_episodes(az_resp.json())
        except Exception:
            parsed = {}

        if not parsed:
            try:
                resp = requests.post(
                    API_URL,
                    json={
                        "query": EPISODE_META_QUERY,
                        "variables": {"id": aid},
                    },
                    impersonate="chrome",
                    timeout=15,
                )
                resp.raise_for_status()
                data = resp.json()
                media = (data.get("data") or {}).get("Media") or {}
                raw = media.get("streamingEpisodes") or []
                parsed = _parse_streaming_episodes(
                    raw, expected_episodes=media.get("episodes")
                )
            except Exception:
                parsed = {}

        self._save_episode_meta_cache(cache_path, parsed)
        return parsed

    def _load_episode_meta_cache(self, cache_path):
        try:
            data = json.loads(Path(cache_path).read_text())
            if data.get("version") != EPISODE_META_CACHE_VERSION:
                return None
            episodes = data.get("episodes") or {}
            max_age = RELATIONS_MAX_AGE if episodes else EPISODE_META_EMPTY_MAX_AGE
            if time.time() - float(data["saved"]) >= max_age:
                return None
            out = {}
            for k, v in episodes.items():
                out[int(k)] = EpisodeMeta(**v)
            return out
        except Exception:
            return None

    def _save_episode_meta_cache(self, cache_path, episodes):
        try:
            payload = {
                "version": EPISODE_META_CACHE_VERSION,
                "saved": time.time(),
                "episodes": {str(k): asdict(v) for k, v in episodes.items()},
            }
            _atomic_write_json(cache_path, payload)
        except Exception:
            pass

    def get_home_feeds(
        self,
        cache_path=HOME_CACHE_PATH,
        force_refresh=False,
    ):
        season, year = current_anime_season()
        if not force_refresh:
            cached = self._load_home_cache(cache_path, season, year)
            if cached is not None:
                return cached

        resp = requests.post(
            API_URL,
            json={
                "query": HOME_QUERY,
                "variables": {"season": season, "seasonYear": year},
            },
            impersonate="chrome",
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()

        payload = data.get("data") or {}
        feeds = {}
        for name in ("seasonal", "trending", "popular"):
            media = (payload.get(name) or {}).get("media") or []
            feeds[name] = [
                _node_to_anime_info(m)
                for m in media
                if m and m.get("id") is not None
            ]

        self._save_home_cache(cache_path, season, year, feeds)
        return feeds

    def get_extra_home_feeds(
        self,
        cache_path=HOME_EXTRA_CACHE_PATH,
        force_refresh=False,
    ):
        next_season, next_year = next_anime_season()
        if not force_refresh:
            cached = self._load_extra_home_cache(cache_path, next_season, next_year)
            if cached is not None:
                return cached

        resp = requests.post(
            API_URL,
            json={
                "query": HOME_EXTRA_QUERY,
                "variables": {"nextSeason": next_season, "nextYear": next_year},
            },
            impersonate="chrome",
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()

        payload = data.get("data") or {}
        feeds = {}
        for name in EXTRA_HOME_FEEDS:
            media = (payload.get(name) or {}).get("media") or []
            feeds[name] = [
                _node_to_anime_info(m)
                for m in media
                if m and m.get("id") is not None
            ]

        self._save_extra_home_cache(cache_path, next_season, next_year, feeds)
        return feeds

    def resolve_info(self, title, cache_path=TITLE_CACHE_PATH):
        """Look up AnimeInfo by title via AniList with a persistent disk cache."""
        key = _norm_title_key(title)
        if not key:
            return None

        cache_path = Path(cache_path)
        now = time.time()
        with self._title_lock:
            store = self._load_title_cache_locked(cache_path)
            entry = store.get(key)
            if isinstance(entry, dict):
                saved = float(entry.get("saved") or 0.0)
                info_dict = entry.get("info")
                if info_dict is None:
                    if now - saved < TITLE_MISS_MAX_AGE:
                        return None
                elif now - saved < TITLE_CACHE_MAX_AGE:
                    try:
                        return AnimeInfo(**info_dict)
                    except Exception:
                        pass

        try:
            hits = self.search(title)
        except Exception:
            return None

        best = None
        best_ratio = 0.0
        for item in hits:
            candidates = [c for c in (item.title, item.english, item.romaji) if c]
            ratio = max(
                (SequenceMatcher(None, key, _norm_title_key(c)).ratio() for c in candidates),
                default=0.0,
            )
            if ratio > best_ratio:
                best_ratio = ratio
                best = item

        matched = best if (best is not None and best_ratio >= 0.65) else (hits[0] if hits else None)
        with self._title_lock:
            store = self._load_title_cache_locked(cache_path)
            store[key] = {
                "saved": time.time(),
                "info": asdict(matched) if matched is not None else None,
            }
            try:
                _atomic_write_json(cache_path, store)
            except Exception:
                pass
        return matched

    def _load_title_cache_locked(self, cache_path):
        if self._title_cache is not None and self._title_cache_path == cache_path:
            return self._title_cache
        try:
            data = json.loads(cache_path.read_text())
            if not isinstance(data, dict):
                data = {}
        except Exception:
            data = {}
        self._title_cache = data
        self._title_cache_path = cache_path
        return data

    def _load_extra_home_cache(self, cache_path, next_season, next_year):
        try:
            data = json.loads(Path(cache_path).read_text())
            saved = float(data["saved"])
            if time.time() - saved >= HOME_CACHE_MAX_AGE:
                return None
            if data.get("next_season") != next_season or data.get("next_year") != next_year:
                return None
            feeds_data = data["feeds"]
            feeds = {}
            for name in EXTRA_HOME_FEEDS:
                entries = feeds_data.get(name)
                if not isinstance(entries, list):
                    return None
                feeds[name] = [AnimeInfo(**entry) for entry in entries]
            return feeds
        except Exception:
            return None

    def _save_extra_home_cache(self, cache_path, next_season, next_year, feeds):
        try:
            payload = {
                "saved": time.time(),
                "next_season": next_season,
                "next_year": next_year,
                "feeds": {
                    name: [asdict(info) for info in feeds.get(name, [])]
                    for name in EXTRA_HOME_FEEDS
                },
            }
            _atomic_write_json(cache_path, payload)
        except Exception:
            pass

    def get_recommendations_for(
        self,
        seed_ids,
        exclude_ids=None,
        limit=16,
        cache_path=HOME_RECS_CACHE_PATH,
        force_refresh=False,
    ):
        clean_seeds = []
        seen_seeds = set()
        for seed in seed_ids or []:
            try:
                seed_int = int(seed)
            except (TypeError, ValueError):
                continue
            if seed_int <= 0 or seed_int in seen_seeds:
                continue
            seen_seeds.add(seed_int)
            clean_seeds.append(seed_int)
            if len(clean_seeds) >= 6:
                break
        if not clean_seeds:
            return []

        seed_key = sorted(clean_seeds)
        if not force_refresh:
            cached = self._load_recs_cache(cache_path, seed_key)
            if cached is not None:
                return cached

        resp = requests.post(
            API_URL,
            json={
                "query": RECOMMENDATIONS_QUERY,
                "variables": {"ids": clean_seeds},
            },
            impersonate="chrome",
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()

        excluded = set()
        for value in exclude_ids or []:
            try:
                excluded.add(int(value))
            except (TypeError, ValueError):
                continue
        seed_set = set(clean_seeds)

        scores = {}
        infos = {}
        media_list = (
            (data.get("data") or {}).get("Page") or {}
        ).get("media") or []
        for media in media_list:
            if not media:
                continue
            nodes = (
                (media.get("recommendations") or {}).get("nodes")
                or []
            )
            for node in nodes:
                if not node:
                    continue
                rec = node.get("mediaRecommendation")
                if not rec:
                    continue
                rec_id = rec.get("id")
                if rec_id is None:
                    continue
                try:
                    rec_id = int(rec_id)
                except (TypeError, ValueError):
                    continue
                if rec_id in seed_set or rec_id in excluded:
                    continue
                if rec_id not in infos:
                    infos[rec_id] = _node_to_anime_info(rec)
                rating = node.get("rating")
                try:
                    weight = max(float(rating or 0), 1.0)
                except (TypeError, ValueError):
                    weight = 1.0
                scores[rec_id] = scores.get(rec_id, 0.0) + weight

        ranked_ids = sorted(
            infos,
            key=lambda rec_id: (
                scores.get(rec_id, 0.0),
                infos[rec_id].score or 0,
            ),
            reverse=True,
        )
        items = [infos[rec_id] for rec_id in ranked_ids[:limit]]

        self._save_recs_cache(cache_path, seed_key, items)
        return items

    def _load_home_cache(self, cache_path, season, year):
        try:
            data = json.loads(Path(cache_path).read_text())
            saved = float(data["saved"])
            if time.time() - saved >= HOME_CACHE_MAX_AGE:
                return None
            if data.get("season") != season or data.get("year") != year:
                return None
            feeds_data = data["feeds"]
            feeds = {}
            for name in ("seasonal", "trending", "popular"):
                entries = feeds_data.get(name)
                if not isinstance(entries, list):
                    return None
                feeds[name] = [AnimeInfo(**entry) for entry in entries]
            return feeds
        except Exception:
            return None

    def _save_home_cache(self, cache_path, season, year, feeds):
        try:
            payload = {
                "saved": time.time(),
                "key": f"{season}-{year}",
                "season": season,
                "year": year,
                "feeds": {
                    name: [asdict(info) for info in feeds.get(name, [])]
                    for name in ("seasonal", "trending", "popular")
                },
            }
            _atomic_write_json(cache_path, payload)
        except Exception:
            pass

    def _load_recs_cache(self, cache_path, seed_key):
        try:
            data = json.loads(Path(cache_path).read_text())
            saved = float(data["saved"])
            if time.time() - saved >= HOME_CACHE_MAX_AGE:
                return None
            if data.get("seed_ids") != seed_key:
                return None
            return [AnimeInfo(**entry) for entry in data["items"]]
        except Exception:
            return None

    def _save_recs_cache(self, cache_path, seed_key, items):
        try:
            payload = {
                "saved": time.time(),
                "seed_ids": seed_key,
                "items": [asdict(info) for info in items],
            }
            _atomic_write_json(cache_path, payload)
        except Exception:
            pass

    def _load_relations_cache(self, cache_path):
        try:
            data = json.loads(cache_path.read_text())
            saved = float(data["saved"])
            if time.time() - saved >= RELATIONS_MAX_AGE:
                return None
            items = []
            for entry in data["items"]:
                info = AnimeInfo(**entry["info"])
                items.append(RelationItem(
                    relation_type=entry["relation_type"],
                    info=info,
                ))
            return items
        except Exception:
            return None

    def _save_relations_cache(self, cache_path, items):
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "saved": time.time(),
                "items": [
                    {"relation_type": item.relation_type, "info": asdict(item.info)}
                    for item in items
                ],
            }
            fd, tmp_path = tempfile.mkstemp(
                dir=cache_path.parent,
                prefix=f".{cache_path.name}.",
                suffix=".tmp",
            )
            try:
                with os.fdopen(fd, "w") as fh:
                    json.dump(payload, fh)
                os.replace(tmp_path, cache_path)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        except Exception:
            pass
