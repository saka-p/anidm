import subprocess
import urllib.parse
import shutil
import threading

from pathlib import Path
from curl_cffi import requests

from .base import Anime, Episode, Backend
from ..clearance import fetch_clearance, refresh_config, load_clearance, save_clearance, write_config
from .. import flaresolverr
from .. import library
from ..library import (
    LIBRARY_DIR,
    ep_tag as _ep_tag,
    safe_name as _safe,
    season_for as _season_for,
)

HOST = "https://animepahe.pw"
SCRIPT_DIR = Path(__file__).resolve().parent.parent.parent / "vendor" / "animepahe-dl"
SCRIPT = SCRIPT_DIR / "animepahe-dl.sh"
CONFIG_PATH = SCRIPT_DIR / "config.json"


class AnimepaheBackend(Backend):
    name = "animepahe"
    needs_flaresolverr = True
    supports_catalog = True

    def __init__(self):
        super().__init__()
        self._creds = None
        self._mint_lock = threading.Lock()

    def warm_up(self):
        self.warm_clearance()

    def _ensure_clearance(self, force=False):
        if self._creds is not None and not force:
            return self._creds

        with self._mint_lock:
            if self._creds is not None and not force:
                return self._creds
            if not force:
                cached = load_clearance()
                if cached:
                    self._creds = cached
                    return self._creds

            cf, ua = fetch_clearance()
            self._creds = (cf, ua)
            save_clearance(cf, ua)
            return self._creds

    def warm_clearance(self):
        cached = load_clearance()
        if cached:
            self._creds = cached
            print("WARM: using cached cookie")
            return
        if not flaresolverr.wait_until_ready():
            print("WARM: flaresolverr never became reachable")
            return
        for attempt in (1, 2):
            try:
                self._ensure_clearance(force=True)
                print("WARM: cookie minted successfully")
                return
            except Exception as e:
                print(f"WARM: attempt {attempt} failed - {e}")
        print("WARM: gave up")

    def _api_get(self, url):
        for attempt in (1, 2):
            cf, ua = self._ensure_clearance(force=(attempt == 2))

            resp = requests.get(
                url,
                cookies={"cf_clearance": cf},
                headers={"User-Agent": ua},
                impersonate="chrome",
                timeout=20,
            )
            if resp.status_code == 200:
                return resp.json()

        raise RuntimeError("animepahe request failed after refreshing clearance.")

    def fetch_index(self):
        for attempt in (1, 2):
            cf, ua = self._ensure_clearance(force=(attempt == 2))
            resp = requests.get(
                f"{HOST}/anime",
                cookies={"cf_clearance": cf},
                headers={"User-Agent": ua},
                impersonate="chrome",
                timeout=30,
            )
            if resp.status_code == 200:
                return resp.text
        raise RuntimeError("Failed to fetch animepahe index after refreshing clearance.")

    def _clean_query(self, q):
        return q.replace("-", " ").replace(":", " ")

    def search(self, query):
        query = self._clean_query(query)
        q = urllib.parse.quote(query)
        url = f"{HOST}/api?m=search&q={q}"
        payload = self._api_get(url)

        results = []
        for item in payload["data"]:
            results.append(Anime(
                slug=item["session"],
                title=item["title"],
                episodes=item["episodes"],
                year=item["year"],
            ))
        
        return results



    def list_episodes(self, anime):
        episodes = []
        page = 1
        while True:
            url = (f"{HOST}/api?m=release&id={anime.slug}"
                   f"&sort=episode_asc&page={page}")
            payload = self._api_get(url)

            for item in payload["data"]:
                episodes.append(Episode(
                    number=item["episode"],
                    session=item["session"],
                    duration=item["duration"],
                    audio=item["audio"],
                ))

            if page >= payload["last_page"]:
                break
            page += 1

        nums = []
        for e in episodes:
            try:
                nums.append(int(e.number))
            except (TypeError, ValueError):
                pass
        if nums:
            self._entry_min[anime.title] = min(nums)
        return episodes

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
        cf, ua = self._ensure_clearance()
        write_config(CONFIG_PATH, cf, ua)
        cmd = [str(SCRIPT), "-s", anime.slug, "-e", str(episode.number)]
        if isinstance(quality, str) and quality.lower().endswith("p"):
            res = quality[:-1]
            if res.isdigit():
                cmd.extend(["-r", res])
        if audio == "eng":
            cmd.extend(["-o", "eng"])
        proc = subprocess.Popen(
            cmd,
            cwd=str(SCRIPT_DIR),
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
            detail = "\n".join(tail)
            raise RuntimeError(
                f"Download failed (exit {proc.returncode}) for episode "
                f"{episode.number}:\n{detail}"
            )

        matches = list(SCRIPT_DIR.glob(f"*/{episode.number}.mp4"))
        if not matches:
            raise RuntimeError(
                f"Script ran but no {episode.number}.mp4 was found under {SCRIPT_DIR}."
            )
        produced = max(matches, key=lambda p: p.stat().st_mtime)

        final = self.library_path(anime, episode, dest_dir, layout=layout)
        final.parent.mkdir(parents=True, exist_ok=True)

        source_folder = produced.parent
        shutil.move(str(produced), str(final))
        shutil.rmtree(source_folder, ignore_errors=True)
        return str(final) 

    @staticmethod
    def cleanup_temp():
        try:
            leftovers = list(SCRIPT_DIR.rglob("*.part")) + list(SCRIPT_DIR.rglob("*.ytdl"))
            for f in leftovers:
                f.unlink(missing_ok=True)
            for d in SCRIPT_DIR.iterdir():
                if d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
        except Exception:
            pass

    def library_root(self, anime, dest_dir, layout="jellyfin"):
        return library.library_root(anime.title, dest_dir, layout=layout)

    def _season_episode_number(self, anime, episode, m):
        return library.season_episode_number(
            episode.number, m, entry_min=self._entry_min.get(anime.title)
        )

    def library_path(self, anime, episode, dest_dir, layout="jellyfin"):
        return library.library_path(
            anime.title,
            episode.number,
            dest_dir,
            entry_min=self._entry_min.get(anime.title),
            layout=layout,
        )
