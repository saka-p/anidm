import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from anidm.config import (
    DEFAULT_CONFIG_PATH,
    VALID_AUDIO,
    VALID_BACKENDS,
    VALID_LAYOUTS,
    VALID_PLAYER_MODES,
    AppConfig,
    load_config,
    save_config,
)


class TestConfigConstants(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(
            DEFAULT_CONFIG_PATH,
            Path.home() / ".config" / "ani-dm" / "config.json",
        )
        self.assertEqual(VALID_LAYOUTS, ("jellyfin", "flat"))
        self.assertEqual(VALID_AUDIO, ("jpn", "eng"))
        self.assertEqual(VALID_PLAYER_MODES, ("default", "custom"))
        self.assertEqual(VALID_BACKENDS, ("animepahe", "ani-cli"))


class TestAppConfig(unittest.TestCase):
    def test_defaults(self):
        cfg = AppConfig()
        self.assertEqual(
            cfg.library_dir, str(Path.home() / "Videos" / "ani-dm")
        )
        self.assertEqual(cfg.library_layout, "jellyfin")
        self.assertEqual(cfg.audio_default, "jpn")
        self.assertEqual(cfg.player_mode, "default")
        self.assertEqual(cfg.player_command, "")
        self.assertTrue(cfg.confirm_delete)
        self.assertEqual(cfg.backend, "animepahe")
        self.assertTrue(cfg.track_watch_history)
        self.assertEqual(cfg.watched_threshold, 90)
        self.assertEqual(cfg.resume_min_seconds, 5)
        self.assertTrue(cfg.show_continue_on_home)
        self.assertEqual(cfg.intro_skip_mode, "prompt")
        self.assertTrue(cfg.embed_intro_chapters)

    def test_library_path_obj_expands_tilde(self):
        cfg = AppConfig(library_dir="~/Videos/ani-dm")
        self.assertEqual(cfg.library_path_obj(), Path.home() / "Videos" / "ani-dm")

    def test_library_path_obj_plain_path(self):
        cfg = AppConfig(library_dir="/tmp/library")
        self.assertEqual(cfg.library_path_obj(), Path("/tmp/library"))


class TestLoadSaveConfig(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.path = self.root / "nested" / "config.json"

    def test_missing_file_returns_defaults(self):
        self.assertEqual(load_config(self.path), AppConfig())

    def test_save_load_roundtrip(self):
        cfg = AppConfig(
            library_dir="/srv/anime",
            library_layout="flat",
            audio_default="eng",
            player_mode="custom",
            player_command="mpv --fs",
            confirm_delete=False,
            backend="ani-cli",
            track_watch_history=False,
            watched_threshold=75,
            resume_min_seconds=10,
            show_continue_on_home=False,
        )
        save_config(cfg, self.path)
        self.assertTrue(self.path.exists())
        self.assertEqual(load_config(self.path), cfg)
        self.assertEqual(load_config(self.path).backend, "ani-cli")
        self.assertFalse(load_config(self.path).track_watch_history)
        self.assertEqual(load_config(self.path).watched_threshold, 75)
        self.assertEqual(load_config(self.path).resume_min_seconds, 10)
        self.assertFalse(load_config(self.path).show_continue_on_home)

    def test_watch_fields_clamp_and_fallback(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        cases = [
            ({"watched_threshold": 10}, {"watched_threshold": 50}),
            ({"watched_threshold": 150}, {"watched_threshold": 99}),
            ({"watched_threshold": "90"}, {"watched_threshold": 90}),
            ({"watched_threshold": True}, {"watched_threshold": 90}),
            ({"watched_threshold": 49.5}, {"watched_threshold": 90}),
            ({"resume_min_seconds": -5}, {"resume_min_seconds": 0}),
            ({"resume_min_seconds": 999}, {"resume_min_seconds": 300}),
            ({"resume_min_seconds": "5"}, {"resume_min_seconds": 5}),
            ({"resume_min_seconds": False}, {"resume_min_seconds": 5}),
            ({"resume_min_seconds": 2.5}, {"resume_min_seconds": 5}),
        ]
        for raw, expected in cases:
            self.path.write_text(json.dumps(raw), encoding="utf-8")
            got = load_config(self.path)
            for key, value in expected.items():
                self.assertEqual(getattr(got, key), value, msg=f"{raw} -> {key}")

    def test_watch_booleans_fall_back_on_invalid_types(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(
                {
                    "track_watch_history": "yes",
                    "show_continue_on_home": 1,
                }
            ),
            encoding="utf-8",
        )
        cfg = load_config(self.path)
        self.assertTrue(cfg.track_watch_history)
        self.assertTrue(cfg.show_continue_on_home)

    def test_roundtrip_valid_alternate_values(self):
        for layout in VALID_LAYOUTS:
            for audio in VALID_AUDIO:
                for mode in VALID_PLAYER_MODES:
                    cfg = AppConfig(
                        library_layout=layout,
                        audio_default=audio,
                        player_mode=mode,
                    )
                    save_config(cfg, self.path)
                    self.assertEqual(load_config(self.path), cfg)

    def test_invalid_enum_values_fall_back_to_defaults(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(
                {
                    "library_dir": "/custom",
                    "library_layout": "bogus",
                    "audio_default": "spa",
                    "player_mode": "weird",
                    "player_command": "vlc",
                    "confirm_delete": False,
                }
            ),
            encoding="utf-8",
        )
        cfg = load_config(self.path)
        self.assertEqual(cfg.library_dir, "/custom")
        self.assertEqual(cfg.library_layout, "jellyfin")
        self.assertEqual(cfg.audio_default, "jpn")
        self.assertEqual(cfg.player_mode, "default")
        self.assertEqual(cfg.player_command, "vlc")
        self.assertFalse(cfg.confirm_delete)

    def test_invalid_backend_falls_back_to_default(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"backend": "bogus"}),
            encoding="utf-8",
        )
        cfg = load_config(self.path)
        self.assertEqual(cfg.backend, "animepahe")

    def test_invalid_types_fall_back_per_field(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(
                {
                    "library_dir": 123,
                    "library_layout": ["jellyfin"],
                    "audio_default": None,
                    "player_mode": 7,
                    "player_command": {"cmd": "mpv"},
                    "confirm_delete": "yes",
                    "track_watch_history": "yes",
                    "watched_threshold": "ninety",
                    "resume_min_seconds": "five",
                    "show_continue_on_home": "yes",
                }
            ),
            encoding="utf-8",
        )
        cfg = load_config(self.path)
        self.assertEqual(cfg, AppConfig())

    def test_missing_keys_use_defaults(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"library_layout": "flat"}),
            encoding="utf-8",
        )
        cfg = load_config(self.path)
        self.assertEqual(cfg.library_layout, "flat")
        self.assertEqual(cfg.library_dir, AppConfig().library_dir)
        self.assertEqual(cfg.audio_default, "jpn")
        self.assertEqual(cfg.player_mode, "default")
        self.assertEqual(cfg.player_command, "")
        self.assertTrue(cfg.confirm_delete)
        self.assertTrue(cfg.track_watch_history)
        self.assertEqual(cfg.watched_threshold, 90)
        self.assertEqual(cfg.resume_min_seconds, 5)
        self.assertTrue(cfg.show_continue_on_home)
        self.assertEqual(cfg.intro_skip_mode, "prompt")
        self.assertTrue(cfg.embed_intro_chapters)

    def test_corrupt_json_returns_defaults(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for content in ("{not valid json", "", "null", "[]", '"text"'):
            self.path.write_text(content, encoding="utf-8")
            self.assertEqual(load_config(self.path), AppConfig())

    def test_non_utf8_file_returns_defaults(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(b"\xff\xfe\x00bad")
        self.assertEqual(load_config(self.path), AppConfig())

    def test_load_config_never_raises_on_unreadable_path(self):
        # A directory in place of the file path makes read_text fail.
        self.path.mkdir(parents=True, exist_ok=True)
        self.assertEqual(load_config(self.path), AppConfig())

    def test_save_validates_enum_fields(self):
        bad_cfgs = [
            AppConfig(library_layout="nope"),
            AppConfig(audio_default="fra"),
            AppConfig(player_mode="dvd"),
            AppConfig(backend="nope"),
            AppConfig(watched_threshold=49),
            AppConfig(watched_threshold=100),
            AppConfig(watched_threshold="90"),
            AppConfig(watched_threshold=True),
            AppConfig(resume_min_seconds=-1),
            AppConfig(resume_min_seconds=301),
            AppConfig(resume_min_seconds="5"),
            AppConfig(resume_min_seconds=False),
            AppConfig(track_watch_history="yes"),
            AppConfig(show_continue_on_home=1),
            AppConfig(intro_skip_mode="bogus"),
            AppConfig(embed_intro_chapters="yes"),
        ]
        for cfg in bad_cfgs:
            with self.assertRaises(ValueError):
                save_config(cfg, self.path)
        self.assertFalse(self.path.exists())

    def test_save_accepts_watch_field_boundaries(self):
        for cfg in (
            AppConfig(watched_threshold=50, resume_min_seconds=0),
            AppConfig(watched_threshold=99, resume_min_seconds=300),
        ):
            save_config(cfg, self.path)
            self.assertEqual(load_config(self.path), cfg)

    def test_atomic_save_leaves_no_temp_files(self):
        cfg = AppConfig(library_layout="flat")
        save_config(cfg, self.path)
        save_config(cfg, self.path)
        files = list(self.path.parent.iterdir())
        self.assertEqual(files, [self.path])
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["library_layout"], "flat")

    def test_atomic_save_cleans_up_temp_on_replace_failure(self):
        cfg = AppConfig()
        with mock.patch("anidm.config.os.replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                save_config(cfg, self.path)
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.path.parent.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
