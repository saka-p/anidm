"""Main application window and Adw.Application lifecycle."""

import datetime
import hashlib
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from curl_cffi import requests
from gi.repository import Adw, Gdk, GdkPixbuf, GLib, Gtk, Pango

from .. import catalog, flaresolverr, meta
from ..backends.anicli import AniCliBackend
from ..backends.animepahe import AnimepaheBackend
from ..backends.base import Anime
from ..bookmarks import BookmarkStore
from ..config import load_config, save_config
from ..downloads import DownloadManager
from ..metadata.anilist import (
    BROWSE_FORMATS,
    BROWSE_GENRES,
    BROWSE_SORTS,
    AniListClient,
    AnimeInfo,
)
from ..mpris import MprisMonitor
from ..watch_state import WatchStore
from .continue_view import ContinueView
from .episode_page import EpisodePage
from .home_view import HomeView
from .library_view import LibraryView
from .preferences import PreferencesDialog
from .queue_popover import QueuePopover
from .widgets import (
    COVER_CACHE,
    COVER_H,
    COVER_MARGIN,
    COVER_W,
    format_media_type,
    scale_crop,
    score_css_class,
)


class AniDmWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Ani-dm")
        self.set_icon_name("com.saka.anidm")
        self.set_default_size(1000, 700)
        self._cover_size = (COVER_W, COVER_H)
        self.connect("notify::default-width", self._on_resize)

        COVER_CACHE.mkdir(parents=True, exist_ok=True)

        self.config = load_config()
        self.anilist = AniListClient()
        self._backends = {
            "animepahe": AnimepaheBackend(),
            "ani-cli": AniCliBackend(),
        }
        self._warmed_backends = set()
        for b in self._backends.values():
            b.cleanup_temp()
        self._warm_active_backend()
        threading.Thread(target=self._refresh_catalog_if_stale, daemon=True).start()
        self.cover_pool = ThreadPoolExecutor(max_workers=16)
        self.decode_pool = ThreadPoolExecutor(max_workers=4)
        self._img_local = threading.local()
        self._texture_cache = OrderedDict()
        self._texture_cache_max = 260
        self._queue_btns = []
        self.manager = DownloadManager(
            self.backend,
            self.library_dir,
            on_change=lambda: GLib.idle_add(self._refresh_downloads),
            layout=self.library_layout,
            audio=self.config.audio_default,
            embed_chapters=self.config.embed_intro_chapters,
        )
        self.watch_store = WatchStore(
            watched_threshold=self.config.watched_threshold / 100.0,
            resume_min_seconds=self.config.resume_min_seconds,
        )
        self.bookmarks = BookmarkStore()
        self.mpris = MprisMonitor(
            self.watch_store,
            self.library_dir,
            on_update=lambda _entry: GLib.idle_add(self._on_watch_updated),
        )
        if self.config.track_watch_history:
            self.mpris.start()
        self.connect("close-request", self._on_close_request)
        self.skip_delete_confirm = not self.config.confirm_delete

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Search anime by title, or filter below…")
        self.search_entry.set_hexpand(True)
        self.search_entry.connect("activate", self._on_search)

        search_bar_clamp = Adw.Clamp()
        search_bar_clamp.set_maximum_size(760)
        search_bar_clamp.set_child(self.search_entry)

        self._browse_page = 1
        self._browse_has_next = False
        self._browse_seq = 0
        self._updating_filters = False

        self._genre_options = [None, *BROWSE_GENRES]
        self.genre_dd = Gtk.DropDown.new_from_strings(["All Genres", *BROWSE_GENRES])
        self.genre_dd.set_tooltip_text("Filter by genre")
        self.genre_dd.connect("notify::selected", self._on_filter_changed)

        self._season_options = [None, "WINTER", "SPRING", "SUMMER", "FALL"]
        self.season_dd = Gtk.DropDown.new_from_strings(
            ["Any Season", "Winter", "Spring", "Summer", "Fall"]
        )
        self.season_dd.set_tooltip_text("Filter by season")
        self.season_dd.connect("notify::selected", self._on_filter_changed)

        cur_year = datetime.date.today().year
        years = list(range(cur_year + 1, 1989, -1))
        self._year_options = [None, *years]
        self.year_dd = Gtk.DropDown.new_from_strings(
            ["Any Year", *(str(y) for y in years)]
        )
        self.year_dd.set_tooltip_text("Filter by year")
        self.year_dd.connect("notify::selected", self._on_filter_changed)

        fmt_labels = {
            "TV": "TV",
            "MOVIE": "Movie",
            "OVA": "OVA",
            "ONA": "ONA",
            "SPECIAL": "Special",
        }
        self._format_options = [None, *BROWSE_FORMATS]
        self.format_dd = Gtk.DropDown.new_from_strings(
            ["All Formats", *(fmt_labels.get(f, f) for f in BROWSE_FORMATS)]
        )
        self.format_dd.set_tooltip_text("Filter by format")
        self.format_dd.connect("notify::selected", self._on_filter_changed)

        sort_labels = {
            "POPULARITY_DESC": "Popular",
            "SCORE_DESC": "Top Rated",
            "TRENDING_DESC": "Trending",
            "START_DATE_DESC": "Newest",
        }
        self._sort_options = list(BROWSE_SORTS)
        self.sort_dd = Gtk.DropDown.new_from_strings(
            [sort_labels.get(s, s) for s in self._sort_options]
        )
        self.sort_dd.set_tooltip_text("Sort browse results")
        self.sort_dd.connect("notify::selected", self._on_filter_changed)

        self.filter_reset_btn = Gtk.Button(label="Reset")
        self.filter_reset_btn.add_css_class("flat")
        self.filter_reset_btn.set_tooltip_text("Clear browse filters")
        self.filter_reset_btn.set_visible(False)
        self.filter_reset_btn.connect("clicked", self._on_reset_filters)

        filter_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        filter_bar.add_css_class("filter-bar")
        filter_bar.set_halign(Gtk.Align.CENTER)
        for widget in (
            self.genre_dd,
            self.season_dd,
            self.year_dd,
            self.format_dd,
            self.sort_dd,
            self.filter_reset_btn,
        ):
            filter_bar.append(widget)

        filter_clamp = Adw.Clamp()
        filter_clamp.set_maximum_size(960)
        filter_clamp.set_child(filter_bar)

        self.spinner = Adw.Spinner()
        self.spinner.set_size_request(28, 28)
        self.spinner.set_halign(Gtk.Align.CENTER)
        self.spinner.set_visible(False)

        self.results = Gtk.FlowBox()
        self.results.set_selection_mode(Gtk.SelectionMode.NONE)
        self.results.set_halign(Gtk.Align.START)
        self.results.set_valign(Gtk.Align.START)
        self.results.set_homogeneous(True)
        self.results.set_column_spacing(14)
        self.results.set_row_spacing(18)
        self.results.set_min_children_per_line(2)
        self.results.set_max_children_per_line(12)
        self.results.connect("child-activated", self._on_child_activated)

        self.load_more_btn = Gtk.Button(label="Load More")
        self.load_more_btn.add_css_class("pill")
        self.load_more_btn.set_halign(Gtk.Align.CENTER)
        self.load_more_btn.set_margin_top(16)
        self.load_more_btn.set_margin_bottom(16)
        self.load_more_btn.set_visible(False)
        self.load_more_btn.connect("clicked", self._on_load_more)

        results_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        results_box.append(self.results)
        results_box.append(self.load_more_btn)

        results_clamp = Adw.Clamp()
        results_clamp.set_maximum_size(1480)
        results_clamp.set_tightening_threshold(1120)
        results_clamp.set_child(results_box)

        scroller = Gtk.ScrolledWindow()
        scroller.set_child(results_clamp)
        scroller.set_vexpand(True)

        quick_box = Gtk.FlowBox()
        quick_box.set_selection_mode(Gtk.SelectionMode.NONE)
        quick_box.set_halign(Gtk.Align.CENTER)
        quick_box.set_column_spacing(8)
        quick_box.set_row_spacing(8)
        quick_box.set_max_children_per_line(6)
        for q_label in ("Frieren", "Re:ZERO", "Cyberpunk", "Apothecary", "Chainsaw Man", "Dandadan"):
            chip = Gtk.Button(label=q_label)
            chip.add_css_class("pill")
            chip.add_css_class("search-chip")
            chip.connect("clicked", self._on_quick_search, q_label)
            quick_box.append(chip)

        self.search_empty = Adw.StatusPage()
        self.search_empty.set_icon_name("system-search-symbolic")
        self.search_empty.set_title("Find Your Next Anime")
        self.search_empty.set_description("Search by title, pick a filter above, or try a quick pick.")
        self.search_empty.set_child(quick_box)

        self.search_stack = Gtk.Stack()
        self.search_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.search_stack.set_vexpand(True)
        self.search_stack.add_named(self.search_empty, "empty")
        self.search_stack.add_named(scroller, "results")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(20)
        box.set_margin_bottom(28)
        box.set_margin_start(28)
        box.set_margin_end(28)
        box.append(search_bar_clamp)
        box.append(filter_clamp)
        box.append(self.spinner)
        box.append(self.search_stack)

        self.view_stack = Adw.ViewStack()
        self.view_stack.add_css_class("app-backdrop")
        self.home = HomeView(self)
        self.view_stack.add_titled_with_icon(
            self.home, "home", "Home", "go-home-symbolic"
        )
        self.continue_view = ContinueView(self)
        self.view_stack.add_titled_with_icon(
            self.continue_view, "continue", "Continue", "media-playback-start-symbolic"
        )
        self.view_stack.add_titled_with_icon(box, "search", "Search", "system-search-symbolic")

        self.library = LibraryView(self)
        self.view_stack.add_titled_with_icon(
            self.library, "library", "Library", "folder-videos-symbolic"
        )
        self.view_stack.connect("notify::visible-child-name", self._on_view_changed)
        self.home.ensure_loaded()

        switcher = Adw.ViewSwitcher()
        switcher.set_stack(self.view_stack)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)

        prefs_btn = Gtk.Button(icon_name="preferences-system-symbolic")
        prefs_btn.set_tooltip_text("Preferences")
        prefs_btn.connect("clicked", self._on_open_preferences)

        root_header = Adw.HeaderBar()
        root_header.set_title_widget(switcher)
        root_header.pack_start(self._make_queue_btn())
        root_header.pack_end(prefs_btn)

        root_toolbar = Adw.ToolbarView()
        root_toolbar.add_top_bar(root_header)
        root_toolbar.set_content(self.view_stack)

        root_page = Adw.NavigationPage(child=root_toolbar, title="Ani-dm")

        self.navview = Adw.NavigationView()
        self.navview.add(root_page)
        self.navview.connect("popped", self._on_page_popped)

        self.toasts = Adw.ToastOverlay()
        self.toasts.set_child(self.navview)
        self.set_content(self.toasts)

    def _make_queue_btn(self):
        btn = Gtk.MenuButton()
        btn.add_css_class("flat")
        btn.set_tooltip_text("Download queue")

        spinner = Gtk.Spinner()
        pause_icon = Gtk.Image(icon_name="media-playback-pause-symbolic")
        done_icon = Gtk.Image(icon_name="object-select-symbolic")
        done_icon.add_css_class("success")
        err_icon = Gtk.Image(icon_name="dialog-warning-symbolic")
        err_icon.add_css_class("error")

        stack = Gtk.Stack()
        stack.add_named(spinner, "busy")
        stack.add_named(pause_icon, "paused")
        stack.add_named(done_icon, "done")
        stack.add_named(err_icon, "error")

        count_lbl = Gtk.Label()
        count_lbl.add_css_class("caption")
        count_lbl.add_css_class("numeric")

        inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        inner.append(stack)
        inner.append(count_lbl)
        btn.set_child(inner)

        popover = QueuePopover(self)
        btn.set_popover(popover)

        btn.set_visible(False)
        btn._spinner = spinner
        btn._stack = stack
        btn._count_lbl = count_lbl
        btn._popover = popover
        self._queue_btns.append(btn)
        return btn

    def _update_queue_btns(self, jobs, paused=False):
        from ..downloads import Status

        active_or_queued = sum(
            1 for j in jobs if j.status in (Status.DOWNLOADING, Status.QUEUED)
        )
        failed = sum(1 for j in jobs if j.status == Status.ERROR)
        visible = bool(jobs)

        for btn in self._queue_btns:
            btn.set_visible(visible)
            if not visible:
                btn._spinner.stop()
                continue
            if active_or_queued > 0:
                if paused:
                    btn._spinner.stop()
                    btn._stack.set_visible_child_name("paused")
                else:
                    btn._stack.set_visible_child_name("busy")
                    btn._spinner.start()
                btn._count_lbl.set_label(str(active_or_queued))
                btn._count_lbl.set_visible(True)
            elif failed > 0:
                btn._spinner.stop()
                btn._stack.set_visible_child_name("error")
                btn._count_lbl.set_label(str(failed))
                btn._count_lbl.set_visible(True)
            else:
                btn._spinner.stop()
                btn._stack.set_visible_child_name("done")
                btn._count_lbl.set_visible(False)

            if btn._popover.get_visible():
                btn._popover.refresh()

    def _on_page_popped(self, _navview, page):
        btn = getattr(page, "_queue_btn", None)
        if btn is not None and btn in self._queue_btns:
            self._queue_btns.remove(btn)

    def _compute_cover_size(self):
        container_width = self.get_width() or self.get_default_size()[0]
        tile = COVER_W + COVER_MARGIN * 2
        nb = max(2, container_width // tile)
        width = (container_width // nb) - COVER_MARGIN * 2
        height = (width * COVER_H) // COVER_W
        self._cover_size = (int(width), int(height))

    def _on_child_activated(self, _flowbox, child):
        card = child.get_child()
        anime = card.anime
        prefilled = getattr(card, "info", None)
        if prefilled is not None:
            info = prefilled
        else:
            m = meta.get_by_title(anime.title)
            info = AnimeInfo(
                anilist_id=m.get("anilist_id"),
                title=anime.title,
                romaji=anime.title,
                english=anime.title,
                year=m.get("year") or anime.year,
                season=None,
                episodes=m.get("episodes") or anime.episodes,
                score=m.get("score"),
                genres=m.get("genres") or [],
                cover_url=m.get("cover_url"),
                cover_url_large=m.get("cover_url"),
                format=m.get("type"),
                description=m.get("synopsis"),
            )
        from_anilist = getattr(card, "from_anilist", False)
        passed_anime = anime if (self.backend.supports_catalog and not from_anilist) else None
        self.navview.push(EpisodePage(self, info, anime=passed_anime))
        self._refresh_downloads()

    def _on_view_changed(self, *args):
        name = self.view_stack.get_visible_child_name()
        if name == "library":
            self.library.refresh()
        elif name == "continue":
            self.continue_view.refresh()
        elif name == "home":
            self.home.ensure_loaded()

    def _current_filters(self):
        genre = self._genre_options[self.genre_dd.get_selected()]
        season = self._season_options[self.season_dd.get_selected()]
        year = self._year_options[self.year_dd.get_selected()]
        fmt = self._format_options[self.format_dd.get_selected()]
        sort = self._sort_options[self.sort_dd.get_selected()]
        return genre, season, year, fmt, sort

    def _has_active_filters(self):
        genre, season, year, fmt, sort = self._current_filters()
        return any(v is not None for v in (genre, season, year, fmt)) or sort != self._sort_options[0]

    def _on_filter_changed(self, *_args):
        if self._updating_filters:
            return
        active = self._has_active_filters()
        self.filter_reset_btn.set_visible(active)
        query = self.search_entry.get_text().strip()
        if active or query:
            self._start_search_or_browse(page=1)
        else:
            self.load_more_btn.set_visible(False)
            self.search_stack.set_visible_child_name("empty")

    def _on_reset_filters(self, _btn):
        self._updating_filters = True
        try:
            self.genre_dd.set_selected(0)
            self.season_dd.set_selected(0)
            self.year_dd.set_selected(0)
            self.format_dd.set_selected(0)
            self.sort_dd.set_selected(0)
        finally:
            self._updating_filters = False
        self.filter_reset_btn.set_visible(False)
        query = self.search_entry.get_text().strip()
        if query:
            self._start_search_or_browse(page=1)
        else:
            self._clear_results()
            self.load_more_btn.set_visible(False)
            self.search_stack.set_visible_child_name("empty")

    def _on_quick_search(self, _btn, query):
        self.search_entry.set_text(query)
        self._start_search_or_browse(page=1)

    def _on_search(self, _entry):
        self._start_search_or_browse(page=1)

    def _on_load_more(self, _btn):
        if self._browse_has_next:
            self._start_search_or_browse(page=self._browse_page + 1)

    def _start_search_or_browse(self, page=1):
        query = self.search_entry.get_text().strip()
        active_filters = self._has_active_filters()
        if not query and not active_filters:
            self.load_more_btn.set_visible(False)
            self.search_stack.set_visible_child_name("empty")
            return
        self._browse_seq += 1
        seq = self._browse_seq
        self._browse_page = page
        self._set_loading(True)
        if active_filters:
            genre, season, year, fmt, sort = self._current_filters()
            threading.Thread(
                target=self._do_browse,
                args=(seq, query or None, genre, season, year, fmt, sort, page),
                daemon=True,
            ).start()
        else:
            threading.Thread(
                target=self._do_search, args=(seq, query), daemon=True
            ).start()

    def _do_browse(self, seq, query, genre, season, year, fmt, sort, page):
        try:
            infos, has_next = self.anilist.browse(
                search=query,
                genre=genre,
                season=season,
                year=year,
                fmt=fmt,
                sort=sort,
                page=page,
                per_page=24,
            )
            items = [
                (
                    Anime(
                        slug=str(info.anilist_id),
                        title=info.title,
                        episodes=info.episodes,
                        year=info.year,
                        anilist_id=info.anilist_id,
                    ),
                    info,
                    True,
                )
                for info in infos
            ]
        except Exception as e:
            GLib.idle_add(self._on_search_error, str(e), seq)
            return
        GLib.idle_add(self._on_search_done, items, seq, page > 1, has_next)

    def _do_search(self, seq, query):
        results = catalog.search(query)
        items = [
            (Anime(slug=r["session"], title=r["title"], episodes=None, year=None), None, False)
            for r in results
        ]
        backend_err = None
        if not items:
            try:
                animes = self.backend.search(query)
                items = [(a, None, False) for a in animes]
            except Exception as e:
                backend_err = str(e)

        if not items:
            try:
                al_hits = self.anilist.search(query)
                items = [
                    (
                        Anime(
                            slug=str(info.anilist_id),
                            title=info.title,
                            episodes=info.episodes,
                            year=info.year,
                            anilist_id=info.anilist_id,
                        ),
                        info,
                        True,
                    )
                    for info in al_hits
                ]
            except Exception as e:
                msg = backend_err or str(e)
                GLib.idle_add(self._on_search_error, msg, seq)
                return

        GLib.idle_add(self._on_search_done, items, seq, False, False)

    def _on_search_done(self, results, seq=None, append=False, has_next=False):
        if seq is not None and seq != self._browse_seq:
            return False
        if not append:
            self._clear_results()
        self._compute_cover_size()
        for item in results:
            if isinstance(item, tuple):
                anime, info, from_al = item
            else:
                anime, info, from_al = item, None, False
            self.results.insert(
                self._make_card(anime, prefilled_info=info, from_anilist=from_al),
                -1,
            )
        self._browse_has_next = bool(has_next)
        self.load_more_btn.set_visible(self._browse_has_next)
        if results or append:
            self.search_stack.set_visible_child_name("results")
        else:
            self.search_empty.set_title("No Matches Found")
            self.search_empty.set_description("Try broadening your filters or a different title.")
            self.search_stack.set_visible_child_name("empty")
        self._set_loading(False)
        return False

    def _on_search_error(self, message, seq=None):
        if seq is not None and seq != self._browse_seq:
            return False
        self._set_loading(False)
        self.toasts.add_toast(Adw.Toast(title=f"Search failed: {message}"))
        return False

    def _make_card(self, anime, prefilled_info=None, from_anilist=False):
        w, h = 154, 220
        m = {} if prefilled_info is not None else meta.get_by_title(anime.title)
        cover_url = prefilled_info.cover_url if prefilled_info else m.get("cover_url")
        score = prefilled_info.score if prefilled_info else m.get("score")
        raw_fmt = prefilled_info.format if prefilled_info else m.get("type")
        fmt = format_media_type(raw_fmt)
        eps = (prefilled_info.episodes if prefilled_info else m.get("episodes")) or anime.episodes
        genres = (prefilled_info.genres if prefilled_info else m.get("genres")) or []
        year = (prefilled_info.year if prefilled_info else m.get("year")) or anime.year

        poster = Gtk.Overlay()
        poster.add_css_class("poster-frame")
        poster.set_overflow(Gtk.Overflow.HIDDEN)
        poster.set_size_request(w, h)
        poster.set_halign(Gtk.Align.START)
        poster.set_valign(Gtk.Align.START)
        poster.set_vexpand(False)

        if cover_url:
            picture = Gtk.Picture()
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            picture.set_size_request(w, h)
            poster.set_child(picture)
            self._load_cover_url(cover_url, picture, w, h)
        else:
            fallback = Gtk.Box()
            fallback.set_size_request(w, h)
            icon = Gtk.Image(icon_name="video-x-generic-symbolic")
            icon.set_pixel_size(56)
            icon.add_css_class("dim-label")
            icon.set_halign(Gtk.Align.CENTER)
            icon.set_valign(Gtk.Align.CENTER)
            icon.set_hexpand(True)
            icon.set_vexpand(True)
            fallback.append(icon)
            poster.set_child(fallback)

        scrim = Gtk.Box()
        scrim.add_css_class("poster-scrim")
        scrim.set_hexpand(True)
        scrim.set_vexpand(True)
        scrim.set_can_target(False)
        poster.add_overlay(scrim)

        if score:
            score_pill = Gtk.Label(label=f"★ {score}%")
            score_pill.add_css_class("score-badge")
            score_pill.add_css_class(score_css_class(score))
            score_pill.set_halign(Gtk.Align.END)
            score_pill.set_valign(Gtk.Align.START)
            score_pill.set_margin_top(8)
            score_pill.set_margin_end(8)
            poster.add_overlay(score_pill)

        badge_bits = [b for b in (fmt, f"{eps} ep" if eps else "") if b]
        if badge_bits:
            fmt_pill = Gtk.Label(label=" · ".join(badge_bits))
            fmt_pill.add_css_class("format-badge")
            fmt_pill.set_halign(Gtk.Align.START)
            fmt_pill.set_valign(Gtk.Align.END)
            fmt_pill.set_margin_bottom(8)
            fmt_pill.set_margin_start(8)
            poster.add_overlay(fmt_pill)

        title = Gtk.Label(label=anime.title, xalign=0, yalign=0)
        title.add_css_class("card-title")
        title.set_wrap(True)
        title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title.set_lines(2)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_max_width_chars(17)
        title.set_width_chars(17)
        title.set_valign(Gtk.Align.START)

        sub_text = " · ".join(genres[:2]) if genres else (str(year) if year else "")
        sub = Gtk.Label(label=sub_text, xalign=0)
        sub.add_css_class("dim-label")
        sub.add_css_class("caption")
        sub.set_ellipsize(Pango.EllipsizeMode.END)
        sub.set_max_width_chars(19)
        sub.set_visible(bool(sub_text))

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        card.add_css_class("home-card")
        card.set_halign(Gtk.Align.START)
        card.set_valign(Gtk.Align.START)
        card.set_size_request(w, -1)
        card.append(poster)
        card.append(title)
        card.append(sub)
        card.anime = anime
        card.info = prefilled_info
        card.from_anilist = from_anilist

        if prefilled_info is None and not cover_url:
            self.cover_pool.submit(
                self._enrich_search_card_from_anilist,
                anime.title,
                card,
                poster,
                sub,
                w,
                h,
                score is None,
                not badge_bits,
            )
        return card

    def _enrich_search_card_from_anilist(
        self, title_str, card, poster, sub, w, h, need_score, need_fmt
    ):
        resolved = self.anilist.resolve_info(title_str)
        if resolved is None:
            return

        def apply_meta():
            card.info = resolved
            if resolved.cover_url:
                picture = Gtk.Picture()
                picture.set_content_fit(Gtk.ContentFit.COVER)
                picture.set_can_shrink(True)
                picture.set_size_request(w, h)
                poster.set_child(picture)
                self._load_cover_url(resolved.cover_url, picture, w, h)
            if need_score and resolved.score:
                score_pill = Gtk.Label(label=f"★ {resolved.score}%")
                score_pill.add_css_class("score-badge")
                score_pill.add_css_class(score_css_class(resolved.score))
                score_pill.set_halign(Gtk.Align.END)
                score_pill.set_valign(Gtk.Align.START)
                score_pill.set_margin_top(8)
                score_pill.set_margin_end(8)
                poster.add_overlay(score_pill)
            if need_fmt:
                fmt = format_media_type(resolved.format)
                bits = [b for b in (fmt, f"{resolved.episodes} ep" if resolved.episodes else "") if b]
                if bits:
                    fmt_pill = Gtk.Label(label=" · ".join(bits))
                    fmt_pill.add_css_class("format-badge")
                    fmt_pill.set_halign(Gtk.Align.START)
                    fmt_pill.set_valign(Gtk.Align.END)
                    fmt_pill.set_margin_bottom(8)
                    fmt_pill.set_margin_start(8)
                    poster.add_overlay(fmt_pill)
            if resolved.genres and not sub.get_label():
                sub.set_label(" · ".join(resolved.genres[:2]))
                sub.set_visible(True)
            return False

        GLib.idle_add(apply_meta)

    @staticmethod
    def _scale_crop(pixbuf, tw, th):
        return scale_crop(pixbuf, tw, th)

    def _http_session(self):
        sess = getattr(self._img_local, "session", None)
        if sess is None:
            sess = requests.Session(impersonate="chrome")
            self._img_local.session = sess
        return sess

    def _get_cached_texture(self, key):
        tex = self._texture_cache.get(key)
        if tex is not None:
            self._texture_cache.move_to_end(key)
        return tex

    def _put_cached_texture(self, key, texture):
        self._texture_cache[key] = texture
        self._texture_cache.move_to_end(key)
        while len(self._texture_cache) > self._texture_cache_max:
            self._texture_cache.popitem(last=False)

    def load_image_into(self, picture, url, cache_name, w=None, h=None):
        """Load an image into picture with 0ms LRU memory cache, fast disk decode pool, and HTTP/2 session pooling."""
        if not url:
            return
        mem_key = (cache_name, w, h)
        cached_tex = self._get_cached_texture(mem_key)
        if cached_tex is not None:
            picture.set_paintable(cached_tex)
            return

        cache_file = COVER_CACHE / cache_name

        def worker():
            try:
                if cache_file.exists():
                    data = cache_file.read_bytes()
                else:
                    resp = self._http_session().get(url, timeout=12)
                    resp.raise_for_status()
                    data = resp.content
                    cache_file.write_bytes(data)
                loader = GdkPixbuf.PixbufLoader()
                loader.write(data)
                loader.close()
                pixbuf = loader.get_pixbuf()
                if w and h:
                    pixbuf = scale_crop(pixbuf, w, h)
                elif h and pixbuf.get_height() > h:
                    pixbuf = scale_crop(pixbuf, max(960, int(h * 2.8)), h)
                texture = Gdk.Texture.new_for_pixbuf(pixbuf)
            except Exception:
                return

            def apply():
                self._put_cached_texture(mem_key, texture)
                picture.set_paintable(texture)
                return False

            GLib.idle_add(apply)

        pool = self.decode_pool if cache_file.exists() else self.cover_pool
        pool.submit(worker)

    def prefetch_image(self, url, cache_name, w=None, h=None):
        """Silently warm disk + memory texture cache for an upcoming image (e.g. hero slides)."""
        if not url:
            return
        mem_key = (cache_name, w, h)
        if mem_key in self._texture_cache:
            return
        cache_file = COVER_CACHE / cache_name

        def worker():
            try:
                if cache_file.exists():
                    data = cache_file.read_bytes()
                else:
                    resp = self._http_session().get(url, timeout=12)
                    resp.raise_for_status()
                    data = resp.content
                    cache_file.write_bytes(data)
                loader = GdkPixbuf.PixbufLoader()
                loader.write(data)
                loader.close()
                pixbuf = loader.get_pixbuf()
                if w and h:
                    pixbuf = scale_crop(pixbuf, w, h)
                elif h and pixbuf.get_height() > h:
                    pixbuf = scale_crop(pixbuf, max(960, int(h * 2.8)), h)
                texture = Gdk.Texture.new_for_pixbuf(pixbuf)
            except Exception:
                return
            GLib.idle_add(self._put_cached_texture, mem_key, texture)

        pool = self.decode_pool if cache_file.exists() else self.cover_pool
        pool.submit(worker)

    def _load_cover(self, info, picture):
        self._load_cover_sized(info, picture, COVER_W, COVER_H)

    def _load_cover_sized(self, info, picture, w, h):
        if not info.cover_url:
            return
        if info.anilist_id is not None:
            cache_name = f"{info.anilist_id}.img"
        else:
            cache_name = hashlib.md5(info.cover_url.encode()).hexdigest() + ".img"
        self.load_image_into(picture, info.cover_url, cache_name, w=w, h=h)

    def _load_banner_url(self, url, picture, max_h=380, target_w=None):
        if not url:
            return
        cache_name = "banner_" + hashlib.md5(url.encode()).hexdigest() + ".img"
        self.load_image_into(picture, url, cache_name, w=target_w, h=max_h)

    def _load_cover_url(self, url, picture, w, h):
        if not url:
            return
        cache_name = hashlib.md5(url.encode()).hexdigest() + ".img"
        self.load_image_into(picture, url, cache_name, w=w, h=h)

    def _clear_results(self):
        child = self.results.get_first_child()
        while child is not None:
            self.results.remove(child)
            child = self.results.get_first_child()

    def _set_loading(self, loading):
        self.search_entry.set_sensitive(not loading)
        self.spinner.set_visible(loading)

    def _on_resize(self, *args):
        pass

    def _refresh_downloads(self):
        page = self.navview.get_visible_page()
        if isinstance(page, EpisodePage):
            page.refresh_download_states()

        for job in self.manager.drain_errors():
            lines = [l for l in (job.error or "").strip().splitlines() if l.strip()]
            reason = lines[-1] if lines else "unknown error"
            self.toasts.add_toast(
                Adw.Toast(title=f"Episode {job.episode.number} failed: {reason}")
            )

        jobs = self.manager.snapshot()
        paused = self.manager.is_paused()
        self._update_queue_btns(jobs, paused=paused)
        return False

    @property
    def backend(self):
        return self._backends.get(self.config.backend, self._backends["animepahe"])

    @property
    def library_dir(self):
        return self.config.library_path_obj()

    @property
    def library_layout(self):
        return self.config.library_layout

    def _warm_active_backend(self):
        b = self.backend
        if b.name in self._warmed_backends:
            return
        self._warmed_backends.add(b.name)

        def run():
            if b.needs_flaresolverr:
                flaresolverr.start()
            b.warm_up()

        threading.Thread(target=run, daemon=True).start()

    def update_config(self, **kwargs):
        for key, value in kwargs.items():
            if hasattr(self.config, key):
                setattr(self.config, key, value)
        save_config(self.config)
        self.manager.backend = self.backend
        self.manager.library_dir = self.library_dir
        self.manager.layout = self.library_layout
        self.manager.audio = self.config.audio_default
        self.manager.embed_chapters = self.config.embed_intro_chapters
        self.mpris.library_dir = self.library_dir
        self.watch_store.configure(
            watched_threshold=self.config.watched_threshold / 100.0,
            resume_min_seconds=self.config.resume_min_seconds,
        )
        if "track_watch_history" in kwargs:
            if self.config.track_watch_history:
                self.mpris.start()
            else:
                self.mpris.stop()
        if "backend" in kwargs:
            self._warm_active_backend()
        if "confirm_delete" in kwargs:
            self.skip_delete_confirm = not self.config.confirm_delete
        page = self.navview.get_visible_page()
        if isinstance(page, EpisodePage):
            if "backend" in kwargs:
                page.reload_for_backend()
            else:
                page.refresh_download_states()
        visible = self.view_stack.get_visible_child_name()
        if visible == "library":
            self.library.refresh()
        elif visible == "continue":
            self.continue_view.refresh()
        if any(k in kwargs for k in ("show_continue_on_home", "track_watch_history", "resume_min_seconds")):
            if self.home._loaded_once:
                self.home.load(force_refresh=False)

    def clear_watch_history(self):
        self.watch_store.clear_all()
        self.toasts.add_toast(Adw.Toast(title="Watch history cleared."))
        self.continue_view.refresh()
        if self.view_stack.get_visible_child_name() == "library":
            self.library.refresh()
        if self.home._loaded_once:
            self.home.load(force_refresh=False)
        page = self.navview.get_visible_page()
        if isinstance(page, EpisodePage):
            page.refresh_download_states()

    def _on_open_preferences(self, _btn):
        PreferencesDialog(self).present(self)

    def _on_close_request(self, *_):
        self.home.stop_timers()
        self.mpris.stop()
        return False

    def _on_watch_updated(self):
        page = self.navview.get_visible_page()
        if isinstance(page, EpisodePage):
            page.refresh_download_states()
        visible = self.view_stack.get_visible_child_name()
        if visible == "library":
            self.library.refresh()
        elif visible == "continue":
            self.continue_view.refresh()
        if self.home._loaded_once:
            self.home.refresh_continue_shelf()
        return False

    def toggle_bookmark(self, info):
        """Toggle an AnimeInfo in Plan to Watch and refresh dependent views."""
        if info is None or not info.anilist_id:
            self.toasts.add_toast(Adw.Toast(title="Couldn't bookmark: missing AniList ID"))
            return False
        added = self.bookmarks.toggle(info)
        label = info.title or info.romaji or "Anime"
        self.toasts.add_toast(
            Adw.Toast(
                title=f"Added {label} to Plan to Watch"
                if added
                else f"Removed {label} from Plan to Watch"
            )
        )
        if self.home._loaded_once:
            self.home.refresh_bookmarks()
        if self.view_stack.get_visible_child_name() == "library":
            self.library.refresh()
        return added

    def _refresh_catalog_if_stale(self):
        if not self.backend.supports_catalog or not catalog.is_stale():
            return
        try:
            catalog.save(catalog.parse_index(self.backend.fetch_index()))
        except Exception:
            pass


class AniDmApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id="com.saka.anidm")

    def do_startup(self):
        Adw.Application.do_startup(self)
        icons_dir = Path(__file__).resolve().parent.parent / "data" / "icons"
        display = Gdk.Display.get_default()
        if display is not None and icons_dir.is_dir():
            Gtk.IconTheme.get_for_display(display).add_search_path(str(icons_dir))
        self._load_css()
        if load_config().backend == "animepahe":
            flaresolverr.start()

    def _load_css(self):
        provider = Gtk.CssProvider()
        provider.load_from_string("""
            .app-backdrop {
                background-image: radial-gradient(
                    ellipse 85% 42% at 50% -8%,
                    alpha(@accent_bg_color, 0.14),
                    transparent 72%
                );
            }
            .cover { border-radius: 12px; }
            .ep-divider { background-color: alpha(currentColor, 0.0); }
            .hero-card {
                border-radius: 18px;
                border: 1px solid alpha(@accent_bg_color, 0.28);
                background-color: #12141c;
                box-shadow: 0 14px 36px rgba(0, 0, 0, 0.36);
            }
            .hero-scrim {
                background-image:
                    linear-gradient(
                        to top,
                        rgba(10, 12, 18, 0.90) 0%,
                        rgba(10, 12, 18, 0.35) 38%,
                        transparent 70%
                    ),
                    linear-gradient(
                        to right,
                        rgba(10, 12, 18, 0.94) 0%,
                        rgba(10, 12, 18, 0.72) 40%,
                        rgba(10, 12, 18, 0.14) 70%,
                        rgba(10, 12, 18, 0.02) 100%
                    );
            }
            .hero-eyebrow {
                background-image: linear-gradient(
                    135deg,
                    alpha(@accent_bg_color, 0.95),
                    rgba(124, 58, 237, 0.92)
                );
                color: #ffffff;
                border-radius: 999px;
                padding: 4px 12px;
                font-size: 11px;
                font-weight: 800;
                letter-spacing: 0.06em;
            }
            .hero-title {
                color: #ffffff;
                font-size: 28px;
                font-weight: 800;
                text-shadow: 0 2px 14px rgba(0, 0, 0, 0.65);
            }
            .hero-meta {
                color: rgba(255, 255, 255, 0.90);
                font-size: 13px;
                font-weight: 600;
            }
            .hero-desc {
                color: rgba(255, 255, 255, 0.80);
                font-size: 13px;
            }
            .hero-genre {
                background-color: rgba(255, 255, 255, 0.14);
                border: 1px solid rgba(255, 255, 255, 0.14);
                color: rgba(255, 255, 255, 0.96);
                border-radius: 999px;
                padding: 3px 10px;
                font-size: 11px;
                font-weight: 600;
            }
            .hero-nav-btn {
                background-color: rgba(14, 16, 24, 0.68);
                color: #ffffff;
                border: 1px solid rgba(255, 255, 255, 0.20);
                min-width: 34px;
                min-height: 34px;
            }
            .hero-nav-btn:hover {
                background-color: rgba(14, 16, 24, 0.90);
            }
            .hero-dot {
                min-width: 8px;
                min-height: 8px;
                padding: 0;
                border-radius: 999px;
                background-color: rgba(255, 255, 255, 0.36);
                border: none;
            }
            .hero-dot-active {
                min-width: 24px;
                background-color: #ffffff;
            }
            .home-card {
                padding: 5px;
                border-radius: 15px;
                transition: background-color 150ms ease;
            }
            .home-card:hover {
                background-color: alpha(@accent_bg_color, 0.12);
            }
            .poster-frame {
                border-radius: 12px;
                border: 1px solid alpha(currentColor, 0.12);
                background-color: alpha(currentColor, 0.06);
                box-shadow: 0 6px 16px rgba(0, 0, 0, 0.24);
            }
            .poster-scrim {
                background-image: linear-gradient(
                    to top,
                    rgba(8, 10, 16, 0.82) 0%,
                    rgba(8, 10, 16, 0.24) 32%,
                    transparent 58%
                );
            }
            .wide-card-frame {
                border-radius: 14px;
                border: 1px solid alpha(currentColor, 0.14);
                background-color: #14161f;
                box-shadow: 0 6px 18px rgba(0, 0, 0, 0.26);
            }
            .wide-card-scrim {
                background-image: linear-gradient(
                    to top,
                    rgba(8, 10, 16, 0.92) 0%,
                    rgba(8, 10, 16, 0.45) 48%,
                    rgba(8, 10, 16, 0.12) 100%
                );
            }
            .wide-card-title {
                color: #ffffff;
                font-weight: 700;
                font-size: 13px;
                text-shadow: 0 1px 6px rgba(0, 0, 0, 0.6);
            }
            .wide-card-sub {
                color: rgba(255, 255, 255, 0.80);
                font-size: 11px;
                font-weight: 600;
            }
            .wide-play-badge {
                background-color: alpha(@accent_bg_color, 0.90);
                color: #ffffff;
                border-radius: 999px;
                padding: 8px;
                box-shadow: 0 4px 12px rgba(0, 0, 0, 0.4);
            }
            .score-badge {
                color: #ffffff;
                border-radius: 8px;
                padding: 2px 7px;
                font-size: 11px;
                font-weight: 700;
                border: 1px solid rgba(255, 255, 255, 0.14);
            }
            .score-high {
                background-color: rgba(14, 78, 46, 0.88);
                border-color: rgba(74, 222, 128, 0.42);
            }
            .score-mid {
                background-color: rgba(94, 62, 14, 0.88);
                border-color: rgba(251, 191, 36, 0.38);
            }
            .score-low {
                background-color: rgba(16, 18, 26, 0.84);
            }
            .rank-badge {
                background-image: linear-gradient(
                    135deg,
                    alpha(@accent_bg_color, 0.95),
                    rgba(124, 58, 237, 0.92)
                );
                color: #ffffff;
                border-radius: 8px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 800;
                box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
            }
            .format-badge {
                background-color: rgba(12, 14, 22, 0.78);
                color: rgba(255, 255, 255, 0.95);
                border-radius: 6px;
                padding: 2px 7px;
                font-size: 10px;
                font-weight: 700;
            }
            .card-title {
                font-weight: 600;
                font-size: 13px;
            }
            .continue-bar trough, .continue-bar progress {
                min-height: 4px;
                border-radius: 0;
            }
            .shelf-arrow {
                min-width: 30px;
                min-height: 30px;
            }
            .search-chip {
                background-color: alpha(@accent_bg_color, 0.14);
                border: 1px solid alpha(@accent_bg_color, 0.25);
                font-size: 12px;
                font-weight: 600;
            }
            .search-chip:hover {
                background-color: alpha(@accent_bg_color, 0.26);
            }
            .detail-banner {
                border-radius: 16px;
                border: 1px solid alpha(currentColor, 0.12);
                background-color: #14161f;
                box-shadow: 0 10px 26px rgba(0, 0, 0, 0.24);
            }
            .detail-banner-scrim {
                background-image:
                    linear-gradient(
                        to top,
                        rgba(12, 14, 20, 0.96) 0%,
                        rgba(12, 14, 20, 0.72) 52%,
                        rgba(12, 14, 20, 0.34) 100%
                    );
            }
            .detail-title {
                color: #ffffff;
                font-size: 24px;
                font-weight: 800;
                text-shadow: 0 2px 10px rgba(0, 0, 0, 0.55);
            }
            .detail-sub {
                color: rgba(255, 255, 255, 0.76);
                font-size: 13px;
            }
            .detail-meta {
                color: rgba(255, 255, 255, 0.88);
                font-size: 13px;
                font-weight: 600;
            }
            .detail-cover {
                border-radius: 12px;
                border: 1px solid rgba(255, 255, 255, 0.20);
                box-shadow: 0 10px 24px rgba(0, 0, 0, 0.45);
            }
            .ep-badge-watched {
                background-color: rgba(22, 101, 52, 0.25);
                border: 1px solid rgba(74, 222, 128, 0.40);
                color: #4ade80;
                border-radius: 999px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 700;
            }
            .ep-badge-resume {
                background-color: alpha(@accent_bg_color, 0.22);
                border: 1px solid alpha(@accent_bg_color, 0.42);
                color: @accent_color;
                border-radius: 999px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 700;
            }
            .relation-btn {
                border-radius: 12px;
                padding: 6px 12px;
            }
            .ep-card {
                background-color: alpha(@card_bg_color, 0.85);
                border: 1px solid alpha(currentColor, 0.08);
                border-radius: 14px;
                padding: 10px 12px;
                transition: background-color 140ms ease, border-color 140ms ease;
            }
            .ep-card:hover {
                background-color: alpha(@accent_bg_color, 0.10);
                border-color: alpha(@accent_bg_color, 0.28);
            }
            .ep-card-selected {
                background-color: alpha(@accent_bg_color, 0.16);
                border-color: alpha(@accent_bg_color, 0.50);
            }
            .ep-thumb-frame {
                border-radius: 10px;
                border: 1px solid alpha(currentColor, 0.12);
                background-color: #14161f;
                box-shadow: 0 3px 10px rgba(0, 0, 0, 0.24);
            }
            .ep-thumb-btn {
                padding: 0;
                border-radius: 10px;
            }
            .ep-card-title {
                font-weight: 700;
                font-size: 14px;
            }
            .ep-badge-dl {
                background-color: rgba(22, 101, 52, 0.22);
                border: 1px solid rgba(74, 222, 128, 0.32);
                color: #4ade80;
                border-radius: 999px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 700;
            }
            .ep-badge-sub {
                background-color: alpha(currentColor, 0.08);
                color: alpha(currentColor, 0.72);
                border-radius: 999px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            .ep-badge-busy {
                background-color: alpha(@accent_bg_color, 0.20);
                color: @accent_color;
                border-radius: 999px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 700;
            }
            .ep-badge-skip {
                background-color: rgba(124, 58, 237, 0.22);
                border: 1px solid rgba(167, 139, 250, 0.36);
                color: #c4b5fd;
                border-radius: 999px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 700;
            }
            .queue-active-card {
                background-color: alpha(@accent_bg_color, 0.12);
                border: 1px solid alpha(@accent_bg_color, 0.26);
                border-radius: 12px;
                padding: 10px 12px;
            }
            .queue-row {
                background-color: alpha(@card_bg_color, 0.70);
                border: 1px solid alpha(currentColor, 0.08);
                border-radius: 10px;
                padding: 6px 10px;
            }
            .new-ep-badge {
                background-image: linear-gradient(
                    135deg,
                    rgba(22, 163, 74, 0.94),
                    rgba(5, 150, 105, 0.94)
                );
                color: #ffffff;
                border-radius: 8px;
                padding: 2px 7px;
                font-size: 11px;
                font-weight: 800;
                border: 1px solid rgba(134, 239, 172, 0.45);
                box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
            }
            .bookmark-btn {
                background-color: rgba(14, 16, 24, 0.62);
                color: #ffffff;
                border: 1px solid rgba(255, 255, 255, 0.22);
                font-weight: 600;
            }
            .bookmark-btn:hover {
                background-color: rgba(14, 16, 24, 0.84);
            }
            .bookmark-btn-active {
                background-color: alpha(@accent_bg_color, 0.28);
                border-color: alpha(@accent_bg_color, 0.65);
                color: #ffffff;
            }
            .filter-bar dropdown button {
                min-height: 32px;
                padding: 2px 10px;
                font-size: 12px;
            }
            .download-toast {
                background-color: rgba(20, 23, 33, 0.94);
                border: 1px solid alpha(@accent_bg_color, 0.45);
                border-radius: 999px;
                padding: 6px 8px 6px 8px;
                box-shadow: 0 10px 30px rgba(0, 0, 0, 0.48);
            }
        """)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def do_activate(self):
        AniDmWindow(self).present()

    def do_shutdown(self):
        flaresolverr.stop()
        Adw.Application.do_shutdown(self)


def main():
    AniDmApp().run(None)
