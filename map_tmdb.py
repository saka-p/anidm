import json, collections, sys
from pathlib import Path


def assign_unique_seasons(meta):
    """Make every entry's season unique within its TMDB group.

    TMDB/Fribb often map several animepahe seasons to the SAME season number
    (data lag, cour splits) e.g. Frieren S1 and S2 are both TMDB season 1.
    Left alone they collide into one Season folder. Here we keep TMDB's number
    when it's free and bump a colliding entry to the next free season, ordered
    by release year, so sequels separate but stay under one [tmdbid-X] folder.
    Specials (season 0) are left at 0. Idempotent.
    """
    groups = collections.defaultdict(list)
    for sess, v in meta.items():
        tv = v.get("tmdb_id")
        if tv and v.get("season") is not None:
            groups[tv].append(sess)

    for tv, sessions in groups.items():
        specials = [s for s in sessions if meta[s]["season"] == 0]
        mains = [s for s in sessions if meta[s]["season"] >= 1]
        mains.sort(key=lambda s: (meta[s]["season"], meta[s].get("year") or 0, meta[s]["title"]))
        used = set()
        for s in mains:
            desired = meta[s]["season"]
            if desired in used:
                desired = max(used) + 1
            used.add(desired)
            meta[s]["season"] = desired
        for s in specials:
            meta[s]["season"] = 0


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

    META.write_text(json.dumps(meta))
    print("tagged", sum(1 for v in meta.values() if v.get("tmdb_id")), "entries across", len(groups), "shows")


if __name__ == "__main__":
    main()
