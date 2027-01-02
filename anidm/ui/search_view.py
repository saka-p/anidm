"""Search and filtered AniList browse view."""

import datetime
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk, Pango

from .. import catalog, meta
from ..backends.base import Anime
from ..metadata.anilist import (
    BROWSE_FORMATS,
    BROWSE_GENRES,
    BROWSE_SORTS,
    AnimeInfo,
)
from .episode_page import EpisodePage
from .widgets import format_media_type, score_css_class


class SearchView(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.window = window
        self.set_margin_top(20)
        self.set_margin_bottom(28)
        self.set_margin_start(28)
        self.set_margin_end(28)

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

        self.append(search_bar_clamp)
        self.append(filter_clamp)
        self.append(self.spinner)
        self.append(self.search_stack)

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
            infos, has_next = self.window.anilist.browse(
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
                animes = self.window.backend.search(query)
                items = [(a, None, False) for a in animes]
            except Exception as e:
                backend_err = str(e)

        if not items:
            try:
                al_hits = self.window.anilist.search(query)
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
        self.window._compute_cover_size()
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
        self.window.toasts.add_toast(Adw.Toast(title=f"Search failed: {message}"))
        return False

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
        passed_anime = (
            anime if (self.window.backend.supports_catalog and not from_anilist) else None
        )
        self.window.navview.push(EpisodePage(self.window, info, anime=passed_anime))
        self.window._refresh_downloads()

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
            self.window._load_cover_url(cover_url, picture, w, h)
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
            self.window.cover_pool.submit(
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
        resolved = self.window.anilist.resolve_info(title_str)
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
                self.window._load_cover_url(resolved.cover_url, picture, w, h)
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

    def _clear_results(self):
        child = self.results.get_first_child()
        while child is not None:
            self.results.remove(child)
            child = self.results.get_first_child()

    def _set_loading(self, loading):
        self.search_entry.set_sensitive(not loading)
        self.spinner.set_visible(loading)
