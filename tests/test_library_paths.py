import unittest
from pathlib import Path
from unittest import mock

from anidm.backends.animepahe import AnimepaheBackend, _ep_tag, _safe, _season_for
from anidm.backends.base import Anime, Episode


class TestLibraryPaths(unittest.TestCase):
    def setUp(self):
        self.backend = AnimepaheBackend()

    def test_safe_sanitizes_filenames(self):
        self.assertEqual(_safe("Fate/stay night\\UBW."), "Fate-stay night-UBW")
        self.assertEqual(_safe("  \x00\x1f  "), "Untitled")

    def test_ep_tag_and_season_for(self):
        self.assertEqual(_ep_tag(1), "E01")
        self.assertEqual(_ep_tag("14"), "E14")
        self.assertEqual(_ep_tag("12.5"), "E12.5")
        self.assertEqual(_season_for("OVA"), 0)
        self.assertEqual(_season_for("Special"), 0)
        self.assertEqual(_season_for("TV"), 1)
        self.assertEqual(_season_for(None), 1)

    def test_movie_library_path(self):
        anime = Anime(slug="s1", title="Spirited Away", episodes=1, year=2001)
        ep = Episode(number=1, session="e1", duration="2:05:00", audio="jpn")
        fake_meta = {"type": "Movie", "year": 2001}
        with mock.patch("anidm.backends.animepahe.meta.get_by_title", return_value=fake_meta):
            path = self.backend.library_path(anime, ep, "/lib")
        self.assertEqual(
            path,
            Path("/lib/Movies/Spirited Away (2001)/Spirited Away (2001).mp4"),
        )

    def test_tmdb_grouped_show_with_ep_base_and_absolute_numbering(self):
        anime = Anime(
            slug="s2p2",
            title="Re:ZERO Season 2 Part 2",
            episodes=12,
            year=2021,
        )
        self.backend._entry_min[anime.title] = 39
        ep = Episode(number=39, session="e39", duration="29:00", audio="jpn")
        fake_meta = {
            "type": "TV",
            "tmdb_id": 65942,
            "season": 2,
            "base_title": "Re:ZERO",
            "ep_base": 14,
        }
        with mock.patch("anidm.backends.animepahe.meta.get_by_title", return_value=fake_meta):
            path = self.backend.library_path(anime, ep, "/lib")
        self.assertEqual(
            path,
            Path("/lib/Shows/Re:ZERO [tmdbid-65942]/Season 02/Re:ZERO S02E14.mp4"),
        )

    def test_fallback_show_without_tmdb(self):
        anime = Anime(slug="s3", title="Original OVA", episodes=2, year=2024)
        self.backend._entry_min[anime.title] = 1
        ep = Episode(number=2, session="e2", duration="24:00", audio="jpn")
        fake_meta = {"type": "OVA"}
        with mock.patch("anidm.backends.animepahe.meta.get_by_title", return_value=fake_meta):
            path = self.backend.library_path(anime, ep, "/lib")
        self.assertEqual(
            path,
            Path("/lib/Shows/Original OVA/Season 00/Original OVA S00E02.mp4"),
        )


if __name__ == "__main__":
    unittest.main()
