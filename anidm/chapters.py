import json
import os
import re
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

INTRO_TITLES = ("intro", "opening", "op")
OUTRO_TITLES = ("outro", "ending", "ed", "credits")


@dataclass
class ChapterSegment:
    start_sec: float
    end_sec: float
    title: str


def probe_duration(mp4_path) -> float:
    path = Path(mp4_path)
    if not path.is_file():
        return 0.0
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return 0.0
    if result.returncode != 0:
        return 0.0
    try:
        value = float(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return 0.0
    if value != value or value <= 0:
        return 0.0
    return value


def read_chapters(mp4_path) -> list[ChapterSegment]:
    path = Path(mp4_path)
    if not path.is_file():
        return []
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_chapters",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    try:
        data = json.loads(result.stdout)
    except (ValueError, TypeError):
        return []
    raw_chapters = data.get("chapters") if isinstance(data, dict) else None
    if not isinstance(raw_chapters, list):
        return []

    chapters = []
    for item in raw_chapters:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start_time", 0.0))
            end = float(item.get("end_time", 0.0))
        except (TypeError, ValueError):
            continue
        tags = item.get("tags")
        title = ""
        if isinstance(tags, dict):
            for key, value in tags.items():
                if str(key).lower() == "title":
                    title = str(value or "")
                    break
        chapters.append(ChapterSegment(start, end, title))
    return chapters


def _matches_title(title: str, keywords: tuple[str, ...]) -> bool:
    text = (title or "").strip().lower()
    if not text:
        return False
    if text in keywords:
        return True
    tokens = re.findall(r"[a-z0-9]+", text)
    if any(token in keywords for token in tokens):
        return True
    for keyword in keywords:
        if text.startswith(keyword):
            rest = text[len(keyword):]
            if not rest or not rest[0].isalnum() or rest[0].isdigit():
                return True
    return False


def find_chapter_segments(
    mp4_path,
) -> tuple[tuple[float, float] | None, tuple[float, float] | None]:
    intro = None
    outro = None
    for chapter in read_chapters(mp4_path):
        if chapter.end_sec <= chapter.start_sec:
            continue
        if intro is None and _matches_title(chapter.title, INTRO_TITLES):
            intro = (chapter.start_sec, chapter.end_sec)
        elif outro is None and _matches_title(chapter.title, OUTRO_TITLES):
            outro = (chapter.start_sec, chapter.end_sec)
        if intro is not None and outro is not None:
            break
    return intro, outro


def has_intro_chapter(mp4_path) -> bool:
    intro, _outro = find_chapter_segments(mp4_path)
    return intro is not None


def _escape_ffmetadata(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("=", "\\=")
        .replace(";", "\\;")
        .replace("#", "\\#")
        .replace("\n", "\\\n")
    )


def build_ffmetadata(
    duration_sec: float,
    intro: tuple[float, float] | None = None,
    outro: tuple[float, float] | None = None,
) -> str:
    try:
        duration = float(duration_sec)
    except (TypeError, ValueError):
        duration = 0.0
    if duration != duration or duration <= 0:
        return ";FFMETADATA1\n"

    def _clamp_span(span):
        if not span or len(span) < 2:
            return None
        try:
            start = float(span[0])
            end = float(span[1])
        except (TypeError, ValueError):
            return None
        start = max(0.0, min(start, duration))
        end = max(0.0, min(end, duration))
        if end <= start:
            return None
        return start, end

    intro_span = _clamp_span(intro)
    outro_span = _clamp_span(outro)

    if intro_span and outro_span and outro_span[0] < intro_span[1]:
        if outro_span[0] > intro_span[0]:
            intro_span = (intro_span[0], outro_span[0])
        else:
            intro_span = None

    segments: list[tuple[float, float, str]] = []
    cursor = 0.0

    if intro_span:
        start, end = intro_span
        if start > 1.0:
            segments.append((0.0, start, "Prologue"))
            cursor = start
            intro_start = start
        else:
            intro_start = 0.0
        if end > intro_start:
            segments.append((intro_start, end, "Intro"))
            cursor = end

    if outro_span:
        start, end = outro_span
        if start > cursor:
            segments.append((cursor, start, "Episode"))
            cursor = start
        outro_start = max(start, cursor)
        if end > outro_start:
            segments.append((outro_start, end, "Outro"))
            cursor = end
        if duration - cursor > 2.0:
            segments.append((cursor, duration, "Preview"))
            cursor = duration
    else:
        if duration > cursor:
            segments.append((cursor, duration, "Episode"))
            cursor = duration

    lines = [";FFMETADATA1"]
    duration_ms = int(round(duration * 1000))
    for start, end, title in segments:
        start_ms = max(0, min(duration_ms, int(round(start * 1000))))
        end_ms = max(0, min(duration_ms, int(round(end * 1000))))
        if end_ms <= start_ms:
            continue
        lines.extend(
            [
                "[CHAPTER]",
                "TIMEBASE=1/1000",
                f"START={start_ms}",
                f"END={end_ms}",
                f"title={_escape_ffmetadata(title)}",
            ]
        )
    return "\n".join(lines) + "\n"


def embed_chapters(
    mp4_path,
    *,
    intro: tuple[float, float] | None = None,
    outro: tuple[float, float] | None = None,
    duration_sec: float | None = None,
) -> bool:
    if intro is None and outro is None:
        return False
    path = Path(mp4_path)
    if not path.is_file():
        return False

    if duration_sec is None:
        duration = probe_duration(path)
    else:
        try:
            duration = float(duration_sec)
        except (TypeError, ValueError):
            duration = 0.0
    if duration != duration or duration <= 0:
        return False

    metadata = build_ffmetadata(duration, intro=intro, outro=outro)
    if "[CHAPTER]" not in metadata:
        return False

    parent = path.parent
    meta_path = None
    tmp_mp4 = None
    try:
        fd, meta_name = tempfile.mkstemp(
            prefix=f".{path.stem}.", suffix=".ffmetadata", dir=str(parent)
        )
        os.close(fd)
        meta_path = Path(meta_name)

        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.stem}.", suffix=".mp4", dir=str(parent)
        )
        os.close(fd)
        tmp_mp4 = Path(tmp_name)

        meta_path.write_text(metadata, encoding="utf-8")
        result = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(path),
                "-i",
                str(meta_path),
                "-map",
                "0",
                "-map_metadata",
                "0",
                "-map_chapters",
                "1",
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(tmp_mp4),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            return False
        if not tmp_mp4.is_file() or tmp_mp4.stat().st_size <= 0:
            return False
        if not read_chapters(tmp_mp4):
            return False
        orig_mode = stat.S_IMODE(path.stat().st_mode)
        os.chmod(tmp_mp4, orig_mode or 0o644)
        os.replace(tmp_mp4, path)
        return True
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    finally:
        for temp_path in (meta_path, tmp_mp4):
            if temp_path is None:
                continue
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
