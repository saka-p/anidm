"""Manual backend-entry picker page."""

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk


class PickerPage(Adw.NavigationPage):
    def __init__(self, window, info, episode_page, backend=None):
        super().__init__(title="Pick the right anime")
        self.window = window
        self.info = info
        self.episode_page = episode_page
        self.backend = backend or window.backend

        self.entry = Gtk.SearchEntry()
        self.entry.set_placeholder_text(f"Search {self.backend.name} directly…")
        self.entry.set_text(info.english or info.romaji or "")
        self.entry.connect("activate", self._on_search)

        self.spinner = Gtk.Spinner()

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.add_css_class("boxed-list")
        self.listbox.connect("row-activated", self._on_row)

        entry_clamp = Adw.Clamp()
        entry_clamp.set_maximum_size(760)
        entry_clamp.set_child(self.entry)

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(760)
        clamp.set_child(self.listbox)
        scroller.set_child(clamp)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(20)
        box.set_margin_start(28)
        box.set_margin_end(28)
        box.set_margin_bottom(24)
        box.append(entry_clamp)
        box.append(self.spinner)
        box.append(scroller)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        toolbar.set_content(box)
        self.set_child(toolbar)

        self._search(self.entry.get_text())

    def _on_search(self, entry):
        self._search(entry.get_text().strip())

    def _search(self, query):
        if not query:
            return
        self.spinner.start()
        threading.Thread(target=self._do_search, args=(query,), daemon=True).start()

    def _do_search(self, query):
        try:
            results = self.backend.search(query)
        except Exception:
            results = []
        GLib.idle_add(self._show, results)

    def _show(self, results):
        self.spinner.stop()
        row = self.listbox.get_first_child()
        while row is not None:
            self.listbox.remove(row)
            row = self.listbox.get_first_child()

        if not results:
            empty = Adw.ActionRow()
            empty.set_title("No results")
            self.listbox.append(empty)
            return

        for anime in results:
            r = Adw.ActionRow()
            r.set_activatable(True)
            r.set_title(anime.title)
            bits = []
            if anime.year:
                bits.append(str(anime.year))
            if getattr(anime, "season", None):
                bits.append(anime.season)
            if anime.episodes:
                bits.append(f"{anime.episodes} eps")
            if bits:
                r.set_subtitle(" · ".join(bits))
            r._anime = anime
            self.listbox.append(r)

    def _on_row(self, _listbox, row):
        anime = getattr(row, "_anime", None)
        if anime is None:
            return
        self.window.navview.pop()
        self.episode_page.load_from_anime(anime)
