import importlib.util
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from anidm import catalog
from anidm.backends.base import Anime, Episode
from anidm.downloads import DownloadManager, Status


def _load_cf_curl():
    path = Path(__file__).resolve().parent.parent / "vendor" / "animepahe-dl" / "cf_curl.py"
    spec = importlib.util.spec_from_file_location("cf_curl", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class _FakeBackend:
    def __init__(self, fail=False):
        self.fail = fail
        self.done_event = threading.Event()

    def download(self, anime, episode, dest_dir, on_progress=None, on_proc=None):
        if on_progress:
            on_progress(50.0, "2.5MiB/s", "00:10")
        if self.fail:
            self.done_event.set()
            raise RuntimeError("simulated download error")
        self.done_event.set()
        return str(Path(dest_dir) / f"{episode.number}.mp4")


class _StallingBackend:
    def __init__(self):
        self.started = threading.Event()
        self.terminated = threading.Event()
        self.calls = 0
        self._lock = threading.Lock()

    def download(self, anime, episode, dest_dir, on_progress=None, on_proc=None):
        with self._lock:
            self.calls += 1
            call = self.calls
        if call == 1:
            terminated = self.terminated

            class _Proc:
                pid = 9999999

                def terminate(inner):
                    terminated.set()

            if on_proc:
                on_proc(_Proc())
            self.started.set()
            deadline = time.monotonic() + 3.0
            while not terminated.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
            if terminated.is_set():
                raise RuntimeError("terminated")
        if on_progress:
            on_progress(100.0, "0", "0")
        return str(Path(dest_dir) / f"{episode.number}.mp4")


class _PhasedBackend:
    def __init__(self):
        self.calls = 0
        self.second_started = threading.Event()
        self.release_second = threading.Event()
        self._lock = threading.Lock()

    def download(self, anime, episode, dest_dir, on_progress=None, on_proc=None):
        with self._lock:
            self.calls += 1
            call = self.calls
        if call >= 2:
            self.second_started.set()
            self.release_second.wait(timeout=3)
        return str(Path(dest_dir) / f"{episode.number}.mp4")


class _RecordingBackend:
    def __init__(self):
        self.calls = []
        self.lock = threading.Lock()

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
        with self.lock:
            self.calls.append(
                {
                    "anime": anime,
                    "episode": episode,
                    "dest_dir": dest_dir,
                    "layout": layout,
                    "audio": audio,
                    "quality": quality,
                }
            )
        if on_progress:
            on_progress(100.0, "0", "0")
        return str(Path(dest_dir) / f"{episode.number}.mp4")


class _ConcurrencyBackend:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.calls = 0
        self.two_started = threading.Event()
        self.release = threading.Event()

    def download(
        self, anime, episode, dest_dir, on_progress=None, on_proc=None, **kwargs
    ):
        with self.lock:
            self.calls += 1
            self.active += 1
            if self.active > self.max_active:
                self.max_active = self.active
            if self.active >= 2:
                self.two_started.set()
        try:
            self.release.wait(timeout=3)
        finally:
            with self.lock:
                self.active -= 1
        return str(Path(dest_dir) / f"{episode.number}.mp4")


class _FallbackBackend:
    def __init__(self):
        self.search_queries = []
        self.episodes_calls = []
        self.downloads = []

    def search(self, query):
        self.search_queries.append(query)
        return [
            Anime(
                slug="fb-1",
                title="Test",
                episodes=2,
                year=2025,
                anilist_id=777,
            )
        ]

    def list_episodes(self, anime):
        self.episodes_calls.append(anime.slug)
        return [
            Episode(number=1, session="fb-e1", duration="24:00", audio="jpn"),
            Episode(number=2, session="fb-e2", duration="24:00", audio="jpn"),
        ]

    def download(
        self, anime, episode, dest_dir, on_progress=None, on_proc=None, **kwargs
    ):
        self.downloads.append((anime.slug, episode.number, kwargs))
        if on_progress:
            on_progress(100.0, "0", "0")
        return str(Path(dest_dir) / f"{episode.number}.mp4")


class TestCatalogDownloadsAndCurl(unittest.TestCase):
    def test_parse_index_and_search_ranking(self):
        html_doc = (
            '<a href="/anime/aaa-1" title="Frieren: Beyond Journey&#x27;s End">x</a>'
            '<a href="/anime/bbb-2" title="Frieren">x</a>'
            '<a href="/anime/ccc-3" title="Mini Frieren">x</a>'
        )
        entries = catalog.parse_index(html_doc)
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0]["title"], "Frieren: Beyond Journey's End")

        with mock.patch.object(catalog, "load", return_value={"updated": 1, "anime": entries}):
            hits = catalog.search("frieren")
        self.assertEqual([h["session"] for h in hits], ["bbb-2", "aaa-1", "ccc-3"])

    def test_download_manager_success_and_error(self):
        anime = Anime(slug="s1", title="Test", episodes=2, year=2025)
        ep = Episode(number=1, session="e1", duration="24:00", audio="jpn")

        done_notify = threading.Event()
        backend = _FakeBackend(fail=False)
        mgr = DownloadManager(backend, "/tmp/lib")
        mgr.on_change = lambda: done_notify.set() if mgr.pending_count() == 0 else None

        job = mgr.enqueue(anime, ep)
        self.assertTrue(backend.done_event.wait(timeout=3))
        self.assertTrue(done_notify.wait(timeout=3))
        self.assertEqual(job.status, Status.DONE)
        self.assertEqual(job.percent, 100.0)
        self.assertEqual(mgr.job_for(anime, ep).status, Status.DONE)

        err_notify = threading.Event()
        err_backend = _FakeBackend(fail=True)
        err_mgr = DownloadManager(err_backend, "/tmp/lib")
        err_mgr.on_change = lambda: err_notify.set() if err_mgr.pending_count() == 0 else None
        err_job = err_mgr.enqueue(anime, ep)
        self.assertTrue(err_backend.done_event.wait(timeout=3))
        self.assertTrue(err_notify.wait(timeout=3))
        self.assertEqual(err_job.status, Status.ERROR)
        drained = err_mgr.drain_errors()
        self.assertEqual(len(drained), 1)
        self.assertIn("simulated download error", drained[0].error)
        self.assertEqual(err_mgr.drain_errors(), [])

    def test_cf_curl_parse_args(self):
        cf_curl = _load_cf_curl()
        method, url, headers, cookies, data = cf_curl.parse_args([
            "-s", "-S", "-L",
            "-A", "Mozilla/5.0",
            "-b", "cf_clearance=abc123; other=xyz",
            "-H", "Accept: application/json",
            "-e", "https://animepahe.pw",
            "--data-raw", '{"k":1}',
            "https://animepahe.pw/api?m=search&q=test",
        ])
        self.assertEqual(method, "POST")
        self.assertEqual(url, "https://animepahe.pw/api?m=search&q=test")
        self.assertEqual(headers["User-Agent"], "Mozilla/5.0")
        self.assertEqual(headers["Accept"], "application/json")
        self.assertEqual(headers["Referer"], "https://animepahe.pw")
        self.assertEqual(cookies, {"cf_clearance": "abc123", "other": "xyz"})
        self.assertEqual(data, '{"k":1}')

    def test_snapshot_job_for_and_ids(self):
        anime = Anime(slug="s1", title="Test", episodes=2, year=2025)
        ep1 = Episode(number=1, session="e1", duration="24:00", audio="jpn")
        ep2 = Episode(number=2, session="e2", duration="24:00", audio="jpn")
        mgr = DownloadManager(_FakeBackend(), "/tmp/lib")
        mgr.pause()
        job1 = mgr.enqueue(anime, ep1)
        job2 = mgr.enqueue(anime, ep2)

        self.assertEqual((job1.id, job2.id), (1, 2))
        snap = mgr.snapshot()
        self.assertEqual([j.id for j in snap], [1, 2])
        self.assertEqual([j.status for j in snap], [Status.QUEUED, Status.QUEUED])
        self.assertIsNot(snap[0], job1)

        snap[0].status = Status.DONE
        self.assertEqual(mgr.snapshot()[0].status, Status.QUEUED)

        found = mgr.job_for(anime, ep2)
        self.assertIsNotNone(found)
        self.assertEqual(found.id, job2.id)
        self.assertIsNot(found, job2)
        self.assertIsNone(
            mgr.job_for(
                anime,
                Episode(number=99, session="e99", duration="24:00", audio="jpn"),
            )
        )

        self.assertTrue(mgr.cancel(job1.id))
        self.assertTrue(mgr.cancel(job2.id))
        self.assertEqual(mgr.snapshot(), [])
        mgr.resume()

    def test_job_for_prefers_active_over_older_done(self):
        anime = Anime(slug="s1", title="Test", episodes=2, year=2025)
        ep = Episode(number=1, session="e1", duration="24:00", audio="jpn")
        backend = _PhasedBackend()
        mgr = DownloadManager(backend, "/tmp/lib")

        first = mgr.enqueue(anime, ep)
        self.assertTrue(_wait_until(lambda: first.status == Status.DONE))

        second = mgr.enqueue(anime, ep)
        self.assertTrue(backend.second_started.wait(timeout=3))
        active = mgr.job_for(anime, ep)
        self.assertIsNotNone(active)
        self.assertEqual(active.id, second.id)
        self.assertEqual(active.status, Status.DOWNLOADING)

        backend.release_second.set()
        self.assertTrue(_wait_until(lambda: second.status == Status.DONE))
        done = mgr.job_for(anime, ep)
        self.assertEqual(done.id, second.id)
        self.assertEqual(done.status, Status.DONE)
        self.assertEqual(mgr.clear_finished(), 2)
        self.assertEqual(mgr.snapshot(), [])

    def test_cancel_queued_job_keeps_paused_state(self):
        anime = Anime(slug="s1", title="Test", episodes=1, year=2025)
        ep = Episode(number=1, session="e1", duration="24:00", audio="jpn")
        mgr = DownloadManager(_FakeBackend(), "/tmp/lib")
        mgr.pause()
        job = mgr.enqueue(anime, ep)

        self.assertTrue(mgr.is_paused())
        self.assertTrue(mgr.cancel(job.id))
        self.assertTrue(mgr.is_paused())
        self.assertEqual(mgr.snapshot(), [])
        self.assertFalse(mgr.cancel(job.id))
        mgr.resume()

    def test_cancel_active_job_leaves_queued_jobs_untouched(self):
        anime = Anime(slug="s1", title="Test", episodes=2, year=2025)
        ep1 = Episode(number=1, session="e1", duration="24:00", audio="jpn")
        ep2 = Episode(number=2, session="e2", duration="24:00", audio="jpn")
        backend = _StallingBackend()
        mgr = DownloadManager(backend, "/tmp/lib")

        first = mgr.enqueue(anime, ep1)
        self.assertTrue(backend.started.wait(timeout=3))
        second = mgr.enqueue(anime, ep2)
        self.assertEqual([j.id for j in mgr.snapshot()], [first.id, second.id])

        self.assertTrue(mgr.cancel(first.id))
        self.assertFalse(mgr.is_paused())
        self.assertTrue(_wait_until(lambda: second.status == Status.DONE))
        remaining = mgr.snapshot()
        self.assertEqual([j.id for j in remaining], [second.id])
        self.assertEqual(remaining[0].status, Status.DONE)
        self.assertFalse(mgr.cancel(first.id))

    def test_retry_failed_job_resets_state(self):
        anime = Anime(slug="s1", title="Test", episodes=1, year=2025)
        ep = Episode(number=1, session="e1", duration="24:00", audio="jpn")
        backend = _FakeBackend(fail=True)
        mgr = DownloadManager(backend, "/tmp/lib")
        job = mgr.enqueue(anime, ep)
        self.assertTrue(backend.done_event.wait(timeout=3))
        self.assertTrue(_wait_until(lambda: job.status == Status.ERROR))

        drained = mgr.drain_errors()
        self.assertEqual(len(drained), 1)
        self.assertTrue(drained[0].reported)
        self.assertFalse(mgr.retry(999))

        mgr.pause()
        backend.fail = False
        backend.done_event.clear()
        self.assertTrue(mgr.retry(job.id))
        retried = mgr.job_for(anime, ep)
        self.assertEqual(retried.status, Status.QUEUED)
        self.assertEqual(retried.percent, 0.0)
        self.assertEqual(retried.speed, "")
        self.assertEqual(retried.eta, "")
        self.assertEqual(retried.error, "")
        self.assertFalse(retried.reported)
        self.assertFalse(mgr.retry(job.id))

        mgr.resume()
        self.assertTrue(backend.done_event.wait(timeout=3))
        self.assertTrue(_wait_until(lambda: job.status == Status.DONE))
        self.assertFalse(mgr.retry(job.id))

    def test_clear_finished_removes_done_and_error_only(self):
        anime = Anime(slug="s1", title="Test", episodes=3, year=2025)
        ep1 = Episode(number=1, session="e1", duration="24:00", audio="jpn")
        ep2 = Episode(number=2, session="e2", duration="24:00", audio="jpn")
        ep3 = Episode(number=3, session="e3", duration="24:00", audio="jpn")
        backend = _FakeBackend(fail=True)
        mgr = DownloadManager(backend, "/tmp/lib")
        notifications = []
        mgr.on_change = lambda: notifications.append(1)

        err = mgr.enqueue(anime, ep1)
        self.assertTrue(backend.done_event.wait(timeout=3))
        self.assertTrue(_wait_until(lambda: err.status == Status.ERROR))

        backend.fail = False
        backend.done_event.clear()
        done = mgr.enqueue(anime, ep2)
        self.assertTrue(backend.done_event.wait(timeout=3))
        self.assertTrue(_wait_until(lambda: done.status == Status.DONE))

        mgr.pause()
        queued = mgr.enqueue(anime, ep3)
        before = len(notifications)
        self.assertEqual(mgr.clear_finished(), 2)
        self.assertGreater(len(notifications), before)
        remaining = mgr.snapshot()
        self.assertEqual([j.id for j in remaining], [queued.id])
        self.assertEqual(remaining[0].status, Status.QUEUED)

        before = len(notifications)
        self.assertEqual(mgr.clear_finished(), 0)
        self.assertEqual(len(notifications), before)

        self.assertTrue(mgr.cancel(queued.id))
        mgr.resume()

    def test_download_manager_passes_quality_audio_and_layout(self):
        anime = Anime(slug="s1", title="Test", episodes=2, year=2025)
        ep = Episode(number=1, session="e1", duration="24:00", audio="jpn")
        backend = _RecordingBackend()
        mgr = DownloadManager(
            backend,
            "/tmp/lib",
            layout="flat",
            audio="eng",
            quality="720p",
        )
        job = mgr.enqueue(anime, ep)
        self.assertTrue(_wait_until(lambda: job.status == Status.DONE))
        self.assertEqual(len(backend.calls), 1)
        call = backend.calls[0]
        self.assertEqual(call["quality"], "720p")
        self.assertEqual(call["audio"], "eng")
        self.assertEqual(call["layout"], "flat")

    def test_max_workers_runs_downloads_concurrently(self):
        anime = Anime(slug="s1", title="Test", episodes=2, year=2025)
        ep1 = Episode(number=1, session="e1", duration="24:00", audio="jpn")
        ep2 = Episode(number=2, session="e2", duration="24:00", audio="jpn")
        backend = _ConcurrencyBackend()
        mgr = DownloadManager(backend, "/tmp/lib", max_workers=2)
        jobs = [mgr.enqueue(anime, ep1), mgr.enqueue(anime, ep2)]
        try:
            self.assertTrue(backend.two_started.wait(timeout=3))
            self.assertEqual(backend.max_active, 2)
        finally:
            backend.release.set()
        self.assertTrue(
            _wait_until(lambda: all(j.status == Status.DONE for j in jobs))
        )
        self.assertEqual(backend.max_active, 2)
        self.assertEqual(backend.calls, 2)

    def test_auto_fallback_backend_downloads_from_fallback(self):
        anime = Anime(slug="s1", title="Test", episodes=2, year=2025)
        ep = Episode(number=1, session="e1", duration="24:00", audio="jpn")
        primary = _FakeBackend(fail=True)
        fallback = _FallbackBackend()
        mgr = DownloadManager(
            primary,
            "/tmp/lib",
            fallback_backend=fallback,
            auto_fallback=True,
        )
        job = mgr.enqueue(anime, ep)
        self.assertTrue(primary.done_event.wait(timeout=3))
        self.assertTrue(_wait_until(lambda: job.status == Status.DONE))
        self.assertEqual(len(fallback.downloads), 1)
        self.assertEqual(fallback.downloads[0][0], "fb-1")
        self.assertEqual(fallback.downloads[0][1], 1)
        self.assertEqual(mgr.drain_errors(), [])

    def test_auto_fallback_disabled_keeps_primary_error(self):
        anime = Anime(slug="s1", title="Test", episodes=2, year=2025)
        ep = Episode(number=1, session="e1", duration="24:00", audio="jpn")
        primary = _FakeBackend(fail=True)
        fallback = _FallbackBackend()
        mgr = DownloadManager(
            primary,
            "/tmp/lib",
            fallback_backend=fallback,
            auto_fallback=False,
        )
        job = mgr.enqueue(anime, ep)
        self.assertTrue(primary.done_event.wait(timeout=3))
        self.assertTrue(_wait_until(lambda: job.status == Status.ERROR))
        self.assertEqual(fallback.downloads, [])
        self.assertEqual(fallback.search_queries, [])
        drained = mgr.drain_errors()
        self.assertEqual(len(drained), 1)
        self.assertIn("simulated download error", drained[0].error)


if __name__ == "__main__":
    unittest.main()
