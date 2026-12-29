"""Library grid view for downloaded anime."""

import re

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk, Pango

from ..library import scan_library
from ..metadata.anilist import AnimeInfo
from .episode_page import EpisodePage
from .widgets import score_css_class

TILE_W, TILE_H = 154, 220


class LibraryView(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window

        self.header_title = Gtk.Label(label="Your Library", xalign=0)
        self.header_title.add_css_class("title-1")
        self.header_sub = Gtk.Label(xalign=0)
        self.header_sub.add_css_class("dim-label")
        self.header_sub.add_css_class("caption")

        header_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        header_box.append(self.header_title)
        header_box.append(self.header_sub)

        self.flowbox = Gtk.FlowBox()
        self.flowbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.flowbox.set_halign(Gtk.Align.START)
        self.flowbox.set_valign(Gtk.Align.START)
        self.flowbox.set_homogeneous(True)
        self.flowbox.set_column_spacing(10)
        self.flowbox.set_row_spacing(14)
        self.flowbox.set_min_children_per_line(2)
        self.flowbox.set_max_children_per_line(12)
        self.flowbox.connect("child-activated", self._on_tile_activated)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        content.set_margin_top(16)
        content.set_margin_bottom(24)
        content.set_margin_start(20)
        content.set_margin_end(20)
        content.append(header_box)
        content.append(self.flowbox)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(1600)
        clamp.set_tightening_threshold(1200)
        clamp.set_child(content)

        grid_scroller = Gtk.ScrolledWindow()
        grid_scroller.set_vexpand(True)
        grid_scroller.set_child(clamp)

        self.empty = Adw.StatusPage()
        self.empty.set_icon_name("folder-videos-symbolic")
        self.empty.set_title("No downloads yet")
        self.empty.set_description("Anime you download will show up here.")

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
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
        total_eps = sum(count for _name, _path, count, _info in series)
        self.header_sub.set_label(
            f"{len(series)} {'title' if len(series) == 1 else 'titles'} · "
            f"{total_eps} {'file' if total_eps == 1 else 'files'} downloaded"
        )
        self.stack.set_visible_child_name("grid")
        for name, path, count, info in series:
            self.flowbox.insert(self._make_tile(name, path, count, info), -1)

    def _scan(self):
        return scan_library(self.window.library_dir, layout=self.window.library_layout)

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
            self.window.cover_pool.submit(
                self.window._load_cover_sized, info, picture, TILE_W, TILE_H
            )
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
            )

        return card

    def _enrich_tile_from_anilist(self, lookup_title, card, poster, sub, need_score):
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

            if resolved.cover_url:
                picture = Gtk.Picture()
                picture.set_content_fit(Gtk.ContentFit.COVER)
                picture.set_can_shrink(True)
                picture.set_size_request(TILE_W, TILE_H)
                poster.set_child(picture)
                self.window.cover_pool.submit(
                    self.window._load_cover_sized, card.info, picture, TILE_W, TILE_H
                )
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
