import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from anidm.metadata.anilist import (
    ALLOWED_RELATIONS,
    RELATIONS_MAX_AGE,
    RELATIONS_QUERY,
    AniListClient,
    AnimeInfo,
    RelationItem,
)


class FakeResponse:
    def __init__(self, data):
        self._data = data
        self.raise_for_status_called = False

    def raise_for_status(self):
        self.raise_for_status_called = True

    def json(self):
        return self._data


def make_node(
    node_id,
    title_romaji="Romaji",
    title_english=None,
    year=2020,
    node_type="ANIME",
    season="WINTER",
    episodes=12,
    score=80,
    genres=None,
    cover_large="https://example.com/large.jpg",
    cover_xl="https://example.com/xl.jpg",
    fmt="TV",
    description="desc",
):
    return {
        "id": node_id,
        "type": node_type,
        "title": {"romaji": title_romaji, "english": title_english},
        "startDate": {"year": year},
        "season": season,
        "episodes": episodes,
        "averageScore": score,
        "genres": genres if genres is not None else ["Action"],
        "coverImage": {"large": cover_large, "extraLarge": cover_xl},
        "format": fmt,
        "description": description,
    }


def make_edges(*pairs):
    return [
        {"relationType": relation_type, "node": node}
        for relation_type, node in pairs
    ]


def relations_payload(edges):
    return {
        "data": {
            "Media": {
                "relations": {
                    "edges": edges,
                }
            }
        }
    }


