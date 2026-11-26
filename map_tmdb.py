import json, collections, sys
from pathlib import Path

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

META.write_text(json.dumps(meta))
print("tagged", sum(1 for v in meta.values() if v.get("tmdb_id")), "entries across", len(groups), "shows")
