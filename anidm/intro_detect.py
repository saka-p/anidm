import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

try:
    import numpy as np
except Exception:  # pragma: no cover - environment dependent fallback
    np = None

from .chapters import find_chapter_segments, probe_duration

ANISKIP_URL = "https://api.aniskip.com/v2/skip-times"
ANIZIP_URL = "https://api.ani.zip/mappings"
SKIP_CACHE_DIR = Path.home() / ".cache" / "ani-dm" / "skip_times"
FP_FRAME_SEC = 4096.0 / 3.0 / 11025.0
INTRO_SCAN_SEC = 540
OUTRO_SCAN_SEC = 300
MIN_SEGMENT_SEC = 45.0
MAX_SEGMENT_SEC = 140.0

ANISKIP_CACHE_MAX_AGE = 7 * 24 * 3600
ANIZIP_CACHE_MAX_AGE = 30 * 24 * 3600
_MAX_REPEAT_RUN = 12
_TOP_OFFSET_CANDIDATES = 32
_POPCOUNT_LUT = None


@dataclass
class SkipIntervals:
    intro: tuple[float, float] | None = None
    outro: tuple[float, float] | None = None
    source: str = ""


def _fmt_seconds(value) -> str:
    number = float(value)
    if number.is_integer():
        return str(int(number))
    return str(number)


def _popcount_np(values):
    global _POPCOUNT_LUT
    if hasattr(np, "bitwise_count"):
        return np.bitwise_count(values)
    if _POPCOUNT_LUT is None:
        table = [bin(i).count("1") for i in range(256)]
        _POPCOUNT_LUT = np.array(table, dtype=np.uint8)
    bytes_view = values.view(np.uint8).reshape(-1, 4)
    return _POPCOUNT_LUT[bytes_view].sum(axis=1, dtype=np.uint8)


def _valid_mask_np(values):
    n = int(values.shape[0])
    valid = values != 0
    if n <= 1:
        return valid
    changes = np.flatnonzero(values[1:] != values[:-1]) + 1
    starts = np.concatenate(([0], changes))
    ends = np.concatenate((changes, [n]))
    lengths = ends - starts
    for start, end in zip(starts[lengths > _MAX_REPEAT_RUN], ends[lengths > _MAX_REPEAT_RUN]):
        valid[int(start):int(end)] = False
    return valid


def _valid_mask_py(values):
    n = len(values)
    valid = [value != 0 for value in values]
    if n <= 1:
        return valid
    run_start = 0
    for i in range(1, n + 1):
        if i == n or values[i] != values[run_start]:
            if i - run_start > _MAX_REPEAT_RUN:
                for j in range(run_start, i):
                    valid[j] = False
            run_start = i
    return valid


def _overlap_bounds(na: int, nb: int, offset: int) -> tuple[int, int, int]:
    """Return (base_a, base_b, length) for b_index - a_index == offset."""
    if offset >= 0:
        base_a = 0
        base_b = offset
        length = min(na, nb - offset)
    else:
        base_a = -offset
        base_b = 0
        length = min(na + offset, nb)
    return base_a, base_b, max(0, length)


