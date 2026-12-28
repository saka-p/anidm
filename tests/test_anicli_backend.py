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


if __name__ == "__main__":
    unittest.main()
