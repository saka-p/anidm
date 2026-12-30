import json
import tempfile
import threading
import unittest
from pathlib import Path

from anidm.bookmarks import BookmarkStore, DEFAULT_BOOKMARKS_PATH
from anidm.metadata.anilist import AnimeInfo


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


class BookmarkStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "bookmarks.json"
        self.store = BookmarkStore(path=self.path)

    def test_default_path_constant(self):
        self.assertEqual(
            DEFAULT_BOOKMARKS_PATH,
            Path.home() / ".local" / "share" / "ani-dm" / "bookmarks.json",
        )

    def test_add_is_bookmarked_and_count(self):
        info = make_info(1)
        self.assertFalse(self.store.is_bookmarked(1))
        self.assertEqual(self.store.count(), 0)
        self.assertTrue(self.store.add(info))
        self.assertTrue(self.store.is_bookmarked(1))
        self.assertTrue(self.store.is_bookmarked("1"))
        self.assertEqual(self.store.ids(), {1})
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self.store.all_items()[0].anilist_id, 1)

    def test_add_duplicate_updates_fields_and_preserves_added_at(self):
        self.assertTrue(self.store.add(make_info(1, title="Old")))
        added_at = self.store._entries["1"]["added_at"]

        updated = make_info(1, title="New", score=95)
        self.assertFalse(self.store.add(updated))
        self.assertEqual(self.store.count(), 1)
        stored = self.store.all_items()[0]
        self.assertEqual(stored.title, "New")
        self.assertEqual(stored.score, 95)
        self.assertEqual(self.store._entries["1"]["added_at"], added_at)

    def test_add_ignores_none_id(self):
        info = make_info(1)
        info.anilist_id = None
        self.assertFalse(self.store.add(info))
        self.assertEqual(self.store.count(), 0)
        self.assertFalse(self.path.exists())

    def test_remove(self):
        self.store.add(make_info(1))
        self.assertTrue(self.store.remove(1))
        self.assertFalse(self.store.remove(1))
        self.assertFalse(self.store.is_bookmarked(1))
        self.assertEqual(self.store.count(), 0)

    def test_toggle(self):
        info = make_info(5)
        self.assertTrue(self.store.toggle(info))
        self.assertTrue(self.store.is_bookmarked(5))
        self.assertFalse(self.store.toggle(info))
        self.assertFalse(self.store.is_bookmarked(5))
        self.assertEqual(self.store.count(), 0)

    def test_persistence_across_reload(self):
        self.store.add(make_info(10, title="Ten"))
        self.store.add(make_info(20, title="Twenty"))
        reloaded = BookmarkStore(path=self.path)
        self.assertEqual(reloaded.ids(), {10, 20})
        self.assertEqual(reloaded.count(), 2)
        items = {item.anilist_id: item for item in reloaded.all_items()}
        self.assertEqual(items[10].title, "Ten")
        self.assertEqual(items[20].banner_url, "https://example.com/banner.jpg")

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

    def test_corrupt_json_recovers(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{broken")
        store = BookmarkStore(path=self.path)
        self.assertEqual(store.count(), 0)
        self.assertFalse(store.is_bookmarked(1))
        self.assertTrue(store.add(make_info(1)))
        self.assertEqual(BookmarkStore(path=self.path).count(), 1)

    def test_missing_and_invalid_entries_tolerated(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "bookmarks": {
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
                },
            }
        }))
        store = BookmarkStore(path=self.path)
        self.assertEqual(store.ids(), {4})
        self.assertEqual(store.all_items()[0].title, "Four")

    def test_atomic_write_leaves_no_tmp_files(self):
        self.store.add(make_info(1))
        self.store.add(make_info(2))
        self.store.remove(1)
        self.store.toggle(make_info(2))
        self.assertEqual(
            sorted(p.name for p in self.path.parent.iterdir()),
            ["bookmarks.json"],
        )
        saved = json.loads(self.path.read_text())
        self.assertIn("bookmarks", saved)

    def test_thread_safety(self):
        errors = []

        def worker(start):
            try:
                for offset in range(10):
                    self.store.add(make_info(start + offset + 1))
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
        reloaded = BookmarkStore(path=self.path)
        self.assertEqual(reloaded.count(), 80)
        self.assertEqual(
            sorted(p.name for p in self.path.parent.iterdir()),
            ["bookmarks.json"],
        )


if __name__ == "__main__":
    unittest.main()
