import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from anidm import sync
from anidm.backends.base import Anime, Episode
from anidm.config import AppConfig
from anidm.library import read_sidecar
from anidm.metadata.anilist import AnimeInfo
from anidm.sync import (
    SyncAction,
    find_missing_episodes,
    is_systemd_timer_enabled,
    match_show_on_backend,
    render_systemd_units,
    run_sync,
    set_systemd_timer_enabled,
)
from anidm.tracked import TrackedStore


def make_info(anilist_id, title="Test Show", **overrides):
    data = dict(
        anilist_id=anilist_id,
        title=title,
        romaji=title,
        english=title,
        year=2024,
        season="SPRING",
        episodes=12,
        score=80,
        genres=["Action"],
        cover_url="https://example.com/large.jpg",
        cover_url_large="https://example.com/xl.jpg",
        format="TV",
        description="desc",
    )
    data.update(overrides)
    return AnimeInfo(**data)


class _FakeBackend:
    def __init__(
        self,
        hits=None,
        episodes=None,
        fail_search=False,
        fail_list=False,
    ):
        self.hits = list(hits or [])
        self.episodes = list(episodes or [])
        self.fail_search = fail_search
        self.fail_list = fail_list
        self.search_queries = []
        self.list_calls = []
        self.download_calls = []

    def search(self, query):
        self.search_queries.append(query)
        if self.fail_search:
            raise RuntimeError("search failed")
        return list(self.hits)

    def list_episodes(self, anime):
        self.list_calls.append(anime.slug)
        if self.fail_list:
            raise RuntimeError("list failed")
        return list(self.episodes)

    def library_path(self, anime, episode, dest_dir, layout="jellyfin"):
        return (
            Path(dest_dir)
            / "Shows"
            / anime.title
            / "Season 01"
            / f"{anime.title} S01E{int(episode.number):02d}.mp4"
        )

    def download(
        self,
        anime,
        episode,
        dest_dir,
        on_progress=None,
        on_proc=None,
        layout="jellyfin",
        audio="jpn",
        quality="best",
    ):
        dest = Path(
            self.library_path(anime, episode, dest_dir, layout=layout)
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"fake video")
        self.download_calls.append(
            {
                "anime": anime,
                "episode": episode,
                "dest_dir": dest_dir,
                "layout": layout,
                "audio": audio,
                "quality": quality,
            }
        )
        return str(dest)


def _episodes(numbers):
    return [
        Episode(number=number, session=f"e{number}", duration="24:00", audio="jpn")
        for number in numbers
    ]


