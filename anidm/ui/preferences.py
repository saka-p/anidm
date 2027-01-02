"""Preferences dialog (Adw.PreferencesDialog) wired to AppConfig."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk

from ..config import (
    VALID_AUDIO,
    VALID_BACKENDS,
    VALID_INTRO_SKIP_MODES,
    VALID_LAYOUTS,
    VALID_PLAYER_MODES,
)

LAYOUT_LABELS = ("Jellyfin (Shows / Movies)", "Flat (One folder per title)")
AUDIO_LABELS = ("Japanese (Sub)", "English (Dub)")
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
            title="Download Source",
            model=Gtk.StringList.new(list(BACKEND_LABELS)),
        )
        self.backend_row.set_selected(
            VALID_BACKENDS.index(cfg.backend)
            if cfg.backend in VALID_BACKENDS
            else 0
        )
        self.backend_row.connect("notify::selected", self._on_backend_changed)
        play_group.add(self.backend_row)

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

    def _on_audio_changed(self, row, _pspec):
        idx = row.get_selected()
        if 0 <= idx < len(VALID_AUDIO):
            self.window.update_config(audio_default=VALID_AUDIO[idx])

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
