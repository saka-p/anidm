import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from anidm.jellyfin_sync import (
    JellyfinClient,
    _parse_iso_ts,
    seconds_to_ticks,
    ticks_to_seconds,
)
from anidm.watch_state import WatchEntry, WatchStore


class FakeResponse:
    def __init__(self, status_code=200, data=None):
        self.status_code = status_code
        self._data = data

    def json(self):
        return self._data


class TicksTests(unittest.TestCase):
    def test_ticks_to_seconds(self):
        self.assertEqual(ticks_to_seconds(0), 0.0)
        self.assertEqual(ticks_to_seconds(10_000_000), 1.0)
        self.assertEqual(ticks_to_seconds(12_345_000_000), 1234.5)
        self.assertEqual(ticks_to_seconds(None), 0.0)

    def test_seconds_to_ticks(self):
        self.assertEqual(seconds_to_ticks(0), 0)
        self.assertEqual(seconds_to_ticks(1.5), 15_000_000)
        self.assertEqual(seconds_to_ticks(42.25), 422_500_000)
        self.assertEqual(seconds_to_ticks(None), 0)

    def test_round_trip(self):
        self.assertEqual(ticks_to_seconds(seconds_to_ticks(123.456)), 123.456)

    def test_parse_iso_ts(self):
        self.assertEqual(_parse_iso_ts("1970-01-01T00:00:01Z"), 1.0)
        self.assertEqual(_parse_iso_ts("1970-01-01T00:00:01.0000000Z"), 1.0)
        self.assertEqual(_parse_iso_ts("2024-01-01T00:00:00Z"), 1704067200.0)
        self.assertEqual(_parse_iso_ts(""), 0.0)
        self.assertEqual(_parse_iso_ts(None), 0.0)
        self.assertEqual(_parse_iso_ts("not-a-date"), 0.0)


class TestConnectionTests(unittest.TestCase):
    def test_ok_and_normalizes_url(self):
        client = JellyfinClient("http://jellyfin:8096/", "secret", user_id="u1")

        def fake_get(url, **kwargs):
            if url.endswith("/System/Info"):
                return FakeResponse(200, {"ServerName": "Home"})
            if url.endswith("/Users"):
                return FakeResponse(
                    200,
                    [
                        {"Id": "u1", "Name": "Alice"},
                        {"Id": "u2", "Name": "Bob"},
                    ],
                )
            raise AssertionError(url)

        with patch("anidm.jellyfin_sync.requests.get", side_effect=fake_get) as get:
            ok, name, users = client.test_connection()

        self.assertTrue(ok)
        self.assertEqual(name, "Home")
        self.assertEqual(users, [("u1", "Alice"), ("u2", "Bob")])
        self.assertEqual(client.server_url, "http://jellyfin:8096")
        first_call = get.call_args_list[0]
        self.assertEqual(first_call.args[0], "http://jellyfin:8096/System/Info")
        self.assertEqual(
            first_call.kwargs["headers"],
            {"X-Emby-Token": "secret", "Accept": "application/json"},
        )

    def test_auth_error(self):
        client = JellyfinClient("http://host", "bad")
        with patch(
            "anidm.jellyfin_sync.requests.get",
            return_value=FakeResponse(401, {}),
        ):
            ok, message, users = client.test_connection()
        self.assertFalse(ok)
        self.assertIn("401", message)
        self.assertEqual(users, [])

    def test_users_request_error(self):
        client = JellyfinClient("http://host", "key")

        def fake_get(url, **kwargs):
            if url.endswith("/System/Info"):
                return FakeResponse(200, {"ServerName": "Home"})
            return FakeResponse(500, {})

        with patch("anidm.jellyfin_sync.requests.get", side_effect=fake_get):
            ok, message, users = client.test_connection()
        self.assertFalse(ok)
        self.assertIn("500", message)
        self.assertEqual(users, [])

    def test_missing_config_no_requests(self):
        with patch("anidm.jellyfin_sync.requests.get") as get:
            ok, message, users = JellyfinClient("", "key").test_connection()
            self.assertFalse(ok)
            self.assertTrue(message)
            self.assertEqual(users, [])
            ok2, message2, users2 = JellyfinClient("http://host", "").test_connection()
            self.assertFalse(ok2)
            self.assertTrue(message2)
            self.assertEqual(users2, [])
        get.assert_not_called()

    def test_exception_returns_error(self):
        client = JellyfinClient("http://host", "key")
        with patch(
            "anidm.jellyfin_sync.requests.get",
            side_effect=RuntimeError("offline"),
        ):
            ok, message, users = client.test_connection()
        self.assertFalse(ok)
        self.assertIn("offline", message)
        self.assertEqual(users, [])


class PullWatchStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.library = self.base / "library"
        self.show_dir = self.library / "Shows" / "Show"
        self.show_dir.mkdir(parents=True)
        self.episode = self.show_dir / "E01.mp4"
        self.episode.write_bytes(b"")
        self.outside = self.base / "other" / "E99.mp4"
        self.outside.parent.mkdir(parents=True)
        self.outside.write_bytes(b"")
        self.store = WatchStore(path=self.base / "watch_state.json")
        self.client = JellyfinClient("http://host", "key", user_id="u1")

    def _item(self, path, item_id, played=False, pos_ticks=0,
              runtime_ticks=0, last_played=None):
        user_data = {
            "Played": played,
            "PlaybackPositionTicks": pos_ticks,
        }
        if last_played is not None:
            user_data["LastPlayedDate"] = last_played
        return {
            "Id": item_id,
            "Path": str(path),
            "RunTimeTicks": runtime_ticks,
            "UserData": user_data,
        }

    def test_pull_matches_library_skips_outside_and_caches_ids(self):
        items = [
            self._item(
                self.episode, "ep1", played=False,
                pos_ticks=seconds_to_ticks(120),
                runtime_ticks=seconds_to_ticks(1400),
                last_played="2024-01-01T00:00:00Z",
            ),
            self._item(
                self.outside, "ep99", played=True,
                pos_ticks=seconds_to_ticks(600),
                runtime_ticks=seconds_to_ticks(1400),
                last_played="2024-01-01T00:00:00Z",
            ),
        ]
        with patch(
            "anidm.jellyfin_sync.requests.get",
            return_value=FakeResponse(200, {"Items": items}),
        ) as get:
            count = self.client.pull_watch_state(self.store, self.library)

        self.assertEqual(count, 1)
        self.assertIsNotNone(self.store.get(self.episode))
        self.assertAlmostEqual(self.store.get(self.episode).position_sec, 120.0)
        self.assertAlmostEqual(self.store.get(self.episode).duration_sec, 1400.0)
        self.assertIsNone(self.store.get(self.outside))
        self.assertEqual(
            self.client._path_to_item_id[str(self.episode.resolve())], "ep1"
        )
        call = get.call_args
        self.assertEqual(call.args[0], "http://host/Users/u1/Items")
        self.assertEqual(
            call.kwargs["params"],
            {
                "Recursive": "true",
                "IncludeItemTypes": "Episode,Movie",
                "Fields": "Path,UserData,RunTimeTicks",
            },
        )

    def test_pull_resolves_user_id_when_empty(self):
        client = JellyfinClient("http://host", "key")
        items = [
            self._item(
                self.episode, "ep1", played=False,
                pos_ticks=seconds_to_ticks(30),
                runtime_ticks=seconds_to_ticks(1000),
            )
        ]

        def fake_get(url, **kwargs):
            if url.endswith("/Users"):
                return FakeResponse(200, [{"Id": "resolved-user", "Name": "A"}])
            if url.endswith("/Users/resolved-user/Items"):
                return FakeResponse(200, {"Items": items})
            raise AssertionError(url)

        with patch("anidm.jellyfin_sync.requests.get", side_effect=fake_get):
            count = client.pull_watch_state(self.store, self.library)
        self.assertEqual(count, 1)
        self.assertEqual(client.user_id, "resolved-user")

    def test_pull_skips_older_and_unchanged_local(self):
        local = self.store.update_progress(
            self.episode, 50.0, 1400.0
        )
        # Make local updated_at far newer than Jellyfin timestamp.
        import dataclasses
        local = dataclasses.replace(local, updated_at=2_000_000_000.0)
        # Write through store internals to preserve the newer timestamp.
        with self.store._lock:
            self.store._entries[local.path] = local
        items = [
            self._item(
                self.episode, "ep1", played=False,
                pos_ticks=seconds_to_ticks(500),
                runtime_ticks=seconds_to_ticks(1400),
                last_played="2024-01-01T00:00:00Z",
            )
        ]
        with patch(
            "anidm.jellyfin_sync.requests.get",
            return_value=FakeResponse(200, {"Items": items}),
        ):
            count = self.client.pull_watch_state(self.store, self.library)
        self.assertEqual(count, 0)
        self.assertAlmostEqual(self.store.get(self.episode).position_sec, 50.0)

    def test_pull_updates_when_remote_newer(self):
        self.store.update_progress(self.episode, 50.0, 1400.0)
        # Default local updated_at is current time; use remote far in future.
        items = [
            self._item(
                self.episode, "ep1", played=False,
                pos_ticks=seconds_to_ticks(500),
                runtime_ticks=seconds_to_ticks(1400),
                last_played="2099-01-01T00:00:00Z",
            )
        ]
        with patch(
            "anidm.jellyfin_sync.requests.get",
            return_value=FakeResponse(200, {"Items": items}),
        ):
            count = self.client.pull_watch_state(self.store, self.library)
        self.assertEqual(count, 1)
        self.assertAlmostEqual(self.store.get(self.episode).position_sec, 500.0)

    def test_pull_marks_played_when_local_not_watched(self):
        self.store.update_progress(self.episode, 100.0, 1400.0)
        items = [
            self._item(
                self.episode, "ep1", played=True,
                pos_ticks=seconds_to_ticks(1400),
                runtime_ticks=seconds_to_ticks(1400),
                last_played="2020-01-01T00:00:00Z",
            )
        ]
        with patch(
            "anidm.jellyfin_sync.requests.get",
            return_value=FakeResponse(200, {"Items": items}),
        ):
            count = self.client.pull_watch_state(self.store, self.library)
        self.assertEqual(count, 1)
        self.assertTrue(self.store.get(self.episode).watched)

    def test_pull_returns_zero_on_error_or_missing_config(self):
        with patch(
            "anidm.jellyfin_sync.requests.get",
            return_value=FakeResponse(500, {}),
        ):
            self.assertEqual(
                self.client.pull_watch_state(self.store, self.library), 0
            )
        with patch("anidm.jellyfin_sync.requests.get") as get:
            self.assertEqual(
                JellyfinClient("", "").pull_watch_state(self.store, self.library), 0
            )
            get.assert_not_called()


class PushEntryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ep.mp4"
        self.path.write_bytes(b"")
        self.resolved = str(self.path.resolve())
        self.client = JellyfinClient("http://host/", "key", user_id="u1")
        self.client._path_to_item_id[self.resolved] = "item42"

    def test_push_watched(self):
        entry = WatchEntry(path=self.resolved, watched=True)
        with patch(
            "anidm.jellyfin_sync.requests.post",
            return_value=FakeResponse(204),
        ) as post:
            self.assertTrue(self.client.push_entry(entry))
        call = post.call_args
        self.assertEqual(
            call.args[0], "http://host/Users/u1/PlayedItems/item42"
        )
        self.assertEqual(
            call.kwargs["headers"],
            {"X-Emby-Token": "key", "Accept": "application/json"},
        )

    def test_push_in_progress(self):
        entry = WatchEntry(path=self.resolved, watched=False, position_sec=42.5)
        with patch(
            "anidm.jellyfin_sync.requests.post",
            return_value=FakeResponse(200),
        ) as post:
            self.assertTrue(self.client.push_entry(entry))
        call = post.call_args
        self.assertEqual(
            call.args[0], "http://host/Users/u1/Items/item42/UserData"
        )
        self.assertEqual(
            call.kwargs["json"],
            {"Played": False, "PlaybackPositionTicks": 425_000_000},
        )

    def test_push_ignores_stream_keys(self):
        entry = WatchEntry(path="stream://1/3", watched=True)
        with patch("anidm.jellyfin_sync.requests.post") as post:
            self.assertFalse(self.client.push_entry(entry))
        post.assert_not_called()

    def test_push_refreshes_map_once_when_missing(self):
        self.client._path_to_item_id.clear()
        items = [{"Id": "item99", "Path": self.resolved}]
        entry = WatchEntry(path=self.resolved, watched=True)
        with patch(
            "anidm.jellyfin_sync.requests.get",
            return_value=FakeResponse(200, {"Items": items}),
        ) as get, patch(
            "anidm.jellyfin_sync.requests.post",
            return_value=FakeResponse(204),
        ) as post:
            self.assertTrue(self.client.push_entry(entry))
        get.assert_called_once()
        self.assertIn("item99", post.call_args.args[0])

    def test_push_returns_false_on_http_error_and_exception(self):
        entry = WatchEntry(path=self.resolved, watched=True)
        with patch(
            "anidm.jellyfin_sync.requests.post",
            return_value=FakeResponse(500),
        ):
            self.assertFalse(self.client.push_entry(entry))
        with patch(
            "anidm.jellyfin_sync.requests.post",
            side_effect=RuntimeError("boom"),
        ):
            self.assertFalse(self.client.push_entry(entry))

    def test_push_missing_item_returns_false(self):
        self.client._path_to_item_id.clear()
        entry = WatchEntry(path=self.resolved, watched=True)
        with patch(
            "anidm.jellyfin_sync.requests.get",
            return_value=FakeResponse(200, {"Items": []}),
        ), patch("anidm.jellyfin_sync.requests.post") as post:
            self.assertFalse(self.client.push_entry(entry))
        post.assert_not_called()


class LibraryScanTests(unittest.TestCase):
    def test_trigger_library_scan_success(self):
        client = JellyfinClient("http://host/", "key")
        with patch(
            "anidm.jellyfin_sync.requests.post",
            return_value=FakeResponse(204),
        ) as post:
            self.assertTrue(client.trigger_library_scan())
        self.assertEqual(post.call_args.args[0], "http://host/Library/Refresh")

    def test_trigger_library_scan_failure_and_exception(self):
        client = JellyfinClient("http://host", "key")
        with patch(
            "anidm.jellyfin_sync.requests.post",
            return_value=FakeResponse(500),
        ):
            self.assertFalse(client.trigger_library_scan())
        with patch(
            "anidm.jellyfin_sync.requests.post",
            side_effect=RuntimeError("down"),
        ):
            self.assertFalse(client.trigger_library_scan())


if __name__ == "__main__":
    unittest.main()
