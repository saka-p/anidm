import json
import os
import re
import sys
from pathlib import Path

from anidm import meta

LIBRARY_DIR = Path(os.environ.get("ANIDM_LIBRARY") or (Path.home() / "Videos" / "ani-dm"))
APPLY = "--apply" in sys.argv
SIDE = ".anidm.json"
EP_RE = re.compile(r"S\d+E(\d+(?:\.\d+)?)", re.IGNORECASE)


def _safe(name):
    cleaned = name.replace("/", "-").replace("\\", "-")
    cleaned = re.sub(r"[\x00-\x1f]", "", cleaned)
    return cleaned.strip().rstrip(".") or "Untitled"


def _season_for(mtype):
    return 0 if (mtype or "").lower() in ("ova", "special", "music") else 1


def _ep_num(name):
    m = EP_RE.search(name)
    if not m:
        return None
    v = float(m.group(1))
    return int(v) if v.is_integer() else v


def _sidecar_title(folder):
    try:
        return json.loads((folder / SIDE).read_text()).get("title")
    except Exception:
        return None


def _resolve(title):
    m = meta.get_by_title(title) or {}
    if m.get("tmdb_id") and m.get("season") is not None:
        season = m["season"]
        base = m.get("base_title") or title
        root_name = f"{_safe(base)} [tmdbid-{m['tmdb_id']}]"
    else:
        season = _season_for(m.get("type"))
        base = title
        root_name = _safe(title)
    return root_name, _safe(base), season, (m.get("ep_base", 1) or 1)


def main():
    shows = LIBRARY_DIR / "Shows"
    if not shows.is_dir():
        print("No Shows/ dir")
        return

    moves, copies, review = [], [], []

    for show in sorted(shows.iterdir()):
        if not show.is_dir():
            continue
        # a source entry = each Season folder holding mp4s (its own entry),
        # or the show folder itself if episodes sit directly in it.
        seasons = [d for d in sorted(show.iterdir())
                   if d.is_dir() and d.name.lower().startswith("season") and any(d.glob("*.mp4"))]
        sources = seasons if seasons else ([show] if any(show.glob("*.mp4")) else [])
        for src in sources:
            title = _sidecar_title(src) or _sidecar_title(show) \
                or re.sub(r"\s*\[tmdbid-\d+\]$", "", show.name)
            if not (meta.get_by_title(title) or {}):
                review.append((str(src.relative_to(LIBRARY_DIR)), f"title not in metadata: {title!r}"))
                continue
            root_name, base, season, ep_base = _resolve(title)
            dest_season = shows / root_name / f"Season {season:02d}"
            files = sorted(src.glob("*.mp4"))
            nums = [n for n in (_ep_num(f.name) for f in files) if n is not None]
            if not nums:
                continue
            fmin = min(nums)
            for f in files:
                n = _ep_num(f.name)
                if n is None:
                    continue
                per = n - fmin + ep_base
                per = int(per) if float(per).is_integer() else per
                tag = f"E{int(per):02d}" if isinstance(per, int) else f"E{per}"
                dest = dest_season / f"{base} S{season:02d}{tag}.mp4"
                if dest != f:
                    moves.append((f, dest))
            sc = src / SIDE if (src / SIDE).exists() else (show / SIDE if (show / SIDE).exists() else None)
            if sc and sc != dest_season / SIDE:
                copies.append((sc, dest_season / SIDE))

    for src, dst in moves:
        print(f"MOVE   {src.relative_to(LIBRARY_DIR)}  ->  {dst.relative_to(LIBRARY_DIR)}")
    seen = set()
    for src, dst in copies:
        if dst not in seen:
            seen.add(dst)
            print(f"SIDE   {dst.relative_to(LIBRARY_DIR)}  <-  {src.relative_to(LIBRARY_DIR)}")
    for name, why in review:
        print(f"REVIEW {name}: {why}")

    if not moves and not copies:
        print("\nNothing to do.")
        return
    if not APPLY:
        print(f"\nDRY RUN - {len(moves)} moves. Re-run with --apply.")
        return

    for src, dst in moves:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            print(f"SKIP exists {dst.relative_to(LIBRARY_DIR)}")
            continue
        src.rename(dst)
    for src, dst in copies:
        if src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(src.read_text())
    # prune emptied dirs
    for show in sorted(shows.iterdir()):
        if not show.is_dir():
            continue
        for d in sorted(show.glob("Season *"), reverse=True):
            if d.is_dir() and not any(d.glob("*.mp4")):
                for junk in d.glob("*"):
                    if junk.name == SIDE:
                        junk.unlink()
                try:
                    d.rmdir()
                except OSError:
                    pass
        if "[tmdbid-" not in show.name and not any(show.rglob("*.mp4")):
            for junk in show.rglob("*"):
                if junk.is_file() and junk.name == SIDE:
                    junk.unlink()
            for d in sorted(show.glob("*"), reverse=True):
                if d.is_dir():
                    try:
                        d.rmdir()
                    except OSError:
                        pass
            try:
                show.rmdir()
            except OSError:
                pass
    print(f"\nDone - {len(moves)} files moved.")


if __name__ == "__main__":
    main()
