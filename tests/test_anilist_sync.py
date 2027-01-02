import tempfile
import unittest
from pathlib import Path
from unittest import mock

from anidm.anilist_sync import AniListSyncClient, API_URL
from anidm.bookmarks import BookmarkStore
from anidm.metadata.anilist import AnimeInfo


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


def _viewer_payload(user_id=42, name="alice"):
    return {"data": {"Viewer": {"id": user_id, "name": name}}}


def _planning_payload(media_list):
    entries = [{"media": media} for media in media_list]
    return {
        "data": {
            "MediaListCollection": {
                "lists": [{"name": "Planning", "entries": entries}]
            }
        }
    }


def _media(anilist_id, title="Test Show"):
    return {
        "id": anilist_id,
        "title": {"romaji": title, "english": title},
        "startDate": {"year": 2024},
        "season": "SPRING",
        "episodes": 12,
        "averageScore": 80,
        "genres": ["Action"],
        "coverImage": {
            "large": "https://example.com/large.jpg",
            "extraLarge": "https://example.com/xl.jpg",
        },
        "bannerImage": "https://example.com/banner.jpg",
        "format": "TV",
        "description": "desc",
    }


class TestAniListSyncClientConnection(unittest.TestCase):
    def test_test_connection_success_saves_user(self):
        client = AniListSyncClient("secret-token")
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            return_value=_FakeResponse(_viewer_payload(77, "bob")),
        ) as post:
            ok, name, user_id = client.test_connection()

        self.assertEqual((ok, name, user_id), (True, "bob", 77))
        self.assertEqual(client.user_id, 77)
        self.assertEqual(client.username, "bob")
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], API_URL)
        self.assertEqual(
            kwargs["headers"]["Authorization"], "Bearer secret-token"
        )
        self.assertEqual(kwargs["headers"]["Content-Type"], "application/json")
        self.assertEqual(kwargs["headers"]["Accept"], "application/json")
        self.assertIn("Viewer", kwargs["json"]["query"])

    def test_test_connection_empty_token_does_not_post(self):
        client = AniListSyncClient("")
        with mock.patch(
            "anidm.anilist_sync.requests.post"
        ) as post:
            ok, msg, user_id = client.test_connection()
        self.assertFalse(ok)
        self.assertTrue(msg)
        self.assertEqual(user_id, 0)
        post.assert_not_called()

    def test_test_connection_401_returns_failure(self):
        client = AniListSyncClient("bad-token")
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            return_value=_FakeResponse({"errors": [{"message": "Unauthorized"}]}, 401),
        ):
            ok, msg, user_id = client.test_connection()
        self.assertFalse(ok)
        self.assertIn("401", msg)
        self.assertEqual(user_id, 0)

    def test_test_connection_graphql_error_returns_failure(self):
        client = AniListSyncClient("token")
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            return_value=_FakeResponse(
                {"errors": [{"message": "Invalid token"}]}, 200
            ),
        ):
            ok, msg, user_id = client.test_connection()
        self.assertFalse(ok)
        self.assertIn("Invalid token", msg)
        self.assertEqual(user_id, 0)

    def test_test_connection_exception_returns_failure(self):
        client = AniListSyncClient("token")
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            side_effect=RuntimeError("network down"),
        ):
            ok, msg, user_id = client.test_connection()
        self.assertFalse(ok)
        self.assertIn("network down", msg)
        self.assertEqual(user_id, 0)


class TestAniListSyncClientMutations(unittest.TestCase):
    def test_push_progress_current(self):
        client = AniListSyncClient("token")
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            return_value=_FakeResponse({"data": {"SaveMediaListEntry": {"id": 1}}}),
        ) as post:
            result = client.push_progress(123, 5, total_episodes=12)
        self.assertTrue(result)
        variables = post.call_args.kwargs["json"]["variables"]
        self.assertEqual(variables["mediaId"], 123)
        self.assertEqual(variables["progress"], 5)
        self.assertEqual(variables["status"], "CURRENT")

    def test_push_progress_completed_at_total(self):
        client = AniListSyncClient("token")
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            return_value=_FakeResponse({"data": {"SaveMediaListEntry": {"id": 1}}}),
        ) as post:
            result = client.push_progress(123, 12.0, total_episodes=12)
        self.assertTrue(result)
        variables = post.call_args.kwargs["json"]["variables"]
        self.assertEqual(variables["progress"], 12)
        self.assertEqual(variables["status"], "COMPLETED")

    def test_push_progress_completed_without_total_is_current(self):
        client = AniListSyncClient("token")
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            return_value=_FakeResponse({"data": {}}),
        ) as post:
            self.assertTrue(client.push_progress(5, 3))
        self.assertEqual(
            post.call_args.kwargs["json"]["variables"]["status"], "CURRENT"
        )

    def test_push_progress_invalid_inputs_do_not_post(self):
        client = AniListSyncClient("token")
        invalid_calls = [
            (0, 1),
            (-1, 1),
            ("bad", 1),
            (123, 0),
            (123, -2),
            (123, "nope"),
            (True, 1),
        ]
        with mock.patch(
            "anidm.anilist_sync.requests.post"
        ) as post:
            for aid, ep in invalid_calls:
                self.assertFalse(client.push_progress(aid, ep))
            empty = AniListSyncClient("")
            self.assertFalse(empty.push_progress(123, 1))
        post.assert_not_called()

    def test_push_progress_errors_return_false(self):
        client = AniListSyncClient("token")
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            return_value=_FakeResponse({"errors": [{"message": "nope"}]}),
        ):
            self.assertFalse(client.push_progress(123, 1))
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            return_value=_FakeResponse({}, 500),
        ):
            self.assertFalse(client.push_progress(123, 1))
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            side_effect=RuntimeError("boom"),
        ):
            self.assertFalse(client.push_progress(123, 1))

    def test_push_planning(self):
        client = AniListSyncClient("token")
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            return_value=_FakeResponse({"data": {"SaveMediaListEntry": {}}}),
        ) as post:
            self.assertTrue(client.push_planning(55))
        variables = post.call_args.kwargs["json"]["variables"]
        self.assertEqual(variables, {"mediaId": 55, "status": "PLANNING"})

    def test_push_planning_failures_never_raise(self):
        client = AniListSyncClient("token")
        with mock.patch("anidm.anilist_sync.requests.post") as post:
            self.assertFalse(client.push_planning(0))
            self.assertFalse(AniListSyncClient("").push_planning(5))
            post.assert_not_called()
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            side_effect=RuntimeError("boom"),
        ):
            self.assertFalse(client.push_planning(5))


