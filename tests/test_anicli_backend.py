import unittest

from anidm.backends.anicli import (
    AniCliBackend,
    parse_episodes_html,
    parse_media_sources,
    parse_search_html,
)


class TestAniCliBackend(unittest.TestCase):
    def test_parse_search_html(self):
        html_doc = (
            'items:['
            '{id:"abc123",external_ids:{mal:["52991"],anilist:["154587"]},'
            'title:{english:"Frieren: Beyond Journey\\\'s End",romaji:"Sousou no Frieren"},'
            'format:"TV",year:2023,episodes:28},'
            '{id:"def456",external_ids:{anilist:["47"]},'
            'title:{romaji:"Akira"},format:"MOVIE",year:1988,episodes:1}'
            '],entityItems:[]'
        )
        results = parse_search_html(html_doc)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].slug, "abc123")
        self.assertEqual(results[0].title, "Frieren: Beyond Journey's End")
        self.assertEqual(results[0].anilist_id, 154587)
        self.assertEqual(results[0].year, 2023)
        self.assertEqual(results[0].episodes, 28)
        self.assertEqual(results[1].title, "Akira")
        self.assertEqual(results[1].anilist_id, 47)

    def test_parse_search_cloudflare_error(self):
        with self.assertRaises(RuntimeError):
            parse_search_html("<title>Just a moment...</title>")

    def test_parse_episodes_html(self):
        page = (
            'episodes:[{number:2,title:"B"},{number:1,title:"A"},'
            '{number:12.5,title:"Recap"},{number:1,title:"dup"}]'
        )
        eps = parse_episodes_html(page)
        self.assertEqual([e.number for e in eps], [1, 2, 12.5])

    def test_parse_media_sources_sub_and_dub(self):
        page = (
            'tracks:['
            '{track:"ssub",providers:[{provider:"sun",'
            'subtitles:[{language:"en",file:"https://cdn.example/en.vtt"}],'
            'servers:[{server:"s1",headers:{Referer:"https://ref.example/",Origin:"https://ref.example"},'
            'streams:[{url:"https://cdn.example/sub.m3u8",format:"hls"}]}]}]},'
            '{track:"dub",providers:[{provider:"sun",'
            'servers:[{server:"s2",headers:{Referer:"https://ref.example/"},'
            'streams:[{url:"https://cdn.example/dub.m3u8",format:"hls"}]}]}]}'
            '],config:{}'
        )
        sub_sources = parse_media_sources(page, audio="jpn")
        self.assertEqual(len(sub_sources), 1)
        self.assertEqual(sub_sources[0]["url"], "https://cdn.example/sub.m3u8")
        self.assertEqual(sub_sources[0]["sub_url"], "https://cdn.example/en.vtt")
        self.assertEqual(sub_sources[0]["origin"], "https://ref.example")

        dub_sources = parse_media_sources(page, audio="eng")
        self.assertEqual(len(dub_sources), 1)
        self.assertEqual(dub_sources[0]["url"], "https://cdn.example/dub.m3u8")
        self.assertIsNone(dub_sources[0]["sub_url"])
        self.assertEqual(dub_sources[0]["origin"], "https://ref.example")
        self.assertFalse(AniCliBackend.needs_flaresolverr)
        self.assertTrue(AniCliBackend.supports_streaming)

    def test_build_stream_command_mpv_vlc_and_custom(self):
        from anidm.ui.widgets import build_stream_command

        info = {
            "url": "https://cdn.example/master.m3u8",
            "referer": "https://ref.example/",
            "origin": "https://ref.example",
            "sub_url": "https://cdn.example/en.vtt",
            "format": "hls",
            "title": "Frieren · Episode 1",
        }
        mpv_cmd = build_stream_command(
            info, which_fn=lambda name: "/usr/bin/mpv" if name == "mpv" else None
        )
        self.assertEqual(mpv_cmd[0], "/usr/bin/mpv")
        self.assertIn("--referrer=https://ref.example/", mpv_cmd)
        self.assertIn("--http-header-fields=Origin: https://ref.example", mpv_cmd)
        self.assertIn("--sub-file=https://cdn.example/en.vtt", mpv_cmd)
        self.assertNotIn("--demuxer-lavf-format=hls", mpv_cmd)
        self.assertEqual(mpv_cmd[-1], "https://cdn.example/master.m3u8")

        no_sub = dict(info, sub_url=None)
        mpv_hls = build_stream_command(
            no_sub, which_fn=lambda name: "/usr/bin/mpv" if name == "mpv" else None
        )
        self.assertIn("--demuxer-lavf-format=hls", mpv_hls)

        vlc_cmd = build_stream_command(
            info, which_fn=lambda name: "/usr/bin/vlc" if name == "vlc" else None
        )
        self.assertEqual(vlc_cmd[0], "/usr/bin/vlc")
        self.assertIn("--http-referrer=https://ref.example/", vlc_cmd)
        self.assertIn("--input-slave=https://cdn.example/en.vtt", vlc_cmd)

        custom_cmd = build_stream_command(
            info, player_mode="custom", player_command="mpv --fullscreen"
        )
        self.assertEqual(custom_cmd[:2], ["mpv", "--fullscreen"])
        self.assertEqual(custom_cmd[-1], "https://cdn.example/master.m3u8")

        mpv_resume = build_stream_command(
            info,
            which_fn=lambda name: "/usr/bin/mpv" if name == "mpv" else None,
            start_sec=125.7,
        )
        self.assertIn("--start=125", mpv_resume)

        mpv_no_resume = build_stream_command(
            info,
            which_fn=lambda name: "/usr/bin/mpv" if name == "mpv" else None,
            start_sec=3.0,
        )
        self.assertFalse(any(a.startswith("--start=") for a in mpv_no_resume))

        vlc_resume = build_stream_command(
            info,
            which_fn=lambda name: "/usr/bin/vlc" if name == "vlc" else None,
            start_sec=310.2,
        )
        self.assertIn("--start-time=310", vlc_resume)

        mpv_skip = build_stream_command(
            info,
            which_fn=lambda name: "/usr/bin/mpv" if name == "mpv" else None,
            skip_mode="auto",
            skip_intro=(30.0, 120.0),
            skip_outro=(1300.0, 1390.0),
        )
        self.assertTrue(any("anidm_skip.lua" in a for a in mpv_skip))
        self.assertTrue(
            any(
                "anidm_skip-mode=auto" in a
                and "anidm_skip-intro=30.00-120.00" in a
                and "anidm_skip-outro=1300.00-1390.00" in a
                for a in mpv_skip
            )
        )

        mpv_skip_off = build_stream_command(
            info,
            which_fn=lambda name: "/usr/bin/mpv" if name == "mpv" else None,
            skip_mode="off",
            skip_intro=(30.0, 120.0),
        )
        self.assertFalse(any("anidm_skip.lua" in a for a in mpv_skip_off))


if __name__ == "__main__":
    unittest.main()