class TestMatchShowOnBackend(unittest.TestCase):
    def test_prefers_exact_anilist_id_match(self):
        info = make_info(154587, title="Frieren: Beyond Journey's End")
        hits = [
            Anime(
                slug="wrong",
                title="Frieren: Beyond Journey's End",
                episodes=28,
                year=2023,
                anilist_id=999,
            ),
            Anime(
                slug="right",
                title="Some Other Localized Name",
                episodes=28,
                year=2023,
                anilist_id=154587,
            ),
        ]
        backend = _FakeBackend(hits=hits)
        matched = match_show_on_backend(info, backend)
        self.assertIsNotNone(matched)
        self.assertEqual(matched.slug, "right")
        self.assertIn("Frieren: Beyond Journey's End", backend.search_queries)

    def test_title_fallback_uses_similarity_and_bonuses(self):
        info = make_info(
            100,
            title="Frieren: Beyond Journey's End",
            romaji="Frieren: Beyond Journey's End",
            english="Frieren: Beyond Journey's End",
            year=2023,
            episodes=28,
        )
        hits = [
            Anime(
                slug="no-bonus",
                title="Frieren: Beyond Journey End",
                episodes=12,
                year=1999,
                anilist_id=None,
            ),
            Anime(
                slug="with-bonus",
                title="Frieren: Beyond Journey End",
                episodes=28,
                year=2023,
                anilist_id=None,
            ),
        ]
        backend = _FakeBackend(hits=hits)
        matched = match_show_on_backend(info, backend)
        self.assertIsNotNone(matched)
        self.assertEqual(matched.slug, "with-bonus")

    def test_near_title_match_passes_threshold(self):
        info = make_info(
            101,
            title="Frieren: Beyond Journey's End",
            romaji="Frieren: Beyond Journey's End",
            english="Frieren: Beyond Journey's End",
            year=2023,
            episodes=28,
        )
        backend = _FakeBackend(
            hits=[
                Anime(
                    slug="close",
                    title="Frieren Beyond Journeys End",
                    episodes=28,
                    year=2023,
                    anilist_id=None,
                )
            ]
        )
        matched = match_show_on_backend(info, backend)
        self.assertIsNotNone(matched)
        self.assertEqual(matched.slug, "close")

    def test_miss_returns_none(self):
        info = make_info(102, title="Frieren: Beyond Journey's End")
        backend = _FakeBackend(
            hits=[
                Anime(
                    slug="other",
                    title="Completely Different Story",
                    episodes=12,
                    year=1999,
                    anilist_id=None,
                )
            ]
        )
        self.assertIsNone(match_show_on_backend(info, backend))

    def test_empty_hits_and_search_exception_return_none(self):
        info = make_info(103, title="Test Show")
        self.assertIsNone(match_show_on_backend(info, _FakeBackend()))
        self.assertIsNone(
            match_show_on_backend(info, _FakeBackend(fail_search=True))
        )


class TestFindMissingEpisodes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "library"

    def test_skips_already_downloaded_and_filters_specials(self):
        info = make_info(200, title="Test Show")
        anime = Anime(
            slug="show-1",
            title="Test Show",
            episodes=3,
            year=2024,
            anilist_id=200,
        )
        episodes = _episodes([1, 2, 3]) + _episodes([0, "Special"])
        backend = _FakeBackend(hits=[anime], episodes=episodes)
        existing = backend.library_path(anime, episodes[0], self.root)
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_bytes(b"already there")

        actions = find_missing_episodes([info], backend, self.root)
        self.assertEqual([a.episode.number for a in actions], [2, 3])
        for action in actions:
            self.assertIsInstance(action, SyncAction)
            self.assertIs(action.info, info)
            self.assertIs(action.backend, backend)
            self.assertEqual(action.anime.slug, "show-1")
            self.assertEqual(
                action.dest_path,
                backend.library_path(action.anime, action.episode, self.root),
            )
            self.assertFalse(action.dest_path.exists())

    def test_falls_back_to_secondary_backend_when_primary_fails(self):
        info = make_info(201, title="Fallback Show")
        primary = _FakeBackend(fail_search=True)
        fallback_hit = Anime(
            slug="fb-show",
            title="Fallback Show",
            episodes=2,
            year=2024,
            anilist_id=201,
        )
        fallback = _FakeBackend(
            hits=[fallback_hit], episodes=_episodes([1, 2])
        )

        actions = find_missing_episodes(
            [info],
            primary,
            self.root,
            fallback_backend=fallback,
            auto_fallback=True,
        )
        self.assertEqual([a.episode.number for a in actions], [1, 2])
        self.assertTrue(all(a.backend is fallback for a in actions))
        self.assertTrue(all(a.anime.slug == "fb-show" for a in actions))

        none_actions = find_missing_episodes(
            [info],
            primary,
            self.root,
            fallback_backend=fallback,
            auto_fallback=False,
        )
        self.assertEqual(none_actions, [])

    def test_falls_back_when_primary_episode_listing_fails(self):
        info = make_info(202, title="List Fail Show")
        primary_hit = Anime(
            slug="p-show",
            title="List Fail Show",
            episodes=1,
            year=2024,
            anilist_id=202,
        )
        primary = _FakeBackend(hits=[primary_hit], fail_list=True)
        fallback_hit = Anime(
            slug="fb-show",
            title="List Fail Show",
            episodes=1,
            year=2024,
            anilist_id=202,
        )
        fallback = _FakeBackend(
            hits=[fallback_hit], episodes=_episodes([1])
        )
        actions = find_missing_episodes(
            [info],
            primary,
            self.root,
            fallback_backend=fallback,
            auto_fallback=True,
        )
        self.assertEqual(len(actions), 1)
        self.assertIs(actions[0].backend, fallback)


