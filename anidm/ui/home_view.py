"""GNOME/libadwaita Home discovery view with horizontal anime shelves."""

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk, Pango

from ..library import scan_library
from ..metadata.anilist import current_anime_season
from .episode_page import EpisodePage
from .widgets import COVER_H, COVER_W


class HomeView(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self._loading = False
        self._loaded_once = False

        self.spinner = Adw.Spinner()
        self.spinner.set_size_request(36, 36)
        self.spinner.set_halign(Gtk.Align.CENTER)
        self.spinner.set_valign(Gtk.Align.CENTER)

        self.loading_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.loading_box.set_valign(Gtk.Align.CENTER)
        self.loading_box.set_halign(Gtk.Align.CENTER)
        self.loading_box.set_vexpand(True)
        loading_lbl = Gtk.Label(label="Loading recommendations…")
        loading_lbl.add_css_class("dim-label")
        self.loading_box.append(self.spinner)
        self.loading_box.append(loading_lbl)

        self.error_page = Adw.StatusPage()
        self.error_page.set_icon_name("network-offline-symbolic")
        self.error_page.set_title("Couldn't load Home")
        self.error_page.set_description("Check your internet connection and try again.")
        retry_btn = Gtk.Button(label="Try Again")
        retry_btn.add_css_class("suggested-action")
        retry_btn.add_css_class("pill")
        retry_btn.set_halign(Gtk.Align.CENTER)
        retry_btn.connect("clicked", lambda _b: self.load(force_refresh=True))
        self.error_page.set_child(retry_btn)

        self.shelves_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        self.shelves_box.set_margin_top(16)
        self.shelves_box.set_margin_bottom(24)
        self.shelves_box.set_margin_start(16)
        self.shelves_box.set_margin_end(16)

        header_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        welcome = Gtk.Label(label="Discover", xalign=0)
        welcome.add_css_class("title-1")
        welcome.set_hexpand(True)
        self.refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        self.refresh_btn.add_css_class("flat")
        self.refresh_btn.set_tooltip_text("Refresh Home")
        self.refresh_btn.set_valign(Gtk.Align.CENTER)
        self.refresh_btn.connect("clicked", lambda _b: self.load(force_refresh=True))
        header_row.append(welcome)
        header_row.append(self.refresh_btn)
        self.shelves_box.append(header_row)

        self.dynamic_shelves = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        self.shelves_box.append(self.dynamic_shelves)

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(self.shelves_box)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self.loading_box, "loading")
        self.stack.add_named(scroller, "content")
        self.stack.add_named(self.error_page, "error")
        self.append(self.stack)

    def ensure_loaded(self):
        if not self._loaded_once and not self._loading:
            self.load(force_refresh=False)

    def load(self, force_refresh=False):
        if self._loading:
            return
        self._loading = True
        self.refresh_btn.set_sensitive(False)
        if not self._loaded_once:
            self.stack.set_visible_child_name("loading")
        threading.Thread(
            target=self._fetch_all,
            args=(force_refresh,),
            daemon=True,
        ).start()

    def _collect_watched_seed_ids(self):
        """Return (seed_ids, all_owned_ids) ordered by recent watch activity."""
        series = scan_library(self.window.library_dir, layout=self.window.library_layout)
        watch_store = getattr(self.window, "watch_store", None)
        scored = []
        owned = set()
        for _name, folder, _count, info in series:
            aid = getattr(info, "anilist_id", None) if info else None
            if not aid:
                continue
            owned.add(aid)
            latest = watch_store.latest_in(folder) if watch_store else None
            ts = latest.updated_at if latest is not None else 0.0
            watched = watch_store.watched_count_in(folder) if watch_store else 0
            scored.append((1 if (watched > 0 or ts > 0) else 0, ts, aid))

        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        seeds = []
        seen = set()
        for _prio, _ts, aid in scored:
            if aid not in seen:
                seen.add(aid)
                seeds.append(aid)
            if len(seeds) >= 6:
                break
        return seeds, owned

    def _fetch_all(self, force_refresh):
        try:
            feeds = self.window.anilist.get_home_feeds(force_refresh=force_refresh)
            seeds, owned = self._collect_watched_seed_ids()
            recs = []
            if seeds:
                try:
                    recs = self.window.anilist.get_recommendations_for(
                        seeds,
                        exclude_ids=owned,
                        limit=16,
                        force_refresh=force_refresh,
                    )
                except Exception:
                    recs = []
        except Exception as e:
            GLib.idle_add(self._on_error, str(e))
            return
        GLib.idle_add(self._on_loaded, feeds, recs)

    def _on_error(self, message):
        self._loading = False
        self.refresh_btn.set_sensitive(True)
        if not self._loaded_once:
            self.error_page.set_description(message or "Check your internet connection and try again.")
            self.stack.set_visible_child_name("error")
        else:
            self.window.toasts.add_toast(Adw.Toast(title=f"Refresh failed: {message}"))
        return False

    def _on_loaded(self, feeds, recs):
        self._loading = False
        self._loaded_once = True
        self.refresh_btn.set_sensitive(True)

        child = self.dynamic_shelves.get_first_child()
        while child is not None:
            self.dynamic_shelves.remove(child)
            child = self.dynamic_shelves.get_first_child()

        season_name, year = current_anime_season()
        season_title = f"New This Season · {season_name.capitalize()} {year}"

        shelves = []
        if recs:
            shelves.append(("Because You Watched", "Picked from your library and watch history", recs))
        if feeds.get("seasonal"):
            shelves.append((season_title, "Popular airing anime right now", feeds["seasonal"]))
        if feeds.get("trending"):
            shelves.append(("Trending Now", "What everyone is watching", feeds["trending"]))
        if feeds.get("popular"):
            shelves.append(("Top Rated", "Highest-scored fan favorites", feeds["popular"]))

        for title, subtitle, items in shelves:
            self.dynamic_shelves.append(self._build_shelf(title, subtitle, items))

        self.stack.set_visible_child_name("content")
        return False

    def _build_shelf(self, title, subtitle, items):
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_lbl = Gtk.Label(label=title, xalign=0)
        title_lbl.add_css_class("title-3")
        sub_lbl = Gtk.Label(label=subtitle, xalign=0)
        sub_lbl.add_css_class("dim-label")
        sub_lbl.add_css_class("caption")
        head.append(title_lbl)
        head.append(sub_lbl)
        section.append(head)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.set_margin_bottom(6)
        for info in items:
            row.append(self._make_card(info))

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        scroller.set_kinetic_scrolling(True)
        scroller.set_propagate_natural_height(True)
        scroller.set_child(row)
        section.append(scroller)
        return section

    def _make_card(self, info):
        cover_wrap = Gtk.Box()
        cover_wrap.add_css_class("cover")
        cover_wrap.set_overflow(Gtk.Overflow.HIDDEN)
        cover_wrap.set_size_request(COVER_W, COVER_H)
        cover_wrap.set_halign(Gtk.Align.CENTER)

        if info.cover_url:
            picture = Gtk.Picture()
            picture.set_size_request(COVER_W, COVER_H)
            cover_wrap.append(picture)
            self.window.cover_pool.submit(self.window._load_cover, info, picture)
        else:
            icon = Gtk.Image(icon_name="video-x-generic-symbolic")
            icon.set_pixel_size(72)
            icon.add_css_class("dim-label")
            icon.set_halign(Gtk.Align.CENTER)
            icon.set_valign(Gtk.Align.CENTER)
            icon.set_hexpand(True)
            icon.set_vexpand(True)
            cover_wrap.append(icon)

        title = Gtk.Label(label=info.title or info.romaji or "")
        title.set_wrap(True)
        title.set_lines(2)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_justify(Gtk.Justification.CENTER)
        title.set_max_width_chars(16)
        title.set_width_chars(16)
        title.set_valign(Gtk.Align.START)

        meta_bits = []
        if info.score:
            meta_bits.append(f"★ {info.score}%")
        if info.year:
            meta_bits.append(str(info.year))
        sub = Gtk.Label(label=" · ".join(meta_bits))
        sub.add_css_class("dim-label")
        sub.add_css_class("caption")

        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inner.append(cover_wrap)
        inner.append(title)
        if meta_bits:
            inner.append(sub)

        btn = Gtk.Button()
        btn.add_css_class("flat")
        btn.add_css_class("home-card")
        btn.set_child(inner)
        btn.set_tooltip_text(info.title or info.romaji or "")
        btn.connect("clicked", self._on_card_clicked, info)
        return btn

    def _on_card_clicked(self, _btn, info):
        self.window.navview.push(EpisodePage(self.window, info))
