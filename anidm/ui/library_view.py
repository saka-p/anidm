"""Library grid view for downloaded anime, Plan to Watch bookmarks, and new episode alerts."""

import re
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk, Pango

from ..library import scan_library
from ..metadata.anilist import AnimeInfo
from .episode_page import EpisodePage
from .widgets import format_media_type, score_css_class

TILE_W, TILE_H = 154, 220


class LibraryView(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self._airing_status = {}
        self._tile_badges = {}
        self._checking_updates = False
        self._series_summary = (0, 0)

        self.header_title = Gtk.Label(label="Your Library", xalign=0)
        self.header_title.add_css_class("title-1")
        self.header_sub = Gtk.Label(xalign=0)
        self.header_sub.add_css_class("dim-label")
        self.header_sub.add_css_class("caption")

        header_titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        header_titles.set_hexpand(True)
        header_titles.append(self.header_title)
        header_titles.append(self.header_sub)

        self.check_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        self.check_btn.add_css_class("flat")
        self.check_btn.set_valign(Gtk.Align.CENTER)
        self.check_btn.set_tooltip_text("Check for newly aired episodes")
        self.check_btn.connect("clicked", lambda _b: self.refresh(force_airing=True))

        header_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header_row.append(header_titles)
        header_row.append(self.check_btn)

        self.flowbox = Gtk.FlowBox()
        self.flowbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.flowbox.set_halign(Gtk.Align.START)
        self.flowbox.set_valign(Gtk.Align.START)
        self.flowbox.set_homogeneous(True)
        self.flowbox.set_column_spacing(14)
        self.flowbox.set_row_spacing(18)
        self.flowbox.set_min_children_per_line(2)
        self.flowbox.set_max_children_per_line(12)
        self.flowbox.connect("child-activated", self._on_tile_activated)

        self.downloads_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.downloads_section.append(header_row)
        self.downloads_section.append(self.flowbox)

        self.bm_title = Gtk.Label(label="Plan to Watch", xalign=0)
        self.bm_title.add_css_class("title-2")
        self.bm_sub = Gtk.Label(xalign=0)
        self.bm_sub.add_css_class("dim-label")
        self.bm_sub.add_css_class("caption")

        bm_header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        bm_header.append(self.bm_title)
        bm_header.append(self.bm_sub)

        self.bookmarks_flowbox = Gtk.FlowBox()
        self.bookmarks_flowbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.bookmarks_flowbox.set_halign(Gtk.Align.START)
        self.bookmarks_flowbox.set_valign(Gtk.Align.START)
        self.bookmarks_flowbox.set_homogeneous(True)
        self.bookmarks_flowbox.set_column_spacing(14)
        self.bookmarks_flowbox.set_row_spacing(18)
        self.bookmarks_flowbox.set_min_children_per_line(2)
        self.bookmarks_flowbox.set_max_children_per_line(12)
        self.bookmarks_flowbox.connect("child-activated", self._on_tile_activated)

        self.bookmarks_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.bookmarks_section.set_margin_top(16)
        self.bookmarks_section.append(bm_header)
        self.bookmarks_section.append(self.bookmarks_flowbox)
        self.bookmarks_section.set_visible(False)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        content.set_margin_top(20)
        content.set_margin_bottom(36)
        content.set_margin_start(28)
        content.set_margin_end(28)
        content.append(self.downloads_section)
        content.append(self.bookmarks_section)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(1480)
        clamp.set_tightening_threshold(1120)
        clamp.set_child(content)

        grid_scroller = Gtk.ScrolledWindow()
        grid_scroller.set_vexpand(True)
        grid_scroller.set_child(clamp)

        self.empty = Adw.StatusPage()
        self.empty.set_icon_name("folder-videos-symbolic")
        self.empty.set_title("No downloads yet")
        self.empty.set_description(
            "Anime you download or bookmark for Plan to Watch will show up here."
        )

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(grid_scroller, "grid")
        self.stack.add_named(self.empty, "empty")
        self.append(self.stack)

    @staticmethod
    def _clear_flowbox(fb):
        child = fb.get_first_child()
        while child is not None:
            fb.remove(child)
            child = fb.get_first_child()

    def refresh(self, force_airing=False):
        self._clear_flowbox(self.flowbox)
        self._clear_flowbox(self.bookmarks_flowbox)
        self._tile_badges = {}

        series = self._scan()
        bookmarks = self.window.bookmarks.all_items() if hasattr(self.window, "bookmarks") else []

        if not series and not bookmarks:
            self.stack.set_visible_child_name("empty")
            return

        self.stack.set_visible_child_name("grid")

        if series:
            self.downloads_section.set_visible(True)
            total_eps = sum(count for _name, _path, count, _info in series)
            self._series_summary = (len(series), total_eps)
            self._update_header_sub()
            airing_ids = []
            for name, path, count, info in series:
                tile = self._make_tile(name, path, count, info)
                self.flowbox.insert(tile, -1)
                if info is not None and info.anilist_id:
                    airing_ids.append(int(info.anilist_id))
            if airing_ids:
                self._apply_airing_badges()
                self._start_airing_check(airing_ids, force_refresh=force_airing)
        else:
            self.downloads_section.set_visible(False)
            self._series_summary = (0, 0)

        if bookmarks:
            self.bookmarks_section.set_visible(True)
            self.bookmarks_section.set_margin_top(14 if series else 0)
            self.bm_sub.set_label(
                f"{len(bookmarks)} {'title' if len(bookmarks) == 1 else 'titles'} saved for later"
            )
            for info in bookmarks:
                self.bookmarks_flowbox.insert(self._make_bookmark_tile(info), -1)
        else:
            self.bookmarks_section.set_visible(False)

    def _scan(self):
        return scan_library(self.window.library_dir, layout=self.window.library_layout)

    def _update_header_sub(self):
        n_titles, total_eps = self._series_summary
        bits = [
            f"{n_titles} {'title' if n_titles == 1 else 'titles'}",
            f"{total_eps} {'file' if total_eps == 1 else 'files'} downloaded",
        ]
        new_shows = sum(
            1
            for aid, (_badge, count) in self._tile_badges.items()
            if self._new_ep_count(aid, count) > 0
        )
        if new_shows > 0:
            bits.append(
                f"{new_shows} {'show has' if new_shows == 1 else 'shows have'} new episodes"
            )
        self.header_sub.set_label(" · ".join(bits))

    def _new_ep_count(self, anilist_id, downloaded_count):
        status = self._airing_status.get(anilist_id)
        if status is None or status.aired_episodes is None:
            return 0
        return max(0, int(status.aired_episodes) - int(downloaded_count))

    def _apply_airing_badges(self):
        for aid, (badge, count) in self._tile_badges.items():
            diff = self._new_ep_count(aid, count)
            if diff > 0:
                badge.set_label(f"+{diff} new")
                badge.set_visible(True)
            else:
                badge.set_visible(False)
        self._update_header_sub()

    def _start_airing_check(self, anilist_ids, force_refresh=False):
        if self._checking_updates:
            return
        self._checking_updates = True
        self.check_btn.set_sensitive(False)

        def worker():
            try:
                statuses = self.window.anilist.check_airing_updates(
                    anilist_ids, force_refresh=force_refresh
                )
            except Exception:
                statuses = None
            GLib.idle_add(self._on_airing_checked, statuses)

        threading.Thread(target=worker, daemon=True).start()

    def _on_airing_checked(self, statuses):
        self._checking_updates = False
        self.check_btn.set_sensitive(True)
        if statuses:
            self._airing_status.update(statuses)
            self._apply_airing_badges()
        return False

    def _make_tile(self, name, path, count, info):
        poster = Gtk.Overlay()
        poster.add_css_class("poster-frame")
        poster.set_overflow(Gtk.Overflow.HIDDEN)
        poster.set_size_request(TILE_W, TILE_H)
        poster.set_halign(Gtk.Align.START)
        poster.set_valign(Gtk.Align.START)
        poster.set_vexpand(False)

        if info is not None and info.cover_url:
            picture = Gtk.Picture()
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            picture.set_size_request(TILE_W, TILE_H)
            poster.set_child(picture)
            self.window._load_cover_sized(info, picture, TILE_W, TILE_H)
        else:
            fallback_box = Gtk.Box()
            fallback_box.set_size_request(TILE_W, TILE_H)
            icon = Gtk.Image(icon_name="video-x-generic-symbolic")
            icon.set_pixel_size(56)
            icon.add_css_class("dim-label")
            icon.set_halign(Gtk.Align.CENTER)
            icon.set_valign(Gtk.Align.CENTER)
            icon.set_hexpand(True)
            icon.set_vexpand(True)
            fallback_box.append(icon)
            poster.set_child(fallback_box)

        scrim = Gtk.Box()
        scrim.add_css_class("poster-scrim")
        scrim.set_hexpand(True)
        scrim.set_vexpand(True)
        scrim.set_can_target(False)
        poster.add_overlay(scrim)

        top_left_badges = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        top_left_badges.set_halign(Gtk.Align.START)
        top_left_badges.set_valign(Gtk.Align.START)
        top_left_badges.set_margin_top(8)
        top_left_badges.set_margin_start(8)

        new_pill = Gtk.Label()
        new_pill.add_css_class("new-ep-badge")
        new_pill.set_halign(Gtk.Align.START)
        new_pill.set_visible(False)
        top_left_badges.append(new_pill)

        tracked_store = getattr(self.window, "tracked", None)
        if info is not None and info.anilist_id and tracked_store and tracked_store.is_tracked(info.anilist_id):
            auto_pill = Gtk.Label(label="Auto")
            auto_pill.add_css_class("tracked-badge")
            auto_pill.set_halign(Gtk.Align.START)
            top_left_badges.append(auto_pill)

        poster.add_overlay(top_left_badges)
        if info is not None and info.anilist_id:
            self._tile_badges[int(info.anilist_id)] = (new_pill, count)

        if info is not None and info.score:
            score_pill = Gtk.Label(label=f"★ {info.score}%")
            score_pill.add_css_class("score-badge")
            score_pill.add_css_class(score_css_class(info.score))
            score_pill.set_halign(Gtk.Align.END)
            score_pill.set_valign(Gtk.Align.START)
            score_pill.set_margin_top(8)
            score_pill.set_margin_end(8)
            poster.add_overlay(score_pill)

        is_movie = path.parent.name == "Movies"
        watch_store = getattr(self.window, "watch_store", None)
        watched_count = watch_store.watched_count_in(path) if watch_store else 0
        latest = watch_store.latest_in(path) if watch_store else None
        progress_frac = None

        if is_movie:
            if watched_count > 0:
                badge_text = "Movie · Watched"
                progress_frac = 1.0
            elif latest is not None and not latest.watched and latest.position_sec >= 5.0:
                badge_text = "Movie · In progress"
                progress_frac = latest.progress
            else:
                badge_text = "Movie"
        elif watched_count > 0:
            badge_text = f"{watched_count}/{count} watched"
            progress_frac = watched_count / float(count)
        else:
            badge_text = f"{count} ep{'s' if count != 1 else ''}"

        fmt_pill = Gtk.Label(label=badge_text)
        fmt_pill.add_css_class("format-badge")
        fmt_pill.set_halign(Gtk.Align.START)
        fmt_pill.set_valign(Gtk.Align.END)
        fmt_pill.set_margin_bottom(10 if progress_frac is not None else 8)
        fmt_pill.set_margin_start(8)
        poster.add_overlay(fmt_pill)

        if progress_frac is not None:
            bar = Gtk.ProgressBar()
            bar.set_fraction(max(0.04, min(1.0, progress_frac)))
            bar.add_css_class("continue-bar")
            bar.set_valign(Gtk.Align.END)
            bar.set_hexpand(True)
            poster.add_overlay(bar)

        title = Gtk.Label(label=(info.title if info else name), xalign=0, yalign=0)
        title.add_css_class("card-title")
        title.set_wrap(True)
        title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title.set_lines(2)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_max_width_chars(17)
        title.set_width_chars(17)
        title.set_valign(Gtk.Align.START)

        genres = (info.genres or []) if info else []
        sub_text = " · ".join(genres[:2]) if genres else (str(info.year) if (info and info.year) else "")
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
        card.set_size_request(TILE_W, -1)
        card.append(poster)
        card.append(title)
        card.append(sub)
        card.info = info
        card.series_name = name
        card.series_path = str(path)

        if info is None or not info.cover_url:
            lookup_title = (info.title if info else None) or re.sub(
                r"\s*\((?:Season\s*\d+|\d{4})\)$", "", name
            )
            self.window.cover_pool.submit(
                self._enrich_tile_from_anilist,
                lookup_title,
                card,
                poster,
                sub,
                info is None or not info.score,
                new_pill,
                count,
            )

        return card

    def _make_bookmark_tile(self, info):
        poster = Gtk.Overlay()
        poster.add_css_class("poster-frame")
        poster.set_overflow(Gtk.Overflow.HIDDEN)
        poster.set_size_request(TILE_W, TILE_H)
        poster.set_halign(Gtk.Align.START)
        poster.set_valign(Gtk.Align.START)
        poster.set_vexpand(False)

        if info.cover_url:
            picture = Gtk.Picture()
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            picture.set_size_request(TILE_W, TILE_H)
            poster.set_child(picture)
            self.window._load_cover_sized(info, picture, TILE_W, TILE_H)
        else:
            fallback_box = Gtk.Box()
            fallback_box.set_size_request(TILE_W, TILE_H)
            icon = Gtk.Image(icon_name="user-bookmarks-symbolic")
            icon.set_pixel_size(52)
            icon.add_css_class("dim-label")
            icon.set_halign(Gtk.Align.CENTER)
            icon.set_valign(Gtk.Align.CENTER)
            icon.set_hexpand(True)
            icon.set_vexpand(True)
            fallback_box.append(icon)
            poster.set_child(fallback_box)

        scrim = Gtk.Box()
        scrim.add_css_class("poster-scrim")
        scrim.set_hexpand(True)
        scrim.set_vexpand(True)
        scrim.set_can_target(False)
        poster.add_overlay(scrim)

        if info.score:
            score_pill = Gtk.Label(label=f"★ {info.score}%")
            score_pill.add_css_class("score-badge")
            score_pill.add_css_class(score_css_class(info.score))
            score_pill.set_halign(Gtk.Align.END)
            score_pill.set_valign(Gtk.Align.START)
            score_pill.set_margin_top(8)
            score_pill.set_margin_end(8)
            poster.add_overlay(score_pill)

        fmt = format_media_type(info.format)
        bits = [b for b in (fmt, f"{info.episodes} ep" if info.episodes else "") if b]
        if bits:
            fmt_pill = Gtk.Label(label=" · ".join(bits))
            fmt_pill.add_css_class("format-badge")
            fmt_pill.set_halign(Gtk.Align.START)
            fmt_pill.set_valign(Gtk.Align.END)
            fmt_pill.set_margin_bottom(8)
            fmt_pill.set_margin_start(8)
            poster.add_overlay(fmt_pill)

        title = Gtk.Label(label=(info.title or info.romaji or ""), xalign=0, yalign=0)
        title.add_css_class("card-title")
        title.set_wrap(True)
        title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title.set_lines(2)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_max_width_chars(17)
        title.set_width_chars(17)
        title.set_valign(Gtk.Align.START)

        genres = info.genres or []
        sub_text = " · ".join(genres[:2]) if genres else (str(info.year) if info.year else "")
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
        card.set_size_request(TILE_W, -1)
        card.append(poster)
        card.append(title)
        card.append(sub)
        card.info = info
        card.series_name = info.title or ""
        return card

    def _enrich_tile_from_anilist(
        self, lookup_title, card, poster, sub, need_score, new_pill=None, count=0
    ):
        resolved = self.window.anilist.resolve_info(lookup_title)
        if resolved is None:
            return

        def apply_meta():
            if card.info is None:
                card.info = resolved
            else:
                if not card.info.cover_url:
                    card.info.cover_url = resolved.cover_url
                    card.info.cover_url_large = resolved.cover_url_large
                if not card.info.banner_url:
                    card.info.banner_url = resolved.banner_url
                if not card.info.anilist_id:
                    card.info.anilist_id = resolved.anilist_id
                if not card.info.description:
                    card.info.description = resolved.description
                if not card.info.genres:
                    card.info.genres = resolved.genres
                if not card.info.score:
                    card.info.score = resolved.score

            if new_pill is not None and card.info.anilist_id:
                self._tile_badges[int(card.info.anilist_id)] = (new_pill, count)
                self._apply_airing_badges()

            if resolved.cover_url:
                picture = Gtk.Picture()
                picture.set_content_fit(Gtk.ContentFit.COVER)
                picture.set_can_shrink(True)
                picture.set_size_request(TILE_W, TILE_H)
                poster.set_child(picture)
                self.window._load_cover_sized(card.info, picture, TILE_W, TILE_H)
            if need_score and resolved.score:
                score_pill = Gtk.Label(label=f"★ {resolved.score}%")
                score_pill.add_css_class("score-badge")
                score_pill.add_css_class(score_css_class(resolved.score))
                score_pill.set_halign(Gtk.Align.END)
                score_pill.set_valign(Gtk.Align.START)
                score_pill.set_margin_top(8)
                score_pill.set_margin_end(8)
                poster.add_overlay(score_pill)
            if resolved.genres and not sub.get_label():
                sub.set_label(" · ".join(resolved.genres[:2]))
                sub.set_visible(True)
            return False

        GLib.idle_add(apply_meta)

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
