"""ani-cli v5.2.4 (miruro.cx) backend.

Uses the same miruro.cx endpoints as upstream ani-cli 5.2.x over curl_cffi
(Chrome TLS fingerprint) and downloads HLS/direct streams with yt-dlp (and
optional ffmpeg softsub muxing). Requires no FlareSolverr container.
"""

import html
import re
import shutil
import subprocess
import urllib.parse
from pathlib import Path

from curl_cffi import requests

from .base import Anime, Backend, Episode

MIRURO_BASE = "https://miruro.cx"
SEARCH_URL = f"{MIRURO_BASE}/search"
WATCH_URL = f"{MIRURO_BASE}/watch/{{show_id}}/x"


def _unescape_js(s):
    if not s:
        return ""
    s = s.replace('\\"', '"').replace("\\/", "/").replace("\\'", "'")
    return html.unescape(s).strip()


def parse_search_html(page_html):
    """Parse miruro.cx /search HTML into list[Anime] with anilist_id when present."""
    low = (page_html or "").lower()
    if "<title>just a moment" in low:
        raise RuntimeError("miruro.cx returned a Cloudflare challenge page.")
    m = re.search(r"items:\[(.*?)\],entityItems:", page_html or "", re.S)
    if not m:
        return []

    raw = m.group(1)
    results = []
    seen = set()
    for chunk in re.split(r'\},\{id:"', raw):
        if chunk.startswith('{id:"'):
            chunk = chunk[len('{id:"'):]
        id_m = re.match(r'([^"]+)"', chunk)
        if not id_m:
            continue
        show_id = id_m.group(1)
        if show_id in seen:
            continue

        title_m = re.search(r"title:\{(.*?)\}", chunk, re.S)
        title_block = title_m.group(1) if title_m else ""
        eng_m = re.search(r'english:"((?:\\.|[^"\\])*)"', title_block)
        rom_m = re.search(r'romaji:"((?:\\.|[^"\\])*)"', title_block)
        title = _unescape_js((eng_m or rom_m).group(1)) if (eng_m or rom_m) else ""
        if not title:
            continue

        al_m = re.search(r'anilist:\["(\d+)"\]', chunk)
        anilist_id = int(al_m.group(1)) if al_m else None

        year_m = re.search(r"year:(\d{4})", chunk)
        year = int(year_m.group(1)) if year_m else None

        ep_m = re.search(r"episodes:(\d+)", chunk)
        episodes = int(ep_m.group(1)) if ep_m else None

        seen.add(show_id)
        results.append(
            Anime(
                slug=show_id,
                title=title,
                episodes=episodes,
                year=year,
                anilist_id=anilist_id,
            )
        )
    return results


def parse_episodes_html(page_html):
    """Parse episode numbers from miruro.cx /watch/<id>/x?ep=1 HTML."""
    low = (page_html or "").lower()
    if "<title>just a moment" in low:
        raise RuntimeError("miruro.cx returned a Cloudflare challenge page.")
    raw_nums = re.findall(r"(?:[,{;]number:|[.]number=)(\d+(?:\.\d+)?)", page_html or "")
    seen = set()
    parsed = []
    for raw in raw_nums:
        val = float(raw)
        num = int(val) if val.is_integer() else val
        if num not in seen:
            seen.add(num)
            parsed.append(num)
    parsed.sort()
    return [
        Episode(
            number=num,
            session=str(num),
            duration="",
            audio="sub/dub",
        )
        for num in parsed
    ]


def _extract_english_sub(prov_block, hoisted_prefix):
    for m in re.finditer(r"\{[^{}]*\}", prov_block):
        obj = m.group(0)
        if re.search(r'language:"(?:en(?:-[^"]+|g)?|[Ee]nglish)"|label:"[Ee]nglish', obj):
            fm = re.search(r'file:"([^"]+)"', obj)
            if fm:
                return _unescape_js(fm.group(1))
    var_m = re.search(r"subtitles:([a-zA-Z_$][\w$]*)[,}]", prov_block)
    if var_m and hoisted_prefix:
        var = re.escape(var_m.group(1))
        for m in re.finditer(rf'{var}\[\d+\]=\{{[^;]*?file:"([^"]+)"[^;]*', hoisted_prefix):
            if re.search(r'language:"(?:en|[Ee]nglish)', m.group(0)):
                return _unescape_js(m.group(1))
    return None


