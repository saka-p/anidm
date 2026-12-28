"""ani-cli v5 (anidb.app) backend.

Uses the same endpoints as ani-cli 5.x over curl_cffi (Chrome TLS fingerprint)
and downloads HLS streams with yt-dlp. Requires no FlareSolverr container.
"""

import html
import re
import subprocess
import urllib.parse
from pathlib import Path

from curl_cffi import requests

from .base import Anime, Backend, Episode

BASE_URL = "https://anidb.app"
SEARCH_URL = f"{BASE_URL}/browse?q={{q}}"
EPISODES_URL = f"{BASE_URL}/api/frontend/anime/{{anime_id}}/episodes"
LANGUAGES_URL = f"{BASE_URL}/api/frontend/episode/{{ep_id}}/languages"


def parse_search_html(page_html):
    """Parse anidb.app /browse HTML into list[Anime]."""
    low = (page_html or "").lower()
    if "just a moment" in low:
        raise RuntimeError("anidb.app returned a Cloudflare challenge page.")
    if "<title>appgo.to" in low:
        raise RuntimeError(
            "ani-cli upstream (anidb.app) is currently unavailable. Switch Download Source to Animepahe in Preferences."
        )
    results = []
    seen = set()
    flat = re.sub(r"\s+", " ", page_html or "")
    for chunk in flat.split("<a href"):
        m = re.search(r'anime/([a-z0-9-]+-[0-9]+)"[^>]*.*?alt="([^"]+)"', chunk)
        if not m:
            continue
        slug, raw_title = m.group(1), m.group(2)
        if slug in seen:
            continue
        seen.add(slug)
        results.append(
            Anime(
                slug=slug,
                title=html.unescape(raw_title).strip(),
                episodes=None,
                year=None,
            )
        )
    return results


def anime_numeric_id(slug):
    """Extract trailing numeric ID from a slug like 'frieren-12345'."""
    if not slug:
        return ""
    return str(slug).rsplit("-", 1)[-1]


def parse_episodes_payload(payload):
    """Parse anidb.app episodes JSON into list[Episode]."""
    items = payload if isinstance(payload, list) else (payload or {}).get("data") or []
    episodes = []
    for item in items:
        if not isinstance(item, dict):
            continue
        ep_id = item.get("id")
        number = item.get("number")
        if ep_id is None or number is None:
            continue
        episodes.append(
            Episode(
                number=number,
                session=str(ep_id),
                duration="",
                audio="sub/dub",
            )
        )
    return episodes


def extract_embed_url(languages_payload, audio="jpn"):
    """Select an embed URL matching preferred audio ('jpn' or 'eng'), with fallback."""
    items = (
        languages_payload
        if isinstance(languages_payload, list)
        else (languages_payload or {}).get("data") or []
    )
    want = "eng" if (audio or "").lower() in ("eng", "dub") else "jpn"
    fallback = None
    for item in items:
        if not isinstance(item, dict):
            continue
        url = item.get("embed_url") or item.get("embedUrl")
        if not url:
            continue
        url = str(url).replace("\\/", "/")
        blob = " ".join(str(v).lower() for v in item.values())
        if want in blob:
            return url
        if fallback is None:
            fallback = url
    return fallback


def extract_m3u8_url(embed_html):
    """Extract master m3u8 URL from an embed page."""
    m = re.search(r"file:\s*['\"]([^'\"]+\.m3u8[^'\"]*)['\"]", embed_html or "")
    if m:
        return m.group(1)
    m = re.search(r"file:\s*['\"]([^'\"]+)['\"]", embed_html or "")
    return m.group(1) if m else None


class AniCliBackend(Backend):
    name = "ani-cli"
    needs_flaresolverr = False
    supports_catalog = False

    def _get(self, url, timeout=20):
        resp = requests.get(url, impersonate="chrome", timeout=timeout)
        resp.raise_for_status()
        return resp

    def search(self, query):
        q = urllib.parse.quote(query.strip())
        resp = self._get(SEARCH_URL.format(q=q))
        return parse_search_html(resp.text)

    def list_episodes(self, anime):
        num_id = anime_numeric_id(anime.slug)
        resp = self._get(EPISODES_URL.format(anime_id=num_id))
        episodes = parse_episodes_payload(resp.json())
        nums = []
        for ep in episodes:
            try:
                nums.append(int(ep.number))
            except (TypeError, ValueError):
                pass
        if nums:
            self._entry_min[anime.title] = min(nums)
        return episodes

    def _resolve_stream_url(self, episode, audio="jpn"):
        lang_resp = self._get(LANGUAGES_URL.format(ep_id=episode.session))
        embed_url = extract_embed_url(lang_resp.json(), audio=audio)
        if not embed_url:
            raise RuntimeError(f"No stream sources found for episode {episode.number}.")
        embed_resp = self._get(embed_url)
        m3u8_url = extract_m3u8_url(embed_resp.text)
        if not m3u8_url:
            raise RuntimeError(f"Could not extract m3u8 stream for episode {episode.number}.")
        return m3u8_url

    def download(
        self,
        anime,
        episode,
        dest_dir,
        on_progress=None,
        on_proc=None,
        layout="jellyfin",
        audio="jpn",
    ):
        stream_url = self._resolve_stream_url(episode, audio=audio)
        final = self.library_path(anime, episode, dest_dir, layout=layout)
        final.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = final.with_suffix(".part.mp4")

        cmd = [
            "yt-dlp",
            stream_url,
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
        if proc.returncode != 0:
            tmp_out.unlink(missing_ok=True)
            detail = "\n".join(tail)
            raise RuntimeError(
                f"ani-cli download failed (exit {proc.returncode}) for episode "
                f"{episode.number}:\n{detail}"
            )

        if tmp_out.exists():
            tmp_out.replace(final)
        elif not final.exists():
            raise RuntimeError(f"yt-dlp finished but output file was not found at {final}.")
        return str(final)
