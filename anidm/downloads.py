"""Threaded download queue with concurrency, pause/resume/cancel/retry, and backend fallback."""

import os
import re
import signal
import threading
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from enum import Enum
from pathlib import Path


class Status(Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    DONE = "done"
    ERROR = "error"


@dataclass
class DownloadJob:
    anime: object
    episode: object
    status: Status = Status.QUEUED
    percent: float = 0.0
    speed: str = ""
    eta: str = ""
    error: str = ""
    reported: bool = False
    id: int = 0
    backend_override: object = None


def _norm_match(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _resolve_fallback_target(fallback_backend, anime, episode):
    """Find matching (Anime, Episode) on fallback_backend by AniList ID or title."""
    hits = fallback_backend.search(anime.title)
    if not hits:
        return None, None
    matched = None
    aid = getattr(anime, "anilist_id", None)
    if aid:
        matched = next((h for h in hits if getattr(h, "anilist_id", None) == aid), None)
    if matched is None:
        want = _norm_match(anime.title)
        best_score = 0.0
        for h in hits:
            score = SequenceMatcher(None, want, _norm_match(h.title)).ratio()
            if score > best_score:
                best_score = score
                matched = h
        if best_score < 0.72:
            return None, None

    eps = fallback_backend.list_episodes(matched)
    target_num = str(episode.number)
    ep = next((e for e in eps if str(e.number) == target_num), None)
    if ep is None:
        return None, None
    return matched, ep


class DownloadManager:
    MAX_WORKER_POOL = 3

    def __init__(
        self,
        backend,
        library_dir,
        on_change=None,
        layout="jellyfin",
        audio="jpn",
        quality="best",
        embed_chapters=False,
        max_workers=1,
        fallback_backend=None,
        auto_fallback=False,
        on_episode_done=None,
    ):
        self.backend = backend
        self.fallback_backend = fallback_backend
        self.auto_fallback = auto_fallback
        self.library_dir = library_dir
        self.layout = layout
        self.audio = audio
        self.quality = quality
        self.embed_chapters = embed_chapters
        self.max_workers = max(1, min(self.MAX_WORKER_POOL, int(max_workers)))
        self.on_change = on_change
        self.on_episode_done = on_episode_done

        self._jobs = []
        self._next_id = 0
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._paused = False
        self._active_jobs = {}
        self._active_procs = {}
        self._job_interrupts = {}

        # Legacy single-job references kept for compatibility with callers/tests
        self._current_job = None
        self._current_proc = None
        self._interrupt = None

        self._workers = []
        for idx in range(self.MAX_WORKER_POOL):
            t = threading.Thread(target=self._run, name=f"anidm-dl-{idx}", daemon=True)
            t.start()
            self._workers.append(t)

    def set_max_workers(self, count):
        with self._cond:
            self.max_workers = max(1, min(self.MAX_WORKER_POOL, int(count)))
            self._cond.notify_all()

    def enqueue(self, anime, episode, backend=None):
        with self._cond:
            self._next_id += 1
            job = DownloadJob(
                anime=anime,
                episode=episode,
                id=self._next_id,
                backend_override=backend,
            )
            self._jobs.append(job)
            self._cond.notify_all()
        self._notify()
        return job

    def pause(self):
        with self._cond:
            if self._paused:
                return
            self._paused = True
            self._interrupt = "pause"
            for jid in list(self._active_jobs):
                self._job_interrupts[jid] = "pause"
            for proc in list(self._active_procs.values()):
                self._kill_locked(proc)
        self._notify()

    def resume(self):
        with self._cond:
            if not self._paused:
                return
            self._paused = False
            self._cond.notify_all()
        self._notify()

    def stop(self):
        with self._cond:
            self._jobs = [j for j in self._jobs if j.status != Status.QUEUED]
            self._paused = False
            self._interrupt = "stop"
            for jid in list(self._active_jobs):
                self._job_interrupts[jid] = "stop"
            for proc in list(self._active_procs.values()):
                self._kill_locked(proc)
        self._notify()

    def is_paused(self):
        return self._paused

    def snapshot(self):
        with self._lock:
            return [replace(j) for j in self._jobs]

    def job_for(self, anime, episode):
        with self._lock:
            matches = [
                j
                for j in self._jobs
                if j.anime.slug == anime.slug
                and j.episode.number == episode.number
            ]
            if not matches:
                return None
            for status in (Status.DOWNLOADING, Status.QUEUED, Status.ERROR):
                for j in matches:
                    if j.status == status:
                        return replace(j)
            return replace(matches[-1])

    def cancel(self, job_id):
        notify = False
        with self._cond:
            job = next((j for j in self._jobs if j.id == job_id), None)
            if job is None:
                return False
            if job.status == Status.QUEUED:
                self._jobs.remove(job)
                notify = True
            elif job.status == Status.DOWNLOADING:
                self._job_interrupts[job_id] = "cancel_one"
                proc = self._active_procs.get(job_id)
                if proc is not None:
                    self._kill_locked(proc)
                notify = True
            else:
                return False
        if notify:
            self._notify()
        return True

    def retry(self, job_id):
        with self._cond:
            job = next((j for j in self._jobs if j.id == job_id), None)
            if job is None or job.status != Status.ERROR:
                return False
            job.status = Status.QUEUED
            job.percent = 0.0
            job.speed = ""
            job.eta = ""
            job.error = ""
            job.reported = False
            self._cond.notify_all()
        self._notify()
        return True

    def clear_finished(self):
        with self._lock:
            before = len(self._jobs)
            self._jobs = [
                j
                for j in self._jobs
                if j.status not in (Status.DONE, Status.ERROR)
            ]
            removed = before - len(self._jobs)
        if removed:
            self._notify()
        return removed

    def _kill_locked(self, proc):
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except Exception:
                pass

    def _next_queued(self):
        for j in self._jobs:
            if j.status == Status.QUEUED:
                return j
        return None

    def _set_job_proc(self, job_id, proc):
        with self._lock:
            self._active_procs[job_id] = proc
            self._current_proc = proc
            if job_id in self._job_interrupts:
                self._kill_locked(proc)

    def _sync_legacy_current_locked(self):
        if self._active_jobs:
            first_id = next(iter(self._active_jobs))
            self._current_job = self._active_jobs[first_id]
            self._current_proc = self._active_procs.get(first_id)
        else:
            self._current_job = None
            self._current_proc = None

    def _invoke_download(self, backend, anime, episode, on_progress, on_proc):
        kwargs = {
            "on_progress": on_progress,
            "on_proc": on_proc,
        }
        if self.layout != "jellyfin":
            kwargs["layout"] = self.layout
        if self.audio != "jpn":
            kwargs["audio"] = self.audio
        if self.quality and self.quality != "best":
            kwargs["quality"] = self.quality
        return backend.download(
            anime,
            episode,
            str(self.library_dir),
            **kwargs,
        )

    def _run(self):
        while True:
            with self._cond:
                while (
                    self._paused
                    or len(self._active_jobs) >= self.max_workers
                    or self._next_queued() is None
                ):
                    self._cond.wait()
                job = self._next_queued()
                job.status = Status.DOWNLOADING
                job.percent = 0.0
                self._active_jobs[job.id] = job
                self._job_interrupts.pop(job.id, None)
                self._sync_legacy_current_locked()
            self._notify()

            last_pct = -1

            def on_progress(percent, speed, eta, _job=job):
                nonlocal last_pct
                _job.percent = percent
                _job.speed = speed
                _job.eta = eta
                if int(percent) != last_pct:
                    last_pct = int(percent)
                    self._notify()

            def on_proc(proc, _jid=job.id):
                self._set_job_proc(_jid, proc)

            active_backend = job.backend_override or self.backend
            used_backend = active_backend
            used_anime = job.anime
            used_episode = job.episode
            error = None
            try:
                self._invoke_download(
                    active_backend,
                    job.anime,
                    job.episode,
                    on_progress,
                    on_proc,
                )
            except Exception as e:
                error = e
                # Check if cancelled/paused/stopped before attempting fallback
                with self._lock:
                    was_interrupted = job.id in self._job_interrupts
                fb = self.fallback_backend
                if (
                    not was_interrupted
                    and self.auto_fallback
                    and fb is not None
                    and fb is not active_backend
                ):
                    try:
                        fb_anime, fb_ep = _resolve_fallback_target(
                            fb, job.anime, job.episode
                        )
                        if fb_anime is not None and fb_ep is not None:
                            last_pct = -1
                            job.percent = 0.0
                            used_backend = fb
                            used_anime = fb_anime
                            used_episode = fb_ep
                            self._invoke_download(
                                fb, fb_anime, fb_ep, on_progress, on_proc
                            )
                            error = None
                    except Exception:
                        pass

                if error is not None:
                    import sys, traceback
                    print("\n=== DOWNLOAD ERROR ===", file=sys.stderr)
                    traceback.print_exc()
                    print(str(error), file=sys.stderr)

            with self._cond:
                self._active_procs.pop(job.id, None)
                self._active_jobs.pop(job.id, None)
                interrupt = self._job_interrupts.pop(job.id, None)
                self._sync_legacy_current_locked()
                if interrupt == "pause":
                    job.status = Status.QUEUED
                    job.percent = 0.0
                elif interrupt == "stop":
                    if job in self._jobs:
                        self._jobs.remove(job)
                elif interrupt == "cancel_one":
                    if job in self._jobs:
                        self._jobs.remove(job)
                elif error is not None:
                    job.status = Status.ERROR
                    job.error = str(error)
                else:
                    job.status = Status.DONE
                    job.percent = 100.0
                self._cond.notify_all()

            if job.status == Status.DONE:
                if self.embed_chapters:
                    self._try_embed_chapters(used_backend, used_anime, used_episode)
                if self.on_episode_done:
                    try:
                        self.on_episode_done(used_anime, used_episode)
                    except Exception:
                        pass
            self._notify()

    def _try_embed_chapters(self, backend, anime, episode):
        """Best-effort lossless Intro/Outro MP4 chapter embedding for Jellyfin & mpv."""
        try:
            from .chapters import embed_chapters, has_intro_chapter
            from .intro_detect import detect_season_intros, lookup_skip_times

            dest = Path(
                backend.library_path(
                    anime,
                    episode,
                    self.library_dir,
                    layout=self.layout,
                )
            )
            if not dest.is_file() or has_intro_chapter(dest):
                return

            skips = None
            siblings = [
                p for p in sorted(dest.parent.glob("*.mp4")) if p != dest and p.is_file()
            ]
            if siblings:
                detected = detect_season_intros([dest, siblings[0]], detect_outro=True)
                skips = detected.get(dest)
            if skips is None or (skips.intro is None and skips.outro is None):
                skips = lookup_skip_times(
                    getattr(anime, "anilist_id", None),
                    episode.number,
                )
            if skips is not None and (skips.intro or skips.outro):
                embed_chapters(dest, intro=skips.intro, outro=skips.outro)
        except Exception:
            pass

    def _notify(self):
        if self.on_change:
            self.on_change()

    def current_job(self):
        with self._lock:
            return self._current_job

    def pending_count(self):
        with self._lock:
            return sum(
                1
                for j in self._jobs
                if j.status in (Status.QUEUED, Status.DOWNLOADING)
            )

    def drain_errors(self):
        out = []
        with self._lock:
            for j in self._jobs:
                if j.status == Status.ERROR and not j.reported:
                    j.reported = True
                    out.append(j)
        return out