def parse_media_sources(page_html, audio="jpn"):
    """Extract candidate stream dicts from miruro.cx /watch/<id>/x?ep=<n> HTML.

    Each candidate dict has keys: url, format, referer, origin, sub_url, track.
    """
    if not page_html:
        return []
    idx = page_html.find("tracks:[")
    if idx == -1:
        return []
    hoisted = page_html[:idx]
    m = re.search(r"tracks:\[(.*?)\],config:", page_html[idx:], re.S)
    if not m:
        return []
    tracks_raw = m.group(1)

    wanted = ("dub",) if (audio or "").lower() in ("eng", "dub") else ("ssub", "sub")
    fallback_order = wanted + tuple(t for t in ("ssub", "sub", "dub") if t not in wanted)

    track_chunks = {}
    for chunk in re.split(r'(?=\{track:")', tracks_raw):
        tm = re.match(r'\{track:"([^"]+)"', chunk)
        if tm:
            track_chunks.setdefault(tm.group(1), []).append(chunk)

    for track_kind in fallback_order:
        candidates = []
        for tchunk in track_chunks.get(track_kind, ()):
            for pchunk in re.split(r'(?=\{provider:")', tchunk):
                if not pchunk.startswith('{provider:"'):
                    continue
                sub_url = _extract_english_sub(pchunk, hoisted) if track_kind != "dub" else None
                for schunk in re.split(r'(?=\{server:")', pchunk):
                    if not schunk.startswith('{server:"'):
                        continue
                    refr_m = re.search(r'Referer:"([^"]+)"', schunk)
                    orig_m = re.search(r'Origin:"([^"]+)"', schunk)
                    referer = _unescape_js(refr_m.group(1)) if refr_m else ""
                    origin = _unescape_js(orig_m.group(1)) if orig_m else ""
                    if not origin and referer:
                        om = re.match(r"(https?://[^/]+)", referer)
                        origin = om.group(1) if om else ""

                    st_m = re.search(r"streams:\[(.*?)\]", schunk, re.S)
                    if not st_m:
                        continue
                    for st in re.split(r'\},\{url:"', st_m.group(1)):
                        if st.startswith('{url:"'):
                            st = st[len('{url:"'):]
                        um = re.match(r'([^"]+)"', st)
                        if not um:
                            continue
                        url = _unescape_js(um.group(1))
                        fmt_m = re.search(r'format:"([^"]+)"', st)
                        fmt = fmt_m.group(1) if fmt_m else "hls"
                        candidates.append({
                            "url": url,
                            "format": fmt,
                            "referer": referer,
                            "origin": origin,
                            "sub_url": sub_url,
                            "track": track_kind,
                        })
        if candidates:
            return candidates
    return []