class TestRunSync(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "library"
        self.store_path = Path(self.tmp.name) / "tracked.json"
        self.store = TrackedStore(path=self.store_path)
        self.info = make_info(300, title="Sync Show")
        self.store.add(self.info)
        self.anime = Anime(
            slug="sync-show",
            title="Sync Show",
            episodes=2,
            year=2024,
            anilist_id=300,
        )
        self.episodes = _episodes([1, 2])

    def test_run_sync_dry_run_reports_without_downloading(self):
        primary = _FakeBackend(hits=[self.anime], episodes=self.episodes)
        fallback = _FakeBackend()
        cfg = AppConfig(
            library_dir=str(self.root),
            backend="animepahe",
            auto_fallback_backend=False,
        )
        with mock.patch("anidm.sync.write_sidecar") as sidecar, mock.patch(
            "anidm.sync.embed_chapters"
        ) as embed:
            summary = run_sync(
                dry_run=True,
                config=cfg,
                tracked_store=self.store,
                backends={"animepahe": primary, "ani-cli": fallback},
            )
        self.assertEqual(
            summary,
            {
                "checked": 1,
                "found": 2,
                "downloaded": 0,
                "embedded": 0,
                "errors": [],
            },
        )
        self.assertEqual(primary.download_calls, [])
        sidecar.assert_not_called()
        embed.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_run_sync_downloads_embeds_chapters_and_scans_jellyfin(self):
        primary = _FakeBackend(hits=[self.anime], episodes=[self.episodes[0]])
        fallback = _FakeBackend()
        cfg = AppConfig(
            library_dir=str(self.root),
            backend="animepahe",
            library_layout="jellyfin",
            audio_default="eng",
            quality_default="720p",
            auto_fallback_backend=False,
            embed_intro_chapters=True,
            jellyfin_sync_enabled=True,
            jellyfin_url="http://jellyfin:8096",
            jellyfin_api_key="secret",
            jellyfin_user_id="user-1",
        )

        jf_calls = []

        class _FakeJellyfin:
            def __init__(self, server_url, api_key, user_id=""):
                jf_calls.append(("init", server_url, api_key, user_id))

            def trigger_library_scan(self):
                jf_calls.append(("scan",))
                return True

        skip_result = mock.Mock(intro=(10.0, 30.0), outro=None)
        with mock.patch(
            "anidm.sync.has_intro_chapter", return_value=False
        ), mock.patch(
            "anidm.sync.lookup_skip_times", return_value=skip_result
        ) as lookup, mock.patch(
            "anidm.sync.embed_chapters", return_value=True
        ) as embed, mock.patch(
            "anidm.sync.JellyfinClient", _FakeJellyfin
        ):
            summary = run_sync(
                dry_run=False,
                config=cfg,
                tracked_store=self.store,
                backends={"animepahe": primary, "ani-cli": fallback},
            )

        self.assertEqual(summary["checked"], 1)
        self.assertEqual(summary["found"], 1)
        self.assertEqual(summary["downloaded"], 1)
        self.assertEqual(summary["embedded"], 1)
        self.assertEqual(summary["errors"], [])

        self.assertEqual(len(primary.download_calls), 1)
        call = primary.download_calls[0]
        self.assertEqual(call["layout"], "jellyfin")
        self.assertEqual(call["audio"], "eng")
        self.assertEqual(call["quality"], "720p")

        dest = primary.library_path(
            self.anime, self.episodes[0], self.root, layout="jellyfin"
        )
        self.assertTrue(dest.is_file())
        sidecar_info = read_sidecar(dest.parent)
        self.assertIsNotNone(sidecar_info)
        self.assertEqual(sidecar_info.anilist_id, 300)

        lookup.assert_called_once_with(300, 1)
        embed.assert_called_once()
        self.assertEqual(embed.call_args.kwargs["intro"], (10.0, 30.0))
        self.assertIsNone(embed.call_args.kwargs["outro"])

        reloaded = TrackedStore(path=self.store_path)
        self.assertGreater(reloaded._entries["300"]["last_checked_at"], 0.0)

        self.assertEqual(
            jf_calls,
            [
                ("init", "http://jellyfin:8096", "secret", "user-1"),
                ("scan",),
            ],
        )


class TestSystemdUnits(unittest.TestCase):
    def test_render_systemd_units(self):
        service, timer = render_systemd_units(python_exe="/usr/bin/python3")
        self.assertIn("[Unit]", service)
        self.assertIn("[Service]", service)
        self.assertIn("Type=oneshot", service)
        self.assertIn(
            "ExecStart=/usr/bin/python3 -m anidm.sync", service
        )

        self.assertIn("[Unit]", timer)
        self.assertIn("[Timer]", timer)
        self.assertIn("OnCalendar=hourly", timer)
        self.assertIn("Persistent=true", timer)
        self.assertIn("Unit=anidm-sync.service", timer)
        self.assertIn("[Install]", timer)
        self.assertIn("WantedBy=timers.target", timer)

    def test_cli_print_systemd(self):
        out = io.StringIO()
        with mock.patch(
            "anidm.sync.render_systemd_units",
            return_value=("SERVICE-UNIT\n", "TIMER-UNIT\n"),
        ):
            with redirect_stdout(out):
                rc = sync.main(["--print-systemd"])
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("SERVICE-UNIT", text)
        self.assertIn("TIMER-UNIT", text)
        self.assertIn("anidm-sync.service", text)
        self.assertIn("anidm-sync.timer", text)

    def test_cli_dry_run_calls_run_sync(self):
        out = io.StringIO()
        summary = {
            "checked": 1,
            "found": 0,
            "downloaded": 0,
            "embedded": 0,
            "errors": [],
        }
        with mock.patch("anidm.sync.run_sync", return_value=summary) as run:
            with redirect_stdout(out):
                rc = sync.main(["--dry-run"])
        self.assertEqual(rc, 0)
        run.assert_called_once_with(dry_run=True)
        self.assertIn("Checked 1 tracked shows", out.getvalue())


class TestSystemdTimerManagement(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.unit_dir = Path(self.tmp.name) / "systemd" / "user"

    def _ok_result(self):
        return mock.Mock(returncode=0, stdout="", stderr="")

    def test_set_enabled_without_systemctl_writes_units(self):
        ok, msg = set_systemd_timer_enabled(
            True,
            unit_dir=self.unit_dir,
            python_exe="/usr/bin/python3",
            run_systemctl=False,
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "Hourly background sync enabled")
        service_path = self.unit_dir / "anidm-sync.service"
        timer_path = self.unit_dir / "anidm-sync.timer"
        self.assertTrue(service_path.is_file())
        self.assertTrue(timer_path.is_file())
        service, timer = render_systemd_units("/usr/bin/python3")
        self.assertEqual(service_path.read_text(encoding="utf-8"), service)
        self.assertEqual(timer_path.read_text(encoding="utf-8"), timer)
        self.assertTrue(
            is_systemd_timer_enabled(self.unit_dir, run_systemctl=False)
        )

    def test_set_disabled_without_systemctl_removes_units(self):
        set_systemd_timer_enabled(
            True,
            unit_dir=self.unit_dir,
            python_exe="/usr/bin/python3",
            run_systemctl=False,
        )
        ok, msg = set_systemd_timer_enabled(
            False, unit_dir=self.unit_dir, run_systemctl=False
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "Background sync disabled")
        self.assertFalse((self.unit_dir / "anidm-sync.service").exists())
        self.assertFalse((self.unit_dir / "anidm-sync.timer").exists())
        self.assertFalse(
            is_systemd_timer_enabled(self.unit_dir, run_systemctl=False)
        )

    def test_set_enabled_with_mocked_systemctl(self):
        with mock.patch(
            "anidm.sync.subprocess.run", return_value=self._ok_result()
        ) as run:
            ok, msg = set_systemd_timer_enabled(
                True,
                unit_dir=self.unit_dir,
                python_exe="/usr/bin/python3",
            )
        self.assertTrue(ok)
        self.assertEqual(msg, "Hourly background sync enabled")
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(
            commands,
            [
                ["systemctl", "--user", "daemon-reload"],
                [
                    "systemctl",
                    "--user",
                    "enable",
                    "--now",
                    "anidm-sync.timer",
                ],
            ],
        )

    def test_set_enabled_systemctl_failure_returns_stderr(self):
        result = mock.Mock(returncode=1, stdout="", stderr="Failed to enable unit")
        with mock.patch("anidm.sync.subprocess.run", return_value=result):
            ok, msg = set_systemd_timer_enabled(
                True,
                unit_dir=self.unit_dir,
                python_exe="/usr/bin/python3",
            )
        self.assertFalse(ok)
        self.assertEqual(msg, "Failed to enable unit")

    def test_set_disabled_with_mocked_systemctl(self):
        set_systemd_timer_enabled(
            True,
            unit_dir=self.unit_dir,
            python_exe="/usr/bin/python3",
            run_systemctl=False,
        )
        with mock.patch(
            "anidm.sync.subprocess.run", return_value=self._ok_result()
        ) as run:
            ok, msg = set_systemd_timer_enabled(
                False, unit_dir=self.unit_dir
            )
        self.assertTrue(ok)
        self.assertEqual(msg, "Background sync disabled")
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(
            commands,
            [
                [
                    "systemctl",
                    "--user",
                    "disable",
                    "--now",
                    "anidm-sync.timer",
                ],
                ["systemctl", "--user", "daemon-reload"],
            ],
        )
        self.assertFalse((self.unit_dir / "anidm-sync.service").exists())
        self.assertFalse((self.unit_dir / "anidm-sync.timer").exists())

    def test_is_systemd_timer_enabled_with_mocked_systemctl(self):
        self.assertFalse(
            is_systemd_timer_enabled(self.unit_dir, run_systemctl=True)
        )
        self.unit_dir.mkdir(parents=True, exist_ok=True)
        (self.unit_dir / "anidm-sync.timer").write_text(
            "[Timer]\n", encoding="utf-8"
        )
        with mock.patch(
            "anidm.sync.subprocess.run", return_value=mock.Mock(returncode=0)
        ) as run:
            self.assertTrue(
                is_systemd_timer_enabled(self.unit_dir, run_systemctl=True)
            )
            self.assertEqual(
                run.call_args.args[0],
                ["systemctl", "--user", "is-enabled", "anidm-sync.timer"],
            )
        with mock.patch(
            "anidm.sync.subprocess.run", return_value=mock.Mock(returncode=1)
        ):
            self.assertFalse(
                is_systemd_timer_enabled(self.unit_dir, run_systemctl=True)
            )
        with mock.patch(
            "anidm.sync.subprocess.run", side_effect=FileNotFoundError
        ):
            self.assertTrue(
                is_systemd_timer_enabled(self.unit_dir, run_systemctl=True)
            )
        self.assertTrue(
            is_systemd_timer_enabled(self.unit_dir, run_systemctl=False)
        )


if __name__ == "__main__":
    unittest.main()
