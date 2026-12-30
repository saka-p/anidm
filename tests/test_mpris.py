import unittest
from pathlib import Path

from anidm.mpris import (
    extract_mpris_media,
    file_uri_to_path,
    is_under_library,
    parse_player_props,
)


class TestMprisHelpers(unittest.TestCase):
    def test_file_uri_to_path(self):
        p = file_uri_to_path("file:///home/user/Videos/ani-dm/Shows/Re%3AZERO/Season%2002/ep%2001.mp4")
        self.assertEqual(p, Path("/home/user/Videos/ani-dm/Shows/Re:ZERO/Season 02/ep 01.mp4"))
        self.assertIsNone(file_uri_to_path("https://example.com/video.mp4"))
        self.assertIsNone(file_uri_to_path(""))
        self.assertIsNone(file_uri_to_path(None))

    def test_is_under_library(self):
        lib = Path("/tmp/test-ani-dm")
        self.assertTrue(is_under_library(lib / "Shows" / "A" / "Season 01" / "A S01E01.mp4", lib))
        self.assertFalse(is_under_library(Path("/tmp/other/video.mp4"), lib))

    def test_extract_mpris_media(self):
        uri, dur = extract_mpris_media({
            "xesam:url": "file:///tmp/lib/ep.mp4",
            "mpris:length": 1440_000_000,
        })
        self.assertEqual(uri, "file:///tmp/lib/ep.mp4")
        self.assertAlmostEqual(dur, 1440.0)
        self.assertEqual(extract_mpris_media({}), (None, 0.0))

    def test_parse_player_props(self):
        lib = Path("/tmp/test-ani-dm")
        props = {
            "PlaybackStatus": "Playing",
            "Position": 600_000_000,
            "Metadata": {
                "xesam:url": "file:///tmp/test-ani-dm/Shows/Frieren/Season%2001/Frieren%20S01E01.mp4",
                "mpris:length": 1440_000_000,
            },
        }
        parsed = parse_player_props(props, lib)
        self.assertIsNotNone(parsed)
        path, pos, dur = parsed
        self.assertEqual(path, Path("/tmp/test-ani-dm/Shows/Frieren/Season 01/Frieren S01E01.mp4"))
        self.assertAlmostEqual(pos, 600.0)
        self.assertAlmostEqual(dur, 1440.0)

        stopped = dict(props, PlaybackStatus="Stopped")
        self.assertIsNone(parse_player_props(stopped, lib))

        outside = dict(props, Metadata={"xesam:url": "file:///tmp/elsewhere/a.mp4", "mpris:length": 100})
        self.assertIsNone(parse_player_props(outside, lib))

    def test_parse_player_props_matches_registered_stream(self):
        lib = Path("/tmp/test-ani-dm")
        registry = {
            "https://cdn.example/master.m3u8": "stream://154587/3",
            "Frieren · Episode 3": "stream://154587/3",
        }
        props = {
            "PlaybackStatus": "Playing",
            "Position": 420_000_000,
            "Metadata": {
                "xesam:url": "https://cdn.example/master.m3u8",
                "xesam:title": "Frieren · Episode 3",
                "mpris:length": 1440_000_000,
            },
        }
        parsed = parse_player_props(props, lib, stream_registry=registry)
        self.assertEqual(parsed, ("stream://154587/3", 420.0, 1440.0))

        by_title_only = dict(
            props,
            Metadata={
                "xesam:url": "https://other-cdn.example/segment.m3u8",
                "xesam:title": "Frieren · Episode 3",
                "mpris:length": 1440_000_000,
            },
        )
        parsed2 = parse_player_props(by_title_only, lib, stream_registry=registry)
        self.assertEqual(parsed2, ("stream://154587/3", 420.0, 1440.0))


if __name__ == "__main__":
    unittest.main()