class AniCliBackend(Backend):
    name = "ani-cli"
    needs_flaresolverr = False
    supports_catalog = False
    supports_streaming = True

    def _get(self, url, params=None, headers=None, timeout=20):
        resp = requests.get(
            url,
            params=params,
            headers=headers,
            impersonate="chrome",
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp

    def search(self, query):
        q = (query or "").strip()
        if not q:
            return []
        resp = self._get(SEARCH_URL, params={"q": q})
        return parse_search_html(resp.text)

    def list_episodes(self, anime):
        resp = self._get(WATCH_URL.format(show_id=anime.slug), params={"ep": "1"})
        episodes = parse_episodes_html(resp.text)
        nums = []
        for ep in episodes:
            try:
                nums.append(int(ep.number))
            except (TypeError, ValueError):
                pass
        if nums:
            self._entry_min[anime.title] = min(nums)
        return episodes

    def _resolve_sources(self, anime, episode, audio="jpn"):
        resp = self._get(
            WATCH_URL.format(show_id=anime.slug),
            params={"ep": str(episode.number)},
        )
        sources = parse_media_sources(resp.text, audio=audio)
        if not sources:
            raise RuntimeError(
                f"No playable sources found on miruro.cx for episode {episode.number}."
            )
        return sources

    def _is_source_reachable(self, src):
        headers = {}
        if src.get("referer"):
            headers["Referer"] = src["referer"]
        if src.get("origin"):
            headers["Origin"] = src["origin"]
        try:
            resp = requests.get(
                src["url"],
                headers=headers,
                impersonate="chrome",
                timeout=8,
            )
            if resp.status_code not in (200, 206):
                return False
            if (src.get("format") or "").lower() == "hls":
                return "#EXTM3U" in resp.text
            return True
        except Exception:
            return False

    def _ordered_working_sources(self, sources):
        working = [s for s in sources if self._is_source_reachable(s)]
        return working

    def resolve_stream(self, anime, episode, audio="jpn"):
        sources = self._resolve_sources(anime, episode, audio=audio)
        for src in sources:
            if self._is_source_reachable(src):
                chosen = dict(src)
                chosen["title"] = f"{anime.title} · Episode {episode.number}"
                return chosen
        raise RuntimeError(
            f"All {len(sources)} miruro.cx mirrors failed for episode {episode.number}."
        )

    def _mux_subtitles(self, mp4_path, sub_url, referer, origin):
        if not sub_url:
            return
        vtt_path = mp4_path.with_suffix(".vtt")
        subbed_path = mp4_path.with_suffix(".subbed.mp4")
        try:
            headers = {}
            if referer:
                headers["Referer"] = referer
            if origin:
                headers["Origin"] = origin
            resp = self._get(sub_url, headers=headers, timeout=15)
            vtt_path.write_bytes(resp.content)
        except Exception:
            vtt_path.unlink(missing_ok=True)
            return

        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return
        try:
            res = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-loglevel",
                    "error",
                    "-i",
                    str(mp4_path),
                    "-i",
                    str(vtt_path),
                    "-map",
                    "0",
                    "-map",
                    "-0:s",
                    "-map",
                    "1",
                    "-c",
                    "copy",
                    "-c:s",
                    "mov_text",
                    str(subbed_path),
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if res.returncode == 0 and subbed_path.exists():
                subbed_path.replace(mp4_path)
                vtt_path.unlink(missing_ok=True)
            else:
                subbed_path.unlink(missing_ok=True)
        except Exception:
            subbed_path.unlink(missing_ok=True)

    def download(
        self,
        anime,
        episode,
        dest_dir,
        on_progress=None,
        on_proc=None,
        layout="jellyfin",
        audio="jpn",
        quality="best",
    ):
        sources = self._resolve_sources(anime, episode, audio=audio)
        final = self.library_path(anime, episode, dest_dir, layout=layout)
        final.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = final.with_suffix(".part.mp4")

        height_cap = None
        if isinstance(quality, str) and quality.lower().endswith("p"):
            try:
                height_cap = int(quality[:-1])
            except ValueError:
                height_cap = None

        last_error = None
        for src in sources:
            if not self._is_source_reachable(src):
                continue
            tmp_out.unlink(missing_ok=True)
            cmd = [
                "yt-dlp",
                src["url"],
                "--impersonate",
                "chrome",
                "--no-skip-unavailable-fragments",
                "--fragment-retries",
                "10",
                "-N",
                "8",
                "--newline",
                "--progress-template",
                "download:ANIDM %(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s",
                "-o",
                str(tmp_out),
            ]
            if height_cap:
                cmd.extend(
                    [
                        "-f",
                        f"bestvideo[height<={height_cap}]+bestaudio/best[height<={height_cap}]/best",
                    ]
                )
            if src.get("referer"):
                cmd.extend(["--referer", src["referer"]])
            if src.get("origin"):
                cmd.extend(["--add-header", f"Origin: {src['origin']}"])

            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            if on_proc:
                on_proc(proc)

            tail = []
            for line in proc.stdout:
                line = line.strip()
                if line.startswith("ANIDM"):
                    parts = line[len("ANIDM"):].strip().split("|")
                    if len(parts) == 3:
                        pct = parts[0].strip().rstrip("%")
                        try:
                            percent = float(pct)
                        except ValueError:
                            continue
                        if on_progress:
                            on_progress(percent, parts[1].strip(), parts[2].strip())
                elif line:
                    tail.append(line)
                    tail = tail[-25:]

            proc.wait()
            if proc.returncode == 0 and tmp_out.exists():
                tmp_out.replace(final)
                self._mux_subtitles(final, src.get("sub_url"), src.get("referer"), src.get("origin"))
                return str(final)

            tmp_out.unlink(missing_ok=True)
            last_error = (
                f"ani-cli download failed (exit {proc.returncode}) for episode "
                f"{episode.number}:\n" + "\n".join(tail)
            )

        raise RuntimeError(last_error or f"ani-cli download failed for episode {episode.number}.")
