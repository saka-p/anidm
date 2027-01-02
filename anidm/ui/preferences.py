"""Preferences dialog (Adw.PreferencesDialog) wired to AppConfig."""

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk

from ..anilist_sync import AniListSyncClient
from ..config import (
    MAX_CONCURRENT_MAX,
    MAX_CONCURRENT_MIN,
    VALID_AUDIO,
    VALID_BACKENDS,
    VALID_INTRO_SKIP_MODES,
    VALID_LAYOUTS,
    VALID_PLAYER_MODES,
    VALID_QUALITIES,
)
from ..jellyfin_sync import JellyfinClient
from ..sync import is_systemd_timer_enabled, set_systemd_timer_enabled

LAYOUT_LABELS = ("Jellyfin (Shows / Movies)", "Flat (One folder per title)")
AUDIO_LABELS = ("Japanese (Sub)", "English (Dub)")
QUALITY_LABELS = ("Best Available", "1080p", "720p", "480p")
PLAYER_LABELS = ("System Default", "Custom Command")
BACKEND_LABELS = ("Animepahe", "ani-cli (Fast, no FlareSolverr)")
INTRO_SKIP_LABELS = (
    "Show Skip Button (Click / Tab)",
    "Auto-Skip Intros",
    "Off",
)


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, window):
        super().__init__(title="Preferences")
        self.window = window
        cfg = window.config

        page = Adw.PreferencesPage(
            title="General",
            icon_name="preferences-system-symbolic",
        )

        lib_group = Adw.PreferencesGroup(
            title="Library",
            description="Changes apply to new downloads and library scanning without moving existing files.",
        )

        self.dir_row = Adw.ActionRow(
            title="Download Folder",
            subtitle=cfg.library_dir,
        )
        choose_btn = Gtk.Button(label="Choose…")
        choose_btn.set_valign(Gtk.Align.CENTER)
        choose_btn.connect("clicked", self._on_choose_dir)
        self.dir_row.add_suffix(choose_btn)
        lib_group.add(self.dir_row)

        self.layout_row = Adw.ComboRow(
            title="Folder Layout",
            model=Gtk.StringList.new(list(LAYOUT_LABELS)),
        )
        self.layout_row.set_selected(
            VALID_LAYOUTS.index(cfg.library_layout)
            if cfg.library_layout in VALID_LAYOUTS
            else 0
        )
        self.layout_row.connect("notify::selected", self._on_layout_changed)
        lib_group.add(self.layout_row)
        page.add(lib_group)

        play_group = Adw.PreferencesGroup(title="Playback &amp; Downloads")

        self.backend_row = Adw.ComboRow(
            title="Primary Source",
            model=Gtk.StringList.new(list(BACKEND_LABELS)),
        )
        self.backend_row.set_selected(
            VALID_BACKENDS.index(cfg.backend)
            if cfg.backend in VALID_BACKENDS
            else 0
        )
        self.backend_row.connect("notify::selected", self._on_backend_changed)
        play_group.add(self.backend_row)

        self.fallback_row = Adw.SwitchRow(
            title="Auto-fallback to secondary source",
            subtitle="Try the alternate backend automatically when a show or mirror fails",
            active=cfg.auto_fallback_backend,
        )
        self.fallback_row.connect("notify::active", self._on_fallback_changed)
        play_group.add(self.fallback_row)

        self.audio_row = Adw.ComboRow(
            title="Preferred Audio",
            model=Gtk.StringList.new(list(AUDIO_LABELS)),
        )
        self.audio_row.set_selected(
            VALID_AUDIO.index(cfg.audio_default)
            if cfg.audio_default in VALID_AUDIO
            else 0
        )
        self.audio_row.connect("notify::selected", self._on_audio_changed)
        play_group.add(self.audio_row)

        self.quality_row = Adw.ComboRow(
            title="Preferred Quality",
            model=Gtk.StringList.new(list(QUALITY_LABELS)),
        )
        self.quality_row.set_selected(
            VALID_QUALITIES.index(cfg.quality_default)
            if cfg.quality_default in VALID_QUALITIES
            else 0
        )
        self.quality_row.connect("notify::selected", self._on_quality_changed)
        play_group.add(self.quality_row)

        self.concurrent_row = Adw.SpinRow.new_with_range(
            MAX_CONCURRENT_MIN, MAX_CONCURRENT_MAX, 1
        )
        self.concurrent_row.set_title("Concurrent downloads")
        self.concurrent_row.set_subtitle("Number of episodes to download at the same time")
        self.concurrent_row.set_value(cfg.max_concurrent_downloads)
        self.concurrent_row.connect("notify::value", self._on_concurrent_changed)
        play_group.add(self.concurrent_row)

        self.auto_sync_row = Adw.SwitchRow(
            title="Auto-download tracked shows on launch",
            subtitle="Check shows marked Auto-Download for newly aired episodes when Ani-dm opens",
            active=cfg.auto_sync_tracked_on_launch,
        )
        self.auto_sync_row.connect("notify::active", self._on_auto_sync_changed)
        play_group.add(self.auto_sync_row)

        self._syncing_timer_toggle = False
        timer_enabled = is_systemd_timer_enabled()
        self.systemd_timer_row = Adw.SwitchRow(
            title="Hourly background sync (systemd)",
            subtitle=(
                "Enabled via ~/.config/systemd/user/anidm-sync.timer"
                if timer_enabled
                else "Install a systemd user timer to download new tracked episodes hourly"
            ),
            active=timer_enabled,
        )
        self.systemd_timer_row.connect(
            "notify::active", self._on_systemd_timer_changed
        )
        play_group.add(self.systemd_timer_row)

        self.player_mode_row = Adw.ComboRow(
            title="Video Player",
            model=Gtk.StringList.new(list(PLAYER_LABELS)),
        )
        self.player_mode_row.set_selected(
            VALID_PLAYER_MODES.index(cfg.player_mode)
            if cfg.player_mode in VALID_PLAYER_MODES
            else 0
        )
        self.player_mode_row.connect("notify::selected", self._on_player_mode_changed)
        play_group.add(self.player_mode_row)

        self.player_cmd_row = Adw.EntryRow(title="Custom Player Command")
        self.player_cmd_row.set_text(cfg.player_command or "")
        self.player_cmd_row.set_sensitive(cfg.player_mode == "custom")
        self.player_cmd_row.connect("changed", self._on_player_cmd_changed)
        play_group.add(self.player_cmd_row)

        self.confirm_del_row = Adw.SwitchRow(
            title="Confirm before deleting episodes",
            active=cfg.confirm_delete,
        )
        self.confirm_del_row.connect("notify::active", self._on_confirm_del_changed)
        play_group.add(self.confirm_del_row)

        page.add(play_group)

        intro_group = Adw.PreferencesGroup(
            title="Intro &amp; Outro Skipping",
            description="Skip openings in mpv and embed standard Intro/Outro MP4 chapters for Jellyfin.",
        )

        self.intro_skip_row = Adw.ComboRow(
            title="Intro Skipper (mpv)",
            model=Gtk.StringList.new(list(INTRO_SKIP_LABELS)),
        )
        self.intro_skip_row.set_selected(
            VALID_INTRO_SKIP_MODES.index(cfg.intro_skip_mode)
            if cfg.intro_skip_mode in VALID_INTRO_SKIP_MODES
            else 0
        )
        self.intro_skip_row.connect("notify::selected", self._on_intro_skip_changed)
        intro_group.add(self.intro_skip_row)

        self.embed_chapters_row = Adw.SwitchRow(
            title="Embed Intro/Outro MP4 chapters",
            subtitle="Losslessly mux Intro &amp; Outro chapters into new downloads for Jellyfin",
            active=cfg.embed_intro_chapters,
        )
        self.embed_chapters_row.connect(
            "notify::active", self._on_embed_chapters_changed
        )
        intro_group.add(self.embed_chapters_row)

        page.add(intro_group)

        jf_group = Adw.PreferencesGroup(
            title="Jellyfin Server Sync",
            description="Two-way watch history sync with your Jellyfin server (generate an API key in Jellyfin Dashboard -> API Keys).",
        )

        self.jf_enable_row = Adw.SwitchRow(
            title="Enable Jellyfin watch sync",
            subtitle="Keep Continue Watching &amp; watched marks synced between Ani-dm and TV/Jellyfin",
            active=cfg.jellyfin_sync_enabled,
        )
        self.jf_enable_row.connect("notify::active", self._on_jf_enable_changed)
        jf_group.add(self.jf_enable_row)

        self.jf_url_row = Adw.EntryRow(title="Server URL (e.g. http://localhost:8096)")
        self.jf_url_row.set_text(cfg.jellyfin_url or "")
        self.jf_url_row.connect("changed", self._on_jf_url_changed)
        jf_group.add(self.jf_url_row)

        self.jf_key_row = Adw.PasswordEntryRow(title="API Key")
        self.jf_key_row.set_text(cfg.jellyfin_api_key or "")
        self.jf_key_row.connect("changed", self._on_jf_key_changed)
        jf_group.add(self.jf_key_row)

        self.jf_status_row = Adw.ActionRow(
            title="Connection",
            subtitle=(
                f"Connected (user ID: {cfg.jellyfin_user_id[:8]}…)"
                if cfg.jellyfin_user_id
                else "Not tested yet"
            ),
        )
        self.jf_test_btn = Gtk.Button(label="Test &amp; Connect")
        self.jf_test_btn.set_valign(Gtk.Align.CENTER)
        self.jf_test_btn.connect("clicked", self._on_jf_test)
        self.jf_status_row.add_suffix(self.jf_test_btn)

        self.jf_sync_btn = Gtk.Button(label="Sync Now")
        self.jf_sync_btn.add_css_class("suggested-action")
        self.jf_sync_btn.set_valign(Gtk.Align.CENTER)
        self.jf_sync_btn.connect("clicked", self._on_jf_sync_now)
        self.jf_status_row.add_suffix(self.jf_sync_btn)
        jf_group.add(self.jf_status_row)

        page.add(jf_group)

        al_group = Adw.PreferencesGroup(
            title="AniList Account Sync",
            description="Sync watched episode progress and Plan to Watch bookmarks with your AniList profile using a personal access token.",
        )

        self.al_enable_row = Adw.SwitchRow(
            title="Enable AniList sync",
            subtitle="Push watched episodes and sync Plan to Watch list automatically",
            active=cfg.anilist_sync_enabled,
        )
        self.al_enable_row.connect("notify::active", self._on_al_enable_changed)
        al_group.add(self.al_enable_row)

        self.al_token_row = Adw.PasswordEntryRow(title="AniList Access Token")
        self.al_token_row.set_text(cfg.anilist_token or "")
        self.al_token_row.connect("changed", self._on_al_token_changed)
        al_group.add(self.al_token_row)

        self.al_status_row = Adw.ActionRow(
            title="Account",
            subtitle=(
                f"Connected as {cfg.anilist_username}"
                if cfg.anilist_username
                else "Not connected yet"
            ),
        )
        self.al_test_btn = Gtk.Button(label="Test &amp; Connect")
        self.al_test_btn.set_valign(Gtk.Align.CENTER)
        self.al_test_btn.connect("clicked", self._on_al_test)
        self.al_status_row.add_suffix(self.al_test_btn)

        self.al_sync_btn = Gtk.Button(label="Sync Bookmarks")
        self.al_sync_btn.add_css_class("suggested-action")
        self.al_sync_btn.set_valign(Gtk.Align.CENTER)
        self.al_sync_btn.connect("clicked", self._on_al_sync_now)
        self.al_status_row.add_suffix(self.al_sync_btn)
        al_group.add(self.al_status_row)

        page.add(al_group)

        watch_group = Adw.PreferencesGroup(
            title="Continue Watching &amp; History",
            description="Tracks playback automatically from MPRIS-compatible players like mpv and VLC.",
        )

        self.track_watch_row = Adw.SwitchRow(
            title="Track watch history",
            subtitle="Record playback progress and update Continue Watching",
            active=cfg.track_watch_history,
        )
        self.track_watch_row.connect("notify::active", self._on_track_watch_changed)
        watch_group.add(self.track_watch_row)

        self.home_continue_row = Adw.SwitchRow(
            title="Show Continue Watching on Home",
            active=cfg.show_continue_on_home,
        )
        self.home_continue_row.connect("notify::active", self._on_home_continue_changed)
        watch_group.add(self.home_continue_row)

        self.threshold_row = Adw.SpinRow.new_with_range(50, 99, 1)
        self.threshold_row.set_title("Auto-mark watched (%)")
        self.threshold_row.set_subtitle("Percentage of an episode watched before marking complete")
        self.threshold_row.set_value(cfg.watched_threshold)
        self.threshold_row.connect("notify::value", self._on_threshold_changed)
        watch_group.add(self.threshold_row)

        self.resume_min_row = Adw.SpinRow.new_with_range(0, 300, 5)
        self.resume_min_row.set_title("Minimum seconds before resume")
        self.resume_min_row.set_subtitle("Ignore brief playback shorter than this")
        self.resume_min_row.set_value(cfg.resume_min_seconds)
        self.resume_min_row.connect("notify::value", self._on_resume_min_changed)
        watch_group.add(self.resume_min_row)

        clear_row = Adw.ActionRow(
            title="Clear watch history",
            subtitle="Remove all saved resume positions and watched states",
        )
        clear_btn = Gtk.Button(label="Clear…")
        clear_btn.add_css_class("destructive-action")
        clear_btn.set_valign(Gtk.Align.CENTER)
        clear_btn.connect("clicked", self._on_clear_history)
        clear_row.add_suffix(clear_btn)
        watch_group.add(clear_row)

        page.add(watch_group)
        self.add(page)

    def _on_choose_dir(self, _btn):
        dialog = Gtk.FileDialog(title="Select Download Folder")
        current = self.window.config.library_path_obj()
        if current.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(current)))
        dialog.select_folder(self.window, None, self._on_folder_selected)

    def _on_folder_selected(self, dialog, result):
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is None or not folder.get_path():
            return
        new_path = folder.get_path()
        self.dir_row.set_subtitle(new_path)
        self.window.update_config(library_dir=new_path)

    def _on_layout_changed(self, row, _pspec):
        idx = row.get_selected()
        if 0 <= idx < len(VALID_LAYOUTS):
            self.window.update_config(library_layout=VALID_LAYOUTS[idx])

    def _on_backend_changed(self, row, _pspec):
        idx = row.get_selected()
        if 0 <= idx < len(VALID_BACKENDS):
            self.window.update_config(backend=VALID_BACKENDS[idx])

    def _on_fallback_changed(self, row, _pspec):
        self.window.update_config(auto_fallback_backend=row.get_active())

    def _on_audio_changed(self, row, _pspec):
        idx = row.get_selected()
        if 0 <= idx < len(VALID_AUDIO):
            self.window.update_config(audio_default=VALID_AUDIO[idx])

    def _on_quality_changed(self, row, _pspec):
        idx = row.get_selected()
        if 0 <= idx < len(VALID_QUALITIES):
            self.window.update_config(quality_default=VALID_QUALITIES[idx])

    def _on_concurrent_changed(self, row, _pspec):
        self.window.update_config(max_concurrent_downloads=int(row.get_value()))

    def _on_auto_sync_changed(self, row, _pspec):
        self.window.update_config(auto_sync_tracked_on_launch=row.get_active())

    def _on_systemd_timer_changed(self, row, _pspec):
        if self._syncing_timer_toggle:
            return
        want = row.get_active()
        row.set_sensitive(False)
        row.set_subtitle("Updating systemd user timer…")

        def worker():
            ok, msg = set_systemd_timer_enabled(want)
            GLib.idle_add(self._on_systemd_timer_done, want, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_systemd_timer_done(self, want, ok, msg):
        self.systemd_timer_row.set_sensitive(True)
        if ok:
            self.systemd_timer_row.set_subtitle(
                "Enabled via ~/.config/systemd/user/anidm-sync.timer"
                if want
                else "Background timer removed"
            )
            self.window.toasts.add_toast(Adw.Toast(title=msg))
        else:
            self._syncing_timer_toggle = True
            self.systemd_timer_row.set_active(not want)
            self._syncing_timer_toggle = False
            self.systemd_timer_row.set_subtitle(f"Error: {msg}")
        return False

    def _on_player_mode_changed(self, row, _pspec):
        idx = row.get_selected()
        if 0 <= idx < len(VALID_PLAYER_MODES):
            mode = VALID_PLAYER_MODES[idx]
            self.player_cmd_row.set_sensitive(mode == "custom")
            self.window.update_config(player_mode=mode)

    def _on_player_cmd_changed(self, row):
        self.window.update_config(player_command=row.get_text().strip())

    def _on_confirm_del_changed(self, row, _pspec):
        self.window.update_config(confirm_delete=row.get_active())

    def _on_intro_skip_changed(self, row, _pspec):
        idx = row.get_selected()
        if 0 <= idx < len(VALID_INTRO_SKIP_MODES):
            self.window.update_config(intro_skip_mode=VALID_INTRO_SKIP_MODES[idx])

    def _on_embed_chapters_changed(self, row, _pspec):
        self.window.update_config(embed_intro_chapters=row.get_active())

    def _on_jf_enable_changed(self, row, _pspec):
        self.window.update_config(jellyfin_sync_enabled=row.get_active())

    def _on_jf_url_changed(self, row):
        self.window.update_config(jellyfin_url=row.get_text().strip())

    def _on_jf_key_changed(self, row):
        self.window.update_config(jellyfin_api_key=row.get_text().strip())

    def _on_jf_test(self, _btn):
        url = self.jf_url_row.get_text().strip()
        key = self.jf_key_row.get_text().strip()
        if not url or not key:
            self.jf_status_row.set_subtitle("Enter Server URL and API Key first")
            return
        self.jf_test_btn.set_sensitive(False)
        self.jf_status_row.set_subtitle("Connecting…")

        def worker():
            client = JellyfinClient(url, key)
            ok, msg, users = client.test_connection()
            GLib.idle_add(self._on_jf_test_done, ok, msg, users)

        threading.Thread(target=worker, daemon=True).start()

    def _on_jf_test_done(self, ok, msg, users):
        self.jf_test_btn.set_sensitive(True)
        if ok:
            uid, uname = users[0] if users else ("", "")
            self.window.update_config(
                jellyfin_url=self.jf_url_row.get_text().strip(),
                jellyfin_api_key=self.jf_key_row.get_text().strip(),
                jellyfin_user_id=uid,
            )
            label = f"Connected to {msg}" + (f" ({uname})" if uname else "")
            self.jf_status_row.set_subtitle(label)
        else:
            self.jf_status_row.set_subtitle(f"Failed: {msg}")
        return False

    def _on_jf_sync_now(self, _btn):
        if not self.window.config.jellyfin_sync_enabled:
            self.jf_enable_row.set_active(True)
        self.window.sync_jellyfin_pull(silent=False)

    def _on_al_enable_changed(self, row, _pspec):
        self.window.update_config(anilist_sync_enabled=row.get_active())

    def _on_al_token_changed(self, row):
        self.window.update_config(anilist_token=row.get_text().strip())

    def _on_al_test(self, _btn):
        token = self.al_token_row.get_text().strip()
        if not token:
            self.al_status_row.set_subtitle("Enter an AniList Access Token first")
            return
        self.al_test_btn.set_sensitive(False)
        self.al_status_row.set_subtitle("Connecting to AniList…")

        def worker():
            client = AniListSyncClient(token)
            ok, msg, uid = client.test_connection()
            GLib.idle_add(self._on_al_test_done, ok, msg, uid)

        threading.Thread(target=worker, daemon=True).start()

    def _on_al_test_done(self, ok, msg, uid):
        self.al_test_btn.set_sensitive(True)
        if ok:
            self.window.update_config(
                anilist_token=self.al_token_row.get_text().strip(),
                anilist_username=msg,
                anilist_user_id=uid,
            )
            self.al_status_row.set_subtitle(f"Connected as {msg}")
        else:
            self.al_status_row.set_subtitle(f"Failed: {msg}")
        return False

    def _on_al_sync_now(self, _btn):
        if not self.window.config.anilist_sync_enabled:
            self.al_enable_row.set_active(True)
        self.window.sync_anilist_bookmarks(silent=False)

    def _on_track_watch_changed(self, row, _pspec):
        self.window.update_config(track_watch_history=row.get_active())

    def _on_home_continue_changed(self, row, _pspec):
        self.window.update_config(show_continue_on_home=row.get_active())

    def _on_threshold_changed(self, row, _pspec):
        self.window.update_config(watched_threshold=int(row.get_value()))

    def _on_resume_min_changed(self, row, _pspec):
        self.window.update_config(resume_min_seconds=int(row.get_value()))

    def _on_clear_history(self, _btn):
        dialog = Adw.MessageDialog(
            transient_for=self.window,
            heading="Clear all watch history?",
            body="This resets all resume timestamps and watched marks. Your downloaded files are not affected.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("clear", "Clear History")
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_clear_confirmed)
        dialog.present()

    def _on_clear_confirmed(self, _dialog, response):
        if response == "clear":
            self.window.clear_watch_history()
