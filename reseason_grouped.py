import json
import os
import re
import sys
from pathlib import Path

from anidm import meta

LIBRARY_DIR = Path(os.environ.get("ANIDM_LIBRARY") or (Path.home() / "Videos" / "ani-dm"))
APPLY = "--apply" in sys.argv
SIDE = ".anidm.json"
TOKEN_RE = re.compile(r"S\d+(E\d+(?:\.\d+)?)", re.IGNORECASE)


def sidecar_title(folder):
    try:
        return json.loads((folder / SIDE).read_text()).get("title")
    except Exception:
        return None


def main():
    shows = LIBRARY_DIR / "Shows"
    if not shows.is_dir():
        print("No Shows/ dir")
        return

    moves, copies, removes, review = [], [], [], []

    for show in sorted(shows.iterdir()):
        if not show.is_dir() or "[tmdbid-" not in show.name:
            continue
        content = [d for d in sorted(show.iterdir())
                   if d.is_dir() and d.name.startswith("Season ") and any(d.glob("*.mp4"))]
        if not content:
            continue
        root_title = sidecar_title(show)
        if len(content) != 1 or not root_title:
            review.append((show.name, f"{len(content)} content season(s), root sidecar={'yes' if root_title else 'no'}"))
            continue

        season = content[0]
        m = meta.get_by_title(root_title)
        S = m.get("season")
        if S is None:
            review.append((show.name, f"'{root_title}' not resolvable in metadata"))
            continue
        nn = re.search(r"(\d+)", season.name)
        NN = int(nn.group(1)) if nn else None
        if NN == S:
            # already correct; just repair a poisoned per-season sidecar if present
            if sidecar_title(season) != root_title and (show / SIDE).exists():
                copies.append((show / SIDE, season / SIDE))
            continue

        dest = show / f"Season {S:02d}"
        for f in sorted(season.glob("*.mp4")):
            newname = TOKEN_RE.sub(lambda mo: f"S{S:02d}{mo.group(1)}", f.name)
            moves.append((f, dest / newname))
        if (show / SIDE).exists():
            copies.append((show / SIDE, dest / SIDE))
        if (season / SIDE).exists():
            removes.append(season / SIDE)

    for src, dst in moves:
        print(f"MOVE   {src.relative_to(LIBRARY_DIR)}  ->  {dst.relative_to(LIBRARY_DIR)}")
    for src, dst in copies:
        print(f"SIDE   {dst.relative_to(LIBRARY_DIR)}  <-  {src.relative_to(LIBRARY_DIR)}")
    for p in removes:
        print(f"RM     {p.relative_to(LIBRARY_DIR)}  (poisoned)")
    for name, why in review:
        print(f"REVIEW {name}: {why}")

    if not moves and not copies:
        print("\nNothing to re-season.")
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
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(src.read_text())
        except Exception:
            pass
    for p in removes:
        try:
            p.unlink()
        except OSError:
            pass
    for show in sorted(shows.iterdir()):
        if show.is_dir() and "[tmdbid-" in show.name:
            for season in sorted(show.glob("Season *")):
                if season.is_dir() and not any(season.iterdir()):
                    try:
                        season.rmdir()
                    except OSError:
                        pass
    print(f"\nDone - {len(moves)} files moved.")


if __name__ == "__main__":
    main()
