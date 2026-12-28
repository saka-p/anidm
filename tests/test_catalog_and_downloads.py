import importlib.util
import threading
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
        self.assertEqual(mgr.status_for(anime, ep), Status.DONE)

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


if __name__ == "__main__":
    unittest.main()
