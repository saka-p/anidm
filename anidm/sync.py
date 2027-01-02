"""Headless automatic download sync for tracked anime shows.

Can be run as a CLI via ``python3 -m anidm.sync`` (for example from a user
systemd timer) or imported by the GUI to find missing episodes.
"""

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from .backends.base import Anime, Episode
from .chapters import embed_chapters, has_intro_chapter
from .config import load_config
from .intro_detect import detect_season_intros, lookup_skip_times
from .jellyfin_sync import JellyfinClient
from .library import write_sidecar
from .metadata.anilist import AnimeInfo
from .tracked import TrackedStore

TITLE_MATCH_THRESHOLD = 0.72
YEAR_BONUS = 0.06
EPISODES_BONUS = 0.04
SYSTEMD_USER_DIR = Path.home() / ".config" / "systemd" / "user"


@dataclass
class SyncAction:
    info: AnimeInfo
    backend: object
    anime: Anime
    episode: Episode
    dest_path: Path


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _search_hits(info, backend):
    queries = []
    for value in (
        getattr(info, "english", None),
        getattr(info, "romaji", None),
        getattr(info, "title", None),
    ):
        if isinstance(value, str) and value.strip() and value not in queries:
            queries.append(value)

    hits = []
    seen = set()
    for query in queries:
        try:
            results = backend.search(query) or []
        except Exception:
            continue
        for hit in results:
            slug = getattr(hit, "slug", None)
            key = ("slug", slug) if slug else ("obj", id(hit))
            if key in seen:
                continue
            seen.add(key)
            hits.append(hit)
    return hits


def match_show_on_backend(info: AnimeInfo, backend) -> Anime | None:
    """Find the best matching Anime on a backend for a tracked AnimeInfo."""
    if info is None or backend is None:
        return None

    hits = _search_hits(info, backend)
    if not hits:
        return None

    anilist_id = getattr(info, "anilist_id", None)
    if anilist_id:
        try:
            wanted_id = int(anilist_id)
        except (TypeError, ValueError):
            wanted_id = None
        if wanted_id is not None:
            for hit in hits:
                hit_id = getattr(hit, "anilist_id", None)
                try:
                    if hit_id is not None and int(hit_id) == wanted_id:
                        return hit
                except (TypeError, ValueError):
                    continue

    target_titles = [
        value
        for value in (
            getattr(info, "english", None),
            getattr(info, "romaji", None),
            getattr(info, "title", None),
        )
        if isinstance(value, str) and _norm(value)
    ]
    if not target_titles:
        return None

    info_year = getattr(info, "year", None)
    info_episodes = getattr(info, "episodes", None)

    best = None
    best_score = 0.0
    for hit in hits:
        hit_titles = [
            value
            for value in (
                getattr(hit, "title", None),
                getattr(hit, "english", None),
                getattr(hit, "romaji", None),
            )
            if isinstance(value, str) and _norm(value)
        ]
        if not hit_titles:
            continue
        score = 0.0
        for target in target_titles:
            norm_target = _norm(target)
            for candidate in hit_titles:
                ratio = SequenceMatcher(None, norm_target, _norm(candidate)).ratio()
                if ratio > score:
                    score = ratio

        hit_year = getattr(hit, "year", None)
        if info_year and hit_year:
            try:
                if int(info_year) == int(hit_year):
                    score += YEAR_BONUS
            except (TypeError, ValueError):
                pass
        hit_episodes = getattr(hit, "episodes", None)
        if info_episodes and hit_episodes:
            try:
                if int(info_episodes) == int(hit_episodes):
                    score += EPISODES_BONUS
            except (TypeError, ValueError):
                pass
        score = min(1.0, score)
        if score > best_score:
            best_score = score
            best = hit

    if best is not None and best_score >= TITLE_MATCH_THRESHOLD:
        return best
    return None


def _regular_episode_number(number):
    """Return an integer episode number for regular episodes, else None."""
    if isinstance(number, bool) or number is None:
        return None
    try:
        if isinstance(number, str):
            value = float(number.strip())
        elif isinstance(number, (int, float)):
            value = float(number)
        else:
            return None
    except (TypeError, ValueError):
        return None
    if value != value or value < 1 or not value.is_integer():
        return None
    return int(value)


def _resolve_on_backend(info, backend):
    if backend is None:
        return None
    try:
        anime = match_show_on_backend(info, backend)
        if anime is None:
            return None
        episodes = backend.list_episodes(anime)
        if not episodes:
            return None
        return backend, anime, episodes
    except Exception:
        return None


