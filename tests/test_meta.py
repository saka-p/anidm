import unittest
from unittest import mock

from anidm import meta


class TestMeta(unittest.TestCase):
    def test_norm_preserves_question_mark(self):
        a = meta._norm("Kaguya-sama: Love is War")
        b = meta._norm("Kaguya-sama: Love is War?")
        self.assertNotEqual(a, b)
        self.assertEqual(a, "kaguyasamaloveiswar")
        self.assertEqual(b, "kaguyasamaloveiswar?")

    def test_get_by_title_and_tmdb_season(self):
        sample = {
            "sess-1": {
                "title": "Re:ZERO -Starting Life in Another World- Season 2",
                "tmdb_id": 65942,
                "season": 2,
                "base_title": "Re:ZERO -Starting Life in Another World-",
            },
            "sess-2": {
                "title": "Kaguya-sama: Love is War?",
                "tmdb_id": 83121,
                "season": 2,
            },
        }
        by_title = {meta._norm(v["title"]): v for v in sample.values()}
        with mock.patch.object(meta, "_load", return_value=(sample, by_title)):
            self.assertEqual(
                meta.get_by_title("Kaguya-sama: Love is War?")["tmdb_id"], 83121
            )
            self.assertEqual(meta.get_by_title("Kaguya-sama: Love is War"), {})
            self.assertEqual(
                meta.get_by_tmdb_season(65942, 2)["base_title"],
                "Re:ZERO -Starting Life in Another World-",
            )
            self.assertEqual(meta.get_by_tmdb_season(None, 2), {})
            self.assertEqual(meta.get_by_tmdb_season(65942, 99), {})

    def test_baked_metadata_loads(self):
        by_session, by_title = meta._load()
        self.assertGreater(len(by_session), 1000)
        self.assertGreater(len(by_title), 1000)


if __name__ == "__main__":
    unittest.main()
