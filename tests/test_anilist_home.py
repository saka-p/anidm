import datetime
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from anidm.metadata.anilist import (
    AIRING_CACHE_MAX_AGE,
    AIRING_CACHE_PATH,
    AIRING_QUERY,
    BROWSE_FORMATS,
    BROWSE_GENRES,
    BROWSE_QUERY,
    BROWSE_SORTS,
    EXTRA_HOME_FEEDS,
    HOME_CACHE_MAX_AGE,
    HOME_CACHE_PATH,
    HOME_EXTRA_CACHE_PATH,
    HOME_EXTRA_QUERY,
    HOME_QUERY,
    HOME_RECS_CACHE_PATH,
    RECOMMENDATIONS_QUERY,
    AiringStatus,
    AniListClient,
    AnimeInfo,
    current_anime_season,
    next_anime_season,
)


class FakeResponse:
    def __init__(self, data):
        self._data = data
        self.raise_for_status_called = False

    def raise_for_status(self):
        self.raise_for_status_called = True

    def json(self):
        return self._data


def make_media(
    media_id,
    romaji="Romaji",
    english=None,
    year=2024,
    season="SPRING",
    episodes=12,
    score=80,
    genres=None,
    cover_large="https://example.com/large.jpg",
    cover_xl="https://example.com/xl.jpg",
    fmt="TV",
    description="desc",
):
    return {
        "id": media_id,
        "title": {"romaji": romaji, "english": english},
        "startDate": {"year": year},
        "season": season,
        "episodes": episodes,
        "averageScore": score,
        "genres": genres if genres is not None else ["Action"],
        "coverImage": {"large": cover_large, "extraLarge": cover_xl},
        "format": fmt,
        "description": description,
    }


def home_payload(seasonal, trending, popular):
    return {
        "data": {
            "seasonal": {"media": seasonal},
            "trending": {"media": trending},
            "popular": {"media": popular},
        }
    }


def recs_payload(seeds):
    return {
        "data": {
            "Page": {
                "media": [
                    {
                        "id": seed_id,
                        "recommendations": {"nodes": nodes},
                    }
                    for seed_id, nodes in seeds
                ]
            }
        }
    }


class CurrentAnimeSeasonTests(unittest.TestCase):
    def test_all_quarters(self):
        cases = [
            (datetime.date(2026, 1, 1), ("WINTER", 2026)),
            (datetime.date(2026, 3, 31), ("WINTER", 2026)),
            (datetime.date(2025, 4, 1), ("SPRING", 2025)),
            (datetime.date(2025, 6, 30), ("SPRING", 2025)),
            (datetime.date(2024, 7, 1), ("SUMMER", 2024)),
            (datetime.date(2024, 9, 30), ("SUMMER", 2024)),
            (datetime.date(2023, 10, 1), ("FALL", 2023)),
            (datetime.date(2023, 12, 31), ("FALL", 2023)),
        ]
        for dt, expected in cases:
            with self.subTest(dt=dt):
                self.assertEqual(current_anime_season(dt), expected)

    def test_constants(self):
        self.assertEqual(
            HOME_CACHE_PATH,
            Path.home() / ".cache" / "ani-dm" / "home.json",
        )
        self.assertEqual(
            HOME_RECS_CACHE_PATH,
            Path.home() / ".cache" / "ani-dm" / "home_recs.json",
        )
        self.assertEqual(HOME_CACHE_MAX_AGE, 6 * 3600)


