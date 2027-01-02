import json
import tempfile
import threading
import unittest
from pathlib import Path

from anidm.metadata.anilist import AnimeInfo
from anidm.tracked import TrackedStore, DEFAULT_TRACKED_PATH


def make_info(anilist_id, title=None, **overrides):
    data = dict(
        anilist_id=anilist_id,
        title=title or f"Show {anilist_id}",
        romaji=f"Romaji {anilist_id}",
        english=f"Show {anilist_id}",
        year=2024,
        season="SPRING",
        episodes=12,
        score=80,
        genres=["Action"],
        cover_url="https://example.com/large.jpg",
        cover_url_large="https://example.com/xl.jpg",
        format="TV",
        description="desc",
        banner_url="https://example.com/banner.jpg",
    )
    data.update(overrides)
    return AnimeInfo(**data)


class TrackedStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "tracked.json"
        self.store = TrackedStore(path=self.path)

    def test_default_path_constant(self):
        self.assertEqual(
            DEFAULT_TRACKED_PATH,
            Path.home() / ".local" / "share" / "ani-dm" / "tracked.json",
        )

    def test_add_is_tracked_and_count(self):
        info = make_info(1)
        self.assertFalse(self.store.is_tracked(1))
        self.assertEqual(self.store.count(), 0)
        self.assertTrue(self.store.add(info))
        self.assertTrue(self.store.is_tracked(1))
        self.assertTrue(self.store.is_tracked("1"))
        self.assertEqual(self.store.ids(), {1})
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self.store.all_items()[0].anilist_id, 1)

    def test_add_duplicate_updates_fields_and_preserves_timestamps(self):
        self.assertTrue(self.store.add(make_info(1, title="Old")))
        self.store.mark_checked(1, ts=123.0)
        added_at = self.store._entries["1"]["added_at"]

        updated = make_info(1, title="New", score=95)
        self.assertFalse(self.store.add(updated))
        self.assertEqual(self.store.count(), 1)
        stored = self.store.all_items()[0]
        self.assertEqual(stored.title, "New")
        self.assertEqual(stored.score, 95)
        self.assertEqual(self.store._entries["1"]["added_at"], added_at)
        self.assertEqual(self.store._entries["1"]["last_checked_at"], 123.0)

    def test_add_ignores_none_or_invalid_id(self):
        info = make_info(1)
        info.anilist_id = None
        self.assertFalse(self.store.add(info))
        self.assertFalse(self.store.add(None))
        self.assertFalse(self.store.add(make_info(0)))
        self.assertEqual(self.store.count(), 0)
        self.assertFalse(self.path.exists())

    def test_remove(self):
        self.store.add(make_info(1))
        self.assertTrue(self.store.remove(1))
        self.assertFalse(self.store.remove(1))
        self.assertFalse(self.store.is_tracked(1))
        self.assertEqual(self.store.count(), 0)

    def test_toggle(self):
        info = make_info(5)
        self.assertTrue(self.store.toggle(info))
        self.assertTrue(self.store.is_tracked(5))
        self.assertFalse(self.store.toggle(info))
        self.assertFalse(self.store.is_tracked(5))
        self.assertEqual(self.store.count(), 0)

    def test_persistence_across_reload(self):
        self.store.add(make_info(10, title="Ten"))
        self.store.add(make_info(20, title="Twenty"))
        self.store.mark_checked(10, ts=999.5)
        reloaded = TrackedStore(path=self.path)
        self.assertEqual(reloaded.ids(), {10, 20})
        self.assertEqual(reloaded.count(), 2)
        items = {item.anilist_id: item for item in reloaded.all_items()}
        self.assertEqual(items[10].title, "Ten")
        self.assertEqual(items[20].banner_url, "https://example.com/banner.jpg")
        self.assertEqual(reloaded._entries["10"]["last_checked_at"], 999.5)
        self.assertEqual(reloaded._entries["20"]["last_checked_at"], 0.0)

    def test_mark_checked(self):
        self.assertFalse(self.store.mark_checked(99, ts=5.0))
        self.store.add(make_info(1))
        self.assertTrue(self.store.mark_checked(1, ts=500.0))
        self.assertEqual(self.store._entries["1"]["last_checked_at"], 500.0)
        self.assertTrue(self.store.mark_checked(1))
        self.assertGreater(self.store._entries["1"]["last_checked_at"], 1000.0)
        reloaded = TrackedStore(path=self.path)
        self.assertGreater(reloaded._entries["1"]["last_checked_at"], 1000.0)

    def test_all_items_newest_first(self):
        self.store.add(make_info(1))
        self.store.add(make_info(2))
        self.store.add(make_info(3))
        self.store._entries["1"]["added_at"] = 300.0
        self.store._entries["2"]["added_at"] = 100.0
        self.store._entries["3"]["added_at"] = 200.0
        self.assertEqual(
            [item.anilist_id for item in self.store.all_items()],
            [1, 3, 2],
        )

    def test_all_items_returns_copies(self):
        self.store.add(make_info(1, title="Original"))
        items = self.store.all_items()
        items[0].title = "Mutated"
        self.assertEqual(self.store.all_items()[0].title, "Original")

    def test_corrupt_json_recovers(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{broken")
        store = TrackedStore(path=self.path)
        self.assertEqual(store.count(), 0)
        self.assertFalse(store.is_tracked(1))
        self.assertTrue(store.add(make_info(1)))
        self.assertEqual(TrackedStore(path=self.path).count(), 1)

    def test_missing_and_invalid_entries_tolerated(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "tracked": {
                "bad": "not-a-dict",
                "2": {"info": "nope", "added_at": 1},
                "3": {"info": {"anilist_id": 3}, "added_at": "bad"},
                "4": {
                    "info": {
                        "anilist_id": 4,
                        "title": "Four",
                        "romaji": "Four",
                        "english": None,
                        "year": 2024,
                        "season": "SPRING",
                        "episodes": 12,
                        "score": 80,
                        "genres": [],
                        "cover_url": None,
                        "cover_url_large": None,
                        "format": "TV",
                        "description": None,
                    },
                    "added_at": 50.0,
                    "last_checked_at": 60.0,
                },
            }
        }))
        store = TrackedStore(path=self.path)
        self.assertEqual(store.ids(), {4})
        self.assertEqual(store.all_items()[0].title, "Four")
        self.assertEqual(store._entries["4"]["last_checked_at"], 60.0)

    def test_atomic_write_leaves_no_tmp_files(self):
        self.store.add(make_info(1))
        self.store.add(make_info(2))
        self.store.mark_checked(1, ts=10.0)
        self.store.remove(1)
        self.store.toggle(make_info(2))
        self.assertEqual(
            sorted(p.name for p in self.path.parent.iterdir()),
            ["tracked.json"],
        )
        saved = json.loads(self.path.read_text())
        self.assertIn("tracked", saved)
        self.assertEqual(saved["tracked"], {})

    def test_thread_safety(self):
        errors = []

        def worker(start):
            try:
                for offset in range(10):
                    aid = start + offset + 1
                    self.store.add(make_info(aid))
                    self.store.mark_checked(aid, ts=float(aid))
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=(index * 10,))
            for index in range(8)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        self.assertEqual(self.store.count(), 80)
        reloaded = TrackedStore(path=self.path)
        self.assertEqual(reloaded.count(), 80)
        self.assertEqual(
            sorted(p.name for p in self.path.parent.iterdir()),
            ["tracked.json"],
        )


if __name__ == "__main__":
    unittest.main()
