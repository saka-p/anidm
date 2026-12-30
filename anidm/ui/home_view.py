"""GNOME/libadwaita Home discovery view with Hero Spotlight and streaming shelves."""

import html
import re
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk, Pango

from ..library import scan_library
from ..metadata.anilist import current_anime_season, next_anime_season
from .episode_page import EpisodePage
from .widgets import format_media_type, format_timestamp, score_css_class

HERO_HEIGHT = 380
CARD_W, CARD_H = 154, 220
WIDE_W, WIDE_H = 272, 156
HERO_ROTATE_SECONDS = 9


def _clean_synopsis(desc):
    if not desc:
        return ""
    text = re.sub(r"<\s*br\s*/?\s*>", " ", desc)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"\(Source:.*?\)", "", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


class HomeView(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self._loading = False
        self._loaded_once = False
        self._hero_items = []
        self._hero_index = 0
        self._hero_timer_id = None
        self._hero_dots = []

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

        self.content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=28)
        self.content_box.set_margin_top(20)
        self.content_box.set_margin_bottom(36)
        self.content_box.set_margin_start(28)
        self.content_box.set_margin_end(28)

        self.hero_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content_box.append(self.hero_slot)

        self.continue_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content_box.append(self.continue_slot)

        self.bookmarks_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content_box.append(self.bookmarks_slot)

        self.dynamic_shelves = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=28)
        self.content_box.append(self.dynamic_shelves)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(1480)
        clamp.set_tightening_threshold(1120)
        clamp.set_child(self.content_box)

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(clamp)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self.loading_box, "loading")
        self.stack.add_named(scroller, "content")
        self.stack.add_named(self.error_page, "error")
        self.append(self.stack)

    def ensure_loaded(self):
        if not self._loaded_once and not self._loading:
            self.load(force_refresh=False)

    def stop_timers(self):
        if self._hero_timer_id is not None:
            GLib.source_remove(self._hero_timer_id)
            self._hero_timer_id = None

    def load(self, force_refresh=False):
        if self._loading:
            return
        self._loading = True
        if not self._loaded_once:
            self.stack.set_visible_child_name("loading")
        threading.Thread(
            target=self._fetch_all,
            args=(force_refresh,),
            daemon=True,
        ).start()

    def _collect_library_context(self):
        """Return (continue_items, seed_ids, owned_ids) from library + WatchStore."""
        series = scan_library(self.window.library_dir, layout=self.window.library_layout)
        watch_store = getattr(self.window, "watch_store", None)
        scored = []
        owned = set()
        in_progress = []

        min_sec = float(self.window.config.resume_min_seconds)

        for _name, folder, count, info in series:
            aid = getattr(info, "anilist_id", None) if info else None
            if aid:
                owned.add(aid)
            latest = watch_store.latest_in(folder) if watch_store else None
            ts = latest.updated_at if latest is not None else 0.0
            watched = watch_store.watched_count_in(folder) if watch_store else 0
            if aid:
                scored.append((1 if (watched > 0 or ts > 0) else 0, ts, aid))

            if info is not None and latest is not None and not latest.watched and latest.position_sec >= min_sec:
                in_progress.append((
                    ts,
                    info,
                    latest.progress,
                    f"Resume · {format_timestamp(latest.position_sec)}",
                ))
            elif info is not None and 0 < watched < count:
                in_progress.append((
                    ts,
                    info,
                    watched / float(count),
                    f"{watched}/{count} episodes watched",
                ))

        in_progress.sort(key=lambda t: t[0], reverse=True)
        continue_items = [(info, prog, label) for _ts, info, prog, label in in_progress[:12]]

        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        seeds = []
        seen = set()
        for _prio, _ts, aid in scored:
            if aid not in seen:
                seen.add(aid)
                seeds.append(aid)
            if len(seeds) >= 6:
                break
        return continue_items, seeds, owned

    def _fetch_all(self, force_refresh):
        try:
            feeds = self.window.anilist.get_home_feeds(force_refresh=force_refresh)
            if (
                not force_refresh
                and feeds.get("trending")
                and not any(getattr(x, "banner_url", None) for x in feeds["trending"][:6])
            ):
                feeds = self.window.anilist.get_home_feeds(force_refresh=True)

            try:
                extra = self.window.anilist.get_extra_home_feeds(force_refresh=force_refresh)
            except Exception:
                extra = {}

            continue_items, seeds, owned = self._collect_library_context()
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
        merged = dict(feeds)
        merged.update(extra)
        GLib.idle_add(self._on_loaded, merged, recs, continue_items)

    def _on_error(self, message):
        self._loading = False
        if not self._loaded_once:
            self.error_page.set_description(message or "Check your internet connection and try again.")
            self.stack.set_visible_child_name("error")
        else:
            self.window.toasts.add_toast(Adw.Toast(title=f"Refresh failed: {message}"))
        return False

    def _pick_hero_items(self, feeds):
        pool = []
        seen = set()
        for bucket in (feeds.get("trending") or [], feeds.get("seasonal") or []):
            for item in bucket:
                if item.anilist_id in seen:
                    continue
                seen.add(item.anilist_id)
                pool.append(item)
        with_banners = [x for x in pool if getattr(x, "banner_url", None)]
        return with_banners[:6] if len(with_banners) >= 3 else pool[:6]

    def _on_loaded(self, feeds, recs, continue_items=None):
        self._loading = False
        self._loaded_once = True
        continue_items = continue_items or []

        self._hero_items = self._pick_hero_items(feeds)
        self._hero_index = 0
        self._build_hero()
        for item in self._hero_items[1:]:
            art = getattr(item, "banner_url", None) or item.cover_url_large or item.cover_url
            if art:
                import hashlib
                cache_name = "banner_" + hashlib.md5(art.encode()).hexdigest() + ".img"
                self.window.prefetch_image(art, cache_name, h=380)

        self.refresh_continue_shelf()
        self.refresh_bookmarks()
        self._clear_box(self.dynamic_shelves)

        season_name, year = current_anime_season()
        season_title = f"New This Season · {season_name.capitalize()} {year}"
        next_season_name, next_year = next_anime_season()
        upcoming_title = f"Upcoming · {next_season_name.capitalize()} {next_year}"

        shelves = []
        if recs:
            shelves.append(("Because You Watched", "Picked from your library and watch history", recs, False))
        if feeds.get("seasonal"):
            shelves.append((season_title, "Popular airing anime right now", feeds["seasonal"], False))
        if feeds.get("trending"):
            shelves.append(("Trending Now", "Most talked-about shows this week", feeds["trending"], True))
        if feeds.get("upcoming"):
            shelves.append((upcoming_title, "Most anticipated releases next season", feeds["upcoming"], False))
        if feeds.get("movies"):
            shelves.append(("Popular Movies", "Feature-length anime films", feeds["movies"], False))
        if feeds.get("action"):
            shelves.append(("Action & Adventure", "High-energy battles and journeys", feeds["action"], False))
        if feeds.get("comedy"):
            shelves.append(("Top Comedy", "Highest-rated laughs and slice of life", feeds["comedy"], False))
        if feeds.get("fantasy"):
            shelves.append(("Fantasy & Other Worlds", "Magic, isekai, and epic realms", feeds["fantasy"], False))
        if feeds.get("popular"):
            shelves.append(("All-Time Top Rated", "Highest-scored fan favorites", feeds["popular"], False))

        for title, subtitle, items, ranked in shelves:
            self.dynamic_shelves.append(
                self._build_shelf(title, subtitle, items, ranked=ranked)
            )

        self.stack.set_visible_child_name("content")
        self._start_hero_timer()
        return False

    def _clear_box(self, box):
        child = box.get_first_child()
        while child is not None:
            box.remove(child)
            child = box.get_first_child()

    def _build_hero(self):
        self._clear_box(self.hero_slot)
        if not self._hero_items:
            return

        overlay = Gtk.Overlay()
        overlay.add_css_class("hero-card")
        overlay.set_overflow(Gtk.Overflow.HIDDEN)
        overlay.set_size_request(-1, HERO_HEIGHT)
        overlay.set_hexpand(True)

        self._hero_picture = Gtk.Picture()
        self._hero_picture.set_content_fit(Gtk.ContentFit.COVER)
        self._hero_picture.set_can_shrink(True)
        self._hero_picture.set_size_request(-1, HERO_HEIGHT)
        self._hero_picture.set_hexpand(True)
        self._hero_picture.set_vexpand(True)
        overlay.set_child(self._hero_picture)

        scrim = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        scrim.add_css_class("hero-scrim")
        scrim.set_hexpand(True)
        scrim.set_vexpand(True)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        left.set_valign(Gtk.Align.END)
        left.set_halign(Gtk.Align.START)
        left.set_hexpand(True)
        left.set_margin_top(26)
        left.set_margin_bottom(26)
        left.set_margin_start(30)
        left.set_margin_end(20)

        self._hero_eyebrow = Gtk.Label(xalign=0)
        self._hero_eyebrow.add_css_class("hero-eyebrow")
        self._hero_eyebrow.set_halign(Gtk.Align.START)

        self._hero_title = Gtk.Label(xalign=0)
        self._hero_title.add_css_class("hero-title")
        self._hero_title.set_wrap(True)
        self._hero_title.set_lines(2)
        self._hero_title.set_ellipsize(Pango.EllipsizeMode.END)
        self._hero_title.set_max_width_chars(30)

        self._hero_meta = Gtk.Label(xalign=0)
        self._hero_meta.add_css_class("hero-meta")

        self._hero_genres = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        self._hero_desc = Gtk.Label(xalign=0)
        self._hero_desc.add_css_class("hero-desc")
        self._hero_desc.set_wrap(True)
        self._hero_desc.set_lines(2)
        self._hero_desc.set_ellipsize(Pango.EllipsizeMode.END)
        self._hero_desc.set_max_width_chars(56)

        cta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        cta_row.set_margin_top(8)

        cta_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cta_inner.append(Gtk.Image(icon_name="media-playback-start-symbolic"))
        cta_inner.append(Gtk.Label(label="View Episodes"))
        self._hero_cta = Gtk.Button()
        self._hero_cta.set_child(cta_inner)
        self._hero_cta.add_css_class("suggested-action")
        self._hero_cta.add_css_class("pill")
        self._hero_cta.connect("clicked", self._on_hero_open)
        cta_row.append(self._hero_cta)

        self._hero_bm_icon = Gtk.Image(icon_name="bookmark-new-symbolic")
        self._hero_bm_lbl = Gtk.Label(label="Plan to Watch")
        bm_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bm_inner.append(self._hero_bm_icon)
        bm_inner.append(self._hero_bm_lbl)
        self._hero_bm_btn = Gtk.Button()
        self._hero_bm_btn.set_child(bm_inner)
        self._hero_bm_btn.add_css_class("pill")
        self._hero_bm_btn.add_css_class("bookmark-btn")
        self._hero_bm_btn.connect("clicked", self._on_hero_bookmark)
        cta_row.append(self._hero_bm_btn)

        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh_btn.add_css_class("circular")
        refresh_btn.add_css_class("hero-nav-btn")
        refresh_btn.set_tooltip_text("Refresh Home")
        refresh_btn.connect("clicked", lambda _b: self.load(force_refresh=True))
        cta_row.append(refresh_btn)

        left.append(self._hero_eyebrow)
        left.append(self._hero_title)
        left.append(self._hero_meta)
        left.append(self._hero_genres)
        left.append(self._hero_desc)
        left.append(cta_row)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        right.set_valign(Gtk.Align.END)
        right.set_halign(Gtk.Align.END)
        right.set_margin_bottom(26)
        right.set_margin_end(26)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        controls.set_halign(Gtk.Align.END)

        prev_btn = Gtk.Button(icon_name="go-previous-symbolic")
        prev_btn.add_css_class("circular")
        prev_btn.add_css_class("hero-nav-btn")
        prev_btn.set_tooltip_text("Previous spotlight")
        prev_btn.connect("clicked", lambda _b: self._step_hero(-1, manual=True))

        next_btn = Gtk.Button(icon_name="go-next-symbolic")
        next_btn.add_css_class("circular")
        next_btn.add_css_class("hero-nav-btn")
        next_btn.set_tooltip_text("Next spotlight")
        next_btn.connect("clicked", lambda _b: self._step_hero(1, manual=True))

        controls.append(prev_btn)
        controls.append(next_btn)

        dots_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dots_box.set_halign(Gtk.Align.END)
        self._hero_dots = []
        for idx in range(len(self._hero_items)):
            dot = Gtk.Button()
            dot.add_css_class("hero-dot")
            dot.connect("clicked", self._on_hero_dot, idx)
            dots_box.append(dot)
            self._hero_dots.append(dot)

        if len(self._hero_items) > 1:
            right.append(controls)
            right.append(dots_box)

        scrim.append(left)
        scrim.append(right)
        overlay.add_overlay(scrim)

        self.hero_slot.append(overlay)
        self._render_hero_slide()

    def _render_hero_slide(self):
        if not self._hero_items:
            return
        info = self._hero_items[self._hero_index]
        season_name, year = current_anime_season()
        self._hero_eyebrow.set_label(
            f"SPOTLIGHT #{self._hero_index + 1}  ·  {season_name} {year}"
        )
        self._hero_title.set_label(info.title or info.romaji or "")

        bits = []
        if info.score:
            bits.append(f"★ {info.score}%")
        fmt = format_media_type(info.format)
        if fmt:
            bits.append(fmt)
        if info.episodes:
            bits.append(f"{info.episodes} Episodes")
        if info.year:
            bits.append(str(info.year))
        self._hero_meta.set_label("  ·  ".join(bits))

        self._clear_box(self._hero_genres)
        for genre in (info.genres or [])[:3]:
            pill = Gtk.Label(label=genre)
            pill.add_css_class("hero-genre")
            self._hero_genres.append(pill)

        desc = _clean_synopsis(info.description)
        self._hero_desc.set_label(desc)
        self._hero_desc.set_visible(bool(desc))

        for i, dot in enumerate(self._hero_dots):
            if i == self._hero_index:
                dot.add_css_class("hero-dot-active")
            else:
                dot.remove_css_class("hero-dot-active")

        art_url = getattr(info, "banner_url", None) or info.cover_url_large or info.cover_url
        if art_url:
            self.window._load_banner_url(art_url, self._hero_picture)
        self._sync_hero_bookmark()

    def _sync_hero_bookmark(self):
        if not self._hero_items or not hasattr(self, "_hero_bm_btn"):
            return
        info = self._hero_items[self._hero_index]
        saved = self.window.bookmarks.is_bookmarked(info.anilist_id)
        if saved:
            self._hero_bm_icon.set_from_icon_name("user-bookmarks-symbolic")
            self._hero_bm_lbl.set_label("Bookmarked")
            self._hero_bm_btn.add_css_class("bookmark-btn-active")
        else:
            self._hero_bm_icon.set_from_icon_name("bookmark-new-symbolic")
            self._hero_bm_lbl.set_label("Plan to Watch")
            self._hero_bm_btn.remove_css_class("bookmark-btn-active")

    def _on_hero_bookmark(self, _btn):
        if self._hero_items:
            self.window.toggle_bookmark(self._hero_items[self._hero_index])

    def refresh_bookmarks(self):
        self._sync_hero_bookmark()
        self._clear_box(self.bookmarks_slot)
        items = self.window.bookmarks.all_items()
        if not items:
            self.bookmarks_slot.set_visible(False)
            return
        self.bookmarks_slot.append(
            self._build_shelf("Plan to Watch", "Saved for later", items, ranked=False)
        )
        self.bookmarks_slot.set_visible(True)

    def _start_hero_timer(self):
        self.stop_timers()
        if len(self._hero_items) > 1:
            self._hero_timer_id = GLib.timeout_add_seconds(
                HERO_ROTATE_SECONDS, self._on_hero_tick
            )

    def _on_hero_tick(self):
        if self.window.view_stack.get_visible_child_name() == "home":
            self._step_hero(1, manual=False)
        return True

    def _step_hero(self, delta, manual=False):
        if not self._hero_items:
            return
        self._hero_index = (self._hero_index + delta) % len(self._hero_items)
        self._render_hero_slide()
        if manual:
            self._start_hero_timer()

    def _on_hero_dot(self, _btn, idx):
        if 0 <= idx < len(self._hero_items):
            self._hero_index = idx
            self._render_hero_slide()
            self._start_hero_timer()

    def _on_hero_open(self, _btn):
        if self._hero_items:
            self.window.navview.push(
                EpisodePage(self.window, self._hero_items[self._hero_index])
            )

    def _scroll_shelf(self, scroller, direction, step_px):
        adj = scroller.get_hadjustment()
        target = max(
            adj.get_lower(),
            min(adj.get_upper() - adj.get_page_size(), adj.get_value() + direction * step_px),
        )
        adj.set_value(target)

    def refresh_continue_shelf(self):
        self._clear_box(self.continue_slot)
        if not self.window.config.show_continue_on_home:
            self.continue_slot.set_visible(False)
            return

        in_progress, up_next = self.window.continue_view.collect_items()
        items = list(in_progress[:8]) + list(up_next[:8])
        if not items:
            self.continue_slot.set_visible(False)
            return

        section, row = self._build_shelf_shell(
            "Continue Watching",
            "Pick up right where you left off",
            min_height=WIDE_H + 28,
            step_px=(WIDE_W + 14) * 2,
            action_label="See All",
            action_cb=lambda _b: self.window.view_stack.set_visible_child_name("continue"),
        )
        for item in items:
            row.append(self._make_wide_card(item))
        self.continue_slot.append(section)
        self.continue_slot.set_visible(True)

    def _build_shelf_shell(
        self, title, subtitle, min_height, step_px, action_label=None, action_cb=None
    ):
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        titles.set_hexpand(True)

        title_lbl = Gtk.Label(label=title, xalign=0)
        title_lbl.add_css_class("title-2")
        sub_lbl = Gtk.Label(label=subtitle, xalign=0)
        sub_lbl.add_css_class("dim-label")
        sub_lbl.add_css_class("caption")
        titles.append(title_lbl)
        titles.append(sub_lbl)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.set_margin_top(4)
        row.set_margin_bottom(8)
        row.set_margin_start(2)
        row.set_margin_end(2)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        scroller.set_kinetic_scrolling(True)
        scroller.set_propagate_natural_height(True)
        scroller.set_min_content_height(min_height)
        scroller.set_child(row)

        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        nav.set_valign(Gtk.Align.CENTER)
        if action_label and action_cb:
            see_all = Gtk.Button(label=action_label)
            see_all.add_css_class("flat")
            see_all.connect("clicked", action_cb)
            nav.append(see_all)
        prev_btn = Gtk.Button(icon_name="go-previous-symbolic")
        prev_btn.add_css_class("circular")
        prev_btn.add_css_class("flat")
        prev_btn.add_css_class("shelf-arrow")
        prev_btn.set_tooltip_text("Scroll left")
        prev_btn.connect("clicked", lambda _b: self._scroll_shelf(scroller, -1, step_px))

        next_btn = Gtk.Button(icon_name="go-next-symbolic")
        next_btn.add_css_class("circular")
        next_btn.add_css_class("flat")
        next_btn.add_css_class("shelf-arrow")
        next_btn.set_tooltip_text("Scroll right")
        next_btn.connect("clicked", lambda _b: self._scroll_shelf(scroller, 1, step_px))

        adj = scroller.get_hadjustment()

        def sync_arrows(*_):
            val = adj.get_value()
            max_val = max(0.0, adj.get_upper() - adj.get_page_size())
            prev_btn.set_sensitive(val > 1.0)
            next_btn.set_sensitive(val < max_val - 1.0)

        adj.connect("value-changed", sync_arrows)
        adj.connect("changed", sync_arrows)
        GLib.idle_add(sync_arrows)

        nav.append(prev_btn)
        nav.append(next_btn)

        header.append(titles)
        header.append(nav)
        section.append(header)
        section.append(scroller)
        return section, row

    def _build_continue_shelf(self, continue_items):
        section, row = self._build_shelf_shell(
            "Continue Watching",
            "Pick up right where you left off",
            min_height=WIDE_H + 28,
            step_px=(WIDE_W + 14) * 2,
        )
        for info, progress, status_text in continue_items:
            row.append(self._make_wide_card(info, progress, status_text))
        return section

    def _make_wide_card(self, item):
        info = item.info
        frame = Gtk.Overlay()
        frame.add_css_class("wide-card-frame")
        frame.set_overflow(Gtk.Overflow.HIDDEN)
        frame.set_size_request(WIDE_W, WIDE_H)
        frame.set_halign(Gtk.Align.START)
        frame.set_valign(Gtk.Align.START)
        frame.set_hexpand(False)
        frame.set_vexpand(False)

        art_url = getattr(info, "banner_url", None) or info.cover_url_large or info.cover_url
        if art_url:
            picture = Gtk.Picture()
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            picture.set_hexpand(False)
            picture.set_vexpand(False)
            picture.set_size_request(WIDE_W, WIDE_H)
            frame.set_child(picture)
            self.window._load_banner_url(art_url, picture, WIDE_H, WIDE_W)
        else:
            fallback = Gtk.Box()
            fallback.set_size_request(WIDE_W, WIDE_H)
            icon = Gtk.Image(icon_name="video-x-generic-symbolic")
            icon.set_pixel_size(48)
            icon.add_css_class("dim-label")
            icon.set_halign(Gtk.Align.CENTER)
            icon.set_valign(Gtk.Align.CENTER)
            icon.set_hexpand(True)
            icon.set_vexpand(True)
            fallback.append(icon)
            frame.set_child(fallback)

        scrim = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        scrim.add_css_class("wide-card-scrim")
        scrim.set_hexpand(True)
        scrim.set_vexpand(True)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.END)
        text_box.set_hexpand(True)
        text_box.set_margin_start(12)
        text_box.set_margin_bottom(14)

        title = Gtk.Label(label=info.title or info.romaji or "", xalign=0)
        title.add_css_class("wide-card-title")
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_max_width_chars(24)

        sub = Gtk.Label(label=item.status_text, xalign=0)
        sub.add_css_class("wide-card-sub")
        text_box.append(title)
        text_box.append(sub)

        play_icon = Gtk.Image(icon_name="media-playback-start-symbolic")
        play_icon.add_css_class("wide-play-badge")
        play_icon.set_valign(Gtk.Align.END)
        play_icon.set_margin_end(12)
        play_icon.set_margin_bottom(14)

        scrim.append(text_box)
        scrim.append(play_icon)
        frame.add_overlay(scrim)

        if item.badge:
            b_pill = Gtk.Label(label=item.badge)
            b_pill.add_css_class("format-badge")
            b_pill.set_halign(Gtk.Align.START)
            b_pill.set_valign(Gtk.Align.START)
            b_pill.set_margin_top(8)
            b_pill.set_margin_start(8)
            frame.add_overlay(b_pill)

        if item.progress is not None:
            bar = Gtk.ProgressBar()
            bar.set_fraction(max(0.04, min(1.0, item.progress)))
            bar.add_css_class("continue-bar")
            bar.set_valign(Gtk.Align.END)
            bar.set_hexpand(True)
            frame.add_overlay(bar)

        btn = Gtk.Button()
        btn.add_css_class("flat")
        btn.add_css_class("home-card")
        btn.set_valign(Gtk.Align.START)
        btn.set_child(frame)
        btn.set_tooltip_text(f"{info.title or info.romaji} · {item.status_text}")
        btn.connect("clicked", lambda _b, it=item: self.window.continue_view.play_item(it))
        return btn

    def _build_shelf(self, title, subtitle, items, ranked=False):
        section, row = self._build_shelf_shell(
            title,
            subtitle,
            min_height=CARD_H + 96,
            step_px=(CARD_W + 14) * 3,
        )
        for idx, info in enumerate(items, start=1):
            row.append(self._make_card(info, rank=idx if ranked else None))
        return section

    def _make_card(self, info, rank=None):
        poster = Gtk.Overlay()
        poster.add_css_class("poster-frame")
        poster.set_overflow(Gtk.Overflow.HIDDEN)
        poster.set_size_request(CARD_W, CARD_H)
        poster.set_halign(Gtk.Align.START)

        if info.cover_url:
            picture = Gtk.Picture()
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            picture.set_size_request(CARD_W, CARD_H)
            poster.set_child(picture)
            self.window._load_cover_sized(info, picture, CARD_W, CARD_H)
        else:
            icon = Gtk.Image(icon_name="video-x-generic-symbolic")
            icon.set_pixel_size(64)
            icon.add_css_class("dim-label")
            icon.set_halign(Gtk.Align.CENTER)
            icon.set_valign(Gtk.Align.CENTER)
            icon.set_hexpand(True)
            icon.set_vexpand(True)
            poster.set_child(icon)

        scrim = Gtk.Box()
        scrim.add_css_class("poster-scrim")
        scrim.set_hexpand(True)
        scrim.set_vexpand(True)
        scrim.set_can_target(False)
        poster.add_overlay(scrim)

        if rank is not None and rank <= 10:
            rank_pill = Gtk.Label(label=f"#{rank}")
            rank_pill.add_css_class("rank-badge")
            rank_pill.set_halign(Gtk.Align.START)
            rank_pill.set_valign(Gtk.Align.START)
            rank_pill.set_margin_top(8)
            rank_pill.set_margin_start(8)
            poster.add_overlay(rank_pill)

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
        badge_bits = [b for b in (fmt, f"{info.episodes} ep" if info.episodes else "") if b]
        if badge_bits:
            fmt_pill = Gtk.Label(label=" · ".join(badge_bits))
            fmt_pill.add_css_class("format-badge")
            fmt_pill.set_halign(Gtk.Align.START)
            fmt_pill.set_valign(Gtk.Align.END)
            fmt_pill.set_margin_bottom(8)
            fmt_pill.set_margin_start(8)
            poster.add_overlay(fmt_pill)

        title = Gtk.Label(label=info.title or info.romaji or "", xalign=0, yalign=0)
        title.add_css_class("card-title")
        title.set_wrap(True)
        title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title.set_lines(2)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_max_width_chars(17)
        title.set_width_chars(17)
        title.set_valign(Gtk.Align.START)

        if info.genres:
            sub_text = " · ".join(info.genres[:2])
        elif info.year:
            sub_text = str(info.year)
        else:
            sub_text = ""

        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        inner.set_size_request(CARD_W, CARD_H + 74)
        inner.append(poster)
        inner.append(title)
        sub = Gtk.Label(label=sub_text, xalign=0)
        sub.add_css_class("dim-label")
        sub.add_css_class("caption")
        sub.set_ellipsize(Pango.EllipsizeMode.END)
        sub.set_max_width_chars(19)
        sub.set_visible(bool(sub_text))
        inner.append(sub)

        btn = Gtk.Button()
        btn.add_css_class("flat")
        btn.add_css_class("home-card")
        btn.set_valign(Gtk.Align.START)
        btn.set_child(inner)
        btn.set_tooltip_text(info.title or info.romaji or "")
        btn.connect("clicked", self._on_card_clicked, info)
        return btn

    def _on_card_clicked(self, _btn, info):
        self.window.navview.push(EpisodePage(self.window, info))