def find_missing_episodes(
    tracked_items: list[AnimeInfo],
    primary_backend,
    library_dir: Path,
    *,
    fallback_backend=None,
    auto_fallback=True,
    layout="jellyfin",
    anilist_client=None,
) -> list[SyncAction]:
    """Return SyncActions for tracked episodes not yet present in the library."""
    actions = []
    for info in tracked_items or []:
        resolved = _resolve_on_backend(info, primary_backend)
        if (
            resolved is None
            and auto_fallback
            and fallback_backend is not None
            and fallback_backend is not primary_backend
        ):
            resolved = _resolve_on_backend(info, fallback_backend)
        if resolved is None:
            continue
        backend, anime, episodes = resolved

        for episode in episodes:
            if _regular_episode_number(getattr(episode, "number", None)) is None:
                continue
            try:
                dest_path = Path(
                    backend.library_path(
                        anime,
                        episode,
                        library_dir,
                        layout=layout,
                    )
                )
            except Exception:
                continue
            if dest_path.exists():
                continue
            actions.append(
                SyncAction(
                    info=info,
                    backend=backend,
                    anime=anime,
                    episode=episode,
                    dest_path=dest_path,
                )
            )
    return actions


def _embed_chapters_for(info, mp4_path, episode):
    """Best-effort Intro/Outro chapter embedding for a downloaded episode."""
    try:
        path = Path(mp4_path)
        if has_intro_chapter(path):
            return False

        skips = None
        siblings = []
        if path.parent.is_dir():
            siblings = [
                p
                for p in sorted(path.parent.glob("*.mp4"))
                if p != path and p.is_file()
            ]
        if siblings and path.is_file():
            try:
                detected = detect_season_intros(
                    [path, siblings[0]], detect_outro=True
                )
                skips = detected.get(path)
            except Exception:
                skips = None
        if skips is None or (skips.intro is None and skips.outro is None):
            skips = lookup_skip_times(
                getattr(info, "anilist_id", None),
                getattr(episode, "number", None),
            )
        if skips is not None and (skips.intro or skips.outro):
            return bool(
                embed_chapters(path, intro=skips.intro, outro=skips.outro)
            )
    except Exception:
        pass
    return False


def _default_backends():
    from .backends.anicli import AniCliBackend
    from .backends.animepahe import AnimepaheBackend

    return {
        "animepahe": AnimepaheBackend(),
        "ani-cli": AniCliBackend(),
    }


def run_sync(
    *,
    dry_run=False,
    config=None,
    tracked_store=None,
    anilist_client=None,
    backends=None,
):
    """Check tracked shows for missing episodes and optionally download them."""
    if config is None:
        cfg = load_config()
    elif isinstance(config, (str, Path)):
        cfg = load_config(config)
    else:
        cfg = config

    if tracked_store is None:
        tracked_store = TrackedStore()
    if backends is None:
        backends = _default_backends()

    tracked_items = tracked_store.all_items()
    primary = backends.get(getattr(cfg, "backend", "animepahe"))
    if primary is None and backends:
        primary = next(iter(backends.values()))
    fallback = None
    if getattr(cfg, "auto_fallback_backend", False):
        for backend in backends.values():
            if backend is not primary:
                fallback = backend
                break

    library_dir = cfg.library_path_obj()
    actions = find_missing_episodes(
        tracked_items,
        primary,
        library_dir,
        fallback_backend=fallback,
        auto_fallback=bool(cfg.auto_fallback_backend),
        layout=cfg.library_layout,
        anilist_client=anilist_client,
    )

    summary = {
        "checked": len(tracked_items),
        "found": len(actions),
        "downloaded": 0,
        "embedded": 0,
        "errors": [],
    }
    if dry_run:
        return summary

    for action in actions:
        try:
            dest_path = Path(action.dest_path)
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            write_sidecar(dest_path.parent, action.info)

            result = action.backend.download(
                action.anime,
                action.episode,
                str(library_dir),
                layout=cfg.library_layout,
                audio=cfg.audio_default,
                quality=cfg.quality_default,
            )
            summary["downloaded"] += 1

            final_path = Path(result) if result else dest_path
            if cfg.embed_intro_chapters:
                if _embed_chapters_for(action.info, final_path, action.episode):
                    summary["embedded"] += 1

            if action.info.anilist_id is not None:
                tracked_store.mark_checked(action.info.anilist_id)
        except Exception as exc:
            title = getattr(action.info, "title", "?")
            number = getattr(action.episode, "number", "?")
            summary["errors"].append(f"{title} E{number}: {exc}")

    if cfg.jellyfin_sync_enabled:
        try:
            client = JellyfinClient(
                cfg.jellyfin_url,
                cfg.jellyfin_api_key,
                cfg.jellyfin_user_id,
            )
            client.trigger_library_scan()
        except Exception as exc:
            summary["errors"].append(f"jellyfin scan: {exc}")

    return summary