class GetHomeFeedsTests(unittest.TestCase):
    def setUp(self):
        self.client = AniListClient()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_path = Path(self.tmp.name) / "home.json"

    def _make_payload(self):
        return home_payload(
            [make_media(1, "Seasonal One", "Seasonal One EN", year=2026)],
            [make_media(2, "Trending Two", None, score=88)],
            [make_media(3, "Popular Three", "Popular Three EN", score=95)],
        )

    def test_parses_all_feeds_and_saved_cache(self):
        with mock.patch(
            "anidm.metadata.anilist.current_anime_season",
            return_value=("SPRING", 2026),
        ), mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._make_payload()),
        ) as post:
            feeds = self.client.get_home_feeds(cache_path=self.cache_path)

        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://graphql.anilist.co")
        self.assertEqual(kwargs["json"]["query"], HOME_QUERY)
        self.assertEqual(
            kwargs["json"]["variables"],
            {"season": "SPRING", "seasonYear": 2026},
        )
        self.assertEqual(kwargs["impersonate"], "chrome")
        self.assertEqual(kwargs["timeout"], 15)

        self.assertEqual(set(feeds.keys()), {"seasonal", "trending", "popular"})
        self.assertEqual([m.anilist_id for m in feeds["seasonal"]], [1])
        self.assertEqual([m.anilist_id for m in feeds["trending"]], [2])
        self.assertEqual([m.anilist_id for m in feeds["popular"]], [3])
        info = feeds["seasonal"][0]
        self.assertIsInstance(info, AnimeInfo)
        self.assertEqual(info.title, "Seasonal One EN")
        self.assertEqual(info.romaji, "Seasonal One")
        self.assertEqual(info.english, "Seasonal One EN")
        self.assertEqual(info.year, 2026)
        self.assertEqual(info.season, "SPRING")
        self.assertEqual(info.score, 80)
        self.assertEqual(info.genres, ["Action"])
        self.assertEqual(info.cover_url, "https://example.com/large.jpg")
        self.assertEqual(info.cover_url_large, "https://example.com/xl.jpg")
        self.assertEqual(info.format, "TV")
        self.assertEqual(info.description, "desc")

        saved = json.loads(self.cache_path.read_text())
        self.assertEqual(saved["season"], "SPRING")
        self.assertEqual(saved["year"], 2026)
        self.assertEqual(len(saved["feeds"]["popular"]), 1)

    def test_cache_hit_skips_network(self):
        response = FakeResponse(self._make_payload())
        with mock.patch(
            "anidm.metadata.anilist.current_anime_season",
            return_value=("SPRING", 2026),
        ), mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=response,
        ) as post:
            first = self.client.get_home_feeds(cache_path=self.cache_path)
            second = self.client.get_home_feeds(cache_path=self.cache_path)

        self.assertEqual(post.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(
            sorted(p.name for p in self.cache_path.parent.iterdir()),
            ["home.json"],
        )

    def test_force_refresh_bypasses_cache(self):
        responses = [
            FakeResponse(home_payload(
                [make_media(1, "Old Seasonal")],
                [make_media(2, "Old Trending")],
                [make_media(3, "Old Popular")],
            )),
            FakeResponse(home_payload(
                [make_media(4, "New Seasonal")],
                [make_media(5, "New Trending")],
                [make_media(6, "New Popular")],
            )),
        ]
        with mock.patch(
            "anidm.metadata.anilist.current_anime_season",
            return_value=("SPRING", 2026),
        ), mock.patch(
            "anidm.metadata.anilist.requests.post",
            side_effect=responses,
        ) as post:
            first = self.client.get_home_feeds(cache_path=self.cache_path)
            second = self.client.get_home_feeds(
                cache_path=self.cache_path,
                force_refresh=True,
            )

        self.assertEqual(post.call_count, 2)
        self.assertEqual(first["seasonal"][0].anilist_id, 1)
        self.assertEqual(second["seasonal"][0].anilist_id, 4)

    def test_season_rollover_invalidates_cache(self):
        spring = FakeResponse(home_payload(
            [make_media(1, "Spring")], [], []
        ))
        summer = FakeResponse(home_payload(
            [make_media(2, "Summer")], [], []
        ))
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            side_effect=[spring, summer],
        ) as post:
            with mock.patch(
                "anidm.metadata.anilist.current_anime_season",
                return_value=("SPRING", 2026),
            ):
                first = self.client.get_home_feeds(cache_path=self.cache_path)
            with mock.patch(
                "anidm.metadata.anilist.current_anime_season",
                return_value=("SUMMER", 2026),
            ):
                second = self.client.get_home_feeds(cache_path=self.cache_path)
                third = self.client.get_home_feeds(cache_path=self.cache_path)

        self.assertEqual(post.call_count, 2)
        self.assertEqual(first["seasonal"][0].anilist_id, 1)
        self.assertEqual(second["seasonal"][0].anilist_id, 2)
        self.assertEqual(third, second)
        saved = json.loads(self.cache_path.read_text())
        self.assertEqual(saved["season"], "SUMMER")
        self.assertEqual(post.call_args_list[1][1]["json"]["variables"], {
            "season": "SUMMER",
            "seasonYear": 2026,
        })

    def test_expired_cache_refetches(self):
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps({
            "saved": time.time() - HOME_CACHE_MAX_AGE - 10,
            "season": "SPRING",
            "year": 2026,
            "feeds": {"seasonal": [], "trending": [], "popular": []},
        }))
        with mock.patch(
            "anidm.metadata.anilist.current_anime_season",
            return_value=("SPRING", 2026),
        ), mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._make_payload()),
        ) as post:
            feeds = self.client.get_home_feeds(cache_path=self.cache_path)

        self.assertEqual(post.call_count, 1)
        self.assertEqual(feeds["seasonal"][0].anilist_id, 1)

    def test_corrupt_cache_recovers(self):
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text("{broken")
        with mock.patch(
            "anidm.metadata.anilist.current_anime_season",
            return_value=("SPRING", 2026),
        ), mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._make_payload()),
        ) as post:
            feeds = self.client.get_home_feeds(cache_path=self.cache_path)

        self.assertEqual(post.call_count, 1)
        self.assertEqual(feeds["popular"][0].anilist_id, 3)


