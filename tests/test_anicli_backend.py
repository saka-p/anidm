import unittest

from anidm.backends.anicli import (
    AniCliBackend,
    anime_numeric_id,
    extract_embed_url,
    extract_m3u8_url,
    parse_episodes_payload,
    parse_search_html,
)


class TestAniCliBackend(unittest.TestCase):
    def test_parse_search_html(self):
        html_doc = (
            '<div class="grid">'
            '<a href="/anime/frieren-12345"><img alt="Frieren: Beyond Journey&#x27;s End"></a>'
            '<a href="/anime/frieren-12345"><img alt="Frieren Duplicate"></a>'
            '<a href="/anime/akira-99"><img alt="Akira"></a>'
            '</div>'
        )
        results = parse_search_html(html_doc)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].slug, "frieren-12345")
        self.assertEqual(results[0].title, "Frieren: Beyond Journey's End")
        self.assertEqual(results[1].slug, "akira-99")

    def test_parse_search_cloudflare_error(self):
        with self.assertRaises(RuntimeError):
            parse_search_html("<title>Just a moment...</title>")

    def test_anime_numeric_id_and_episodes(self):
        self.assertEqual(anime_numeric_id("re-zero-s2-54321"), "54321")
        eps = parse_episodes_payload([
            {"id": 1001, "number": 1},
            {"id": 1002, "number": 2},
        ])
        self.assertEqual(len(eps), 2)
        self.assertEqual(eps[0].session, "1001")
        self.assertEqual(eps[1].number, 2)

    def test_extract_embed_and_m3u8(self):
        langs = [
            {"language": "jpn", "embed_url": "https:\\/\\/embed.example\\/sub"},
            {"language": "eng", "embed_url": "https:\\/\\/embed.example\\/dub"},
        ]
        self.assertEqual(extract_embed_url(langs, audio="jpn"), "https://embed.example/sub")
        self.assertEqual(extract_embed_url(langs, audio="eng"), "https://embed.example/dub")
        self.assertEqual(
            extract_m3u8_url("jwplayer().setup({ file: 'https://cdn.example/master.m3u8' });"),
            "https://cdn.example/master.m3u8",
        )
        self.assertEqual(AniCliBackend.needs_flaresolverr, False)


if __name__ == "__main__":
    unittest.main()