def render_systemd_units(python_exe=sys.executable) -> tuple[str, str]:
    """Return (service_unit, timer_unit) text for an hourly user timer."""
    service = (
        "[Unit]\n"
        "Description=ani-dm tracked anime sync\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={python_exe} -m anidm.sync\n"
    )
    timer = (
        "[Unit]\n"
        "Description=Run ani-dm tracked anime sync hourly\n"
        "\n"
        "[Timer]\n"
        "OnCalendar=hourly\n"
        "Persistent=true\n"
        "Unit=anidm-sync.service\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    return service, timer


def _run_systemctl(args):
    return subprocess.run(
        ["systemctl", "--user", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _result_stderr(result, fallback):
    stderr = getattr(result, "stderr", "") or ""
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", "replace")
    stderr = str(stderr).strip()
    return stderr or fallback


def is_systemd_timer_enabled(unit_dir=SYSTEMD_USER_DIR, run_systemctl=True) -> bool:
    """Return whether the hourly user timer unit is installed and enabled."""
    timer_path = Path(unit_dir) / "anidm-sync.timer"
    if not timer_path.is_file():
        return False
    if not run_systemctl:
        return True
    try:
        result = _run_systemctl(["is-enabled", "anidm-sync.timer"])
    except (FileNotFoundError, OSError):
        return True
    return getattr(result, "returncode", 1) == 0


def set_systemd_timer_enabled(
    enable: bool,
    *,
    unit_dir=SYSTEMD_USER_DIR,
    python_exe=sys.executable,
    run_systemctl=True,
) -> tuple[bool, str]:
    """Install/enable or remove/disable the hourly user systemd timer."""
    unit_path = Path(unit_dir)
    service_path = unit_path / "anidm-sync.service"
    timer_path = unit_path / "anidm-sync.timer"

    if enable:
        try:
            unit_path.mkdir(parents=True, exist_ok=True)
            service, timer = render_systemd_units(python_exe)
            service_path.write_text(service, encoding="utf-8")
            timer_path.write_text(timer, encoding="utf-8")
        except OSError as exc:
            return False, str(exc)

        if run_systemctl:
            try:
                result = _run_systemctl(["daemon-reload"])
                if getattr(result, "returncode", 1) != 0:
                    return False, _result_stderr(
                        result, "systemctl --user daemon-reload failed"
                    )
                result = _run_systemctl(
                    ["enable", "--now", "anidm-sync.timer"]
                )
                if getattr(result, "returncode", 1) != 0:
                    return False, _result_stderr(
                        result, "systemctl --user enable failed"
                    )
            except (FileNotFoundError, OSError):
                pass
        return True, "Hourly background sync enabled"

    if run_systemctl:
        try:
            _run_systemctl(["disable", "--now", "anidm-sync.timer"])
        except (FileNotFoundError, OSError):
            pass
    for path in (service_path, timer_path):
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass
    if run_systemctl:
        try:
            _run_systemctl(["daemon-reload"])
        except (FileNotFoundError, OSError):
            pass
    return True, "Background sync disabled"


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m anidm.sync",
        description="Check tracked anime shows and download missing episodes.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report missing episodes without downloading them.",
    )
    parser.add_argument(
        "--print-systemd",
        action="store_true",
        help="Print hourly user systemd service and timer units.",
    )
    args = parser.parse_args(argv)

    if args.print_systemd:
        service, timer = render_systemd_units()
        print("# ~/.config/systemd/user/anidm-sync.service")
        print(service.rstrip())
        print()
        print("# ~/.config/systemd/user/anidm-sync.timer")
        print(timer.rstrip())
        return 0

    summary = run_sync(dry_run=args.dry_run)
    errors = summary.get("errors", [])
    print(
        f"Checked {summary.get('checked', 0)} tracked shows, "
        f"found {summary.get('found', 0)} missing episodes, "
        f"downloaded {summary.get('downloaded', 0)}, "
        f"embedded {summary.get('embedded', 0)}, "
        f"errors {len(errors)}"
    )
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
