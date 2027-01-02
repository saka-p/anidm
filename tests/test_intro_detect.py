import random
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from anidm.intro_detect import (
    FP_FRAME_SEC,
    SkipIntervals,
    detect_season_intros,
    fetch_aniskip,
    find_shared_segment,
    lookup_skip_times,
    resolve_mal_id,
)


def make_random_sequence(rng, length):
    values = []
    for _ in range(length):
        value = rng.getrandbits(32)
        if value == 0:
            value = 1
        values.append(value)
    return values


def flip_bits(value, probability, rng):
    mask = 0
    for bit in range(32):
        if rng.random() < probability:
            mask |= 1 << bit
    return (value ^ mask) & 0xFFFFFFFF


class TestFindSharedSegment(unittest.TestCase):
    def test_exact_match_at_shifted_offsets(self):
        rng = random.Random(11)
        segment = make_random_sequence(rng, 500)
        a = make_random_sequence(rng, 1400)
        b = make_random_sequence(rng, 1400)
        a[100:600] = segment
        b[350:850] = segment

        result = find_shared_segment(a, b)
        self.assertIsNotNone(result)
        span_a, span_b = result
        tolerance = 2 * FP_FRAME_SEC
        self.assertAlmostEqual(span_a[0], 100 * FP_FRAME_SEC, delta=tolerance)
        self.assertAlmostEqual(span_a[1], 600 * FP_FRAME_SEC, delta=tolerance)
        self.assertAlmostEqual(span_b[0], 350 * FP_FRAME_SEC, delta=tolerance)
        self.assertAlmostEqual(span_b[1], 850 * FP_FRAME_SEC, delta=tolerance)
        self.assertAlmostEqual(
            span_a[1] - span_a[0], 500 * FP_FRAME_SEC, delta=tolerance
        )

    def test_noisy_bit_flip_match(self):
        rng = random.Random(22)
        segment = make_random_sequence(rng, 600)
        noisy = [flip_bits(value, 0.2, rng) for value in segment]
        a = make_random_sequence(rng, 1600)
        b = make_random_sequence(rng, 1600)
        a[120:720] = noisy
        b[500:1100] = segment

        result = find_shared_segment(a, b)
        self.assertIsNotNone(result)
        span_a, span_b = result
        self.assertAlmostEqual(span_a[0], 120 * FP_FRAME_SEC, delta=1.5)
        self.assertAlmostEqual(span_b[0], 500 * FP_FRAME_SEC, delta=1.5)
        duration = span_a[1] - span_a[0]
        self.assertGreaterEqual(duration, 45.0)
        self.assertLessEqual(duration, 140.0)

    def test_silence_and_constant_runs_rejected(self):
        self.assertIsNone(find_shared_segment([0] * 1000, [0] * 1000))
        self.assertIsNone(find_shared_segment([123456] * 1000, [123456] * 1000))
        rng = random.Random(33)
        pattern = [0] * 300 + [999] * 300
        a = make_random_sequence(rng, 300) + pattern + make_random_sequence(rng, 300)
        b = make_random_sequence(rng, 300) + pattern + make_random_sequence(rng, 300)
        self.assertIsNone(find_shared_segment(a, b))

    def test_short_logo_under_min_duration_rejected(self):
        rng = random.Random(44)
        segment = make_random_sequence(rng, 300)  # ~37 seconds
        a = make_random_sequence(rng, 1000)
        b = make_random_sequence(rng, 1000)
        a[100:400] = segment
        b[400:700] = segment
        self.assertIsNone(find_shared_segment(a, b))

    def test_bridges_small_gap(self):
        rng = random.Random(55)
        total_frames = 520
        segment = make_random_sequence(rng, total_frames)
        a = make_random_sequence(rng, 1400)
        b = make_random_sequence(rng, 1400)
        gap_a = list(segment)
        gap_b = list(segment)
        gap_start = 252
        gap_end = gap_start + 16
        for index in range(gap_start, gap_end):
            gap_a[index] = 0
            gap_b[index] = (gap_b[index] ^ 0xFFFFFFFF) or 1
        a[100:620] = gap_a
        b[300:820] = gap_b

        result = find_shared_segment(a, b)
        self.assertIsNotNone(result)
        span_a, span_b = result
        tolerance = 3 * FP_FRAME_SEC
        self.assertAlmostEqual(span_a[0], 100 * FP_FRAME_SEC, delta=tolerance)
        self.assertAlmostEqual(span_a[1], 620 * FP_FRAME_SEC, delta=tolerance)
        self.assertAlmostEqual(span_b[0], 300 * FP_FRAME_SEC, delta=tolerance)
        self.assertAlmostEqual(span_b[1], 820 * FP_FRAME_SEC, delta=tolerance)

    def test_large_gap_not_bridged(self):
        rng = random.Random(66)
        segment = make_random_sequence(rng, 520)
        a = make_random_sequence(rng, 1400)
        b = make_random_sequence(rng, 1400)
        gap_a = list(segment)
        gap_b = list(segment)
        for index in range(240, 280):  # ~5 seconds gap
            gap_a[index] = 0
            gap_b[index] = (gap_b[index] ^ 0xFFFFFFFF) or 1
        a[100:620] = gap_a
        b[300:820] = gap_b
        self.assertIsNone(find_shared_segment(a, b))


