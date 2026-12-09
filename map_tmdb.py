import json, collections, re, sys
from pathlib import Path


_ROMAN = {"ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8}


def _title_season(title, base_title):
    """(declared_season, is_continuation) from the title suffix after base_title.

    declared_season: explicit number ('... Season 2', '2nd Season', '... III').
    is_continuation: a bare cour marker ('... Part 2', '... Cour 2') with no
    season number, meaning the same season as the previous entry.
    """
    suffix = title or ""
    if base_title and suffix.lower().startswith(base_title.lower()):
        suffix = suffix[len(base_title):]
    s = suffix.lower()
    m = re.search(r"season\s*(\d+)", s) or re.search(r"(\d+)(?:st|nd|rd|th)\s*season", s)
    if m:
        return int(m.group(1)), False
    m = re.search(r"\b(ii|iii|iv|v|vi|vii|viii)\b", s)
    if m:
        return _ROMAN[m.group(1)], False
    cont = bool(re.search(r"\b(?:part|cour)\s*(?:2|3|4|ii|iii|iv)\b", s)
                or re.search(r"\b(?:2nd|second|final)\s+(?:cour|part|half)\b", s))
    return None, cont


def assign_unique_seasons(meta):
    """Assign each entry's season within its TMDB group.

    Prefer the number stated in the title, so a cour split ('Season 2 Part 2')
    folds into the same season as its first cour and genuinely-new seasons keep
    their real number. Numberless entries fall back to Fribb's TMDB season; a
    bare 'Part 2' continuation inherits the previous entry's season; remaining
    collisions among numberless entries are bumped. Specials stay 0.
    """
    groups = collections.defaultdict(list)
    for sess, v in meta.items():
        tv = v.get("tmdb_id")
        if tv and v.get("season") is not None:
            groups[tv].append(sess)

    for tv, sessions in groups.items():
        specials = [s for s in sessions if meta[s]["season"] == 0]
        mains = [s for s in sessions if meta[s]["season"] >= 1]
        mains.sort(key=lambda s: (meta[s].get("year") or 0, meta[s]["title"]))
        used = set()
        prev = None
        for s in mains:
            declared, cont = _title_season(meta[s].get("title"), meta[s].get("base_title"))
            if declared is not None:
                season = declared
            elif cont and prev is not None:
                season = prev
            else:
                season = meta[s]["season"]
                if season in used:
                    season = max(used) + 1
            used.add(season)
            meta[s]["season"] = season
            prev = season
        for s in specials:
            meta[s]["season"] = 0


def assign_ep_base(meta):
    """Per-entry starting episode number within its (tmdb, season) group.

    So a folded cour continues instead of restarting: Re:Zero S2 Part 1 starts
    at 1 (no ep_base), Part 2 starts at 14 (ep_base=14 = 1 + Part 1's 13 eps).
    Only stored when > 1; code defaults to 1.
    """
    groups = collections.defaultdict(list)
    for sess, v in meta.items():
        if v.get("tmdb_id") and v.get("season") and v["season"] >= 1:
            groups[(v["tmdb_id"], v["season"])].append(sess)
    for key, sessions in groups.items():
        sessions.sort(key=lambda s: (meta[s].get("year") or 0, meta[s]["title"]))
        cum = 0
        for s in sessions:
            meta[s].pop("ep_base", None)
            if 1 + cum > 1:
                meta[s]["ep_base"] = 1 + cum
            cum += meta[s].get("episodes") or 0


def main():
    fribb = json.loads(Path(sys.argv[1]).read_text())
    by_al = {e["anilist_id"]: e for e in fribb if e.get("anilist_id") is not None}

    META = Path("anidm/data/metadata.json")
    meta = json.loads(META.read_text())

    groups = collections.defaultdict(list)
    for sess, v in meta.items():
        if (v.get("type") or "").lower() == "movie":
            continue
        f = by_al.get(v.get("anilist_id"))
        if not f:
            continue
        tmdb = f.get("themoviedb_id")
        tv = tmdb.get("tv") if isinstance(tmdb, dict) else None
        sea = f.get("season")
        season = sea.get("tmdb") if isinstance(sea, dict) else None
        if tv and season is not None:
            v["tmdb_id"] = tv
            v["season"] = season
            if f.get("tvdb_id"):
                v["tvdb_id"] = f["tvdb_id"]
            groups[tv].append((season, v["title"], sess))

    for tv, items in groups.items():
        real = [x for x in items if x[0] >= 1] or items
        real.sort(key=lambda x: (x[0], len(x[1])))
        base = real[0][1]
        for season, title, sess in items:
            meta[sess]["base_title"] = base

    assign_unique_seasons(meta)
    assign_ep_base(meta)

    META.write_text(json.dumps(meta))
    print("tagged", sum(1 for v in meta.values() if v.get("tmdb_id")), "entries across", len(groups), "shows")


if __name__ == "__main__":
    main()
