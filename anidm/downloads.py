import os
import signal
import threading
from dataclasses import dataclass, replace
from enum import Enum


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


class DownloadManager:
    def __init__(
        self,
        backend,
        library_dir,
        on_change=None,
        layout="jellyfin",
        audio="jpn",
        embed_chapters=False,
    ):
        self.backend = backend
        self.library_dir = library_dir
        self.layout = layout
        self.audio = audio
        self.embed_chapters = embed_chapters
        self.on_change = on_change
        self._jobs = []
        self._next_id = 0
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._paused = False
        self._current_job = None
        self._current_proc = None
        self._interrupt = None
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()

    def enqueue(self, anime, episode):
        with self._cond:
            self._next_id += 1
            job = DownloadJob(anime=anime, episode=episode, id=self._next_id)
            self._jobs.append(job)
            self._cond.notify()
        self._notify()
        return job

    def pause(self):
        with self._cond:
            if self._paused:
                return
            self._paused = True
            if self._current_proc is not None:
                self._interrupt = "pause"
                self._kill_locked(self._current_proc)
        self._notify()

    def resume(self):
        with self._cond:
            if not self._paused:
                return
            self._paused = False
            self._cond.notify()
        self._notify()

    def stop(self):
        with self._cond:
            self._jobs = [j for j in self._jobs if j.status != Status.QUEUED]
            self._paused = False
            if self._current_proc is not None:
                self._interrupt = "stop"
                self._kill_locked(self._current_proc)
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
                self._interrupt = "cancel_one"
                if self._current_proc is not None:
                    self._kill_locked(self._current_proc)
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
            self._cond.notify()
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

    def _set_current_proc(self, proc):
        with self._cond:
            self._current_proc = proc

    def _run(self):
        while True:
            with self._cond:
                while self._paused or self._next_queued() is None:
                    self._cond.wait()
                job = self._next_queued()
                job.status = Status.DOWNLOADING
                job.percent = 0.0
                self._current_job = job
                self._interrupt = None
            self._notify()

            last_pct = -1

            def on_progress(percent, speed, eta):
                nonlocal last_pct
                job.percent = percent
                job.speed = speed
                job.eta = eta
                if int(percent) != last_pct:
                    last_pct = int(percent)
                    self._notify()

            error = None
            try:
                kwargs = {
                    "on_progress": on_progress,
                    "on_proc": self._set_current_proc,
                }
                if self.layout != "jellyfin":
                    kwargs["layout"] = self.layout
                if self.audio != "jpn":
                    kwargs["audio"] = self.audio
                self.backend.download(
                    job.anime,
                    job.episode,
                    str(self.library_dir),
                    **kwargs,
                )
            except Exception as e:
                error = e
                import sys, traceback
                print("\n=== DOWNLOAD ERROR ===", file=sys.stderr)
                traceback.print_exc()
                print(str(e), file=sys.stderr)

            with self._cond:
                self._current_proc = None
                self._current_job = None
                interrupt = self._interrupt
                self._interrupt = None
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
            if job.status == Status.DONE and self.embed_chapters:
                self._try_embed_chapters(job)
            self._notify()

    def _try_embed_chapters(self, job):
        """Best-effort lossless Intro/Outro MP4 chapter embedding for Jellyfin & mpv."""
        try:
            from pathlib import Path
            from .chapters import embed_chapters, has_intro_chapter
            from .intro_detect import detect_season_intros, lookup_skip_times

            dest = Path(
                self.backend.library_path(
                    job.anime,
                    job.episode,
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
                    getattr(job.anime, "anilist_id", None),
                    job.episode.number,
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
            return sum(1 for j in self._jobs
                       if j.status in (Status.QUEUED, Status.DOWNLOADING))

    def drain_errors(self):
        out = []
        with self._lock:
            for j in self._jobs:
                if j.status == Status.ERROR and not j.reported:
                    j.reported = True
                    out.append(j)
        return out

    def status_for(self, anime, episode):
        with self._lock:
            for j in self._jobs:
                if (j.anime.slug == anime.slug
                        and j.episode.number == episode.number):
                    return j.status
        return None