class GetRecommendationsForTests(unittest.TestCase):
    def setUp(self):
        self.client = AniListClient()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_path = Path(self.tmp.name) / "home_recs.json"

    def _node(self, media_id, rating, score=75):
        return {
            "rating": rating,
            "mediaRecommendation": None if media_id is None else make_media(
                media_id,
                f"Rec {media_id}",
                score=score,
            ),
        }

    def _payload(self):
        return recs_payload([
            (10, [
                self._node(100, 80, score=80),
                self._node(101, 50, score=90),
                self._node(200, 90, score=60),
                self._node(10, 99, score=99),
                self._node(999, 99, score=99),
                self._node(None, 99, score=99),
            ]),
            (20, [
                self._node(100, 70, score=80),
                self._node(101, 60, score=90),
                self._node(102, None, score=99),
                self._node(103, 30, score=88),
            ]),
            (30, [
                self._node(104, 20, score=70),
            ]),
            (40, [
                self._node(105, 20, score=95),
            ]),
        ])

    def test_empty_or_invalid_seeds_return_empty_without_network(self):
        with mock.patch("anidm.metadata.anilist.requests.post") as post:
            self.assertEqual(
                self.client.get_recommendations_for(
                    [], cache_path=self.cache_path
                ),
                [],
            )
            self.assertEqual(
                self.client.get_recommendations_for(
                    [None, "bad", 0, -1], cache_path=self.cache_path
                ),
                [],
            )
            post.assert_not_called()
        self.assertFalse(self.cache_path.exists())

    def test_cleans_seeds_dedupes_excludes_and_ranks(self):
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._payload()),
        ) as post:
            result = self.client.get_recommendations_for(
                [10, "20", 10, None, "bad", 30, 40, 50, 60, 70],
                exclude_ids=[999],
                cache_path=self.cache_path,
            )

        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://graphql.anilist.co")
        self.assertEqual(kwargs["json"]["query"], RECOMMENDATIONS_QUERY)
        self.assertEqual(
            kwargs["json"]["variables"],
            {"ids": [10, 20, 30, 40, 50, 60]},
        )
        self.assertEqual(kwargs["impersonate"], "chrome")
        self.assertEqual(kwargs["timeout"], 15)

        ids = [info.anilist_id for info in result]
        self.assertEqual(ids, [100, 101, 200, 103, 105, 104, 102])
        self.assertTrue(all(isinstance(info, AnimeInfo) for info in result))
        self.assertEqual(result[0].title, "Rec 100")
        self.assertNotIn(10, ids)
        self.assertNotIn(999, ids)

    def test_limit_slices_and_caches_atomically(self):
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._payload()),
        ):
            result = self.client.get_recommendations_for(
                [10, 20, 30, 40],
                limit=3,
                cache_path=self.cache_path,
            )

        self.assertEqual(
            [info.anilist_id for info in result],
            [100, 101, 999],
        )
        self.assertEqual(
            sorted(p.name for p in self.cache_path.parent.iterdir()),
            ["home_recs.json"],
        )
        saved = json.loads(self.cache_path.read_text())
        self.assertEqual(saved["seed_ids"], [10, 20, 30, 40])
        self.assertEqual(
            [entry["anilist_id"] for entry in saved["items"]],
            [100, 101, 999],
        )

    def test_cache_hit_matches_sorted_seed_ids(self):
        response = FakeResponse(self._payload())
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=response,
        ) as post:
            first = self.client.get_recommendations_for(
                [10, 20], cache_path=self.cache_path
            )
            second = self.client.get_recommendations_for(
                [20, 10, 10], cache_path=self.cache_path
            )

        self.assertEqual(post.call_count, 1)
        self.assertEqual(first, second)

    def test_seed_change_invalidates_cache(self):
        first_payload = recs_payload([
            (10, [self._node(100, 50)]),
        ])
        second_payload = recs_payload([
            (10, [self._node(100, 50)]),
            (21, [self._node(201, 80)]),
        ])
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            side_effect=[
                FakeResponse(first_payload),
                FakeResponse(second_payload),
            ],
        ) as post:
            first = self.client.get_recommendations_for(
                [10, 20], cache_path=self.cache_path
            )
            second = self.client.get_recommendations_for(
                [10, 21], cache_path=self.cache_path
            )

        self.assertEqual(post.call_count, 2)
        self.assertEqual([i.anilist_id for i in first], [100])
        self.assertEqual([i.anilist_id for i in second], [201, 100])
        self.assertEqual(
            post.call_args_list[1][1]["json"]["variables"],
            {"ids": [10, 21]},
        )
        saved = json.loads(self.cache_path.read_text())
        self.assertEqual(saved["seed_ids"], [10, 21])

    def test_force_refresh_bypasses_cache(self):
        payload = recs_payload([
            (10, [self._node(100, 50)]),
        ])
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(payload),
        ) as post:
            self.client.get_recommendations_for(
                [10], cache_path=self.cache_path
            )
            self.client.get_recommendations_for(
                [10],
                cache_path=self.cache_path,
                force_refresh=True,
            )

        self.assertEqual(post.call_count, 2)

    def test_expired_recs_cache_refetches(self):
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps({
            "saved": time.time() - HOME_CACHE_MAX_AGE - 10,
            "seed_ids": [10],
            "items": [],
        }))
        payload = recs_payload([
            (10, [self._node(100, 50)]),
        ])
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(payload),
        ) as post:
            result = self.client.get_recommendations_for(
                [10], cache_path=self.cache_path
            )

        self.assertEqual(post.call_count, 1)
        self.assertEqual([i.anilist_id for i in result], [100])

    def test_corrupt_recs_cache_recovers(self):
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text("not json")
        payload = recs_payload([
            (10, [self._node(100, 50)]),
        ])
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(payload),
        ) as post:
            result = self.client.get_recommendations_for(
                [10], cache_path=self.cache_path
            )

        self.assertEqual(post.call_count, 1)
        self.assertEqual([i.anilist_id for i in result], [100])


