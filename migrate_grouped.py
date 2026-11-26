import json
import os
import re
import sys
from pathlib import Path

from anidm import meta

LIBRARY_DIR = Path(os.environ.get("ANIDM_LIBRARY") or (Path.home() / "Videos" / "ani-dm"))
APPLY = "--apply" in sys.argv
EP_RE = re.compile(r"S\d+E(\d+(?:\.\d+)?)", re.IGNORECASE)


def _safe(name):
    cleaned = name.replace("/", "-").replace("\\", "-")
    cleaned = re.sub(r"[\x00-\x1f]", "", cleaned)
    return cleaned.strip().rstrip(".") or "Untitled"


def _ep_tag(number):
    try:
        return f"E{int(number):02d}"
    except (TypeError, ValueError):
        return f"E{number}"


def _season_for(mtype):
    return 0 if (mtype or "").lower() in ("ova", "special", "music") else 1


def library_root(title, dest):
    m = meta.get_by_title(title)
    if (m.get("type") or "").lower() == "movie":
        safe = _safe(title)
        name = f"{safe} ({m['year']})" if m.get("year") else safe
        return dest / "Movies" / name
    tmdb = m.get("tmdb_id")
    if tmdb:
        return dest / "Shows" / f"{_safe(m.get('base_title') or title)} [tmdbid-{tmdb}]"
    return dest / "Shows" / _safe(title)


def library_path(title, number, dest):
    m = meta.get_by_title(title)
    root = library_root(title, dest)
    if (m.get("type") or "").lower() == "movie":
        return root / f"{root.name}.mp4"
    if m.get("tmdb_id") and m.get("season") is not None:
        season = m["season"]
        base = _safe(m.get("base_title") or title)
    else:
        season = _season_for(m.get("type"))
        base = _safe(title)
    return root / f"Season {season:02d}" / f"{base} S{season:02d}{_ep_tag(number)}.mp4"


def read_title(folder):
    try:
        d = json.loads((folder / ".anidm.json").read_text())
        if d.get("title"):
            return d["title"]
    except Exception:
        pass
    return folder.name


def main():
    root = LIBRARY_DIR
    shows = root / "Shows"
    if not shows.is_dir():
        print("No Shows/ dir")
        return
    moves = []
    for folder in sorted(shows.iterdir()):
        if not folder.is_dir() or "[tmdbid-" in folder.name:
            continue
        title = read_title(folder)
        for f in sorted(folder.glob("Season */*.mp4")):
            mm = EP_RE.search(f.name)
            num = mm.group(1) if mm else f.stem.split()[-1]
            moves.append((f, library_path(title, num, root)))
        sc = folder / ".anidm.json"
        if sc.exists():
            moves.append((sc, library_root(title, root) / ".anidm.json"))

    if not moves:
        print("Nothing to migrate (already grouped?).")
        return
    for src, dest in moves:
        print(f"{src.relative_to(root)}  ->  {dest.relative_to(root)}")
    if not APPLY:
        print(f"\nDRY RUN - {len(moves)} items. Re-run with --apply to move them.")
        return
    for src, dest in moves:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            print(f"SKIP (exists): {dest.relative_to(root)}")
            continue
        src.rename(dest)
    for folder in sorted(shows.iterdir()):
        if folder.is_dir() and "[tmdbid-" not in folder.name:
            for sub in sorted(folder.glob("Season *")):
                try:
                    sub.rmdir()
                except OSError:
                    pass
            try:
                folder.rmdir()
            except OSError:
                pass
    print(f"\nMigrated {len(moves)} items.")


if __name__ == "__main__":
    main()
