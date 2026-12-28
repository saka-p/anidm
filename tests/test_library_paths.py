import tempfile
import unittest
from pathlib import Path
from unittest import mock

from anidm import library
from anidm.backends.animepahe import AnimepaheBackend, _ep_tag, _safe, _season_for
from anidm.backends.base import Anime, Episode
from anidm.metadata.anilist import AnimeInfo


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
        with mock.patch("anidm.library.meta.get_by_title", return_value=fake_meta):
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
        with mock.patch("anidm.library.meta.get_by_title", return_value=fake_meta):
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
        with mock.patch("anidm.library.meta.get_by_title", return_value=fake_meta):
            path = self.backend.library_path(anime, ep, "/lib")
        self.assertEqual(
            path,
            Path("/lib/Shows/Original OVA/Season 00/Original OVA S00E02.mp4"),
        )

    def test_scan_library_and_readonly_sidecar_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            movie_dir = root / "Movies" / "Akira (1988)"
            movie_dir.mkdir(parents=True)
            (movie_dir / "Akira (1988).mp4").write_bytes(b"")

            season_dir = root / "Shows" / "Re:ZERO [tmdbid-65942]" / "Season 02"
            season_dir.mkdir(parents=True)
            (season_dir / "Re:ZERO S02E01.mp4").write_bytes(b"")
            (season_dir / "Re:ZERO S02E02.mp4").write_bytes(b"")

            sidecar_dir = root / "Shows" / "Frieren [tmdbid-209867]" / "Season 01"
            sidecar_dir.mkdir(parents=True)
            (sidecar_dir / "Frieren S01E01.mp4").write_bytes(b"")
            saved_info = AnimeInfo(
                anilist_id=154587,
                title="Frieren",
                romaji="Sousou no Frieren",
                english="Frieren",
                year=2023,
                season="FALL",
                episodes=28,
                score=91,
                genres=["Adventure"],
                cover_url="https://example.com/frieren.jpg",
                cover_url_large="https://example.com/frieren.jpg",
                format="TV",
                description="desc",
            )
            library.write_sidecar(sidecar_dir, saved_info)

            with (
                mock.patch("anidm.library.meta.get_by_title", return_value={"title": "Akira", "year": 1988}),
                mock.patch("anidm.library.meta.get_by_tmdb_season", return_value={"title": "Re:ZERO Season 2", "anilist_id": 108632}),
            ):
                results = library.scan_library(root)

            self.assertEqual(len(results), 3)
            by_path = {p: (name, count, info) for name, p, count, info in results}
            self.assertEqual(by_path[movie_dir][1], 1)
            self.assertEqual(by_path[movie_dir][2].title, "Akira")
            self.assertEqual(by_path[season_dir][1], 2)
            self.assertEqual(by_path[season_dir][2].title, "Re:ZERO Season 2")
            self.assertEqual(by_path[sidecar_dir][1], 1)
            self.assertEqual(by_path[sidecar_dir][2].anilist_id, 154587)

            # Fallback lookups must remain strictly read-only.
            self.assertFalse((movie_dir / library.SIDECAR_NAME).exists())
            self.assertFalse((season_dir / library.SIDECAR_NAME).exists())

    def test_flat_layout_paths_and_scan(self):
        anime = Anime(slug="f1", title="Frieren", episodes=28, year=2023)
        self.backend._entry_min[anime.title] = 1
        ep = Episode(number=3, session="e3", duration="24:00", audio="jpn")
        with mock.patch("anidm.library.meta.get_by_title", return_value={"type": "TV", "tmdb_id": 209867, "season": 1}):
            path = self.backend.library_path(anime, ep, "/lib", layout="flat")
        self.assertEqual(path, Path("/lib/Frieren/Frieren - E03.mp4"))

        movie = Anime(slug="m1", title="Akira", episodes=1, year=1988)
        with mock.patch("anidm.library.meta.get_by_title", return_value={"type": "Movie", "year": 1988}):
            mpath = self.backend.library_path(movie, ep, "/lib", layout="flat")
        self.assertEqual(mpath, Path("/lib/Akira/Akira.mp4"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Shows" / "Ignored" / "Season 01").mkdir(parents=True)
            show_dir = root / "Frieren"
            show_dir.mkdir()
            (show_dir / "Frieren - E01.mp4").write_bytes(b"")
            (show_dir / "Frieren - E02.mp4").write_bytes(b"")
            with mock.patch("anidm.library.meta.get_by_title", return_value={"title": "Frieren"}):
                scanned = library.scan_library(root, layout="flat")
            self.assertEqual(len(scanned), 1)
            name, folder, count, info = scanned[0]
            self.assertEqual(name, "Frieren")
            self.assertEqual(folder, show_dir)
            self.assertEqual(count, 2)
            self.assertEqual(info.title, "Frieren")
            self.assertFalse((show_dir / library.SIDECAR_NAME).exists())


if __name__ == "__main__":
    unittest.main()