class QueryShapeTests(unittest.TestCase):
    def test_home_query_contains_feeds_and_filters(self):
        for fragment in (
            "seasonal:",
            "trending:",
            "popular:",
            "POPULARITY_DESC",
            "TRENDING_DESC",
            "SCORE_DESC",
            "popularity_greater: 30000",
            "isAdult: false",
            "perPage: 16",
        ):
            self.assertIn(fragment, HOME_QUERY)

    def test_recommendations_query_shape(self):
        self.assertIn("media(id_in: $ids, type: ANIME)", RECOMMENDATIONS_QUERY)
        self.assertIn("perPage: 6", RECOMMENDATIONS_QUERY)
        self.assertIn("recommendations(perPage: 8, sort: RATING_DESC)", RECOMMENDATIONS_QUERY)
        self.assertIn("rating", RECOMMENDATIONS_QUERY)
        self.assertIn("mediaRecommendation", RECOMMENDATIONS_QUERY)


class ExtraHomeAndResolveTests(unittest.TestCase):
    def test_next_anime_season_rollover(self):
        self.assertEqual(next_anime_season(datetime.date(2026, 2, 1)), ("SPRING", 2026))
        self.assertEqual(next_anime_season(datetime.date(2026, 5, 1)), ("SUMMER", 2026))
        self.assertEqual(next_anime_season(datetime.date(2026, 8, 1)), ("FALL", 2026))
        self.assertEqual(next_anime_season(datetime.date(2026, 11, 1)), ("WINTER", 2027))

    def test_get_extra_home_feeds_and_cache(self):
        client = AniListClient()
        payload = {
            "data": {
                name: {"media": [make_media(idx + 1, romaji=f"Show {name}")]}
                for idx, name in enumerate(EXTRA_HOME_FEEDS)
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "extra.json"
            with mock.patch(
                "anidm.metadata.anilist.requests.post",
                return_value=FakeResponse(payload),
            ) as post:
                feeds = client.get_extra_home_feeds(cache_path=cache_path)
                self.assertEqual(set(feeds.keys()), set(EXTRA_HOME_FEEDS))
                self.assertEqual(post.call_count, 1)

                feeds2 = client.get_extra_home_feeds(cache_path=cache_path)
                self.assertEqual(post.call_count, 1)
                self.assertEqual(feeds2["movies"][0].title, "Show movies")

    def test_resolve_info_caches_hits_and_misses(self):
        client = AniListClient()
        sample = AnimeInfo(
            anilist_id=12345,
            title="Spirit Circle",
            romaji="Spirit Circle",
            english="Spirit Circle",
            year=2027,
            season="WINTER",
            episodes=12,
            score=84,
            genres=["Drama", "Sci-Fi"],
            cover_url="https://example.com/sc.jpg",
            cover_url_large="https://example.com/sc_xl.jpg",
            format="TV",
            description="desc",
            banner_url="https://example.com/sc_banner.jpg",
        )
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "titles.json"
            with mock.patch.object(client, "search", return_value=[sample]) as search:
                got = client.resolve_info("Spirit Circle", cache_path=cache_path)
                self.assertIsNotNone(got)
                self.assertEqual(got.anilist_id, 12345)
                self.assertEqual(search.call_count, 1)

                got2 = client.resolve_info("Spirit Circle", cache_path=cache_path)
                self.assertEqual(got2.anilist_id, 12345)
                self.assertEqual(search.call_count, 1)

            with mock.patch.object(client, "search", return_value=[]) as search_miss:
                self.assertIsNone(client.resolve_info("Unknown Show XYZ", cache_path=cache_path))
                self.assertIsNone(client.resolve_info("Unknown Show XYZ", cache_path=cache_path))
                self.assertEqual(search_miss.call_count, 1)

    def test_get_episode_metadata_prefers_anizip_and_caches(self):
        client = AniListClient()
        anizip_payload = {
            "episodes": {
                "1": {
                    "title": {"en": "This Self-Proclaimed Goddess!"},
                    "image": "https://tvdb.example/s1e1.jpg",
                },
                "2": {
                    "title": {"en": "God`s Blessing!"},
                    "image": "https://tvdb.example/s1e2.jpg",
                },
                "S1": {
                    "title": {"en": "OVA Special"},
                    "image": "https://tvdb.example/ova.jpg",
                },
            }
        }

        class FakeGetResp:
            status_code = 200

            def json(self):
                return anizip_payload

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "ep_meta"
            # Pre-seed a stale v1 cache file (without version=2) to verify invalidation
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / "21202.json").write_text(
                json.dumps(
                    {
                        "saved": time.time(),
                        "episodes": {
                            "1": {"number": 1, "title": "Wrong Season 3 Title", "thumbnail": None}
                        },
                    }
                )
            )
            with mock.patch(
                "anidm.metadata.anilist.requests.get",
                return_value=FakeGetResp(),
            ) as get, mock.patch(
                "anidm.metadata.anilist.requests.post",
            ) as post:
                eps = client.get_episode_metadata(21202, cache_dir=cache_dir)
                self.assertEqual(sorted(eps.keys()), [1, 2])
                self.assertEqual(eps[1].title, "This Self-Proclaimed Goddess!")
                self.assertEqual(eps[1].thumbnail, "https://tvdb.example/s1e1.jpg")
                self.assertEqual(eps[2].title, "God's Blessing!")
                self.assertEqual(get.call_count, 1)
                self.assertEqual(post.call_count, 0)

                eps2 = client.get_episode_metadata(21202, cache_dir=cache_dir)
                self.assertEqual(eps2[1].title, "This Self-Proclaimed Goddess!")
                self.assertEqual(get.call_count, 1)

    def test_get_episode_metadata_anilist_fallback_and_wrong_season_guard(self):
        client = AniListClient()
        good_payload = {
            "data": {
                "Media": {
                    "episodes": 12,
                    "streamingEpisodes": [
                        {
                            "title": "Episode 1 - Sleepless Princess of the Castle",
                            "thumbnail": "https://img.example/ep1.jpg",
                        },
                        {
                            "title": "Episode 2 - Furious Fluff",
                            "thumbnail": "https://img.example/ep2.jpg",
                        },
                    ],
                }
            }
        }
        wrong_season_payload = {
            "data": {
                "Media": {
                    "episodes": 10,
                    "streamingEpisodes": [
                        {"title": "OVA Special", "thumbnail": "https://img.example/ova.jpg"},
                        {"title": "Episode 11 - Season 3 Finale", "thumbnail": "https://img.example/s3e11.jpg"},
                        {"title": "Episode 1 - Season 3 Opener", "thumbnail": "https://img.example/s3e1.jpg"},
                    ],
                }
            }
        }

        class EmptyGetResp:
            status_code = 404

            def json(self):
                return {}

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "ep_meta"
            with mock.patch(
                "anidm.metadata.anilist.requests.get",
                return_value=EmptyGetResp(),
            ), mock.patch(
                "anidm.metadata.anilist.requests.post",
                return_value=FakeResponse(good_payload),
            ) as post:
                eps = client.get_episode_metadata(111428, cache_dir=cache_dir)
                self.assertEqual(eps[1].title, "Sleepless Princess of the Castle")
                self.assertEqual(eps[1].thumbnail, "https://img.example/ep1.jpg")
                self.assertEqual(post.call_count, 1)

            with mock.patch(
                "anidm.metadata.anilist.requests.get",
                return_value=EmptyGetResp(),
            ), mock.patch(
                "anidm.metadata.anilist.requests.post",
                return_value=FakeResponse(wrong_season_payload),
            ):
                rejected = client.get_episode_metadata(21202, cache_dir=cache_dir)
                self.assertEqual(rejected, {})


class BrowseTests(unittest.TestCase):
    def setUp(self):
        self.client = AniListClient()

    def _payload(self, has_next=False):
        return {
            "data": {
                "Page": {
                    "pageInfo": {"hasNextPage": has_next},
                    "media": [
                        make_media(101, "Browse One", "Browse One EN"),
                        make_media(102, "Browse Two", None, fmt="MOVIE"),
                    ],
                }
            }
        }

    def test_browse_constants_and_query_shape(self):
        self.assertIn("Action", BROWSE_GENRES)
        self.assertEqual(BROWSE_FORMATS, ("TV", "MOVIE", "OVA", "ONA", "SPECIAL"))
        self.assertEqual(
            BROWSE_SORTS,
            ("POPULARITY_DESC", "SCORE_DESC", "TRENDING_DESC", "START_DATE_DESC"),
        )
        self.assertEqual(
            AIRING_CACHE_PATH,
            Path.home() / ".cache" / "ani-dm" / "airing_status.json",
        )
        self.assertEqual(AIRING_CACHE_MAX_AGE, 30 * 60)
        self.assertIn("pageInfo { hasNextPage }", BROWSE_QUERY)
        self.assertIn("$search: String", BROWSE_QUERY)
        self.assertIn("$genre: String", BROWSE_QUERY)
        self.assertIn("$season: MediaSeason", BROWSE_QUERY)
        self.assertIn("$seasonYear: Int", BROWSE_QUERY)
        self.assertIn("$format: MediaFormat", BROWSE_QUERY)
        self.assertIn("$sort: [MediaSort]", BROWSE_QUERY)
        self.assertIn("media(id_in: $ids, type: ANIME)", AIRING_QUERY)
        self.assertIn("perPage: 50", AIRING_QUERY)
        self.assertIn("nextAiringEpisode", AIRING_QUERY)

    def test_browse_sends_filters_and_parses_page_info(self):
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._payload(has_next=True)),
        ) as post:
            items, has_next = self.client.browse(
                search="  Frieren  ",
                genre="Fantasy",
                season="FALL",
                year=2023,
                fmt="TV",
                sort="SCORE_DESC",
                page=2,
                per_page=12,
            )

        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://graphql.anilist.co")
        self.assertEqual(kwargs["json"]["query"], BROWSE_QUERY)
        self.assertEqual(
            kwargs["json"]["variables"],
            {
                "page": 2,
                "perPage": 12,
                "search": "Frieren",
                "genre": "Fantasy",
                "season": "FALL",
                "seasonYear": 2023,
                "format": "TV",
                "sort": ["SCORE_DESC"],
            },
        )
        self.assertEqual(kwargs["impersonate"], "chrome")
        self.assertEqual(kwargs["timeout"], 15)
        self.assertTrue(has_next)
        self.assertEqual([i.anilist_id for i in items], [101, 102])
        self.assertTrue(all(isinstance(i, AnimeInfo) for i in items))
        self.assertEqual(items[0].title, "Browse One EN")
        self.assertEqual(items[1].format, "MOVIE")

    def test_browse_omits_none_and_empty_filters(self):
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._payload(has_next=False)),
        ) as post:
            items, has_next = self.client.browse(
                search="   ",
                genre=None,
                season="",
                year=None,
                fmt="  ",
            )

        variables = post.call_args[1]["json"]["variables"]
        self.assertEqual(
            variables,
            {
                "page": 1,
                "perPage": 24,
                "sort": ["POPULARITY_DESC"],
            },
        )
        for key in ("search", "genre", "season", "seasonYear", "format"):
            self.assertNotIn(key, variables)
        self.assertFalse(has_next)
        self.assertEqual([i.anilist_id for i in items], [101, 102])

    def test_browse_invalid_sort_falls_back_to_popularity(self):
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._payload()),
        ) as post:
            self.client.browse(sort="NOT_A_SORT")
        self.assertEqual(
            post.call_args[1]["json"]["variables"]["sort"],
            ["POPULARITY_DESC"],
        )

    def test_browse_returns_empty_when_no_media(self):
        payload = {"data": {"Page": {"pageInfo": {}, "media": []}}}
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(payload),
        ):
            items, has_next = self.client.browse()
        self.assertEqual(items, [])
        self.assertFalse(has_next)