class TestAniListSyncBookmarks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = BookmarkStore(path=Path(self.tmp.name) / "bookmarks.json")

    def _local_info(self, aid, title):
        return AnimeInfo(
            anilist_id=aid,
            title=title,
            romaji=title,
            english=title,
            year=2024,
            season="SPRING",
            episodes=12,
            score=80,
            genres=["Action"],
            cover_url="https://example.com/large.jpg",
            cover_url_large="https://example.com/xl.jpg",
            format="TV",
            description="desc",
        )

    def test_sync_bookmarks_bidirectional_pull_and_push(self):
        self.store.add(self._local_info(200, "Local Push"))
        self.store.add(self._local_info(400, "Local Push Two"))

        calls = []

        def fake_post(url, json=None, headers=None, timeout=None, **kwargs):
            query = json["query"]
            calls.append((query, json.get("variables", {})))
            if "Viewer" in query:
                return _FakeResponse(_viewer_payload(99, "alice"))
            if "MediaListCollection" in query:
                return _FakeResponse(
                    _planning_payload(
                        [
                            _media(100, "Remote Pull"),
                            _media(300, "Remote Pull Two"),
                        ]
                    )
                )
            if "SaveMediaListEntry" in query:
                return _FakeResponse(
                    {"data": {"SaveMediaListEntry": {"id": 1}}}
                )
            raise AssertionError(f"unexpected query: {query}")

        client = AniListSyncClient("token")
        with mock.patch(
            "anidm.anilist_sync.requests.post", side_effect=fake_post
        ):
            pulled, pushed = client.sync_bookmarks(self.store)

        self.assertEqual(pulled, 2)
        self.assertEqual(pushed, 2)
        self.assertEqual(client.user_id, 99)
        self.assertEqual(self.store.ids(), {100, 200, 300, 400})
        pulled_info = next(
            item for item in self.store.all_items() if item.anilist_id == 100
        )
        self.assertEqual(pulled_info.title, "Remote Pull")
        self.assertEqual(pulled_info.cover_url, "https://example.com/large.jpg")
        self.assertEqual(pulled_info.banner_url, "https://example.com/banner.jpg")

        planning_calls = [
            variables
            for query, variables in calls
            if "MediaListCollection" in query
        ]
        self.assertEqual(planning_calls, [{"userId": 99}])
        pushed_ids = sorted(
            variables["mediaId"]
            for query, variables in calls
            if "SaveMediaListEntry" in query
        )
        self.assertEqual(pushed_ids, [200, 400])

    def test_sync_bookmarks_uses_existing_user_id(self):
        self.store.add(self._local_info(10, "Only Local"))
        calls = []

        def fake_post(url, json=None, headers=None, timeout=None, **kwargs):
            query = json["query"]
            calls.append((query, json.get("variables", {})))
            if "MediaListCollection" in query:
                return _FakeResponse(_planning_payload([_media(10, "Only Local")]))
            if "SaveMediaListEntry" in query:
                return _FakeResponse({"data": {"SaveMediaListEntry": {}}})
            raise AssertionError(f"unexpected query: {query}")

        client = AniListSyncClient("token", user_id=7, username="alice")
        with mock.patch(
            "anidm.anilist_sync.requests.post", side_effect=fake_post
        ):
            pulled, pushed = client.sync_bookmarks(self.store)

        self.assertEqual((pulled, pushed), (0, 0))
        self.assertFalse(any("Viewer" in query for query, _ in calls))
        self.assertFalse(any("SaveMediaListEntry" in q for q, _ in calls))

    def test_sync_bookmarks_failure_returns_zeros(self):
        client = AniListSyncClient("token", user_id=5)
        with mock.patch(
            "anidm.anilist_sync.requests.post",
            return_value=_FakeResponse({"errors": [{"message": "denied"}]}),
        ):
            self.assertEqual(client.sync_bookmarks(self.store), (0, 0))
        self.assertEqual(
            AniListSyncClient("").sync_bookmarks(self.store), (0, 0)
        )


if __name__ == "__main__":
    unittest.main()