class AniListRelationsTests(unittest.TestCase):
    def setUp(self):
        self.client = AniListClient()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_dir = Path(self.tmp.name) / "relations"

    def test_none_or_zero_id_returns_empty_without_network(self):
        with mock.patch("anidm.metadata.anilist.requests.post") as post:
            self.assertEqual(self.client.get_relations(None, self.cache_dir), [])
            self.assertEqual(self.client.get_relations(0, self.cache_dir), [])
            post.assert_not_called()
        self.assertFalse(self.cache_dir.exists())

    def test_filters_non_anime_and_disallowed_relations(self):
        edges = make_edges(
            ("PREQUEL", make_node(1, "Prequel")),
            ("SEQUEL", make_node(2, "Sequel")),
            ("PARENT", make_node(3, "Parent")),
            ("SIDE_STORY", make_node(4, "Side Story")),
            ("ALTERNATIVE", make_node(5, "Alternative")),
            ("SPIN_OFF", make_node(6, "Spin Off")),
            ("PREQUEL", make_node(7, "Manga Prequel", node_type="MANGA")),
        )

        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(relations_payload(edges)),
        ):
            result = self.client.get_relations(100, self.cache_dir)

        self.assertEqual(
            [(item.relation_type, item.info.anilist_id) for item in result],
            [
                ("PREQUEL", 1),
                ("SEQUEL", 2),
                ("PARENT", 3),
                ("SIDE_STORY", 4),
            ],
        )

    def test_sorts_by_relation_order_year_then_title(self):
        edges = make_edges(
            ("SIDE_STORY", make_node(1, "Side")),
            ("SEQUEL", make_node(2, "Sequel Z", year=2021)),
            ("SEQUEL", make_node(3, "Sequel A", year=2021)),
            ("SEQUEL", make_node(4, "Sequel Old", year=2019)),
            ("SEQUEL", make_node(5, "Sequel Unknown", year=None)),
            ("PREQUEL", make_node(6, "Prequel Late", year=2018)),
            ("PREQUEL", make_node(7, "Prequel Early", year=2010)),
            ("PARENT", make_node(8, "Parent")),
        )

        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(relations_payload(edges)),
        ):
            result = self.client.get_relations(200, self.cache_dir)

        self.assertEqual(
            [(item.relation_type, item.info.anilist_id) for item in result],
            [
                ("PREQUEL", 7),
                ("PREQUEL", 6),
                ("SEQUEL", 4),
                ("SEQUEL", 3),
                ("SEQUEL", 2),
                ("SEQUEL", 5),
                ("PARENT", 8),
                ("SIDE_STORY", 1),
            ],
        )

    def test_fields_are_mapped_into_anime_info(self):
        node = make_node(
            42,
            title_romaji="Romaji Title",
            title_english=None,
            year=2015,
            season="SPRING",
            episodes=24,
            score=91,
            genres=["Comedy", "Romance"],
            cover_large="https://example.com/l.jpg",
            cover_xl="https://example.com/xl.jpg",
            fmt="TV",
            description="A synopsis",
        )
        edges = make_edges(("SEQUEL", node))

        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(relations_payload(edges)),
        ):
            result = self.client.get_relations(42, self.cache_dir)

        self.assertEqual(len(result), 1)
        item = result[0]
        self.assertIsInstance(item, RelationItem)
        self.assertEqual(item.relation_type, "SEQUEL")
        info = item.info
        self.assertIsInstance(info, AnimeInfo)
        self.assertEqual(info.anilist_id, 42)
        self.assertEqual(info.title, "Romaji Title")
        self.assertEqual(info.romaji, "Romaji Title")
        self.assertIsNone(info.english)
        self.assertEqual(info.year, 2015)
        self.assertEqual(info.season, "SPRING")
        self.assertEqual(info.episodes, 24)
        self.assertEqual(info.score, 91)
        self.assertEqual(info.genres, ["Comedy", "Romance"])
        self.assertEqual(info.cover_url, "https://example.com/l.jpg")
        self.assertEqual(info.cover_url_large, "https://example.com/xl.jpg")
        self.assertEqual(info.format, "TV")
        self.assertEqual(info.description, "A synopsis")

    def test_request_shape_and_query(self):
        edges = make_edges(("PREQUEL", make_node(9, "Pre")))

        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(relations_payload(edges)),
        ) as post:
            self.client.get_relations(777, self.cache_dir)

        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://graphql.anilist.co")
        self.assertEqual(kwargs["json"]["query"], RELATIONS_QUERY)
        self.assertEqual(kwargs["json"]["variables"], {"id": 777})
        self.assertEqual(kwargs["impersonate"], "chrome")
        self.assertEqual(kwargs["timeout"], 15)

    def test_cache_hit_skips_network(self):
        edges = make_edges(
            ("PREQUEL", make_node(10, "First")),
            ("SEQUEL", make_node(11, "Second")),
        )
        response = FakeResponse(relations_payload(edges))

        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=response,
        ) as post:
            first = self.client.get_relations(300, self.cache_dir)
            second = self.client.get_relations(300, self.cache_dir)

        self.assertEqual(post.call_count, 1)
        self.assertEqual(len(first), 2)
        self.assertEqual(first, second)
        self.assertTrue((self.cache_dir / "300.json").exists())

    def test_empty_result_is_cached_and_skips_network(self):
        response = FakeResponse(relations_payload([]))

        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=response,
        ) as post:
            first = self.client.get_relations(301, self.cache_dir)
            second = self.client.get_relations(301, self.cache_dir)

        self.assertEqual(first, [])
        self.assertEqual(second, [])
        self.assertEqual(post.call_count, 1)

    def test_expired_cache_refetches(self):
        self.cache_dir.mkdir(parents=True)
        cache_path = self.cache_dir / "400.json"
        old_saved = time.time() - RELATIONS_MAX_AGE - 5
        cache_path.write_text(json.dumps({
            "saved": old_saved,
            "items": [{
                "relation_type": "PREQUEL",
                "info": {
                    "anilist_id": 1,
                    "title": "Stale",
                    "romaji": "Stale",
                    "english": None,
                    "year": 2000,
                    "season": None,
                    "episodes": None,
                    "score": None,
                    "genres": [],
                    "cover_url": None,
                    "cover_url_large": None,
                    "format": None,
                    "description": None,
                },
            }],
        }))
        edges = make_edges(("SEQUEL", make_node(20, "Fresh", year=2024)))
        response = FakeResponse(relations_payload(edges))

        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=response,
        ) as post:
            result = self.client.get_relations(400, self.cache_dir)

        self.assertEqual(post.call_count, 1)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].relation_type, "SEQUEL")
        self.assertEqual(result[0].info.anilist_id, 20)
        saved_data = json.loads(cache_path.read_text())
        self.assertEqual(saved_data["items"][0]["info"]["anilist_id"], 20)
        self.assertGreater(saved_data["saved"], old_saved)

    def test_corrupt_json_cache_recovers(self):
        self.cache_dir.mkdir(parents=True)
        cache_path = self.cache_dir / "500.json"
        cache_path.write_text("{not valid json")
        edges = make_edges(("PREQUEL", make_node(30, "Recovered")))
        response = FakeResponse(relations_payload(edges))

        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=response,
        ) as post:
            result = self.client.get_relations(500, self.cache_dir)

        self.assertEqual(post.call_count, 1)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].info.anilist_id, 30)
        self.assertEqual(
            json.loads(cache_path.read_text())["items"][0]["info"]["anilist_id"],
            30,
        )

    def test_malformed_cache_entry_recovers(self):
        self.cache_dir.mkdir(parents=True)
        cache_path = self.cache_dir / "501.json"
        cache_path.write_text(json.dumps({
            "saved": time.time(),
            "items": [{"relation_type": "PREQUEL"}],
        }))
        edges = make_edges(("SEQUEL", make_node(31, "Recovered")))
        response = FakeResponse(relations_payload(edges))

        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=response,
        ) as post:
            result = self.client.get_relations(501, self.cache_dir)

        self.assertEqual(post.call_count, 1)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].info.anilist_id, 31)

    def test_cache_save_leaves_no_temp_files(self):
        edges = make_edges(("PREQUEL", make_node(40, "One")))
        response = FakeResponse(relations_payload(edges))

        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=response,
        ):
            self.client.get_relations(600, self.cache_dir)

        files = sorted(p.name for p in self.cache_dir.iterdir())
        self.assertEqual(files, ["600.json"])

    def test_allowed_relations_constant(self):
        self.assertEqual(
            ALLOWED_RELATIONS,
            ("PREQUEL", "SEQUEL", "PARENT", "SIDE_STORY"),
        )


if __name__ == "__main__":
    unittest.main()
