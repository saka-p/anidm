import datetime
import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from curl_cffi import requests

API_URL = "https://graphql.anilist.co"

RELATIONS_CACHE_DIR = Path.home() / ".cache" / "ani-dm" / "relations"
RELATIONS_MAX_AGE = 7 * 24 * 3600
ALLOWED_RELATIONS = ("PREQUEL", "SEQUEL", "PARENT", "SIDE_STORY")

HOME_CACHE_PATH = Path.home() / ".cache" / "ani-dm" / "home.json"
HOME_RECS_CACHE_PATH = Path.home() / ".cache" / "ani-dm" / "home_recs.json"
HOME_CACHE_MAX_AGE = 6 * 3600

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
class RelationItem:
    relation_type: str
    info: AnimeInfo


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