def _density_threshold(length: int, _gap_limit_frames: float = 0.0) -> tuple[int, int]:
    half = 4
    effective = min(2 * half + 1, max(1, length))
    threshold = max(2, (effective + 1) // 2)
    return half, threshold


def _filter_dense_np(match_flags, gap_limit_frames: float):
    half, threshold = _density_threshold(int(match_flags.shape[0]), gap_limit_frames)
    window = 2 * half + 1
    kernel = np.ones(window, dtype=np.int32)
    local = np.convolve(match_flags.astype(np.int32), kernel, mode="same")
    return match_flags & (local >= threshold)


def _filter_dense_py(positions, length: int, gap_limit_frames: float):
    if not positions:
        return []
    half, threshold = _density_threshold(length, gap_limit_frames)
    # Positions are sorted; use two pointers to count matches within half.
    out = []
    left = 0
    right = 0
    total = len(positions)
    for index, position in enumerate(positions):
        while left < total and positions[left] < position - half:
            left += 1
        if right < index:
            right = index
        while right + 1 < total and positions[right + 1] <= position + half:
            right += 1
        if right - left + 1 >= threshold:
            out.append(position)
    return out


def _find_shared_np(a, b, frame_sec, min_sec, max_sec, max_hamming, max_gap_sec):
    na = int(a.shape[0])
    nb = int(b.shape[0])
    valid_a = _valid_mask_np(a)
    valid_b = _valid_mask_np(b)
    offset_count = na + nb - 1
    counts = np.zeros(offset_count, dtype=np.int32)
    for offset in range(-(nb - 1), na):
        base_a, base_b, length = _overlap_bounds(na, nb, offset)
        if length <= 0:
            continue
        x = a[base_a:base_a + length] ^ b[base_b:base_b + length]
        mask = valid_a[base_a:base_a + length] & valid_b[base_b:base_b + length]
        matches = (_popcount_np(x) <= max_hamming) & mask
        counts[offset + (nb - 1)] = int(np.count_nonzero(matches))

    if not np.any(counts > 0):
        return None
    k = min(_TOP_OFFSET_CANDIDATES, offset_count)
    if k < offset_count:
        top_indices = np.argpartition(counts, offset_count - k)[offset_count - k:]
    else:
        top_indices = np.arange(offset_count)
    top_indices = top_indices[np.argsort(counts[top_indices])[::-1]]

    best = None
    best_duration = -1.0
    gap_limit_frames = max_gap_sec / frame_sec if frame_sec > 0 else 0.0

    for idx in top_indices:
        if counts[int(idx)] <= 0:
            continue
        offset = int(idx) - (nb - 1)
        base_a, base_b, length = _overlap_bounds(na, nb, offset)
        if length <= 0:
            continue
        x = a[base_a:base_a + length] ^ b[base_b:base_b + length]
        mask = valid_a[base_a:base_a + length] & valid_b[base_b:base_b + length]
        match_flags = (_popcount_np(x) <= max_hamming) & mask
        match_flags = _filter_dense_np(match_flags, gap_limit_frames)
        positions = np.flatnonzero(match_flags)
        if positions.size == 0:
            continue

        if positions.size > 1:
            missing = positions[1:] - positions[:-1] - 1
            breaks = np.flatnonzero(missing > gap_limit_frames) + 1
            starts = np.concatenate(([0], breaks))
            ends = np.concatenate((breaks - 1, [positions.size - 1]))
        else:
            starts = np.array([0])
            ends = np.array([0])

        for group_start, group_end in zip(starts, ends):
            first = int(positions[int(group_start)])
            last = int(positions[int(group_end)])
            duration = (last - first + 1) * frame_sec
            if duration > best_duration:
                best_duration = duration
                a_start = (base_a + first) * frame_sec
                a_end = (base_a + last + 1) * frame_sec
                b_start = (base_b + first) * frame_sec
                b_end = (base_b + last + 1) * frame_sec
                best = ((a_start, a_end), (b_start, b_end))

    if best is None:
        return None
    if best_duration < min_sec - 1e-9 or best_duration > max_sec + 1e-9:
        return None
    return best


def _find_shared_py(a, b, frame_sec, min_sec, max_sec, max_hamming, max_gap_sec):
    na = len(a)
    nb = len(b)
    valid_a = _valid_mask_py(a)
    valid_b = _valid_mask_py(b)
    offset_count = na + nb - 1
    counts = [0] * offset_count
    for offset in range(-(nb - 1), na):
        base_a, base_b, length = _overlap_bounds(na, nb, offset)
        count = 0
        for p in range(length):
            ia = base_a + p
            ib = base_b + p
            if not valid_a[ia] or not valid_b[ib]:
                continue
            if (a[ia] ^ b[ib]).bit_count() <= max_hamming:
                count += 1
        counts[offset + (nb - 1)] = count

    if not any(counts):
        return None
    top_indices = sorted(range(offset_count), key=counts.__getitem__, reverse=True)[
        :_TOP_OFFSET_CANDIDATES
    ]
    gap_limit_frames = max_gap_sec / frame_sec if frame_sec > 0 else 0.0
    best = None
    best_duration = -1.0

    for idx in top_indices:
        if counts[idx] <= 0:
            continue
        offset = idx - (nb - 1)
        base_a, base_b, length = _overlap_bounds(na, nb, offset)
        positions = []
        for p in range(length):
            ia = base_a + p
            ib = base_b + p
            if not valid_a[ia] or not valid_b[ib]:
                continue
            if (a[ia] ^ b[ib]).bit_count() <= max_hamming:
                positions.append(p)
        if not positions:
            continue
        positions = _filter_dense_py(positions, length, gap_limit_frames)
        if not positions:
            continue
        first = positions[0]
        prev = positions[0]
        for position in positions[1:]:
            if position - prev - 1 > gap_limit_frames:
                duration = (prev - first + 1) * frame_sec
                if duration > best_duration:
                    best_duration = duration
                    best = (
                        ((base_a + first) * frame_sec, (base_a + prev + 1) * frame_sec),
                        ((base_b + first) * frame_sec, (base_b + prev + 1) * frame_sec),
                    )
                first = position
            prev = position
        duration = (prev - first + 1) * frame_sec
        if duration > best_duration:
            best_duration = duration
            best = (
                ((base_a + first) * frame_sec, (base_a + prev + 1) * frame_sec),
                ((base_b + first) * frame_sec, (base_b + prev + 1) * frame_sec),
            )

    if best is None:
        return None
    if best_duration < min_sec - 1e-9 or best_duration > max_sec + 1e-9:
        return None
    return best


def find_shared_segment(
    fp_a,
    fp_b,
    *,
    frame_sec=FP_FRAME_SEC,
    min_sec=MIN_SEGMENT_SEC,
    max_sec=MAX_SEGMENT_SEC,
    max_hamming=11,
    max_gap_sec=3.0,
):
    try:
        a_list = [int(value) & 0xFFFFFFFF for value in fp_a]
        b_list = [int(value) & 0xFFFFFFFF for value in fp_b]
    except (TypeError, ValueError):
        return None
    if len(a_list) < 2 or len(b_list) < 2:
        return None
    if frame_sec <= 0:
        return None

    if np is not None:
        a = np.asarray(a_list, dtype=np.uint32)
        b = np.asarray(b_list, dtype=np.uint32)
        return _find_shared_np(
            a, b, frame_sec, min_sec, max_sec, max_hamming, max_gap_sec
        )
    return _find_shared_py(
        a_list, b_list, frame_sec, min_sec, max_sec, max_hamming, max_gap_sec
    )


def _parse_fpcalc_output(stdout: str) -> list[int]:
    try:
        data = json.loads(stdout)
    except (ValueError, TypeError):
        return []
    if not isinstance(data, dict):
        return []
    raw = data.get("fingerprint")
    if raw is None:
        raw = data.get("raw_fingerprint")
    if not isinstance(raw, list):
        return []
    try:
        return [int(value) for value in raw]
    except (TypeError, ValueError):
        return []


def extract_intro_fingerprint(
    mp4_path, max_sec=INTRO_SCAN_SEC
) -> tuple[list[int], float]:
    path = Path(mp4_path)
    if not path.is_file():
        return [], FP_FRAME_SEC
    try:
        result = subprocess.run(
            [
                "fpcalc",
                "-raw",
                "-json",
                "-length",
                _fmt_seconds(max_sec),
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError):
        return [], FP_FRAME_SEC
    if result.returncode != 0:
        return [], FP_FRAME_SEC
    return _parse_fpcalc_output(result.stdout), FP_FRAME_SEC


def extract_outro_fingerprint(
    mp4_path, tail_sec=OUTRO_SCAN_SEC, duration_sec=None
) -> tuple[list[int], float, float]:
    path = Path(mp4_path)
    if duration_sec is None:
        duration = probe_duration(path)
    else:
        try:
            duration = float(duration_sec)
        except (TypeError, ValueError):
            duration = 0.0
    if duration != duration or duration < 0:
        duration = 0.0
    offset_start = max(0.0, duration - float(tail_sec))
    if not path.is_file():
        return [], FP_FRAME_SEC, offset_start

    ffmpeg_cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-sseof",
        f"-{_fmt_seconds(tail_sec)}",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "11025",
        "-f",
        "s16le",
        "-",
    ]
    fpcalc_cmd = [
        "fpcalc",
        "-raw",
        "-json",
        "-format",
        "s16le",
        "-rate",
        "11025",
        "-channels",
        "1",
        "-length",
        _fmt_seconds(tail_sec),
        "-",
    ]

    ffmpeg_proc = None
    result = None
    try:
        ffmpeg_proc = subprocess.Popen(
            ffmpeg_cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        result = subprocess.run(
            fpcalc_cmd,
            stdin=ffmpeg_proc.stdout,
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError):
        return [], FP_FRAME_SEC, offset_start
    finally:
        if ffmpeg_proc is not None:
            try:
                if ffmpeg_proc.stdout is not None:
                    ffmpeg_proc.stdout.close()
            except OSError:
                pass
            try:
                ffmpeg_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                ffmpeg_proc.kill()
                try:
                    ffmpeg_proc.wait(timeout=5)
                except subprocess.SubprocessError:
                    pass
            except subprocess.SubprocessError:
                pass

    if result is None or result.returncode != 0:
        return [], FP_FRAME_SEC, offset_start
    return _parse_fpcalc_output(result.stdout), FP_FRAME_SEC, offset_start


def _mean_span(spans):
    if not spans:
        return None
    return (
        sum(span[0] for span in spans) / len(spans),
        sum(span[1] for span in spans) / len(spans),
    )


def detect_season_intros(mp4_paths, *, detect_outro=True, on_progress=None):
    paths = [Path(path) for path in mp4_paths]
    count = len(paths)
    if count < 2:
        raise ValueError("detect_season_intros requires at least 2 episode paths")

    total = count * (2 if detect_outro else 1)
    done = 0

    intro_fps = []
    intro_frame_secs = []
    outro_fps = []
    outro_offsets = []
    outro_frame_secs = []

    for path in paths:
        fp, frame_sec = extract_intro_fingerprint(path)
        intro_fps.append(fp)
        intro_frame_secs.append(frame_sec)
        done += 1
        if on_progress is not None:
            on_progress(done, total, path.name)

        if detect_outro:
            out_fp, out_frame_sec, offset = extract_outro_fingerprint(path)
            outro_fps.append(out_fp)
            outro_frame_secs.append(out_frame_sec)
            outro_offsets.append(offset)
            done += 1
            if on_progress is not None:
                on_progress(done, total, path.name)

    intro_votes: list[list[tuple[float, float]]] = [[] for _ in range(count)]
    outro_votes: list[list[tuple[float, float]]] = [[] for _ in range(count)]

    for idx in range(count - 1):
        next_idx = idx + 1
        intro_result = find_shared_segment(
            intro_fps[idx],
            intro_fps[next_idx],
            frame_sec=intro_frame_secs[idx] or FP_FRAME_SEC,
        )
        if intro_result is not None:
            span_a, span_b = intro_result
            intro_votes[idx].append(span_a)
            intro_votes[next_idx].append(span_b)

        if detect_outro:
            outro_result = find_shared_segment(
                outro_fps[idx],
                outro_fps[next_idx],
                frame_sec=outro_frame_secs[idx] or FP_FRAME_SEC,
            )
            if outro_result is not None:
                span_a, span_b = outro_result
                offset_a = outro_offsets[idx]
                offset_b = outro_offsets[next_idx]
                outro_votes[idx].append(
                    (span_a[0] + offset_a, span_a[1] + offset_a)
                )
                outro_votes[next_idx].append(
                    (span_b[0] + offset_b, span_b[1] + offset_b)
                )

    results: dict[Path, SkipIntervals] = {}
    for idx, path in enumerate(paths):
        intro = _mean_span(intro_votes[idx])
        outro = _mean_span(outro_votes[idx]) if detect_outro else None
        source = ""
        if intro is not None or outro is not None:
            source = "fingerprint"
        results[path] = SkipIntervals(intro=intro, outro=outro, source=source)
    return results


def _get_json(url: str, timeout: float = 15.0):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "anidm/1.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    return json.loads(raw)


def _atomic_write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def resolve_mal_id(anilist_id, *, cache_dir=SKIP_CACHE_DIR) -> int | None:
    try:
        aid = int(anilist_id)
    except (TypeError, ValueError):
        return None
    if aid <= 0:
        return None

    cache_path = Path(cache_dir) / f"mal_{aid}.json"
    now = time.time()
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        saved = float(cached.get("saved", 0))
        if now - saved < ANIZIP_CACHE_MAX_AGE:
            mal = cached.get("mal_id")
            if mal is not None:
                mal_int = int(mal)
                if mal_int > 0:
                    return mal_int
    except (OSError, ValueError, TypeError):
        pass

    url = f"{ANIZIP_URL}?anilist_id={aid}"
    try:
        payload = _get_json(url)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    mal = None
    mappings = payload.get("mappings")
    if isinstance(mappings, dict) and mappings.get("mal_id") is not None:
        mal = mappings.get("mal_id")
    elif payload.get("mal_id") is not None:
        mal = payload.get("mal_id")
    try:
        mal_int = int(mal)
    except (TypeError, ValueError):
        return None
    if mal_int <= 0:
        return None
    try:
        _atomic_write_json(cache_path, {"saved": now, "mal_id": mal_int})
    except Exception:
        pass
    return mal_int


def _parse_aniskip_payload(payload) -> SkipIntervals | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("found") is False:
        return None
    results = payload.get("results")
    if not isinstance(results, list):
        return None
    intro = None
    outro = None
    for item in results:
        if not isinstance(item, dict):
            continue
        skip_type = str(item.get("skipType") or "").strip().lower()
        interval = item.get("interval")
        if not isinstance(interval, dict):
            continue
        try:
            start = float(interval.get("startTime"))
            end = float(interval.get("endTime"))
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        if skip_type in ("op", "mixed-op") and intro is None:
            intro = (start, end)
        elif skip_type in ("ed", "mixed-ed") and outro is None:
            outro = (start, end)
    if intro is None and outro is None:
        return None
    return SkipIntervals(intro=intro, outro=outro, source="aniskip")


def fetch_aniskip(
    mal_id, episode_number, *, cache_dir=SKIP_CACHE_DIR
) -> SkipIntervals | None:
    try:
        mal = int(mal_id)
        episode = int(episode_number)
    except (TypeError, ValueError):
        return None
    if mal <= 0:
        return None

    cache_path = Path(cache_dir) / f"{mal}_{episode}.json"
    now = time.time()
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        saved = float(cached.get("saved", 0))
        if now - saved < ANISKIP_CACHE_MAX_AGE:
            intro_raw = cached.get("intro")
            outro_raw = cached.get("outro")
            intro = (
                (float(intro_raw[0]), float(intro_raw[1]))
                if isinstance(intro_raw, list) and len(intro_raw) == 2
                else None
            )
            outro = (
                (float(outro_raw[0]), float(outro_raw[1]))
                if isinstance(outro_raw, list) and len(outro_raw) == 2
                else None
            )
            if intro is not None or outro is not None:
                return SkipIntervals(intro=intro, outro=outro, source="aniskip")
    except (OSError, ValueError, TypeError, KeyError):
        pass

    url = f"{ANISKIP_URL}/{mal}/{episode}?types=op&types=ed&episodeLength=0"
    try:
        payload = _get_json(url)
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError):
        return None
    except Exception:
        return None
    result = _parse_aniskip_payload(payload)
    if result is None:
        return None
    try:
        _atomic_write_json(
            cache_path,
            {
                "saved": now,
                "intro": list(result.intro) if result.intro else None,
                "outro": list(result.outro) if result.outro else None,
            },
        )
    except Exception:
        pass
    return result


def lookup_skip_times(
    anilist_id, episode_number, mp4_path=None, *, cache_dir=SKIP_CACHE_DIR
) -> SkipIntervals | None:
    if mp4_path is not None:
        try:
            intro, outro = find_chapter_segments(mp4_path)
        except Exception:
            intro, outro = None, None
        if intro is not None or outro is not None:
            return SkipIntervals(intro=intro, outro=outro, source="chapters")

    mal_id = resolve_mal_id(anilist_id, cache_dir=cache_dir)
    if mal_id is None:
        return None
    return fetch_aniskip(mal_id, episode_number, cache_dir=cache_dir)
