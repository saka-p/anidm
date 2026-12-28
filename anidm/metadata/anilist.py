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
