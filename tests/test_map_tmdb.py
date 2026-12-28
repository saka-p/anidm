import unittest

import map_tmdb


class TestMapTmdb(unittest.TestCase):
    def test_title_season_parsing(self):
        self.assertEqual(
            map_tmdb._title_season("Re:ZERO Season 2 Part 2", "Re:ZERO"),
            (2, False),
        )
        self.assertEqual(
            map_tmdb._title_season("Show 3rd Season", "Show"),
            (3, False),
        )
        self.assertEqual(
            map_tmdb._title_season("Show IV", "Show"),
            (4, False),
        )
        self.assertEqual(
            map_tmdb._title_season("Show Part 2", "Show"),
            (None, True),
        )
        self.assertEqual(
            map_tmdb._title_season("Show 2nd Cour", "Show"),
            (None, True),
        )
        self.assertEqual(
            map_tmdb._title_season("Show", "Show"),
            (None, False),
        )

    def test_assign_unique_seasons_and_ep_base(self):
        data = {
            "s1": {
                "title": "Re:ZERO",
                "base_title": "Re:ZERO",
                "tmdb_id": 65942,
                "season": 1,
                "year": 2016,
                "episodes": 25,
            },
            "s2p1": {
                "title": "Re:ZERO Season 2",
                "base_title": "Re:ZERO",
                "tmdb_id": 65942,
                "season": 2,
                "year": 2020,
                "episodes": 13,
            },
            "s2p2": {
                "title": "Re:ZERO Season 2 Part 2",
                "base_title": "Re:ZERO",
                "tmdb_id": 65942,
                "season": 3,
                "year": 2021,
                "episodes": 12,
            },
            "s3": {
                "title": "Re:ZERO Season 3",
                "base_title": "Re:ZERO",
                "tmdb_id": 65942,
                "season": 4,
                "year": 2024,
                "episodes": 16,
            },
            "ova": {
                "title": "Re:ZERO Memory Snow",
                "base_title": "Re:ZERO",
                "tmdb_id": 65942,
                "season": 0,
                "year": 2018,
                "episodes": 1,
            },
        }
        map_tmdb.assign_unique_seasons(data)
        map_tmdb.assign_ep_base(data)

        self.assertEqual(data["s1"]["season"], 1)
        self.assertEqual(data["s2p1"]["season"], 2)
        self.assertEqual(data["s2p2"]["season"], 2)
        self.assertEqual(data["s3"]["season"], 3)
        self.assertEqual(data["ova"]["season"], 0)

        self.assertNotIn("ep_base", data["s2p1"])
        self.assertEqual(data["s2p2"]["ep_base"], 14)
        self.assertNotIn("ep_base", data["s3"])


if __name__ == "__main__":
    unittest.main()
