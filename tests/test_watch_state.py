import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from anidm.watch_state import (
    DEFAULT_WATCH_STATE_PATH,
    RESUME_MIN_SECONDS,
    STREAM_PREFIX,
    WATCHED_THRESHOLD,
    WatchEntry,
    WatchStore,
    is_stream_key,
    normalize_path,
    stream_key,
)


class TestWatchEntry(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(
            DEFAULT_WATCH_STATE_PATH,
            Path.home() / ".local" / "share" / "ani-dm" / "watch_state.json",
        )
        self.assertEqual(WATCHED_THRESHOLD, 0.90)
        self.assertEqual(RESUME_MIN_SECONDS, 5.0)

    def test_progress_clamps_and_handles_zero_duration(self):
        self.assertEqual(WatchEntry("a.mp4").progress, 0.0)
        self.assertEqual(WatchEntry("a.mp4", position_sec=10, duration_sec=0).progress, 0.0)
        self.assertEqual(WatchEntry("a.mp4", position_sec=10, duration_sec=-5).progress, 0.0)
        self.assertEqual(WatchEntry("a.mp4", position_sec=30, duration_sec=100).progress, 0.3)
        self.assertEqual(WatchEntry("a.mp4", position_sec=-10, duration_sec=100).progress, 0.0)
        self.assertEqual(WatchEntry("a.mp4", position_sec=150, duration_sec=100).progress, 1.0)

    def test_default_metadata_fields(self):
        entry = WatchEntry("a.mp4")
        self.assertEqual(entry.title, "")
        self.assertEqual(entry.episode_number, "")
        self.assertIsNone(entry.anilist_id)
        self.assertIsNone(entry.total_episodes)
        self.assertIsNone(entry.cover_url)
        self.assertIsNone(entry.banner_url)

    def test_stream_key_helpers_and_normalize_preserves_stream_keys(self):
        self.assertEqual(STREAM_PREFIX, "stream://")
        self.assertEqual(stream_key(21, 3), "stream://21/3")
        self.assertEqual(stream_key("456", "2"), "stream://456/2")
        self.assertEqual(stream_key(0, 4, fallback_slug="one-piece"), "stream://slug:one-piece/4")
        self.assertEqual(stream_key(None, 5, fallback_slug="demo"), "stream://slug:demo/5")
        self.assertEqual(stream_key("bad", 6, fallback_slug="demo"), "stream://slug:demo/6")

        key = stream_key(21, 3)
        self.assertTrue(is_stream_key(key))
        self.assertTrue(is_stream_key("stream://slug:demo/1"))
        self.assertFalse(is_stream_key("a.mp4"))
        self.assertFalse(is_stream_key(None))

        weird = "stream://21/../3"
        self.assertEqual(normalize_path(key), key)
        self.assertEqual(normalize_path(weird), weird)


class TestWatchStore(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.state_path = self.root / "state" / "watch_state.json"
        self.store = WatchStore(self.state_path)

    def test_update_and_persistence_across_reload(self):
        media = self.root / "Shows" / "Demo" / "ep01.mp4"
        entry = self.store.update_progress(media, 120.0, 1440.0)

        self.assertEqual(entry.path, normalize_path(media))
        self.assertEqual(entry.position_sec, 120.0)
        self.assertEqual(entry.duration_sec, 1440.0)
        self.assertFalse(entry.watched)
        self.assertGreater(entry.updated_at, 0.0)
        self.assertEqual(self.store.resume_position(media), 120.0)

        reloaded = WatchStore(self.state_path)
        got = reloaded.get(media)
        self.assertIsNotNone(got)
        self.assertEqual(got.path, entry.path)
        self.assertEqual(got.position_sec, 120.0)
        self.assertEqual(got.duration_sec, 1440.0)
        self.assertFalse(got.watched)
        self.assertEqual(got.updated_at, entry.updated_at)

    def test_default_constructor_uses_default_path(self):
        self.assertEqual(WatchStore().path, DEFAULT_WATCH_STATE_PATH)

    def test_path_keys_are_normalized(self):
        media = self.root / "Movies" / "Film.mp4"
        indirect = media.parent / ".." / "Movies" / "Film.mp4"
        self.store.update_progress(str(indirect), 10.0, 100.0)

        self.assertIsNotNone(self.store.get(str(media)))
        self.assertFalse(self.store.is_watched(media))
        self.assertEqual(self.store.resume_position(str(media)), 10.0)

        data = json.loads(self.state_path.read_text())
        self.assertIn(str(media.resolve(strict=False)), data)

    def test_threshold_auto_marks_watched(self):
        media = self.root / "ep.mp4"
        entry = self.store.update_progress(media, 899.0, 1000.0)
        self.assertFalse(entry.watched)
        self.assertFalse(self.store.is_watched(media))

        entry = self.store.update_progress(media, 900.0, 1000.0)
        self.assertTrue(entry.watched)
        self.assertTrue(self.store.is_watched(media))

        zero_duration = self.store.update_progress(self.root / "unknown.mp4", 50.0, 0.0)
        self.assertFalse(zero_duration.watched)

    def test_watched_is_sticky_on_later_progress_updates(self):
        media = self.root / "ep.mp4"
        self.store.update_progress(media, 950.0, 1000.0)
        self.assertTrue(self.store.is_watched(media))

        entry = self.store.update_progress(media, 20.0, 1000.0)
        self.assertTrue(entry.watched)
        self.assertEqual(entry.position_sec, 20.0)
        self.assertTrue(self.store.is_watched(media))
        self.assertEqual(self.store.resume_position(media), 0.0)

    def test_manual_mark_and_unmark(self):
        media = self.root / "ep.mp4"
        self.store.update_progress(media, 60.0, 1000.0)

        entry = self.store.set_watched(media, True)
        self.assertTrue(entry.watched)
        self.assertEqual(entry.position_sec, 60.0)
        self.assertEqual(entry.duration_sec, 1000.0)
        self.assertTrue(self.store.is_watched(media))

        entry = self.store.set_watched(media, False)
        self.assertFalse(entry.watched)
        self.assertEqual(entry.position_sec, 0.0)
        self.assertEqual(entry.duration_sec, 1000.0)
        self.assertFalse(self.store.is_watched(media))
        self.assertEqual(self.store.resume_position(media), 0.0)

        reloaded = WatchStore(self.state_path)
        self.assertFalse(reloaded.is_watched(media))
        self.assertEqual(reloaded.get(media).position_sec, 0.0)

    def test_manual_mark_creates_missing_entry(self):
        media = self.root / "new.mp4"
        entry = self.store.set_watched(media, True)
        self.assertTrue(entry.watched)
        self.assertEqual(entry.position_sec, 0.0)
        self.assertEqual(entry.duration_sec, 0.0)
        self.assertGreater(entry.updated_at, 0.0)
        self.assertEqual(self.store.watched_count_in(self.root), 1)

    def test_resume_position_threshold(self):
        media = self.root / "ep.mp4"
        self.assertEqual(self.store.resume_position(media), 0.0)

        self.store.update_progress(media, 4.99, 1000.0)
        self.assertEqual(self.store.resume_position(media), 0.0)

        self.store.update_progress(media, 5.0, 1000.0)
        self.assertEqual(self.store.resume_position(media), 5.0)

        self.store.update_progress(media, 900.0, 1000.0)
        self.assertTrue(self.store.is_watched(media))
        self.assertEqual(self.store.resume_position(media), 0.0)

    def test_watched_count_in_respects_folder_boundaries(self):
        show = self.root / "Shows" / "Alpha"
        other_prefix = self.root / "Shows" / "Alpha2"
        movie = self.root / "Movies" / "Film.mp4"

        self.store.update_progress(show / "e1.mp4", 950.0, 1000.0)
        self.store.update_progress(show / "nested" / "e2.mp4", 950.0, 1000.0)
        self.store.update_progress(show / "e3.mp4", 10.0, 1000.0)
        self.store.set_watched(show / "e4.mp4", True)
        self.store.update_progress(other_prefix / "e5.mp4", 950.0, 1000.0)
        self.store.update_progress(movie, 950.0, 1000.0)

        self.assertEqual(self.store.watched_count_in(show), 3)
        self.assertEqual(self.store.watched_count_in(other_prefix), 1)
        self.assertEqual(self.store.watched_count_in(self.root / "Shows"), 4)
        self.assertEqual(self.store.watched_count_in(self.root / "Missing"), 0)

        self.store.set_watched(show / "e4.mp4", False)
        self.assertEqual(self.store.watched_count_in(show), 2)

    def test_latest_in_returns_most_recent_entry_in_folder(self):
        folder = self.root / "Shows" / "Alpha"
        other = self.root / "Shows" / "Beta"
        self.assertIsNone(self.store.latest_in(folder))

        with mock.patch("anidm.watch_state.time.time", return_value=100.0):
            self.store.update_progress(folder / "e1.mp4", 10.0, 1000.0)
        with mock.patch("anidm.watch_state.time.time", return_value=300.0):
            self.store.update_progress(folder / "e2.mp4", 20.0, 1000.0)
        with mock.patch("anidm.watch_state.time.time", return_value=200.0):
            self.store.update_progress(folder / "e3.mp4", 30.0, 1000.0)
        with mock.patch("anidm.watch_state.time.time", return_value=500.0):
            self.store.update_progress(other / "e1.mp4", 40.0, 1000.0)

        latest = self.store.latest_in(folder)
        self.assertIsNotNone(latest)
        self.assertEqual(latest.path, normalize_path(folder / "e2.mp4"))
        self.assertEqual(latest.updated_at, 300.0)
        self.assertEqual(self.store.latest_in(other).path, normalize_path(other / "e1.mp4"))

        reloaded = WatchStore(self.state_path)
        self.assertEqual(reloaded.latest_in(folder).path, normalize_path(folder / "e2.mp4"))

    def test_corrupt_json_is_ignored_and_overwritten(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text("{not valid json", encoding="utf-8")

        store = WatchStore(self.state_path)
        media = self.root / "ep.mp4"
        self.assertIsNone(store.get(media))
        self.assertFalse(store.is_watched(media))
        self.assertEqual(store.resume_position(media), 0.0)
        self.assertEqual(store.watched_count_in(self.root), 0)
        self.assertIsNone(store.latest_in(self.root))

        store.update_progress(media, 12.0, 100.0)
        reloaded = WatchStore(self.state_path)
        self.assertEqual(reloaded.get(media).position_sec, 12.0)
        json.loads(self.state_path.read_text(encoding="utf-8"))

    def test_non_dict_and_malformed_entries_are_ignored(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text("[]", encoding="utf-8")
        self.assertIsNone(WatchStore(self.state_path).get(self.root / "ep.mp4"))

        self.state_path.write_text(
            json.dumps(
                {
                    "bad-number": {
                        "path": "bad-number",
                        "position_sec": "oops",
                        "duration_sec": 10,
                    },
                    "bad-value": "not-a-dict",
                    str(self.root / "good.mp4"): {
                        "path": str(self.root / "good.mp4"),
                        "position_sec": 42,
                        "duration_sec": 100,
                        "watched": False,
                        "updated_at": 5,
                    },
                }
            ),
            encoding="utf-8",
        )
        store = WatchStore(self.state_path)
        self.assertIsNone(store.get("bad-number"))
        self.assertEqual(store.get(self.root / "good.mp4").position_sec, 42.0)

    def test_atomic_save_leaves_no_temp_files(self):
        media = self.root / "ep.mp4"
        self.store.update_progress(media, 10.0, 100.0)
        self.store.set_watched(media, True)

        files = list(self.state_path.parent.iterdir())
        self.assertEqual(files, [self.state_path])
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertTrue(data[normalize_path(media)]["watched"])

    def test_concurrent_updates_are_serialized(self):
        errors = []

        def worker(index):
            try:
                for step in range(10):
                    media = self.root / "Shows" / "Demo" / f"e{index}.mp4"
                    self.store.update_progress(media, float(step), 100.0)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(len(self.store._entries), 6)
        self.assertEqual(self.store.watched_count_in(self.root / "Shows"), 0)
        reloaded = WatchStore(self.state_path)
        self.assertEqual(len(reloaded._entries), 6)

    def test_custom_thresholds_and_configure_take_effect(self):
        store = WatchStore(
            self.state_path, watched_threshold=0.5, resume_min_seconds=10.0
        )
        self.assertEqual(store.watched_threshold, 0.5)
        self.assertEqual(store.resume_min_seconds, 10.0)

        media = self.root / "ep.mp4"
        entry = store.update_progress(media, 500.0, 1000.0)
        self.assertTrue(entry.watched)
        self.assertEqual(store.resume_position(media), 0.0)

        media2 = self.root / "ep2.mp4"
        store.update_progress(media2, 6.0, 1000.0)
        self.assertEqual(store.resume_position(media2), 0.0)

        store.configure(watched_threshold=0.9, resume_min_seconds=5.0)
        self.assertEqual(store.watched_threshold, 0.9)
        self.assertEqual(store.resume_min_seconds, 5.0)
        self.assertEqual(store.resume_position(media2), 6.0)

        entry3 = store.update_progress(self.root / "ep3.mp4", 800.0, 1000.0)
        self.assertFalse(entry3.watched)
        entry4 = store.update_progress(self.root / "ep4.mp4", 900.0, 1000.0)
        self.assertTrue(entry4.watched)

        # configure with only one field leaves the other unchanged.
        store.configure(resume_min_seconds=20.0)
        self.assertEqual(store.watched_threshold, 0.9)
        self.assertEqual(store.resume_min_seconds, 20.0)
        store.configure(watched_threshold=0.6)
        self.assertEqual(store.watched_threshold, 0.6)
        self.assertEqual(store.resume_min_seconds, 20.0)
        store.configure(watched_threshold=0.9, resume_min_seconds=5.0)
        self.assertEqual(store.resume_position(media2), 6.0)

    def test_all_entries_sorted_newest_first(self):
        self.assertEqual(self.store.all_entries(), [])
        with mock.patch("anidm.watch_state.time.time", return_value=100.0):
            self.store.update_progress(self.root / "a.mp4", 10.0, 100.0)
        with mock.patch("anidm.watch_state.time.time", return_value=300.0):
            self.store.update_progress(self.root / "b.mp4", 20.0, 100.0)
        with mock.patch("anidm.watch_state.time.time", return_value=200.0):
            self.store.update_progress(self.root / "c.mp4", 30.0, 100.0)

        entries = self.store.all_entries()
        self.assertEqual(
            [entry.path for entry in entries],
            [
                normalize_path(self.root / "b.mp4"),
                normalize_path(self.root / "c.mp4"),
                normalize_path(self.root / "a.mp4"),
            ],
        )
        # Returned entries are copies of the internal state.
        entries[0].watched = True
        self.assertFalse(self.store.is_watched(self.root / "b.mp4"))

    def test_remove_persists_and_reports_presence(self):
        media = self.root / "ep.mp4"
        self.assertFalse(self.store.remove(media))

        self.store.update_progress(media, 12.0, 100.0)
        self.assertTrue(self.store.remove(media))
        self.assertFalse(self.store.remove(media))
        self.assertIsNone(self.store.get(media))
        self.assertIsNone(WatchStore(self.state_path).get(media))

        self.store.update_progress(media, 12.0, 100.0)
        self.assertTrue(self.store.remove(str(self.root / "sub" / ".." / "ep.mp4")))

    def test_remove_folder_respects_boundaries_and_persists(self):
        show = self.root / "Shows" / "Alpha"
        other_prefix = self.root / "Shows" / "Alpha2"
        movie = self.root / "Movies" / "Film.mp4"
        self.store.update_progress(show / "e1.mp4", 10.0, 100.0)
        self.store.update_progress(show / "nested" / "e2.mp4", 20.0, 100.0)
        self.store.update_progress(other_prefix / "e3.mp4", 30.0, 100.0)
        self.store.update_progress(movie, 40.0, 100.0)

        self.assertEqual(self.store.remove_folder(show), 2)
        self.assertEqual(self.store.remove_folder(show), 0)
        self.assertIsNone(self.store.get(show / "e1.mp4"))
        self.assertIsNone(self.store.get(show / "nested" / "e2.mp4"))
        self.assertIsNotNone(self.store.get(other_prefix / "e3.mp4"))
        self.assertIsNotNone(self.store.get(movie))

        reloaded = WatchStore(self.state_path)
        self.assertIsNone(reloaded.get(show / "e1.mp4"))
        self.assertIsNotNone(reloaded.get(other_prefix / "e3.mp4"))
        self.assertIsNotNone(reloaded.get(movie))

    def test_clear_all_removes_everything_and_persists(self):
        self.store.update_progress(self.root / "e1.mp4", 10.0, 100.0)
        self.store.update_progress(self.root / "e2.mp4", 20.0, 100.0)
        self.assertEqual(len(self.store.all_entries()), 2)

        self.assertIsNone(self.store.clear_all())
        self.assertEqual(self.store.all_entries(), [])
        self.assertEqual(self.store.watched_count_in(self.root), 0)
        self.assertEqual(WatchStore(self.state_path).all_entries(), [])
        self.assertEqual(
            json.loads(self.state_path.read_text(encoding="utf-8")), {}
        )

    def test_record_stream_creates_and_persists_metadata(self):
        key = stream_key(21, 3)
        with mock.patch("anidm.watch_state.time.time", return_value=100.0):
            entry = self.store.record_stream(
                key,
                title="One Piece",
                episode_number="3",
                anilist_id=21,
                total_episodes=1000,
                cover_url="https://cdn.example/cover.jpg",
                banner_url="https://cdn.example/banner.jpg",
                position_sec=120.0,
                duration_sec=1440.0,
            )

        self.assertEqual(entry.path, key)
        self.assertEqual(entry.title, "One Piece")
        self.assertEqual(entry.episode_number, "3")
        self.assertEqual(entry.anilist_id, 21)
        self.assertEqual(entry.total_episodes, 1000)
        self.assertEqual(entry.cover_url, "https://cdn.example/cover.jpg")
        self.assertEqual(entry.banner_url, "https://cdn.example/banner.jpg")
        self.assertEqual(entry.position_sec, 120.0)
        self.assertEqual(entry.duration_sec, 1440.0)
        self.assertFalse(entry.watched)
        self.assertEqual(entry.updated_at, 100.0)
        self.assertAlmostEqual(entry.progress, 120.0 / 1440.0)

        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIn(key, data)
        self.assertEqual(data[key]["title"], "One Piece")
        self.assertEqual(data[key]["anilist_id"], 21)
        self.assertEqual(data[key]["total_episodes"], 1000)
        self.assertEqual(data[key]["cover_url"], "https://cdn.example/cover.jpg")
        self.assertEqual(data[key]["banner_url"], "https://cdn.example/banner.jpg")

        reloaded = WatchStore(self.state_path).get(key)
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded, entry)

    def test_record_stream_updates_position_and_auto_marks_watched(self):
        key = stream_key(42, 1)
        self.store.record_stream(key, title="Show", anilist_id=42)
        self.assertEqual(self.store.get(key).position_sec, 0.0)

        with mock.patch("anidm.watch_state.time.time", return_value=200.0):
            entry = self.store.record_stream(
                key, position_sec=90.0, duration_sec=100.0
            )
        self.assertTrue(entry.watched)
        self.assertEqual(entry.position_sec, 90.0)
        self.assertEqual(entry.duration_sec, 100.0)
        # Omitted metadata is preserved on update.
        self.assertEqual(entry.title, "Show")
        self.assertEqual(entry.anilist_id, 42)
        self.assertEqual(entry.updated_at, 200.0)
        self.assertTrue(self.store.is_watched(key))
        self.assertEqual(self.store.resume_position(key), 0.0)

        with mock.patch("anidm.watch_state.time.time", return_value=300.0):
            updated = self.store.record_stream(
                key,
                title="New Title",
                total_episodes=24,
                cover_url="https://cdn.example/new.jpg",
                position_sec=10.0,
            )
        self.assertTrue(updated.watched)
        self.assertEqual(updated.title, "New Title")
        self.assertEqual(updated.total_episodes, 24)
        self.assertEqual(updated.cover_url, "https://cdn.example/new.jpg")
        self.assertEqual(updated.duration_sec, 100.0)
        self.assertEqual(updated.updated_at, 300.0)

    def test_stream_metadata_preserved_across_progress_watch_and_reload(self):
        key = stream_key(7, 12, fallback_slug="fallback")
        self.store.record_stream(
            key,
            title="Stream Title",
            episode_number="12",
            anilist_id=7,
            total_episodes=13,
            cover_url="https://cdn.example/c.jpg",
            banner_url="https://cdn.example/b.jpg",
        )

        expected = {
            "title": "Stream Title",
            "episode_number": "12",
            "anilist_id": 7,
            "total_episodes": 13,
            "cover_url": "https://cdn.example/c.jpg",
            "banner_url": "https://cdn.example/b.jpg",
        }

        progressed = self.store.update_progress(key, 50.0, 100.0)
        for field, value in expected.items():
            self.assertEqual(getattr(progressed, field), value)

        unwatched = self.store.set_watched(key, False)
        for field, value in expected.items():
            self.assertEqual(getattr(unwatched, field), value)

        watched = self.store.set_watched(key, True)
        for field, value in expected.items():
            self.assertEqual(getattr(watched, field), value)

        reloaded = WatchStore(self.state_path).get(key)
        self.assertIsNotNone(reloaded)
        for field, value in expected.items():
            self.assertEqual(getattr(reloaded, field), value)
        self.assertEqual(reloaded.path, key)
        self.assertTrue(reloaded.watched)

    def test_stream_entries_filters_and_sorts_newest_first(self):
        self.assertEqual(self.store.stream_entries(), [])
        with mock.patch("anidm.watch_state.time.time", return_value=50.0):
            self.store.update_progress(self.root / "local.mp4", 10.0, 100.0)
        with mock.patch("anidm.watch_state.time.time", return_value=100.0):
            self.store.record_stream(stream_key(1, 1), title="Older")
        with mock.patch("anidm.watch_state.time.time", return_value=300.0):
            self.store.record_stream(stream_key(2, 1), title="Newer")
        with mock.patch("anidm.watch_state.time.time", return_value=200.0):
            self.store.record_stream(
                stream_key(None, 2, fallback_slug="slug"), title="Middle"
            )

        streams = self.store.stream_entries()
        self.assertEqual(
            [entry.title for entry in streams], ["Newer", "Middle", "Older"]
        )
        self.assertTrue(all(is_stream_key(entry.path) for entry in streams))

        streams[0].title = "Mutated"
        self.assertEqual(self.store.get(stream_key(2, 1)).title, "Newer")

        reloaded = self.store.stream_entries()
        self.assertEqual(
            [entry.title for entry in WatchStore(self.state_path).stream_entries()],
            [entry.title for entry in reloaded],
        )

    def test_old_entries_load_with_default_stream_metadata(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        media = self.root / "legacy.mp4"
        self.state_path.write_text(
            json.dumps(
                {
                    normalize_path(media): {
                        "path": normalize_path(media),
                        "position_sec": 12,
                        "duration_sec": 100,
                        "watched": False,
                        "updated_at": 5,
                    }
                }
            ),
            encoding="utf-8",
        )
        entry = WatchStore(self.state_path).get(media)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.title, "")
        self.assertEqual(entry.episode_number, "")
        self.assertIsNone(entry.anilist_id)
        self.assertIsNone(entry.total_episodes)
        self.assertIsNone(entry.cover_url)
        self.assertIsNone(entry.banner_url)


if __name__ == "__main__":
    unittest.main()