class TestDetectSeasonIntros(unittest.TestCase):
    def test_mocked_fingerprints_for_neighbors(self):
        rng = random.Random(77)
        intro_segment = make_random_sequence(rng, 500)
        outro_segment = make_random_sequence(rng, 480)
        intro1 = make_random_sequence(rng, 800)
        intro2 = make_random_sequence(rng, 800)
        intro1[70:570] = intro_segment
        intro2[120:620] = intro_segment
        outro1 = make_random_sequence(rng, 650)
        outro2 = make_random_sequence(rng, 650)
        outro1[40:520] = outro_segment
        outro2[90:570] = outro_segment

        ep1 = Path("/tmp/episode_s01e01.mkv")
        ep2 = Path("/tmp/episode_s01e02.mkv")
        intro_map = {ep1: intro1, ep2: intro2}
        outro_map = {ep1: outro1, ep2: outro2}
        offsets = {ep1: 1100.0, ep2: 1150.0}

        def fake_intro(path, max_sec=None):
            return intro_map[path], FP_FRAME_SEC

        def fake_outro(path, tail_sec=None, duration_sec=None):
            return outro_map[path], FP_FRAME_SEC, offsets[path]

        progress = []
        with (
            mock.patch(
                "anidm.intro_detect.extract_intro_fingerprint",
                side_effect=fake_intro,
            ),
            mock.patch(
                "anidm.intro_detect.extract_outro_fingerprint",
                side_effect=fake_outro,
            ),
        ):
            result = detect_season_intros(
                [ep1, ep2], on_progress=lambda d, t, label: progress.append((d, t, label))
            )

        self.assertEqual(set(result), {ep1, ep2})
        self.assertEqual(result[ep1].source, "fingerprint")
        self.assertAlmostEqual(
            result[ep1].intro[0], 70 * FP_FRAME_SEC, delta=1.0
        )
        self.assertAlmostEqual(
            result[ep2].intro[0], 120 * FP_FRAME_SEC, delta=1.0
        )
        self.assertAlmostEqual(
            result[ep1].outro[0], 1100.0 + 40 * FP_FRAME_SEC, delta=1.0
        )
        self.assertAlmostEqual(
            result[ep2].outro[0], 1150.0 + 90 * FP_FRAME_SEC, delta=1.0
        )
        self.assertEqual([d for d, _t, _l in progress], [1, 2, 3, 4])
        self.assertTrue(all(t == 4 for _d, t, _l in progress))

    def test_requires_at_least_two_paths(self):
        with self.assertRaises(ValueError):
            detect_season_intros([Path("/tmp/only.mp4")])


