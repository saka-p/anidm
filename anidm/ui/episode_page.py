"""Anime detail and streaming-style episode page with 16:9 episode cards."""

import hashlib
import html
import re
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango

from ..chapters import embed_chapters, find_chapter_segments
from ..downloads import Status
from ..intro_detect import detect_season_intros, lookup_skip_times
from ..library import write_sidecar
from ..synopsis_fading import SynopsisFading
from ..watch_state import stream_key
from .picker_page import PickerPage
from .widgets import (
    format_media_type,
    format_timestamp,
    norm_title,
    play_file,
    score_css_class,
    stream_media,
    title_similarity,
)

THUMB_W, THUMB_H = 168, 96


class EpisodePage(Adw.NavigationPage):
    def __init__(self, window, info, anime=None):
        super().__init__(title=info.title)
        self.window = window
        self.info = info
        self.anime = anime
        self._active_backend = window.backend
        self._updating_source_dd = False
        self._ep_meta = {}
        self._chapter_cache = {}
        self._detecting_intros = False

        actions = Gio.SimpleActionGroup()
        redl = Gio.SimpleAction.new("redownload", GLib.VariantType.new("s"))
        redl.connect("activate", self._act_redownload)
        actions.add_action(redl)
        dele = Gio.SimpleAction.new("delete", GLib.VariantType.new("s"))
        dele.connect("activate", self._act_delete)
        actions.add_action(dele)
        mark_w = Gio.SimpleAction.new("mark_watched", GLib.VariantType.new("s"))
        mark_w.connect("activate", self._act_mark_watched)
        actions.add_action(mark_w)
        mark_u = Gio.SimpleAction.new("mark_unwatched", GLib.VariantType.new("s"))
        mark_u.connect("activate", self._act_mark_unwatched)
        actions.add_action(mark_u)
        self.insert_action_group("ep", actions)

        header = Adw.HeaderBar()
        self._queue_btn = self.window._make_queue_btn()
        header.pack_start(self._queue_btn)

        self.pick_btn = Gtk.Button(label="Wrong match?")
        self.pick_btn.add_css_class("flat")
        self.pick_btn.connect("clicked", self._on_pick)
        header.pack_end(self.pick_btn)

        self._source_names = ["ani-cli", "animepahe"]
        self.source_dd = Gtk.DropDown.new_from_strings(["ani-cli", "Animepahe"])
        self.source_dd.set_tooltip_text("Switch episode source for this show")
        self._sync_source_dd()
        self.source_dd.connect("notify::selected", self._on_source_changed)
        header.pack_end(self.source_dd)

        self.stack = Gtk.Stack()

        banner_overlay = Gtk.Overlay()
        banner_overlay.add_css_class("detail-banner")
        banner_overlay.set_overflow(Gtk.Overflow.HIDDEN)
        banner_overlay.set_hexpand(True)
        banner_overlay.set_vexpand(False)
        banner_overlay.set_valign(Gtk.Align.START)
        banner_overlay.set_size_request(-1, 288)

        self._banner_picture = Gtk.Picture()
        self._banner_picture.set_content_fit(Gtk.ContentFit.COVER)
        self._banner_picture.set_can_shrink(True)
        self._banner_picture.set_hexpand(True)
        self._banner_picture.set_vexpand(False)
        self._banner_picture.set_size_request(-1, 288)
        banner_overlay.set_child(self._banner_picture)

        cover_frame = Gtk.Box()
        cover_frame.set_size_request(164, 236)
        cover_frame.add_css_class("detail-cover")
        cover_frame.set_overflow(Gtk.Overflow.HIDDEN)
        cover_frame.set_valign(Gtk.Align.CENTER)
        cover_frame.set_halign(Gtk.Align.START)
        cover_frame.set_hexpand(False)
        cover_frame.set_vexpand(False)

        cover = Gtk.Picture()
        cover.set_content_fit(Gtk.ContentFit.COVER)
        cover.set_can_shrink(True)
        cover.set_hexpand(False)
        cover.set_vexpand(False)
        cover.set_size_request(164, 236)
        cover_frame.append(cover)
        self._detail_cover = cover

        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        titles.set_valign(Gtk.Align.END)
        titles.set_hexpand(True)

        title_main = Gtk.Label(label=info.english or info.romaji or "")
        title_main.add_css_class("detail-title")
        title_main.set_wrap(True)
        title_main.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title_main.set_lines(2)
        title_main.set_ellipsize(Pango.EllipsizeMode.END)
        title_main.set_hexpand(True)
        title_main.set_xalign(0)
        titles.append(title_main)

        if info.romaji and info.romaji != (info.english or ""):
            title_sub = Gtk.Label(label=info.romaji)
            title_sub.add_css_class("detail-sub")
            title_sub.set_ellipsize(Pango.EllipsizeMode.END)
            title_sub.set_hexpand(True)
            title_sub.set_xalign(0)
            titles.append(title_sub)

        meta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        meta_row.set_margin_top(4)
        if info.score:
            sc_pill = Gtk.Label(label=f"★ {info.score}%")
            sc_pill.add_css_class("score-badge")
            sc_pill.add_css_class(score_css_class(info.score))
            meta_row.append(sc_pill)

        meta_bits = []
        if info.format:
            meta_bits.append(format_media_type(info.format))
        if info.episodes:
            meta_bits.append(f"{info.episodes} Episodes")
        if info.year:
            meta_bits.append(str(info.year))
        if info.season:
            meta_bits.append(info.season.capitalize())

        if meta_bits:
            meta_label = Gtk.Label(label="  ·  ".join(meta_bits))
            meta_label.add_css_class("detail-meta")
            meta_label.set_xalign(0)
            meta_label.set_wrap(True)
            meta_row.append(meta_label)

        if info.score or meta_bits:
            titles.append(meta_row)

        if info.genres:
            genre_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            genre_box.set_margin_top(4)
            for g in info.genres[:4]:
                pill = Gtk.Label(label=g)
                pill.add_css_class("hero-genre")
                genre_box.append(pill)
            titles.append(genre_box)

        hero_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        hero_actions.set_margin_top(8)

        self._primary_play_lbl = Gtk.Label(label="Play Episode 1")
        play_cta_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        play_cta_inner.append(Gtk.Image(icon_name="media-playback-start-symbolic"))
        play_cta_inner.append(self._primary_play_lbl)
        self.primary_play_btn = Gtk.Button()
        self.primary_play_btn.set_child(play_cta_inner)
        self.primary_play_btn.add_css_class("suggested-action")
        self.primary_play_btn.add_css_class("pill")
        self.primary_play_btn.set_visible(False)
        self.primary_play_btn.connect("clicked", self._on_primary_play)
        hero_actions.append(self.primary_play_btn)

        self._bookmark_icon = Gtk.Image(icon_name="bookmark-new-symbolic")
        self._bookmark_lbl = Gtk.Label(label="Plan to Watch")
        bm_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bm_inner.append(self._bookmark_icon)
        bm_inner.append(self._bookmark_lbl)
        self.bookmark_btn = Gtk.Button()
        self.bookmark_btn.set_child(bm_inner)
        self.bookmark_btn.add_css_class("pill")
        self.bookmark_btn.add_css_class("bookmark-btn")
        self.bookmark_btn.connect("clicked", self._on_toggle_bookmark)
        hero_actions.append(self.bookmark_btn)
        self._sync_bookmark_btn()

        self._track_icon = Gtk.Image(icon_name="emblem-synchronizing-symbolic")
        self._track_lbl = Gtk.Label(label="Auto-Download")
        tr_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        tr_inner.append(self._track_icon)
        tr_inner.append(self._track_lbl)
        self.track_btn = Gtk.Button()
        self.track_btn.set_child(tr_inner)
        self.track_btn.add_css_class("pill")
        self.track_btn.add_css_class("bookmark-btn")
        self.track_btn.set_tooltip_text("Automatically download newly aired episodes")
        self.track_btn.connect("clicked", self._on_toggle_tracked)
        hero_actions.append(self.track_btn)
        self._sync_track_btn()

        self.match_label = Gtk.Label()
        self.match_label.add_css_class("detail-sub")
        self.match_label.add_css_class("caption")
        self.match_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.match_label.set_hexpand(True)
        self.match_label.set_xalign(0)
        self.match_label.set_margin_top(2)
        titles.append(hero_actions)
        titles.append(self.match_label)

        detail_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=26)
        detail_row.add_css_class("detail-banner-scrim")
        detail_row.set_hexpand(True)
        detail_row.set_vexpand(False)
        cover_frame.set_margin_top(26)
        cover_frame.set_margin_bottom(26)
        cover_frame.set_margin_start(26)
        titles.set_margin_top(26)
        titles.set_margin_bottom(26)
        titles.set_margin_end(26)
        detail_row.append(cover_frame)
        detail_row.append(titles)
        banner_overlay.add_overlay(detail_row)

        self._summary_expanded = False

        summary_child = Gtk.Label(
            hexpand=True,
            xalign=0,
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
        )
        summary_child.add_css_class("document")

        self.synopsis = SynopsisFading()
        self.synopsis.set_child(summary_child)
        self.synopsis.set_markup(self._clean_summary(info.description))
        self.synopsis.set_margin_top(10)

        self.more_btn = Gtk.ToggleButton(label="Show More")
        self.more_btn.add_css_class("circular")
        self.more_btn.set_halign(Gtk.Align.CENTER)
        self.more_btn.get_child().set_margin_start(24)
        self.more_btn.get_child().set_margin_end(24)
        self.more_btn.connect("toggled", self._toggle_summary)
        self.synopsis.bind_property(
            "faded",
            self.more_btn,
            "visible",
            GObject.BindingFlags.SYNC_CREATE,
        )

        rel_heading = Gtk.Label(label="Related Seasons", xalign=0)
        rel_heading.add_css_class("dim-label")
        rel_heading.add_css_class("caption")

        self.relations_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        rel_scroller = Gtk.ScrolledWindow()
        rel_scroller.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        rel_scroller.set_kinetic_scrolling(True)
        rel_scroller.set_child(self.relations_row)

        self.relations_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.relations_box.set_margin_top(6)
        self.relations_box.append(rel_heading)
        self.relations_box.append(rel_scroller)
        self.relations_box.set_visible(False)

        self.list_spinner = Adw.Spinner()
        self.list_spinner.set_size_request(32, 32)
        self.list_spinner.set_halign(Gtk.Align.CENTER)
        self.list_spinner.set_margin_top(24)
        self.list_spinner.set_margin_bottom(24)

        self.list_divider = Gtk.Separator()
        self.list_divider.add_css_class("ep-divider")

        self.ep_header_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.ep_header_row.set_margin_top(6)
        self.ep_heading = Gtk.Label(label="Episodes", xalign=0)
        self.ep_heading.add_css_class("title-2")
        self.ep_heading.set_hexpand(True)

        self._detect_lbl = Gtk.Label(label="Detect Intros")
        detect_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        detect_inner.append(Gtk.Image(icon_name="media-skip-forward-symbolic"))
        detect_inner.append(self._detect_lbl)
        self.detect_intros_btn = Gtk.Button()
        self.detect_intros_btn.set_child(detect_inner)
        self.detect_intros_btn.add_css_class("flat")
        self.detect_intros_btn.set_tooltip_text(
            "Analyze downloaded episodes and embed Intro/Outro MP4 chapters for Jellyfin & mpv"
        )
        self.detect_intros_btn.set_visible(False)
        self.detect_intros_btn.connect("clicked", self._on_detect_intros)

        self.select_all_btn = Gtk.Button(label="Select All")
        self.select_all_btn.add_css_class("flat")
        self.select_all_btn.connect("clicked", self._on_toggle_select_all)
        self.ep_header_row.append(self.ep_heading)
        self.ep_header_row.append(self.detect_intros_btn)
        self.ep_header_row.append(self.select_all_btn)
        self.ep_header_row.set_visible(False)

        self.listbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        content.set_margin_top(20)
        content.set_margin_start(28)
        content.set_margin_end(28)
        content.set_margin_bottom(88)
        content.append(banner_overlay)
        content.append(self.synopsis)
        content.append(self.more_btn)
        content.append(self.relations_box)
        content.append(self.list_divider)
        content.append(self.ep_header_row)
        content.append(self.list_spinner)
        content.append(self.listbox)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(1220)
        clamp.set_tightening_threshold(960)
        clamp.set_child(content)

        list_scroller = Gtk.ScrolledWindow()
        list_scroller.set_vexpand(True)
        list_scroller.add_css_class("app-backdrop")
        list_scroller.set_child(clamp)

        self.stack.add_named(list_scroller, "list")

        # Clickable floating download toast revealed when episodes are selected
        self._dl_toast_lbl = Gtk.Label(label="Download")
        dl_btn_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        dl_btn_inner.append(Gtk.Image(icon_name="folder-download-symbolic"))
        dl_btn_inner.append(self._dl_toast_lbl)
        self.download_btn = Gtk.Button()
        self.download_btn.set_child(dl_btn_inner)
        self.download_btn.add_css_class("suggested-action")
        self.download_btn.add_css_class("pill")
        self.download_btn.set_sensitive(False)
        self.download_btn.connect("clicked", self._on_download)

        clear_sel_btn = Gtk.Button(icon_name="window-close-symbolic")
        clear_sel_btn.add_css_class("flat")
        clear_sel_btn.add_css_class("circular")
        clear_sel_btn.set_tooltip_text("Clear selection")
        clear_sel_btn.connect("clicked", self._on_clear_selection)

        toast_pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        toast_pill.add_css_class("download-toast")
        toast_pill.append(self.download_btn)
        toast_pill.append(clear_sel_btn)

        self.download_revealer = Gtk.Revealer()
        self.download_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self.download_revealer.set_transition_duration(200)
        self.download_revealer.set_halign(Gtk.Align.CENTER)
        self.download_revealer.set_valign(Gtk.Align.END)
        self.download_revealer.set_margin_bottom(22)
        self.download_revealer.set_reveal_child(False)
        self.download_revealer.set_child(toast_pill)

        page_overlay = Gtk.Overlay()
        page_overlay.set_child(self.stack)
        page_overlay.add_overlay(self.download_revealer)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(page_overlay)
        self.set_child(toolbar)

        self.stack.set_visible_child_name("list")
        self.list_spinner.set_visible(True)
        if anime is not None:
            threading.Thread(target=self._load_chosen, args=(anime,), daemon=True).start()
        else:
            threading.Thread(target=self._load, daemon=True).start()

        self._load_detail_images()
        if info.anilist_id:
            threading.Thread(target=self._load_relations, daemon=True).start()
            threading.Thread(target=self._load_episode_meta, daemon=True).start()
        if not info.cover_url or not info.description or not getattr(info, "banner_url", None):
            threading.Thread(target=self._enrich_from_anilist, daemon=True).start()

    def _sync_bookmark_btn(self):
        aid = getattr(self.info, "anilist_id", None)
        if not aid:
            self.bookmark_btn.set_visible(False)
            return
        self.bookmark_btn.set_visible(True)
        saved = self.window.bookmarks.is_bookmarked(aid)
        if saved:
            self._bookmark_icon.set_from_icon_name("user-bookmarks-symbolic")
            self._bookmark_lbl.set_label("Bookmarked")
            self.bookmark_btn.add_css_class("bookmark-btn-active")
        else:
            self._bookmark_icon.set_from_icon_name("bookmark-new-symbolic")
            self._bookmark_lbl.set_label("Plan to Watch")
            self.bookmark_btn.remove_css_class("bookmark-btn-active")

    def _on_toggle_bookmark(self, _btn):
        self.window.toggle_bookmark(self.info)
        self._sync_bookmark_btn()

    def _sync_track_btn(self):
        aid = getattr(self.info, "anilist_id", None)
        if not aid or not hasattr(self.window, "tracked"):
            self.track_btn.set_visible(False)
            return
        self.track_btn.set_visible(True)
        tracked = self.window.tracked.is_tracked(aid)
        if tracked:
            self._track_lbl.set_label("Auto-Downloading")
            self.track_btn.add_css_class("bookmark-btn-active")
        else:
            self._track_lbl.set_label("Auto-Download")
            self.track_btn.remove_css_class("bookmark-btn-active")

    def _on_toggle_tracked(self, _btn):
        self.window.toggle_tracked(self.info)
        self._sync_track_btn()

    def _sync_source_dd(self):
        self._updating_source_dd = True
        try:
            name = getattr(self._active_backend, "name", "animepahe")
            idx = self._source_names.index(name) if name in self._source_names else 0
            self.source_dd.set_selected(idx)
        finally:
            self._updating_source_dd = False

    def _on_source_changed(self, dd, _pspec):
        if self._updating_source_dd:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(self._source_names):
            chosen_name = self._source_names[idx]
            backend = self.window._backends.get(chosen_name)
            if backend is not None and backend is not self._active_backend:
                self._active_backend = backend
                self.reload_for_backend(keep_source=True)

    def _load_detail_images(self):
        cover_url = self.info.cover_url_large or self.info.cover_url
        if cover_url:
            if self.info.anilist_id is not None:
                cache_name = f"{self.info.anilist_id}.img"
            else:
                cache_name = hashlib.md5(cover_url.encode()).hexdigest() + ".img"
            self.window.load_image_into(self._detail_cover, cover_url, cache_name, w=156, h=224)

        banner_art = (
            getattr(self.info, "banner_url", None)
            or self.info.cover_url_large
            or self.info.cover_url
        )
        if banner_art:
            self.window._load_banner_url(banner_art, self._banner_picture, 276)

    def _enrich_from_anilist(self):
        lookup = self.info.english or self.info.romaji or self.info.title
        if not lookup:
            return
        resolved = self.window.anilist.resolve_info(lookup)
        if resolved is None:
            return

        def apply_resolved():
            had_id = bool(self.info.anilist_id)
            if not self.info.anilist_id:
                self.info.anilist_id = resolved.anilist_id
            if not self.info.cover_url and resolved.cover_url:
                self.info.cover_url = resolved.cover_url
                self.info.cover_url_large = resolved.cover_url_large or resolved.cover_url
            if not getattr(self.info, "banner_url", None) and resolved.banner_url:
                self.info.banner_url = resolved.banner_url
            self._load_detail_images()
            self._sync_bookmark_btn()
            self._sync_track_btn()
            if not self.info.description and resolved.description:
                self.info.description = resolved.description
                self.synopsis.set_markup(self._clean_summary(resolved.description))
            if not had_id and self.info.anilist_id:
                threading.Thread(target=self._load_relations, daemon=True).start()
                threading.Thread(target=self._load_episode_meta, daemon=True).start()
            return False

        GLib.idle_add(apply_resolved)

    def _load_episode_meta(self):
        if not self.info.anilist_id:
            return
        try:
            ep_meta = self.window.anilist.get_episode_metadata(self.info.anilist_id)
        except Exception:
            return
        if ep_meta:
            GLib.idle_add(self._apply_episode_meta, ep_meta)

    def _apply_episode_meta(self, ep_meta):
        self._ep_meta = ep_meta
        for row in self._rows():
            self._update_row_meta(row)
        return False

    def _meta_for_episode(self, ep):
        if not self._ep_meta:
            return None
        try:
            num = int(ep.number)
        except (TypeError, ValueError):
            return None
        m = self._ep_meta.get(num)
        if m is not None:
            return m
        # Handle absolute numbering (e.g. eps 39..50 mapped to season 1..12)
        entry_min = getattr(self._active_backend, "_entry_min", None)
        base_min = entry_min.get(self.anime.title) if (entry_min and self.anime) else None
        if base_min is None:
            nums = []
            for r in self._rows():
                try:
                    n = int(r._episode.number)
                    if n >= 1:
                        nums.append(n)
                except (TypeError, ValueError):
                    pass
            base_min = min(nums) if nums else None
        if base_min is not None and base_min > 1:
            return self._ep_meta.get(num - base_min + 1)
        return None

    def _update_row_meta(self, row):
        ep = row._episode
        m = self._meta_for_episode(ep)
        if m is not None and m.title and m.title.lower() != f"episode {ep.number}":
            row._title_lbl.set_label(f"{ep.number}. {m.title}")
        else:
            row._title_lbl.set_label(f"Episode {ep.number}")

        thumb_url = (
            (m.thumbnail if m else None)
            or getattr(self.info, "banner_url", None)
            or self.info.cover_url_large
            or self.info.cover_url
        )
        if thumb_url and getattr(row, "_thumb_url", None) != thumb_url:
            row._thumb_url = thumb_url
            cache_name = "ep_" + hashlib.md5(thumb_url.encode()).hexdigest() + ".img"
            self.window.load_image_into(row._thumb_pic, thumb_url, cache_name, w=THUMB_W, h=THUMB_H)

    def _load_relations(self):
        try:
            items = self.window.anilist.get_relations(self.info.anilist_id)
        except Exception:
            return
        if items:
            GLib.idle_add(self._show_relations, items)

    @staticmethod
    def _relation_badge(relation_type):
        return {
            "PREQUEL": "← Prequel",
            "SEQUEL": "Sequel →",
            "PARENT": "Parent",
            "SIDE_STORY": "Side Story",
        }.get(relation_type, relation_type.replace("_", " ").title())

    def _show_relations(self, items):
        child = self.relations_row.get_first_child()
        while child is not None:
            self.relations_row.remove(child)
            child = self.relations_row.get_first_child()

        for rel in items:
            badge = self._relation_badge(rel.relation_type)
            title = rel.info.title or rel.info.romaji or ""
            label_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            badge_lbl = Gtk.Label(label=badge, xalign=0)
            badge_lbl.add_css_class("caption")
            badge_lbl.add_css_class("dim-label")
            title_lbl = Gtk.Label(label=title, xalign=0)
            title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            title_lbl.set_max_width_chars(24)
            label_box.append(badge_lbl)
            label_box.append(title_lbl)

            btn = Gtk.Button()
            btn.add_css_class("relation-btn")
            btn.set_child(label_box)
            btn.set_tooltip_text(f"{badge}: {title}")
            btn.connect("clicked", self._on_relation_clicked, rel.info)
            self.relations_row.append(btn)

        self.relations_box.set_visible(bool(items))
        return False

    def _on_relation_clicked(self, _btn, rel_info):
        self.window.navview.push(EpisodePage(self.window, rel_info))

    def _match_anime(self, info, backend=None):
        backend = backend or self._active_backend
        want_year = info.year
        want_season = (info.season or "").lower()
        target_norms = [norm_title(t) for t in (info.english, info.romaji, info.title) if t]
        best = None
        best_score = 0.0

        seen = {}
        queries = []
        for title in (info.english, info.romaji, info.title):
            if title and title not in queries:
                queries.append(title)
        for title in queries:
            try:
                results = backend.search(title)
            except Exception:
                continue
            for r in results:
                seen[r.slug] = r
                if info.anilist_id and getattr(r, "anilist_id", None) == info.anilist_id:
                    return r

        for r in seen.values():
            title_score = max(
                (title_similarity(t, r.title) for t in queries),
                default=0.0,
            )

            bonus = 0.0
            r_season = (getattr(r, "season", "") or "").lower()
            if want_year and r.year == want_year:
                bonus += 0.25
                if want_season and r_season == want_season:
                    bonus += 0.25
            if info.episodes and r.episodes and info.episodes == r.episodes:
                bonus += 0.15
            if norm_title(r.title) in target_norms:
                bonus += 0.35

            score = title_score + bonus
            if score > best_score:
                best_score = score
                best = r

        if best is not None and best_score >= 1.15:
            return best
        if best is not None and best.year is None and best.episodes is None and best_score >= 0.85:
            return best
        return None

    def _load(self):
        primary = self._active_backend
        other_name = "animepahe" if primary.name == "ani-cli" else "ani-cli"
        fallback = self.window._backends.get(other_name)
        candidates = [primary]
        if self.window.config.auto_fallback_backend and fallback is not None and fallback is not primary:
            candidates.append(fallback)

        last_err = None
        for idx, backend in enumerate(candidates):
            try:
                anime = self._match_anime(self.info, backend=backend)
                if anime is None:
                    last_err = f"Not found on {backend.name}."
                    continue
                episodes = backend.list_episodes(anime)
                if not episodes and idx + 1 < len(candidates):
                    last_err = f"No episodes on {backend.name}."
                    continue
                GLib.idle_add(self._on_loaded, anime, episodes, backend)
                return
            except Exception as e:
                last_err = str(e)
        GLib.idle_add(self._on_error, last_err or f"Not found on {primary.name}.")

    def _make_episode_card(self, ep):
        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        card.add_css_class("ep-card")

        thumb_overlay = Gtk.Overlay()
        thumb_overlay.add_css_class("ep-thumb-frame")
        thumb_overlay.set_overflow(Gtk.Overflow.HIDDEN)
        thumb_overlay.set_size_request(THUMB_W, THUMB_H)
        thumb_overlay.set_halign(Gtk.Align.START)
        thumb_overlay.set_valign(Gtk.Align.CENTER)
        thumb_overlay.set_hexpand(False)
        thumb_overlay.set_vexpand(False)

        thumb_pic = Gtk.Picture()
        thumb_pic.set_content_fit(Gtk.ContentFit.COVER)
        thumb_pic.set_can_shrink(True)
        thumb_pic.set_hexpand(False)
        thumb_pic.set_vexpand(False)
        thumb_pic.set_size_request(THUMB_W, THUMB_H)
        thumb_overlay.set_child(thumb_pic)

        thumb_scrim = Gtk.Box()
        thumb_scrim.add_css_class("poster-scrim")
        thumb_scrim.set_hexpand(True)
        thumb_scrim.set_vexpand(True)
        thumb_scrim.set_can_target(False)
        thumb_overlay.add_overlay(thumb_scrim)

        ep_num_pill = Gtk.Label(label=f"EP {ep.number}")
        ep_num_pill.add_css_class("format-badge")
        ep_num_pill.set_halign(Gtk.Align.START)
        ep_num_pill.set_valign(Gtk.Align.END)
        ep_num_pill.set_margin_bottom(6)
        ep_num_pill.set_margin_start(6)
        thumb_overlay.add_overlay(ep_num_pill)

        if ep.duration:
            dur_pill = Gtk.Label(label=ep.duration)
            dur_pill.add_css_class("format-badge")
            dur_pill.set_halign(Gtk.Align.END)
            dur_pill.set_valign(Gtk.Align.END)
            dur_pill.set_margin_bottom(6)
            dur_pill.set_margin_end(6)
            thumb_overlay.add_overlay(dur_pill)

        thumb_bar = Gtk.ProgressBar()
        thumb_bar.add_css_class("continue-bar")
        thumb_bar.set_valign(Gtk.Align.END)
        thumb_bar.set_hexpand(True)
        thumb_bar.set_visible(False)
        thumb_overlay.add_overlay(thumb_bar)

        thumb_btn = Gtk.Button()
        thumb_btn.add_css_class("flat")
        thumb_btn.add_css_class("ep-thumb-btn")
        thumb_btn.set_valign(Gtk.Align.CENTER)
        thumb_btn.set_child(thumb_overlay)

        info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        info_box.set_hexpand(True)
        info_box.set_valign(Gtk.Align.CENTER)

        title_lbl = Gtk.Label(label=f"Episode {ep.number}", xalign=0)
        title_lbl.add_css_class("ep-card-title")
        title_lbl.set_wrap(True)
        title_lbl.set_lines(2)
        title_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        chips = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        if ep.audio:
            audio_lbl = "Sub / Dub" if ep.audio == "sub/dub" else str(ep.audio).upper()
            audio_chip = Gtk.Label(label=audio_lbl)
            audio_chip.add_css_class("ep-badge-sub")
            chips.append(audio_chip)

        dl_chip = Gtk.Label(label="Downloaded")
        dl_chip.add_css_class("ep-badge-dl")
        dl_chip.set_visible(False)
        chips.append(dl_chip)

        busy_chip = Gtk.Label(label="Downloading…")
        busy_chip.add_css_class("ep-badge-busy")
        busy_chip.set_visible(False)
        chips.append(busy_chip)

        watch_badge = Gtk.Label()
        watch_badge.set_visible(False)
        chips.append(watch_badge)

        skip_chip = Gtk.Label(label="Intro")
        skip_chip.add_css_class("ep-badge-skip")
        skip_chip.set_visible(False)
        chips.append(skip_chip)

        info_box.append(title_lbl)
        info_box.append(chips)

        actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions_box.set_valign(Gtk.Align.CENTER)

        check = Gtk.CheckButton()
        check.set_valign(Gtk.Align.CENTER)
        check.set_halign(Gtk.Align.CENTER)
        check.set_tooltip_text("Select for download")
        check.connect("toggled", self._on_selection_changed)
        done_icon = Gtk.Image(icon_name="object-select-symbolic")
        done_icon.add_css_class("success")
        spinner = Gtk.Spinner()
        queued = Gtk.Label(label="Queued")
        queued.add_css_class("dim-label")

        status = Gtk.Stack()
        status.set_valign(Gtk.Align.CENTER)
        status.set_halign(Gtk.Align.CENTER)
        status.set_size_request(28, 28)
        status.add_named(check, "select")
        status.add_named(done_icon, "done")
        status.add_named(spinner, "busy")
        status.add_named(queued, "queued")

        play_btn = Gtk.Button(icon_name="media-playback-start-symbolic")
        play_btn.add_css_class("circular")
        play_btn.add_css_class("flat")
        play_btn.set_valign(Gtk.Align.CENTER)
        play_btn.set_visible(False)
        play_btn.connect("clicked", self._on_row_play, ep)
        thumb_btn.connect("clicked", lambda _b, c=card: self._on_thumb_clicked(c))

        menu_btn = Gtk.MenuButton()
        menu_btn.set_icon_name("view-more-symbolic")
        menu_btn.add_css_class("flat")
        menu_btn.add_css_class("circular")
        menu_btn.set_valign(Gtk.Align.CENTER)
        menu_btn.set_popover(self._make_episode_menu(ep, False))
        menu_btn.set_visible(False)

        actions_box.append(status)
        actions_box.append(play_btn)
        actions_box.append(menu_btn)

        card.append(thumb_btn)
        card.append(info_box)
        card.append(actions_box)

        card._episode = ep
        card._title_lbl = title_lbl
        card._thumb_pic = thumb_pic
        card._thumb_bar = thumb_bar
        card._thumb_url = None
        card._dl_chip = dl_chip
        card._busy_chip = busy_chip
        card._watch_badge = watch_badge
        card._skip_chip = skip_chip
        card._check = check
        card._status = status
        card._status_spinner = spinner
        card._menu_btn = menu_btn
        card._play_btn = play_btn
        card._thumb_btn = thumb_btn
        card._menu_state = None

        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("released", self._on_card_clicked, card)
        card.add_controller(click)

        self._update_row_meta(card)
        return card

    @staticmethod
    def _is_inside(widget, ancestor):
        cur = widget
        while cur is not None:
            if cur is ancestor:
                return True
            cur = cur.get_parent()
        return False

    def _on_card_clicked(self, _gesture, _n_press, x, y, card):
        if card._status.get_visible_child_name() != "select":
            return
        target = card.pick(x, y, Gtk.PickFlags.DEFAULT)
        for control in (card._check, card._play_btn, card._menu_btn, card._thumb_btn):
            if self._is_inside(target, control):
                return
        card._check.set_active(not card._check.get_active())

    def _on_thumb_clicked(self, card):
        if card._status.get_visible_child_name() == "select":
            card._check.set_active(not card._check.get_active())
            return
        self._on_row_play(card._play_btn, card._episode)

    def _on_loaded(self, anime, episodes, used_backend=None):
        self._clear_list()
        if used_backend is not None and used_backend is not self._active_backend:
            self._active_backend = used_backend
            self._sync_source_dd()
        self.anime = anime
        self.match_label.set_text(f"{self._active_backend.name} · {anime.title}")

        for ep in episodes:
            self.listbox.append(self._make_episode_card(ep))

        self.ep_heading.set_label(f"Episodes ({len(episodes)})")
        self.ep_header_row.set_visible(bool(episodes))
        self.list_spinner.set_visible(False)
        self.download_btn.set_sensitive(True)
        self._update_download_btn()
        self.refresh_download_states()
        self._scan_existing_chapters_async()

    def _on_error(self, message):
        self.list_spinner.set_visible(False)
        self.match_label.set_text(f"Couldn't load episodes: {message}")

    def _rows(self):
        row = self.listbox.get_first_child()
        while row is not None:
            yield row
            row = row.get_next_sibling()

    def _ep_path(self, ep):
        return self._active_backend.library_path(
            self.anime,
            ep,
            self.window.library_dir,
            layout=self.window.library_layout,
        )

    def _stream_watch_key(self, ep):
        slug = self.anime.slug if self.anime else norm_title(self.info.title)
        return stream_key(self.info.anilist_id, ep.number, fallback_slug=slug)

    def _watch_target(self, ep):
        path = self._ep_path(ep)
        if path.exists():
            return path
        return self._stream_watch_key(ep)

    def _on_selection_changed(self, _check):
        self._update_download_btn()

    def _selectable_rows(self):
        return [
            r for r in self._rows()
            if r._status.get_visible_child_name() == "select"
        ]

    def _update_download_btn(self):
        selected = 0
        for r in self._rows():
            is_sel = r._check.get_active() and r._status.get_visible_child_name() == "select"
            if is_sel:
                selected += 1
                r.add_css_class("ep-card-selected")
            else:
                r.remove_css_class("ep-card-selected")
        noun = "Episode" if selected == 1 else "Episodes"
        self._dl_toast_lbl.set_label(
            f"Download {selected} {noun}" if selected else "Download"
        )
        self.download_btn.set_sensitive(selected > 0 and self.anime is not None)
        self.download_revealer.set_reveal_child(selected > 0)
        selectable = self._selectable_rows()
        all_checked = bool(selectable) and all(r._check.get_active() for r in selectable)
        self.select_all_btn.set_label("Clear" if all_checked else "Select All")
        self.select_all_btn.set_visible(bool(selectable))

    def _on_clear_selection(self, _btn):
        for r in self._rows():
            if r._check.get_active():
                r._check.set_active(False)
        self._update_download_btn()

    def _on_toggle_select_all(self, _btn):
        selectable = self._selectable_rows()
        if not selectable:
            return
        all_checked = all(r._check.get_active() for r in selectable)
        target = not all_checked
        for r in selectable:
            r._check.set_active(target)
        self._update_download_btn()

    def _on_download(self, _btn):
        selected_rows = [row for row in self._rows() if row._check.get_active()]
        if not selected_rows:
            return
        season_dir = self._ep_path(selected_rows[0]._episode).parent
        season_dir.mkdir(parents=True, exist_ok=True)
        write_sidecar(season_dir, self.info)
        for row in selected_rows:
            row._check.set_active(False)
            self.window.manager.enqueue(
                self.anime, row._episode, backend=self._active_backend
            )
        self._update_download_btn()

    def _make_episode_menu(self, ep, downloaded, watched=False, trackable=False):
        menu = Gio.Menu()
        if downloaded or trackable:
            if watched:
                menu.append("Mark unwatched", f"ep.mark_unwatched::{ep.number}")
            else:
                menu.append("Mark watched", f"ep.mark_watched::{ep.number}")
        if downloaded:
            menu.append("Redownload", f"ep.redownload::{ep.number}")
            menu.append("Delete", f"ep.delete::{ep.number}")
        return Gtk.PopoverMenu.new_from_model(menu)

    def _play_episode(self, ep):
        path = self._ep_path(ep)
        start_sec = self.window.watch_store.resume_position(path)
        cfg = self.window.config
        if cfg.intro_skip_mode == "off":
            play_file(
                path,
                start_sec=start_sec,
                player_mode=cfg.player_mode,
                player_command=cfg.player_command,
                skip_mode="off",
            )
            return

        cached = self._chapter_cache.get(str(path))
        if cached and (cached[0] or cached[1]):
            play_file(
                path,
                start_sec=start_sec,
                player_mode=cfg.player_mode,
                player_command=cfg.player_command,
                skip_mode=cfg.intro_skip_mode,
                skip_intro=cached[0],
                skip_outro=cached[1],
            )
            return

        aid = self.info.anilist_id

        def worker():
            skips = None
            try:
                skips = lookup_skip_times(aid, ep.number, mp4_path=path)
            except Exception:
                skips = None
            play_file(
                path,
                start_sec=start_sec,
                player_mode=cfg.player_mode,
                player_command=cfg.player_command,
                skip_mode=cfg.intro_skip_mode,
                skip_intro=skips.intro if skips else None,
                skip_outro=skips.outro if skips else None,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _scan_existing_chapters_async(self):
        if self.anime is None:
            return
        targets = [
            (r._episode.number, self._ep_path(r._episode))
            for r in self._rows()
            if self._ep_path(r._episode).is_file()
        ]
        if not targets:
            return

        def worker():
            found = {}
            for _num, path in targets:
                try:
                    found[str(path)] = find_chapter_segments(path)
                except Exception:
                    pass
            GLib.idle_add(self._apply_chapter_cache, found)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_chapter_cache(self, found):
        self._chapter_cache.update(found)
        for row in self._rows():
            self._update_skip_chip(row)
        return False

    def _update_skip_chip(self, row):
        if self.anime is None:
            row._skip_chip.set_visible(False)
            return
        path = self._ep_path(row._episode)
        spans = self._chapter_cache.get(str(path))
        if not spans or (spans[0] is None and spans[1] is None):
            row._skip_chip.set_visible(False)
            return
        intro, outro = spans
        bits = []
        if intro:
            bits.append(f"Intro {format_timestamp(intro[0])}–{format_timestamp(intro[1])}")
        if outro:
            bits.append(f"Outro {format_timestamp(outro[0])}–{format_timestamp(outro[1])}")
        row._skip_chip.set_label(
            "Intro · Outro" if (intro and outro) else ("Intro" if intro else "Outro")
        )
        row._skip_chip.set_tooltip_text(" · ".join(bits) + " (embedded in MP4)")
        row._skip_chip.set_visible(True)

    def _on_detect_intros(self, _btn):
        if self._detecting_intros or self.anime is None:
            return
        pairs = [
            (r._episode, self._ep_path(r._episode))
            for r in self._rows()
            if self._ep_path(r._episode).is_file()
        ]
        if not pairs:
            return
        self._detecting_intros = True
        self.detect_intros_btn.set_sensitive(False)
        self._detect_lbl.set_label("Analyzing…")
        aid = self.info.anilist_id

        def on_progress(done, total, _label):
            GLib.idle_add(self._detect_lbl.set_label, f"Analyzing {done}/{total}…")

        def worker():
            paths = [p for _ep, p in pairs]
            by_path = {}
            if len(paths) >= 2:
                try:
                    by_path = detect_season_intros(
                        paths, detect_outro=True, on_progress=on_progress
                    )
                except Exception:
                    by_path = {}

            embedded = 0
            updated_cache = {}
            GLib.idle_add(self._detect_lbl.set_label, "Embedding chapters…")
            for ep, path in pairs:
                skips = by_path.get(path)
                if skips is None or (skips.intro is None and skips.outro is None):
                    try:
                        skips = lookup_skip_times(aid, ep.number, mp4_path=None)
                    except Exception:
                        skips = None
                if skips is not None and (skips.intro or skips.outro):
                    try:
                        if embed_chapters(path, intro=skips.intro, outro=skips.outro):
                            embedded += 1
                            updated_cache[str(path)] = (skips.intro, skips.outro)
                    except Exception:
                        pass

            GLib.idle_add(self._on_detect_intros_done, embedded, len(pairs), updated_cache)

        threading.Thread(target=worker, daemon=True).start()

    def _on_detect_intros_done(self, embedded, total, updated_cache):
        self._detecting_intros = False
        self.detect_intros_btn.set_sensitive(True)
        self._detect_lbl.set_label("Detect Intros")
        self._chapter_cache.update(updated_cache)
        for row in self._rows():
            self._update_skip_chip(row)
        if embedded > 0:
            noun = "episode" if embedded == 1 else "episodes"
            self.window.toasts.add_toast(
                Adw.Toast(
                    title=f"Embedded Intro/Outro chapters in {embedded}/{total} {noun} (Jellyfin-ready)"
                )
            )
        else:
            msg = (
                "No shared intro found across these episodes."
                if total >= 2
                else "Download at least 2 episodes for local intro fingerprinting."
            )
            self.window.toasts.add_toast(Adw.Toast(title=msg))
        return False

    def _act_play(self, _action, param):
        number = param.get_string()
        ep = self._episode_by_number(number)
        if ep is not None:
            self._play_episode(ep)

    def _on_row_play(self, btn, ep):
        if self._ep_path(ep).exists():
            self._play_episode(ep)
            return
        if getattr(self._active_backend, "supports_streaming", False):
            self._stream_episode(ep, btn)

    def _on_primary_play(self, _btn):
        target_row = getattr(self, "_primary_row", None)
        if target_row is not None:
            self._on_row_play(target_row._play_btn, target_row._episode)

    def _stream_episode(self, ep, btn):
        if getattr(btn, "_streaming", False):
            return
        btn._streaming = True
        btn.set_sensitive(False)
        spinner = Gtk.Spinner()
        spinner.start()
        btn.set_child(spinner)
        anime = self.anime
        info = self.info
        backend = self._active_backend
        cfg = self.window.config
        skey = self._stream_watch_key(ep)
        start_sec = self.window.watch_store.resume_position(skey)

        def worker():
            try:
                stream_info = backend.resolve_stream(
                    anime, ep, audio=cfg.audio_default
                )
                if cfg.track_watch_history:
                    self.window.watch_store.record_stream(
                        skey,
                        title=info.title or anime.title,
                        episode_number=str(ep.number),
                        anilist_id=info.anilist_id,
                        total_episodes=info.episodes or anime.episodes,
                        cover_url=info.cover_url,
                        banner_url=getattr(info, "banner_url", None),
                    )
                    self.window.mpris.register_stream(
                        stream_info.get("url"),
                        skey,
                        title=stream_info.get("title"),
                    )
                skips = None
                if cfg.intro_skip_mode != "off" and info.anilist_id:
                    try:
                        skips = lookup_skip_times(info.anilist_id, ep.number)
                    except Exception:
                        skips = None
                stream_media(
                    stream_info,
                    player_mode=cfg.player_mode,
                    player_command=cfg.player_command,
                    start_sec=start_sec,
                    skip_mode=cfg.intro_skip_mode,
                    skip_intro=skips.intro if skips else None,
                    skip_outro=skips.outro if skips else None,
                )
            except Exception as e:
                GLib.idle_add(self._on_stream_done, btn, ep, str(e))
                return
            GLib.idle_add(self._on_stream_done, btn, ep, None)

        threading.Thread(target=worker, daemon=True).start()

    def _on_stream_done(self, btn, ep, error):
        btn._streaming = False
        btn.set_sensitive(True)
        btn.set_icon_name("media-playback-start-symbolic")
        if error:
            self.window.toasts.add_toast(
                Adw.Toast(title=f"Stream failed for Ep {ep.number}: {error}")
            )
        else:
            self.refresh_download_states()
            if self.window.home._loaded_once:
                self.window.home.refresh_continue_shelf()
        return False

    def _act_mark_watched(self, _action, param):
        ep = self._episode_by_number(param.get_string())
        if ep is not None:
            target = self._watch_target(ep)
            if isinstance(target, str):
                self.window.watch_store.record_stream(
                    target,
                    title=self.info.title or (self.anime.title if self.anime else ""),
                    episode_number=str(ep.number),
                    anilist_id=self.info.anilist_id,
                    total_episodes=self.info.episodes or (self.anime.episodes if self.anime else None),
                    cover_url=self.info.cover_url,
                    banner_url=getattr(self.info, "banner_url", None),
                )
            entry = self.window.watch_store.set_watched(target, True)
            self.window.push_jellyfin_watch(entry)
            self.window.push_anilist_progress(
                self.info.anilist_id,
                ep.number,
                total_episodes=self.info.episodes
                or (self.anime.episodes if self.anime else None),
            )
            self.refresh_download_states()
            if self.window.home._loaded_once:
                self.window.home.refresh_continue_shelf()

    def _act_mark_unwatched(self, _action, param):
        ep = self._episode_by_number(param.get_string())
        if ep is not None:
            target = self._watch_target(ep)
            entry = self.window.watch_store.set_watched(target, False)
            self.window.push_jellyfin_watch(entry)
            self.refresh_download_states()
            if self.window.home._loaded_once:
                self.window.home.refresh_continue_shelf()

    def _act_redownload(self, _action, param):
        number = param.get_string()
        ep = self._episode_by_number(number)
        if ep is not None:
            self.window.manager.enqueue(
                self.anime, ep, backend=self._active_backend
            )

    def _act_delete(self, _action, param):
        number = param.get_string()
        ep = self._episode_by_number(number)
        if ep is not None:
            self._confirm_delete(ep)

    def _episode_by_number(self, number):
        number = str(number)
        for row in self._rows():
            if str(row._episode.number) == number:
                return row._episode
        return None

    def _on_pick(self, _btn):
        self.window.navview.push(
            PickerPage(self.window, self.info, self, backend=self._active_backend)
        )

    def reload_for_backend(self, keep_source=False):
        if not keep_source:
            self._active_backend = self.window.backend
            self._sync_source_dd()
        self.anime = None
        self.download_btn.set_sensitive(False)
        self.download_revealer.set_reveal_child(False)
        self.primary_play_btn.set_visible(False)
        self.list_spinner.set_visible(True)
        self._clear_list()
        threading.Thread(target=self._load, daemon=True).start()

    def load_from_anime(self, anime):
        self.anime = anime
        self.list_spinner.set_visible(True)
        self._clear_list()
        threading.Thread(target=self._load_chosen, args=(anime,), daemon=True).start()

    def _load_chosen(self, anime):
        backend = self._active_backend
        try:
            anime = self._resolve_live(anime, backend=backend)
            episodes = backend.list_episodes(anime)
        except Exception as e:
            GLib.idle_add(self._on_error, str(e))
            return
        GLib.idle_add(self._on_loaded, anime, episodes, backend)

    def _resolve_live(self, anime, backend=None):
        backend = backend or self._active_backend
        target = norm_title(anime.title)
        try:
            results = backend.search(anime.title)
        except Exception:
            return anime
        for r in results:
            if norm_title(r.title) == target:
                return r
        return anime

    def _clear_list(self):
        row = self.listbox.get_first_child()
        while row is not None:
            self.listbox.remove(row)
            row = self.listbox.get_first_child()

    @staticmethod
    def _clean_summary(desc):
        if not desc:
            return "No summary available."
        text = re.sub(r"<\s*br\s*/?\s*>", " ", desc)
        text = re.sub(r"<[^>]+>", "", text)
        text = html.unescape(text)
        text = re.sub(r"\(Source:.*?\)", "", text, flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r"\s+", " ", text)
        return text.strip() or "No summary available."

    def _toggle_summary(self, button):
        active = button.get_active()
        self.more_btn.set_label("Show Less" if active else "Show More")
        self.synopsis.set_revealed(active)

    def _downloaded_numbers(self):
        numbers = set()
        for row in self._rows():
            ep = row._episode
            if self._ep_path(ep).exists():
                numbers.add(ep.number)
        return numbers

    def refresh_download_states(self):
        if getattr(self, "anime", None) is None:
            return
        downloaded = self._downloaded_numbers()
        watch_store = getattr(self.window, "watch_store", None)
        can_stream = getattr(self._active_backend, "supports_streaming", False)
        min_sec = float(self.window.config.resume_min_seconds)

        primary_resume = None
        primary_next_dl = None
        primary_next_stream = None
        primary_first = None

        for row in self._rows():
            ep = row._episode
            if primary_first is None:
                primary_first = row
            job = self.window.manager.job_for(self.anime, ep)
            st = job.status if job is not None else None
            is_dl = ep.number in downloaded
            watched = False
            resume_sec = 0.0
            progress_frac = None

            if watch_store is not None:
                target = self._ep_path(ep) if is_dl else (self._stream_watch_key(ep) if can_stream else None)
                if target is not None:
                    entry = watch_store.get(target)
                    watched = bool(entry and entry.watched)
                    resume_sec = watch_store.resume_position(target)
                    if entry is not None and not watched and entry.position_sec >= min_sec:
                        progress_frac = entry.progress
                        if primary_resume is None:
                            primary_resume = (row, resume_sec)
                    elif is_dl and not watched and primary_next_dl is None:
                        primary_next_dl = row
                    elif can_stream and not is_dl and not watched and primary_next_stream is None:
                        primary_next_stream = row

            if st == Status.DOWNLOADING:
                row._status.set_visible_child_name("busy")
                row._status_spinner.start()
                pct = job.percent or 0.0
                spd = f" · {job.speed}" if job.speed else ""
                row._busy_chip.set_label(f"Downloading {pct:.0f}%{spd}")
                row._busy_chip.set_visible(True)
            elif st == Status.QUEUED:
                row._status.set_visible_child_name("queued")
                row._status_spinner.stop()
                row._busy_chip.set_label("Queued")
                row._busy_chip.set_visible(True)
            elif is_dl:
                row._status.set_visible_child_name("done")
                row._status_spinner.stop()
                row._busy_chip.set_visible(False)
            else:
                row._status.set_visible_child_name("select")
                row._status_spinner.stop()
                row._busy_chip.set_visible(False)

            row._dl_chip.set_visible(is_dl and st not in (Status.DOWNLOADING, Status.QUEUED))

            if st == Status.DOWNLOADING:
                row._thumb_bar.set_fraction(max(0.02, min(1.0, (job.percent or 0.0) / 100.0)))
                row._thumb_bar.set_visible(True)
            elif progress_frac is not None:
                row._thumb_bar.set_fraction(max(0.04, min(1.0, progress_frac)))
                row._thumb_bar.set_visible(True)
            elif (is_dl or can_stream) and watched:
                row._thumb_bar.set_fraction(1.0)
                row._thumb_bar.set_visible(True)
            else:
                row._thumb_bar.set_visible(False)

            badge = row._watch_badge
            badge.remove_css_class("ep-badge-watched")
            badge.remove_css_class("ep-badge-resume")
            if (is_dl or can_stream) and watched:
                badge.set_label("Watched")
                badge.add_css_class("ep-badge-watched")
                badge.set_visible(True)
            elif (is_dl or can_stream) and resume_sec >= min_sec:
                badge.set_label(f"Resume {format_timestamp(resume_sec)}")
                badge.add_css_class("ep-badge-resume")
                badge.set_visible(True)
            else:
                badge.set_visible(False)

            row._menu_btn.set_visible(
                st in (Status.DOWNLOADING, Status.QUEUED) or is_dl or can_stream
            )
            row._play_btn.set_visible(is_dl or can_stream)
            if is_dl:
                row._play_btn.add_css_class("suggested-action")
                row._play_btn.remove_css_class("flat")
            else:
                row._play_btn.remove_css_class("suggested-action")
                row._play_btn.add_css_class("flat")

            if is_dl and resume_sec >= min_sec:
                row._play_btn.set_tooltip_text(f"Resume from {format_timestamp(resume_sec)}")
            elif is_dl:
                row._play_btn.set_tooltip_text("Play downloaded episode")
            elif can_stream and resume_sec >= min_sec:
                row._play_btn.set_tooltip_text(f"Resume stream from {format_timestamp(resume_sec)}")
            elif can_stream:
                row._play_btn.set_tooltip_text(f"Stream via {self._active_backend.name}")

            menu_state = (is_dl, watched, can_stream)
            if getattr(row, "_menu_state", None) != menu_state:
                row._menu_btn.set_popover(
                    self._make_episode_menu(ep, is_dl, watched, trackable=can_stream)
                )
                row._menu_state = menu_state

        if primary_resume is not None:
            row, rsec = primary_resume
            self._primary_row = row
            self._primary_play_lbl.set_label(
                f"Resume Ep {row._episode.number} · {format_timestamp(rsec)}"
            )
            self.primary_play_btn.set_visible(True)
        elif primary_next_dl is not None:
            self._primary_row = primary_next_dl
            self._primary_play_lbl.set_label(f"Play Episode {primary_next_dl._episode.number}")
            self.primary_play_btn.set_visible(True)
        elif can_stream and (primary_next_stream is not None or primary_first is not None):
            pick = primary_next_stream or primary_first
            self._primary_row = pick
            self._primary_play_lbl.set_label(f"Stream Episode {pick._episode.number}")
            self.primary_play_btn.set_visible(True)
        else:
            self._primary_row = None
            self.primary_play_btn.set_visible(False)

        self.detect_intros_btn.set_visible(bool(downloaded))
        for row in self._rows():
            self._update_skip_chip(row)
        self._update_download_btn()

    def _confirm_delete(self, ep):
        if self.window.skip_delete_confirm or not self.window.config.confirm_delete:
            self._do_delete(ep)
            return

        dialog = Adw.MessageDialog(
            transient_for=self.window,
            heading="Delete this episode?",
            body=f"Episode {ep.number} will be moved to Trash.",
        )
        check = Gtk.CheckButton(label="Don't ask again this session")
        dialog.set_extra_child(check)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_delete_response, ep, check)
        dialog.present()

    def _on_delete_response(self, _dialog, response, ep, check):
        if response != "delete":
            return
        if check.get_active():
            self.window.skip_delete_confirm = True
        self._do_delete(ep)

    def _do_delete(self, ep):
        path = self._ep_path(ep)
        try:
            Gio.File.new_for_path(str(path)).trash(None)
        except GLib.Error:
            pass
        for row in self._rows():
            if row._episode.number == ep.number:
                row._check.set_active(False)
                break
        self.refresh_download_states()