class CheckAiringUpdatesTests(unittest.TestCase):
    def setUp(self):
        self.client = AniListClient()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_path = Path(self.tmp.name) / "airing_status.json"

    def _payload(self, media):
        return {"data": {"Page": {"media": media}}}

    def _releasing_payload(self):
        return self._payload([
            {
                "id": 1,
                "status": "RELEASING",
                "episodes": 12,
                "nextAiringEpisode": {"episode": 5, "airingAt": 1700000000},
            },
            {
                "id": 2,
                "status": "FINISHED",
                "episodes": 24,
                "nextAiringEpisode": None,
            },
            {
                "id": 3,
                "status": "NOT_YET_RELEASED",
                "episodes": 13,
                "nextAiringEpisode": {"episode": 1, "airingAt": 1700001000},
            },
        ])

    def test_empty_ids_skip_network_and_cache(self):
        with mock.patch("anidm.metadata.anilist.requests.post") as post:
            self.assertEqual(
                self.client.check_airing_updates(
                    [], cache_path=self.cache_path
                ),
                {},
            )
            self.assertEqual(
                self.client.check_airing_updates(
                    [None, "bad", 0, -5], cache_path=self.cache_path
                ),
                {},
            )
            post.assert_not_called()
        self.assertFalse(self.cache_path.exists())

    def test_releasing_and_finished_parsing(self):
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._releasing_payload()),
        ) as post:
            result = self.client.check_airing_updates(
                [3, 1, 2, 1], cache_path=self.cache_path
            )

        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://graphql.anilist.co")
        self.assertEqual(kwargs["json"]["query"], AIRING_QUERY)
        self.assertEqual(kwargs["json"]["variables"], {"ids": [1, 2, 3]})
        self.assertEqual(kwargs["impersonate"], "chrome")
        self.assertEqual(kwargs["timeout"], 15)

        self.assertEqual(set(result.keys()), {1, 2, 3})
        self.assertTrue(all(isinstance(v, AiringStatus) for v in result.values()))

        releasing = result[1]
        self.assertEqual(releasing.status, "RELEASING")
        self.assertEqual(releasing.total_episodes, 12)
        self.assertEqual(releasing.next_episode, 5)
        self.assertEqual(releasing.next_airing_at, 1700000000)
        self.assertEqual(releasing.aired_episodes, 4)

        finished = result[2]
        self.assertEqual(finished.status, "FINISHED")
        self.assertEqual(finished.total_episodes, 24)
        self.assertIsNone(finished.next_episode)
        self.assertIsNone(finished.next_airing_at)
        self.assertEqual(finished.aired_episodes, 24)

        upcoming = result[3]
        self.assertEqual(upcoming.next_episode, 1)
        self.assertEqual(upcoming.aired_episodes, 0)

    def test_unknown_aired_episodes_is_none(self):
        payload = self._payload([
            {
                "id": 9,
                "status": "NOT_YET_RELEASED",
                "episodes": 12,
                "nextAiringEpisode": None,
            },
        ])
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(payload),
        ):
            result = self.client.check_airing_updates(
                [9], cache_path=self.cache_path
            )
        self.assertIsNone(result[9].aired_episodes)
        self.assertIsNone(result[9].next_episode)

    def test_limits_to_50_sorted_ids(self):
        payload = self._payload([])
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(payload),
        ) as post:
            self.client.check_airing_updates(
                range(1, 61), cache_path=self.cache_path
            )
        self.assertEqual(
            post.call_args[1]["json"]["variables"]["ids"],
            list(range(1, 51)),
        )

    def test_cache_hit_skips_network(self):
        response = FakeResponse(self._releasing_payload())
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=response,
        ) as post:
            first = self.client.check_airing_updates(
                [1, 2, 3], cache_path=self.cache_path
            )
            second = self.client.check_airing_updates(
                [3, 2, 1, 2], cache_path=self.cache_path
            )

        self.assertEqual(post.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(
            sorted(p.name for p in self.cache_path.parent.iterdir()),
            ["airing_status.json"],
        )
        saved = json.loads(self.cache_path.read_text())
        self.assertEqual(saved["ids"], [1, 2, 3])
        self.assertEqual(saved["items"]["1"]["aired_episodes"], 4)

    def test_id_change_invalidates_cache(self):
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._releasing_payload()),
        ) as post:
            self.client.check_airing_updates([1, 2], cache_path=self.cache_path)
            self.client.check_airing_updates(
                [1, 3], cache_path=self.cache_path
            )

        self.assertEqual(post.call_count, 2)
        self.assertEqual(
            post.call_args_list[1][1]["json"]["variables"],
            {"ids": [1, 3]},
        )
        saved = json.loads(self.cache_path.read_text())
        self.assertEqual(saved["ids"], [1, 3])

    def test_force_refresh_bypasses_cache(self):
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._releasing_payload()),
        ) as post:
            self.client.check_airing_updates([1], cache_path=self.cache_path)
            self.client.check_airing_updates(
                [1], cache_path=self.cache_path, force_refresh=True
            )

        self.assertEqual(post.call_count, 2)

    def test_expired_and_corrupt_cache_refetches(self):
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps({
            "saved": time.time() - AIRING_CACHE_MAX_AGE - 10,
            "ids": [1],
            "items": {},
        }))
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._releasing_payload()),
        ) as post:
            result = self.client.check_airing_updates(
                [1], cache_path=self.cache_path
            )
        self.assertEqual(post.call_count, 1)
        self.assertEqual(result[1].aired_episodes, 4)

        self.cache_path.write_text("{broken")
        with mock.patch(
            "anidm.metadata.anilist.requests.post",
            return_value=FakeResponse(self._releasing_payload()),
        ) as post:
            result = self.client.check_airing_updates(
                [1], cache_path=self.cache_path
            )
        self.assertEqual(post.call_count, 1)
        self.assertEqual(result[1].status, "RELEASING")


if __name__ == "__main__":
    unittest.main()
