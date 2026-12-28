import threading
import time
import unittest
from unittest import mock

from anidm.backends.animepahe import AnimepaheBackend


class TestEnsureClearanceLock(unittest.TestCase):
    def test_concurrent_callers_only_mint_once(self):
        backend = AnimepaheBackend()
        fetch_calls = []
        calls_lock = threading.Lock()
        barrier = threading.Barrier(2)

        def fake_fetch():
            with calls_lock:
                fetch_calls.append(1)
            # Hold the mint open long enough for a second caller to race.
            time.sleep(0.15)
            return ("cf", "ua")

        def run():
            barrier.wait(timeout=2)
            return backend._ensure_clearance()

        results = []
        errors = []

        def worker():
            try:
                results.append(run())
            except Exception as exc:
                errors.append(exc)

        with (
            mock.patch("anidm.backends.animepahe.load_clearance", return_value=None),
            mock.patch("anidm.backends.animepahe.fetch_clearance", side_effect=fake_fetch),
            mock.patch("anidm.backends.animepahe.save_clearance") as save,
        ):
            threads = [threading.Thread(target=worker) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=3)

            self.assertTrue(all(not t.is_alive() for t in threads))
            self.assertEqual(errors, [])
            self.assertEqual(len(fetch_calls), 1)
            self.assertEqual(results, [("cf", "ua"), ("cf", "ua")])
            save.assert_called_once_with("cf", "ua")


if __name__ == "__main__":
    unittest.main()
