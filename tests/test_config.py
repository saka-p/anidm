import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from anidm.config import (
    DEFAULT_CONFIG_PATH,
    MAX_CONCURRENT_MAX,
    MAX_CONCURRENT_MIN,
    VALID_AUDIO,
    VALID_BACKENDS,
    VALID_LAYOUTS,
    VALID_PLAYER_MODES,
    VALID_QUALITIES,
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

    def test_defaults_for_new_settings(self):
        cfg = AppConfig()
        self.assertEqual(cfg.quality_default, "best")
        self.assertTrue(cfg.auto_fallback_backend)
        self.assertEqual(cfg.max_concurrent_downloads, 1)
        self.assertFalse(cfg.jellyfin_sync_enabled)
        self.assertEqual(cfg.jellyfin_url, "")
        self.assertEqual(cfg.jellyfin_api_key, "")
        self.assertEqual(cfg.jellyfin_user_id, "")
        self.assertTrue(cfg.auto_sync_tracked_on_launch)
        self.assertFalse(cfg.anilist_sync_enabled)
        self.assertEqual(cfg.anilist_token, "")
        self.assertEqual(cfg.anilist_username, "")
        self.assertEqual(cfg.anilist_user_id, 0)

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

    def test_new_settings_roundtrip(self):
        cfg = AppConfig(
            quality_default="720p",
            auto_fallback_backend=False,
            max_concurrent_downloads=3,
            jellyfin_sync_enabled=True,
            jellyfin_url="http://jellyfin:8096",
            jellyfin_api_key="secret-key",
            jellyfin_user_id="user-1",
            auto_sync_tracked_on_launch=False,
            anilist_sync_enabled=True,
            anilist_token="tok-abc",
            anilist_username="saka",
            anilist_user_id=4242,
        )
        save_config(cfg, self.path)
        self.assertEqual(load_config(self.path), cfg)

    def test_quality_fallback_concurrency_and_jellyfin_load_validation(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        cases = [
            ({"quality_default": "4k"}, {"quality_default": "best"}),
            ({"quality_default": 720}, {"quality_default": "best"}),
            ({"auto_fallback_backend": "no"}, {"auto_fallback_backend": True}),
            ({"auto_fallback_backend": 0}, {"auto_fallback_backend": True}),
            (
                {"max_concurrent_downloads": 0},
                {"max_concurrent_downloads": 1},
            ),
            (
                {"max_concurrent_downloads": 9},
                {"max_concurrent_downloads": 3},
            ),
            (
                {"max_concurrent_downloads": "2"},
                {"max_concurrent_downloads": 1},
            ),
            (
                {"max_concurrent_downloads": True},
                {"max_concurrent_downloads": 1},
            ),
            (
                {"jellyfin_sync_enabled": "yes"},
                {"jellyfin_sync_enabled": False},
            ),
            ({"jellyfin_url": 123}, {"jellyfin_url": ""}),
            ({"jellyfin_api_key": None}, {"jellyfin_api_key": ""}),
            ({"jellyfin_user_id": []}, {"jellyfin_user_id": ""}),
            (
                {"auto_sync_tracked_on_launch": 1},
                {"auto_sync_tracked_on_launch": True},
            ),
            (
                {"anilist_sync_enabled": "yes"},
                {"anilist_sync_enabled": False},
            ),
            ({"anilist_token": 123}, {"anilist_token": ""}),
            ({"anilist_username": None}, {"anilist_username": ""}),
            ({"anilist_user_id": -5}, {"anilist_user_id": 0}),
            ({"anilist_user_id": True}, {"anilist_user_id": 0}),
            ({"anilist_user_id": "99"}, {"anilist_user_id": 0}),
        ]
        for raw, expected in cases:
            self.path.write_text(json.dumps(raw), encoding="utf-8")
            got = load_config(self.path)
            for key, value in expected.items():
                self.assertEqual(
                    getattr(got, key), value, msg=f"{raw} -> {key}"
                )

    def test_save_accepts_quality_values_and_concurrency_bounds(self):
        for quality in VALID_QUALITIES:
            for count in (MAX_CONCURRENT_MIN, MAX_CONCURRENT_MAX):
                cfg = AppConfig(
                    quality_default=quality,
                    max_concurrent_downloads=count,
                )
                save_config(cfg, self.path)
                self.assertEqual(load_config(self.path), cfg)

    def test_save_validates_new_settings(self):
        bad_cfgs = [
            AppConfig(quality_default="4k"),
            AppConfig(auto_fallback_backend="yes"),
            AppConfig(max_concurrent_downloads=0),
            AppConfig(max_concurrent_downloads=4),
            AppConfig(max_concurrent_downloads="2"),
            AppConfig(max_concurrent_downloads=True),
            AppConfig(jellyfin_sync_enabled="yes"),
            AppConfig(auto_sync_tracked_on_launch=1),
            AppConfig(anilist_sync_enabled="yes"),
            AppConfig(anilist_user_id=-1),
            AppConfig(anilist_user_id=True),
            AppConfig(anilist_user_id="42"),
        ]
        for cfg in bad_cfgs:
            with self.assertRaises(ValueError):
                save_config(cfg, self.path)
        self.assertFalse(self.path.exists())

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
