"""Library grid view for downloaded anime."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, Pango

from ..library import scan_library
from ..metadata.anilist import AnimeInfo
from .episode_page import EpisodePage
from .widgets import COVER_H, COVER_W


class LibraryView(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window

        self.flowbox = Gtk.FlowBox()
        self.flowbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.flowbox.set_valign(Gtk.Align.START)
        self.flowbox.set_homogeneous(True)
        self.flowbox.set_column_spacing(12)
        self.flowbox.set_row_spacing(12)
        self.flowbox.set_min_children_per_line(2)
        self.flowbox.set_max_children_per_line(999)
        self.flowbox.set_margin_top(12)
        self.flowbox.set_margin_bottom(12)
        self.flowbox.set_margin_start(12)
        self.flowbox.set_margin_end(12)
        self.flowbox.connect("child-activated", self._on_tile_activated)

        grid_scroller = Gtk.ScrolledWindow()
        grid_scroller.set_vexpand(True)
        grid_scroller.set_child(self.flowbox)

        self.empty = Adw.StatusPage()
        self.empty.set_icon_name("folder-videos-symbolic")
        self.empty.set_title("No downloads yet")
        self.empty.set_description("Anime you download will show up here.")

        self.stack = Gtk.Stack()
        self.stack.add_named(grid_scroller, "grid")
        self.stack.add_named(self.empty, "empty")
        self.append(self.stack)

    def refresh(self):
        child = self.flowbox.get_first_child()
        while child is not None:
            self.flowbox.remove(child)
            child = self.flowbox.get_first_child()

        series = self._scan()
        if not series:
            self.stack.set_visible_child_name("empty")
            return
        self.stack.set_visible_child_name("grid")
        for name, path, count, info in series:
            self.flowbox.insert(self._make_tile(name, path, count, info), -1)

    def _scan(self):
        return scan_library(self.window.library_dir, layout=self.window.library_layout)

    def _make_tile(self, name, path, count, info):
        cover_wrap = Gtk.Box()
        cover_wrap.add_css_class("cover")
        cover_wrap.set_overflow(Gtk.Overflow.HIDDEN)
        cover_wrap.set_size_request(COVER_W, COVER_H)
        cover_wrap.set_halign(Gtk.Align.CENTER)

        if info is not None:
            picture = Gtk.Picture()
            picture.set_size_request(COVER_W, COVER_H)
            cover_wrap.append(picture)
            self.window.cover_pool.submit(self.window._load_cover, info, picture)
        else:
            icon = Gtk.Image(icon_name="video-x-generic-symbolic")
            icon.set_pixel_size(96)
            icon.add_css_class("dim-label")
            icon.set_halign(Gtk.Align.CENTER)
            icon.set_valign(Gtk.Align.CENTER)
            icon.set_hexpand(True)
            icon.set_vexpand(True)
            cover_wrap.append(icon)

        title = Gtk.Label(label=(info.title if info else name))
        title.set_wrap(True)
        title.set_lines(2)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_justify(Gtk.Justification.CENTER)
        title.set_max_width_chars(18)
        title.set_width_chars(18)
        title.set_valign(Gtk.Align.START)

        is_movie = path.parent.name == "Movies"
        watch_store = getattr(self.window, "watch_store", None)
        watched_count = watch_store.watched_count_in(path) if watch_store else 0
        if is_movie:
            latest = watch_store.latest_in(path) if watch_store else None
            if watched_count > 0:
                sub_text = "Movie · Watched"
            elif latest is not None and not latest.watched and latest.position_sec >= 5.0:
                sub_text = "Movie · In progress"
            else:
                sub_text = "Movie"
        elif watched_count > 0:
            sub_text = f"{watched_count}/{count} watched"
        else:
            sub_text = f"{count} episode{'s' if count != 1 else ''}"
        sub = Gtk.Label(label=sub_text)
        sub.add_css_class("dim-label")
        sub.add_css_class("caption")

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.append(cover_wrap)
        card.append(title)
        card.append(sub)
        card.info = info
        card.series_name = name
        card.series_path = str(path)
        return card

    def _on_tile_activated(self, _flowbox, child):
        card = child.get_child()
        info = getattr(card, "info", None)
        if info is None:
            info = AnimeInfo(
                anilist_id=None,
                title=card.series_name,
                romaji=card.series_name,
                english=card.series_name,
                year=None,
                season=None,
                episodes=None,
                score=None,
                genres=[],
                cover_url=None,
                cover_url_large=None,
                format=None,
                description=None,
            )
        self.window.navview.push(EpisodePage(self.window, info))