class TestSkipTimeLookups(unittest.TestCase):
    def test_resolve_mal_id_caches(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            cache_dir = Path(tmp_dir)
            urls = []

            def fake_get(url, timeout=15.0):
                urls.append(url)
                return {"mappings": {"mal_id": 21}}

            with mock.patch("anidm.intro_detect._get_json", side_effect=fake_get):
                self.assertEqual(
                    resolve_mal_id(42, cache_dir=cache_dir),
                    21,
                )
                self.assertEqual(
                    resolve_mal_id(42, cache_dir=cache_dir),
                    21,
                )
            self.assertEqual(len(urls), 1)
            self.assertIn("anilist_id=42", urls[0])

    def test_fetch_aniskip_maps_types_and_caches(self):
        payload = {
            "found": True,
            "results": [
                {
                    "skipType": "mixed-op",
                    "interval": {"startTime": 10.0, "endTime": 95.0},
                },
                {
                    "skipType": "ed",
                    "interval": {"startTime": 1300.0, "endTime": 1390.0},
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp_dir:
            cache_dir = Path(tmp_dir)
            urls = []

            def fake_get(url, timeout=15.0):
                urls.append(url)
                return payload

            with mock.patch("anidm.intro_detect._get_json", side_effect=fake_get):
                first = fetch_aniskip(123, 5, cache_dir=cache_dir)
                second = fetch_aniskip(123, 5, cache_dir=cache_dir)

            self.assertEqual(
                first,
                SkipIntervals(intro=(10.0, 95.0), outro=(1300.0, 1390.0), source="aniskip"),
            )
            self.assertEqual(second, first)
            self.assertEqual(len(urls), 1)
            self.assertEqual(
                urls[0],
                "https://api.aniskip.com/v2/skip-times/123/5?types=op&types=ed&episodeLength=0",
            )
            cache_files = list(cache_dir.glob("*.json"))
            self.assertEqual(len(cache_files), 1)

            # Expire the cache entry and ensure a fresh request is made.
            import json

            data = json.loads(cache_files[0].read_text())
            data["saved"] = time.time() - 8 * 24 * 3600
            cache_files[0].write_text(json.dumps(data))
            with mock.patch("anidm.intro_detect._get_json", side_effect=fake_get):
                third = fetch_aniskip(123, 5, cache_dir=cache_dir)
            self.assertEqual(third, first)
            self.assertEqual(len(urls), 2)

    def test_fetch_aniskip_404_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            error = urllib.error.HTTPError(
                "https://api.aniskip.com/v2/skip-times/999/1",
                404,
                "Not Found",
                {},
                None,
            )
            with mock.patch("anidm.intro_detect._get_json", side_effect=error):
                result = fetch_aniskip(999, 1, cache_dir=Path(tmp_dir))
            self.assertIsNone(result)

    def test_lookup_prefers_embedded_chapters(self):
        with (
            mock.patch(
                "anidm.intro_detect.find_chapter_segments",
                return_value=((15.0, 105.0), (1300.0, 1380.0)),
            ),
            mock.patch("anidm.intro_detect.resolve_mal_id") as resolve,
            mock.patch("anidm.intro_detect.fetch_aniskip") as fetch,
        ):
            result = lookup_skip_times(
                42,
                3,
                mp4_path=Path("/tmp/episode.mp4"),
                cache_dir=Path("/tmp/cache"),
            )
        self.assertEqual(result.source, "chapters")
        self.assertEqual(result.intro, (15.0, 105.0))
        self.assertEqual(result.outro, (1300.0, 1380.0))
        resolve.assert_not_called()
        fetch.assert_not_called()

    def test_lookup_falls_back_to_aniskip(self):
        cache_dir = Path("/tmp/cache")
        expected = SkipIntervals(intro=(5.0, 95.0), source="aniskip")
        with (
            mock.patch(
                "anidm.intro_detect.find_chapter_segments",
                return_value=(None, None),
            ),
            mock.patch("anidm.intro_detect.resolve_mal_id", return_value=999) as resolve,
            mock.patch(
                "anidm.intro_detect.fetch_aniskip", return_value=expected
            ) as fetch,
        ):
            result = lookup_skip_times(
                42, 3, mp4_path=Path("/tmp/episode.mp4"), cache_dir=cache_dir
            )
        self.assertEqual(result, expected)
        resolve.assert_called_once_with(42, cache_dir=cache_dir)
        fetch.assert_called_once_with(999, 3, cache_dir=cache_dir)


if __name__ == "__main__":
    unittest.main()
