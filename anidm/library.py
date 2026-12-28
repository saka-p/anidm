"""Single source of truth for library layout, sidecars, and library scanning."""

import dataclasses
import json
import re
from pathlib import Path

from . import meta
from .metadata.anilist import AnimeInfo

LIBRARY_DIR = Path.home() / "Videos" / "ani-dm"
SIDECAR_NAME = ".anidm.json"


def safe_name(name):
    cleaned = name.replace("/", "-").replace("\\", "-")
    cleaned = re.sub(r"[\x00-\x1f]", "", cleaned)
    return cleaned.strip().rstrip(".") or "Untitled"


def ep_tag(number):
    try:
        return f"E{int(number):02d}"
    except (TypeError, ValueError):
        return f"E{number}"


def season_for(mtype):
    if (mtype or "").lower() in ("ova", "special", "music"):
        return 0
    return 1


def season_episode_number(episode_number, meta_entry, entry_min=None):
    """Convert a source's (often absolute) episode number to a per-season number.

    Anchored on the lowest episode number seen for this title, so it is
    correct whether the source restarts each entry at 1 or counts absolutely,
    and a folded cour continues via ep_base (Part 2 -> E14..).
    """
    try:
        n = int(episode_number)
    except (TypeError, ValueError):
        return episode_number
    if entry_min is None:
        return episode_number
    return n - entry_min + (meta_entry.get("ep_base", 1) or 1)


def library_root(anime_title, dest_dir=LIBRARY_DIR, meta_entry=None, layout="jellyfin"):
    m = meta.get_by_title(anime_title) if meta_entry is None else meta_entry
    dest = Path(dest_dir)
    if layout == "flat":
        return dest / safe_name(anime_title)
    if (m.get("type") or "").lower() == "movie":
        safe = safe_name(anime_title)
        name = f"{safe} ({m['year']})" if m.get("year") else safe
        return dest / "Movies" / name
    tmdb = m.get("tmdb_id")
    if tmdb:
        base = safe_name(m.get("base_title") or anime_title)
        return dest / "Shows" / f"{base} [tmdbid-{tmdb}]"
    return dest / "Shows" / safe_name(anime_title)


def library_path(
    anime_title,
    episode_number,
    dest_dir=LIBRARY_DIR,
    entry_min=None,
    meta_entry=None,
    layout="jellyfin",
):
    m = meta.get_by_title(anime_title) if meta_entry is None else meta_entry
    root = library_root(anime_title, dest_dir, meta_entry=m, layout=layout)
    if layout == "flat":
        if (m.get("type") or "").lower() == "movie":
            return root / f"{root.name}.mp4"
        num = season_episode_number(episode_number, m, entry_min=entry_min)
        return root / f"{root.name} - {ep_tag(num)}.mp4"
    if (m.get("type") or "").lower() == "movie":
        return root / f"{root.name}.mp4"
    if m.get("tmdb_id") and m.get("season") is not None:
        season = m["season"]
        base = safe_name(m.get("base_title") or anime_title)
    else:
        season = season_for(m.get("type"))
        base = safe_name(anime_title)
    num = season_episode_number(episode_number, m, entry_min=entry_min)
    return root / f"Season {season:02d}" / f"{base} S{season:02d}{ep_tag(num)}.mp4"


def write_sidecar(folder, info):
    try:
        data = dataclasses.asdict(info)
        (Path(folder) / SIDECAR_NAME).write_text(json.dumps(data, indent=2))
    except Exception:
        pass


def read_sidecar(folder):
    try:
        data = json.loads((Path(folder) / SIDECAR_NAME).read_text())
        return AnimeInfo(**data)
    except Exception:
        return None


def info_from_meta(m, title):
    if not m:
        return None
    name = m.get("title") or title
    return AnimeInfo(
        anilist_id=m.get("anilist_id"),
        title=name,
        romaji=name,
        english=name,
        year=m.get("year"),
        season=None,
        episodes=m.get("episodes"),
        score=m.get("score"),
        genres=m.get("genres") or [],
        cover_url=m.get("cover_url"),
        cover_url_large=m.get("cover_url"),
        format=m.get("type"),
        description=m.get("synopsis"),
    )


def scan_library(library_dir=LIBRARY_DIR, layout="jellyfin"):
    """Scan downloaded media in either Jellyfin or flat layout.

    Missing sidecars fall back to read-only metadata lookups and are never
    written to disk.
    """
    lib = Path(library_dir)
    results = []
    if not lib.is_dir():
        return results

    if layout == "flat":
        for folder in sorted(lib.iterdir()):
            if not folder.is_dir() or folder.name in ("Movies", "Shows"):
                continue
            count = len(list(folder.glob("*.mp4")))
            if not count:
                continue
            info = read_sidecar(folder)
            if info is None:
                info = info_from_meta(meta.get_by_title(folder.name), folder.name)
            results.append((folder.name, folder, count, info))
        return results

    movies = lib / "Movies"
    if movies.is_dir():
        for folder in sorted(movies.iterdir()):
            if not folder.is_dir():
                continue
            count = len(list(folder.glob("*.mp4")))
            if count:
                info = read_sidecar(folder)
                if info is None:
                    title = re.sub(r"\s*\(\d{4}\)$", "", folder.name)
                    info = info_from_meta(meta.get_by_title(title), title)
                results.append((folder.name, folder, count, info))

    shows = lib / "Shows"
    if shows.is_dir():
        for show in sorted(shows.iterdir()):
            if not show.is_dir():
                continue
            base = re.sub(r"\s*\[tmdbid-\d+\]$", "", show.name)
            tmdb_m = re.search(r"\[tmdbid-(\d+)\]", show.name)
            tmdb_id = int(tmdb_m.group(1)) if tmdb_m else None
            for season in sorted(show.iterdir()):
                if not season.is_dir() or not season.name.startswith("Season "):
                    continue
                count = len(list(season.glob("*.mp4")))
                if not count:
                    continue
                info = read_sidecar(season) or read_sidecar(show)
                if info is None:
                    num_m = re.search(r"(\d+)", season.name)
                    num = int(num_m.group(1)) if num_m else None
                    m = meta.get_by_tmdb_season(tmdb_id, num) or meta.get_by_title(base)
                    info = info_from_meta(m, base)
                fallback = f"{base} ({season.name})"
                results.append((fallback, season, count, info))

    return results
