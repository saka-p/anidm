import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from anidm import chapters
from anidm.chapters import (
    ChapterSegment,
    build_ffmetadata,
    embed_chapters,
    find_chapter_segments,
    has_intro_chapter,
    probe_duration,
    read_chapters,
)


def parse_ffmetadata(text):
    lines = text.splitlines()
    assert lines and lines[0] == ";FFMETADATA1"
    chapters_out = []
    index = 1
    while index < len(lines):
        if not lines[index]:
            index += 1
            continue
        assert lines[index] == "[CHAPTER]", lines[index]
        index += 1
        fields = {}
        while index < len(lines) and lines[index] != "[CHAPTER]":
            if lines[index].strip():
                key, value = lines[index].split("=", 1)
                fields[key] = value
            index += 1
        chapters_out.append(
            (
                int(fields["START"]),
                int(fields["END"]),
                fields["title"],
                fields["TIMEBASE"],
            )
        )
    return chapters_out


def make_synthetic_mp4(path, duration=12):
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s=64x64:r=10:d={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


class TestBuildFFMetadata(unittest.TestCase):
    def assert_contiguous(self, parsed):
        for left, right in zip(parsed, parsed[1:]):
            self.assertEqual(left[1], right[0])
        for start, end, _title, timebase in parsed:
            self.assertLess(start, end)
            self.assertEqual(timebase, "1/1000")

    def test_no_segments_is_plain_episode(self):
        parsed = parse_ffmetadata(build_ffmetadata(100.0))
        self.assertEqual(parsed, [(0, 100000, "Episode", "1/1000")])
        self.assert_contiguous(parsed)

    def test_intro_only_with_prologue(self):
        parsed = parse_ffmetadata(
            build_ffmetadata(1000.0, intro=(10.0, 100.0))
        )
        self.assertEqual(
            [(s, e, t) for s, e, t, _tb in parsed],
            [
                (0, 10000, "Prologue"),
                (10000, 100000, "Intro"),
                (100000, 1000000, "Episode"),
            ],
        )
        self.assert_contiguous(parsed)

    def test_intro_near_start_skips_prologue(self):
        parsed = parse_ffmetadata(
            build_ffmetadata(1000.0, intro=(0.5, 90.0))
        )
        self.assertEqual(
            [(s, e, t) for s, e, t, _tb in parsed],
            [
                (0, 90000, "Intro"),
                (90000, 1000000, "Episode"),
            ],
        )
        self.assert_contiguous(parsed)

    def test_outro_only_with_preview(self):
        parsed = parse_ffmetadata(
            build_ffmetadata(1000.0, outro=(800.0, 960.0))
        )
        self.assertEqual(
            [(s, e, t) for s, e, t, _tb in parsed],
            [
                (0, 800000, "Episode"),
                (800000, 960000, "Outro"),
                (960000, 1000000, "Preview"),
            ],
        )
        self.assert_contiguous(parsed)

    def test_outro_without_preview_when_tail_is_short(self):
        parsed = parse_ffmetadata(
            build_ffmetadata(1000.0, outro=(800.0, 998.0))
        )
        self.assertEqual(
            [(s, e, t) for s, e, t, _tb in parsed],
            [
                (0, 800000, "Episode"),
                (800000, 998000, "Outro"),
            ],
        )
        self.assert_contiguous(parsed)

    def test_intro_and_outro_full_layout(self):
        parsed = parse_ffmetadata(
            build_ffmetadata(1400.0, intro=(90.0, 180.0), outro=(1250.0, 1370.0))
        )
        self.assertEqual(
            [(s, e, t) for s, e, t, _tb in parsed],
            [
                (0, 90000, "Prologue"),
                (90000, 180000, "Intro"),
                (180000, 1250000, "Episode"),
                (1250000, 1370000, "Outro"),
                (1370000, 1400000, "Preview"),
            ],
        )
        self.assert_contiguous(parsed)

    def test_clamps_out_of_range_timestamps(self):
        parsed = parse_ffmetadata(
            build_ffmetadata(1000.0, intro=(-5.0, 100.0), outro=(950.0, 1500.0))
        )
        self.assertEqual(
            [(s, e, t) for s, e, t, _tb in parsed],
            [
                (0, 100000, "Intro"),
                (100000, 950000, "Episode"),
                (950000, 1000000, "Outro"),
            ],
        )
        self.assert_contiguous(parsed)

    def test_clamping_intro_past_end_drops_later_chapters(self):
        parsed = parse_ffmetadata(build_ffmetadata(1000.0, intro=(10.0, 5000.0)))
        self.assertEqual(
            [(s, e, t) for s, e, t, _tb in parsed],
            [
                (0, 10000, "Prologue"),
                (10000, 1000000, "Intro"),
            ],
        )
        self.assert_contiguous(parsed)

    def test_drops_zero_length_and_invalid_segments(self):
        parsed = parse_ffmetadata(build_ffmetadata(500.0, intro=(50.0, 50.0)))
        self.assertEqual(
            [(s, e, t) for s, e, t, _tb in parsed],
            [(0, 500000, "Episode")],
        )
        parsed = parse_ffmetadata(
            build_ffmetadata(500.0, intro=(200.0, 100.0), outro=(2000.0, 3000.0))
        )
        self.assertEqual(
            [(s, e, t) for s, e, t, _tb in parsed],
            [(0, 500000, "Episode")],
        )


class TestChapterHelpers(unittest.TestCase):
    def test_chapter_title_matching(self):
        sample = [
            ChapterSegment(0.0, 10.0, "Opening 1"),
            ChapterSegment(10.0, 100.0, "Episode 1: Start"),
            ChapterSegment(100.0, 130.0, "End Credits"),
        ]
        with mock.patch("anidm.chapters.read_chapters", return_value=sample):
            intro, outro = find_chapter_segments(Path("episode.mp4"))
        self.assertEqual(intro, (0.0, 10.0))
        self.assertEqual(outro, (100.0, 130.0))

    def test_dataclass_fields(self):
        segment = ChapterSegment(1.5, 2.5, "Intro")
        self.assertEqual(segment.start_sec, 1.5)
        self.assertEqual(segment.end_sec, 2.5)
        self.assertEqual(segment.title, "Intro")


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "ffmpeg and ffprobe are required",
)
class TestEmbedChaptersRealFile(unittest.TestCase):
    def test_embed_and_read_synthetic_mp4(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            mp4 = tmp_path / "episode.mp4"
            make_synthetic_mp4(mp4, duration=12)
            mp4.chmod(0o644)

            duration = probe_duration(mp4)
            self.assertGreater(duration, 10.0)
            self.assertEqual(read_chapters(mp4), [])
            self.assertFalse(embed_chapters(mp4))
            self.assertFalse(has_intro_chapter(mp4))

            ok = embed_chapters(
                mp4,
                intro=(2.0, 7.0),
                outro=(9.0, 11.0),
                duration_sec=duration,
            )
            self.assertTrue(ok)
            self.assertEqual(mp4.stat().st_mode & 0o777, 0o644)

            parsed = read_chapters(mp4)
            self.assertEqual(
                [chapter.title for chapter in parsed],
                ["Prologue", "Intro", "Episode", "Outro"],
            )
            for left, right in zip(parsed, parsed[1:]):
                self.assertAlmostEqual(left.end_sec, right.start_sec, delta=0.01)
            intro, outro = find_chapter_segments(mp4)
            self.assertIsNotNone(intro)
            self.assertIsNotNone(outro)
            self.assertAlmostEqual(intro[0], 2.0, delta=0.05)
            self.assertAlmostEqual(intro[1], 7.0, delta=0.05)
            self.assertAlmostEqual(outro[0], 9.0, delta=0.05)
            self.assertAlmostEqual(outro[1], 11.0, delta=0.05)
            self.assertTrue(has_intro_chapter(mp4))

            # Temp metadata/output files must be cleaned up.
            leftovers = [
                name
                for name in (p.name for p in tmp_path.iterdir())
                if name != "episode.mp4"
            ]
            self.assertEqual(leftovers, [])

            missing = tmp_path / "missing.mp4"
            self.assertFalse(embed_chapters(missing, intro=(2.0, 7.0)))


if __name__ == "__main__":
    unittest.main()
