"""Dedicated Continue Watching tab showing In Progress and Up Next episodes."""

import re
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, Gtk, Pango

from ..library import scan_library
from ..metadata.anilist import AnimeInfo
from .episode_page import EpisodePage
from .widgets import format_timestamp, play_file

CARD_W, CARD_H = 340, 192
_EP_TOKEN_RE = re.compile(r"(S\d+E\d+(?:\.\d+)?|E\d+(?:\.\d+)?)", re.IGNORECASE)


def _episode_label(file_path):
    stem = Path(file_path).stem
    m = _EP_TOKEN_RE.search(stem)
    if m:
        return m.group(1).upper()
    return stem


class ContinueView(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window

        self.header_title = Gtk.Label(label="Continue Watching", xalign=0)
        self.header_title.add_css_class("title-1")
        self.header_sub = Gtk.Label(xalign=0)
        self.header_sub.add_css_class("dim-label")
        self.header_sub.add_css_class("caption")

        head_titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        head_titles.set_hexpand(True)
        head_titles.append(self.header_title)
        head_titles.append(self.header_sub)

        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh_btn.add_css_class("flat")
        refresh_btn.add_css_class("circular")
        refresh_btn.set_valign(Gtk.Align.CENTER)
        refresh_btn.set_tooltip_text("Refresh Continue Watching")
        refresh_btn.connect("clicked", lambda _b: self.refresh())

        prefs_btn = Gtk.Button(icon_name="preferences-system-symbolic")
        prefs_btn.add_css_class("flat")
        prefs_btn.add_css_class("circular")
        prefs_btn.set_valign(Gtk.Align.CENTER)
        prefs_btn.set_tooltip_text("Watch tracking settings")
        prefs_btn.connect("clicked", self.window._on_open_preferences)

        header_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header_row.append(head_titles)
        header_row.append(refresh_btn)
        header_row.append(prefs_btn)

        self.sections_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        content.set_margin_top(16)
        content.set_margin_bottom(28)
        content.set_margin_start(20)
        content.set_margin_end(20)
        content.append(header_row)
        content.append(self.sections_box)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(1600)
        clamp.set_tightening_threshold(1200)
        clamp.set_child(content)

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_child(clamp)

        self.empty = Adw.StatusPage()
        self.empty.set_icon_name("document-open-recent-symbolic")
        self.empty.set_title("Nothing in progress")
        self.empty.set_description(
            "Watch an episode from your library and your progress will show up here automatically."
        )
        self.empty_btn = Gtk.Button(label="Go to Library")
        self.empty_btn.add_css_class("suggested-action")
        self.empty_btn.add_css_class("pill")
        self.empty_btn.set_halign(Gtk.Align.CENTER)
        self.empty_btn.connect("clicked", self._on_empty_action)
        self.empty.set_child(self.empty_btn)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(scroller, "content")
        self.stack.add_named(self.empty, "empty")
        self.append(self.stack)

    def _on_empty_action(self, _btn):
        if not self.window.config.track_watch_history:
            self.window._on_open_preferences(None)
        else:
            self.window.view_stack.set_visible_child_name("library")

    def _collect_items(self):
        """Return (in_progress, up_next) lists for the Continue Watching tab."""
        series = scan_library(self.window.library_dir, layout=self.window.library_layout)
        watch_store = self.window.watch_store
        min_sec = float(self.window.config.resume_min_seconds)

        in_progress = []
        up_next = []

        for name, folder, _count, info in series:
            mp4s = sorted(folder.glob("*.mp4"))
            if not mp4s:
                continue

            if info is None:
                info = AnimeInfo(
                    anilist_id=None,
                    title=name,
                    romaji=name,
                    english=name,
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

            # Check for the most recent unwatched in-progress file in this folder.
            folder_in_prog = []
            last_watched_idx = -1
            last_watched_ts = 0.0
            for idx, mp4 in enumerate(mp4s):
                entry = watch_store.get(mp4)
                if entry is None:
                    continue
                if entry.watched:
                    if entry.updated_at >= last_watched_ts:
                        last_watched_ts = entry.updated_at
                        last_watched_idx = idx
                elif entry.position_sec >= min_sec:
                    folder_in_prog.append((entry.updated_at, mp4, entry))

            if folder_in_prog:
                folder_in_prog.sort(key=lambda t: t[0], reverse=True)
                ts, mp4, entry = folder_in_prog[0]
                in_progress.append((ts, info, folder, mp4, entry))
            elif last_watched_idx >= 0 and last_watched_idx + 1 < len(mp4s):
                next_mp4 = mp4s[last_watched_idx + 1]
                next_entry = watch_store.get(next_mp4)
                if next_entry is None or not next_entry.watched:
                    up_next.append((last_watched_ts, info, folder, next_mp4))

        in_progress.sort(key=lambda t: t[0], reverse=True)
        up_next.sort(key=lambda t: t[0], reverse=True)
        return in_progress, up_next

    def refresh(self):
        child = self.sections_box.get_first_child()
        while child is not None:
            self.sections_box.remove(child)
            child = self.sections_box.get_first_child()

        tracking_on = self.window.config.track_watch_history
        in_progress, up_next = self._collect_items()

        if not in_progress and not up_next:
            if not tracking_on:
                self.empty.set_title("Watch tracking is paused")
                self.empty.set_description(
                    "Enable Watch History Tracking in Preferences to automatically track playback and resume episodes."
                )
                self.empty_btn.set_label("Open Preferences")
            else:
                self.empty.set_title("Nothing in progress")
                self.empty.set_description(
                    "Watch an episode from your library and your progress will appear here automatically."
                )
                self.empty_btn.set_label("Go to Library")
            self.stack.set_visible_child_name("empty")
            return

        status_note = (
            f"Auto-marks watched at {self.window.config.watched_threshold}%"
            if tracking_on
            else "Tracking paused in Preferences"
        )
        parts = []
        if in_progress:
            parts.append(f"{len(in_progress)} in progress")
        if up_next:
            parts.append(f"{len(up_next)} up next")
        self.header_sub.set_label(f"{' · '.join(parts)} · {status_note}")

        if in_progress:
            self.sections_box.append(
                self._build_section(
                    "In Progress",
                    "Resume right where you left off",
                    [self._make_in_progress_card(info, folder, mp4, entry) for _ts, info, folder, mp4, entry in in_progress],
                )
            )
        if up_next:
            self.sections_box.append(
                self._build_section(
                    "Up Next",
                    "Next downloaded episode ready to play",
                    [self._make_up_next_card(info, folder, mp4) for _ts, info, folder, mp4 in up_next],
                )
            )

        self.stack.set_visible_child_name("content")

    def _build_section(self, title, subtitle, cards):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        t_lbl = Gtk.Label(label=title, xalign=0)
        t_lbl.add_css_class("title-2")
        s_lbl = Gtk.Label(label=subtitle, xalign=0)
        s_lbl.add_css_class("dim-label")
        s_lbl.add_css_class("caption")
        head.append(t_lbl)
        head.append(s_lbl)

        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_halign(Gtk.Align.START)
        flow.set_valign(Gtk.Align.START)
        flow.set_homogeneous(True)
        flow.set_column_spacing(14)
        flow.set_row_spacing(14)
        flow.set_min_children_per_line(1)
        flow.set_max_children_per_line(6)
        for card in cards:
            flow.insert(card, -1)

        box.append(head)
        box.append(flow)
        return box

    def _make_card_shell(self, info, folder, mp4, badge_text, sub_text, progress, start_sec):
        frame = Gtk.Overlay()
        frame.add_css_class("wide-card-frame")
        frame.set_overflow(Gtk.Overflow.HIDDEN)
        frame.set_size_request(CARD_W, CARD_H)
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
            picture.set_size_request(CARD_W, CARD_H)
            frame.set_child(picture)
            self.window.cover_pool.submit(
                self.window._load_banner_url, art_url, picture, CARD_H, CARD_W
            )
        else:
            fallback = Gtk.Box()
            fallback.set_size_request(CARD_W, CARD_H)
            icon = Gtk.Image(icon_name="video-x-generic-symbolic")
            icon.set_pixel_size(48)
            icon.add_css_class("dim-label")
            icon.set_halign(Gtk.Align.CENTER)
            icon.set_valign(Gtk.Align.CENTER)
            icon.set_hexpand(True)
            icon.set_vexpand(True)
            fallback.append(icon)
            frame.set_child(fallback)

        scrim = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scrim.add_css_class("wide-card-scrim")
        scrim.set_hexpand(True)
        scrim.set_vexpand(True)

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        top_row.set_margin_top(10)
        top_row.set_margin_start(10)
        top_row.set_margin_end(10)

        ep_pill = Gtk.Label(label=badge_text)
        ep_pill.add_css_class("format-badge")
        ep_pill.set_halign(Gtk.Align.START)
        ep_pill.set_valign(Gtk.Align.START)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)

        menu_pop = Gtk.Popover()
        pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        pop_box.set_margin_top(6)
        pop_box.set_margin_bottom(6)
        pop_box.set_margin_start(6)
        pop_box.set_margin_end(6)

        open_btn = Gtk.Button(label="Open Series")
        open_btn.add_css_class("flat")
        open_btn.connect("clicked", lambda _b: (menu_pop.popdown(), self._open_series(info)))
        pop_box.append(open_btn)

        watched_btn = Gtk.Button(label="Mark Watched")
        watched_btn.add_css_class("flat")
        watched_btn.connect("clicked", lambda _b: (menu_pop.popdown(), self._mark_watched(mp4)))
        pop_box.append(watched_btn)

        dismiss_btn = Gtk.Button(label="Remove from Continue")
        dismiss_btn.add_css_class("flat")
        dismiss_btn.connect("clicked", lambda _b: (menu_pop.popdown(), self._dismiss(folder, mp4)))
        pop_box.append(dismiss_btn)

        menu_pop.set_child(pop_box)

        menu_btn = Gtk.MenuButton()
        menu_btn.set_icon_name("view-more-symbolic")
        menu_btn.add_css_class("circular")
        menu_btn.add_css_class("hero-nav-btn")
        menu_btn.set_popover(menu_pop)
        menu_btn.set_tooltip_text("More actions")

        top_row.append(ep_pill)
        top_row.append(spacer)
        top_row.append(menu_btn)

        mid_spacer = Gtk.Box()
        mid_spacer.set_vexpand(True)

        bottom_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bottom_row.set_margin_start(12)
        bottom_row.set_margin_end(12)
        bottom_row.set_margin_bottom(14)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.END)
        text_box.set_hexpand(True)

        title_lbl = Gtk.Label(label=info.title or info.romaji or "", xalign=0)
        title_lbl.add_css_class("wide-card-title")
        title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        title_lbl.set_max_width_chars(24)

        sub_lbl = Gtk.Label(label=sub_text, xalign=0)
        sub_lbl.add_css_class("wide-card-sub")
        sub_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        text_box.append(title_lbl)
        text_box.append(sub_lbl)

        play_btn = Gtk.Button(icon_name="media-playback-start-symbolic")
        play_btn.add_css_class("circular")
        play_btn.add_css_class("suggested-action")
        play_btn.set_valign(Gtk.Align.END)
        play_btn.set_tooltip_text(
            f"Resume from {format_timestamp(start_sec)}" if start_sec >= 5.0 else "Play episode"
        )
        play_btn.connect("clicked", lambda _b: self._play(mp4, start_sec))

        bottom_row.append(text_box)
        bottom_row.append(play_btn)

        scrim.append(top_row)
        scrim.append(mid_spacer)
        scrim.append(bottom_row)
        frame.add_overlay(scrim)

        if progress is not None:
            bar = Gtk.ProgressBar()
            bar.set_fraction(max(0.04, min(1.0, progress)))
            bar.add_css_class("continue-bar")
            bar.set_valign(Gtk.Align.END)
            bar.set_hexpand(True)
            frame.add_overlay(bar)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class("home-card")
        card.set_halign(Gtk.Align.START)
        card.set_valign(Gtk.Align.START)
        card.set_hexpand(False)
        card.set_size_request(CARD_W, -1)
        card.append(frame)
        return card

    def _make_in_progress_card(self, info, folder, mp4, entry):
        ep_lbl = _episode_label(mp4)
        pos_str = format_timestamp(entry.position_sec)
        if entry.duration_sec > 0:
            sub = f"Resume {pos_str} / {format_timestamp(entry.duration_sec)}"
        else:
            sub = f"Resume at {pos_str}"
        return self._make_card_shell(
            info, folder, mp4, ep_lbl, sub, entry.progress, entry.position_sec
        )

    def _make_up_next_card(self, info, folder, mp4):
        ep_lbl = f"Up Next · {_episode_label(mp4)}"
        return self._make_card_shell(
            info, folder, mp4, ep_lbl, "Ready to play", None, 0.0
        )

    def _play(self, mp4, start_sec):
        cfg = self.window.config
        play_file(
            mp4,
            start_sec=start_sec,
            player_mode=cfg.player_mode,
            player_command=cfg.player_command,
        )

    def _open_series(self, info):
        self.window.navview.push(EpisodePage(self.window, info))

    def _mark_watched(self, mp4):
        self.window.watch_store.set_watched(mp4, True)
        self.refresh()
        self.window.home.load(force_refresh=False)

    def _dismiss(self, folder, mp4):
        if hasattr(self.window.watch_store, "remove"):
            self.window.watch_store.remove(mp4)
        else:
            self.window.watch_store.set_watched(mp4, False)
        self.refresh()
