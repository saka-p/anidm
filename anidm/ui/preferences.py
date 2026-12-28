"""Preferences dialog (Adw.PreferencesDialog) wired to AppConfig."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk

from ..config import VALID_AUDIO, VALID_BACKENDS, VALID_LAYOUTS, VALID_PLAYER_MODES

LAYOUT_LABELS = ("Jellyfin (Shows / Movies)", "Flat (One folder per title)")
AUDIO_LABELS = ("Japanese (Sub)", "English (Dub)")
PLAYER_LABELS = ("System Default", "Custom Command")
BACKEND_LABELS = ("Animepahe", "ani-cli (Fast, no FlareSolverr)")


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
