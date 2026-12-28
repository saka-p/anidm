"""Anime detail and episode download/playback page."""

import hashlib
import html
import re
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from curl_cffi import requests
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango

from ..downloads import Status
from ..library import write_sidecar
from ..synopsis_fading import SynopsisFading
from .picker_page import PickerPage
from .widgets import (
    COVER_CACHE,
    format_timestamp,
    norm_title,
    play_file,
    scale_crop,
    stream_media,
    title_similarity,
)


class EpisodePage(Adw.NavigationPage):
    def __init__(self, window, info, anime=None):
        super().__init__(title=info.title)
        self.window = window
        self.info = info
        self.anime = anime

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

        self.download_btn = Gtk.Button(label="Download")
        self.download_btn.add_css_class("suggested-action")
        self.download_btn.set_sensitive(False)
        self.download_btn.connect("clicked", self._on_download)

        header = Adw.HeaderBar()
        self._queue_btn = self.window._make_queue_btn()
        header.pack_start(self._queue_btn)
        header.pack_end(self.download_btn)

        self.pick_btn = Gtk.Button(label="Wrong match?")
        self.pick_btn.connect("clicked", self._on_pick)
        header.pack_end(self.pick_btn)

        self.stack = Gtk.Stack()

        cover = Gtk.Picture()
        cover.set_size_request(168, 240)
        cover.add_css_class("cover")
        cover.set_overflow(Gtk.Overflow.HIDDEN)
        cover.set_valign(Gtk.Align.START)
        cover.set_halign(Gtk.Align.START)
        self._detail_cover = cover

        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        titles.set_valign(Gtk.Align.END)
        titles.set_hexpand(True)

        title_main = Gtk.Label(label=info.english or info.romaji or "")
        title_main.add_css_class("title-1")
        title_main.set_wrap(True)
        title_main.set_xalign(0)
        titles.append(title_main)

        if info.romaji and info.romaji != (info.english or ""):
            title_sub = Gtk.Label(label=info.romaji)
            title_sub.add_css_class("dim-label")
            title_sub.set_wrap(True)
            title_sub.set_xalign(0)
            titles.append(title_sub)

        meta_bits = []
        if info.format:
            meta_bits.append(info.format)
        if info.episodes:
            meta_bits.append(f"{info.episodes} episodes")
        if info.year:
            meta_bits.append(str(info.year))
        if info.season:
            meta_bits.append(info.season.capitalize())
        if info.score:
            meta_bits.append(f"★ {info.score}%")

        if meta_bits:
            meta_label = Gtk.Label(label="  ·  ".join(meta_bits))
            meta_label.add_css_class("dim-label")
            meta_label.set_xalign(0)
            meta_label.set_wrap(True)
            meta_label.set_margin_top(8)
            titles.append(meta_label)

        if info.genres:
            genre_label = Gtk.Label(label=", ".join(info.genres[:4]))
            genre_label.add_css_class("dim-label")
            genre_label.add_css_class("caption")
            genre_label.set_xalign(0)
            genre_label.set_wrap(True)
            genre_label.set_margin_top(2)
            titles.append(genre_label)

        self.match_label = Gtk.Label()
        self.match_label.add_css_class("dim-label")
        self.match_label.add_css_class("caption")
        self.match_label.set_xalign(0)
        self.match_label.set_margin_top(8)
        titles.append(self.match_label)

        detail_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        detail_row.append(cover)
        detail_row.append(titles)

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
        self.synopsis.set_margin_top(12)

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
        rel_scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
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

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.listbox.add_css_class("boxed-list")

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.set_margin_top(12)
        content.set_margin_start(12)
        content.set_margin_end(12)
        content.set_margin_bottom(12)
        content.append(detail_row)
        content.append(self.synopsis)
        content.append(self.more_btn)
        content.append(self.relations_box)
        content.append(self.list_divider)
        content.append(self.list_spinner)
        content.append(self.listbox)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(768)
        clamp.set_child(content)

        list_scroller = Gtk.ScrolledWindow()
        list_scroller.set_vexpand(True)
        list_scroller.set_child(clamp)

        self.stack.add_named(list_scroller, "list")

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(self.stack)
        self.set_child(toolbar)

        self.stack.set_visible_child_name("list")
        self.list_spinner.set_visible(True)
        if anime is not None:
            threading.Thread(target=self._load_chosen, args=(anime,), daemon=True).start()
        else:
            threading.Thread(target=self._load, daemon=True).start()
        threading.Thread(target=self._load_detail_cover, daemon=True).start()
        if info.anilist_id:
            threading.Thread(target=self._load_relations, daemon=True).start()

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
            btn.set_child(label_box)
            btn.set_tooltip_text(f"{badge}: {title}")
            btn.connect("clicked", self._on_relation_clicked, rel.info)
            self.relations_row.append(btn)

        self.relations_box.set_visible(bool(items))
        return False

    def _on_relation_clicked(self, _btn, rel_info):
        self.window.navview.push(EpisodePage(self.window, rel_info))

    def _make_pick_button(self, label):
        btn = Gtk.Button(label=label)
        btn.add_css_class("suggested-action")
        btn.set_halign(Gtk.Align.CENTER)
        btn.connect("clicked", self._on_pick)
        return btn

    def _match_anime(self, info):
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
                results = self.window.backend.search(title)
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
        try:
            anime = self._match_anime(self.info)
            if anime is None:
                GLib.idle_add(self._on_error, f"Not found on {self.window.backend.name}.")
                return
            episodes = self.window.backend.list_episodes(anime)
        except Exception as e:
            GLib.idle_add(self._on_error, str(e))
            return
        GLib.idle_add(self._on_loaded, anime, episodes)

    def _on_loaded(self, anime, episodes):
        self._clear_list()
        self.anime = anime
        self.match_label.set_text(f"{self.window.backend.name} match: {anime.title}")

        for ep in episodes:
            row = Adw.ActionRow()
            row.set_title(f"Episode {ep.number}")
            if ep.duration or ep.audio:
                row.set_subtitle(f"{ep.duration} · {ep.audio}")

            check = Gtk.CheckButton()
            check.set_valign(Gtk.Align.CENTER)
            check.set_halign(Gtk.Align.CENTER)
            done_icon = Gtk.Image(icon_name="object-select-symbolic")
            done_icon.add_css_class("success")
            spinner = Gtk.Spinner()
            queued = Gtk.Label(label="Queued")
            queued.add_css_class("dim-label")

            status = Gtk.Stack()
            status.set_valign(Gtk.Align.CENTER)
            status.set_halign(Gtk.Align.CENTER)
            status.set_size_request(24, 24)
            status.add_named(check, "select")
            status.add_named(done_icon, "done")
            status.add_named(spinner, "busy")
            status.add_named(queued, "queued")
            row.add_prefix(status)
            row.set_activatable_widget(check)

            play_btn = Gtk.Button(icon_name="media-playback-start-symbolic")
            play_btn.add_css_class("flat")
            play_btn.set_valign(Gtk.Align.CENTER)
            play_btn.set_visible(False)
            play_btn.connect("clicked", self._on_row_play, ep)
            row.add_suffix(play_btn)

            menu_btn = Gtk.MenuButton()
            menu_btn.set_icon_name("view-more-symbolic")
            menu_btn.add_css_class("flat")
            menu_btn.set_valign(Gtk.Align.CENTER)
            menu_btn.set_popover(self._make_episode_menu(ep, False))
            menu_btn.set_visible(False)
            row.add_suffix(menu_btn)

            row._episode = ep
            row._base_subtitle = (
                f"{ep.duration} · {ep.audio}" if (ep.duration or ep.audio) else ""
            )
            row._check = check
            row._status = status
            row._status_spinner = spinner
            row._menu_btn = menu_btn
            row._play_btn = play_btn
            row._menu_state = None
            self.listbox.append(row)
        self.list_spinner.set_visible(False)
        self.download_btn.set_sensitive(True)
        self.refresh_download_states()

    def _on_error(self, message):
        self.list_spinner.set_visible(False)
        self.match_label.set_text(f"Couldn't load episodes: {message}")

    def _rows(self):
        row = self.listbox.get_first_child()
        while row is not None:
            yield row
            row = row.get_next_sibling()

    def _ep_path(self, ep):
        return self.window.backend.library_path(
            self.anime,
            ep,
            self.window.library_dir,
            layout=self.window.library_layout,
        )

    def _on_download(self, _btn):
        selected = [row._episode for row in self._rows() if row._check.get_active()]
        if not selected:
            self.window.toasts.add_toast(Adw.Toast(title="Select at least one episode."))
            return
        season_dir = self._ep_path(selected[0]).parent
        season_dir.mkdir(parents=True, exist_ok=True)
        write_sidecar(season_dir, self.info)
        for ep in selected:
            self.window.manager.enqueue(self.anime, ep)

    def _make_episode_menu(self, ep, downloaded, watched=False):
        menu = Gio.Menu()
        if downloaded:
            if watched:
                menu.append("Mark unwatched", f"ep.mark_unwatched::{ep.number}")
            else:
                menu.append("Mark watched", f"ep.mark_watched::{ep.number}")
        menu.append("Redownload", f"ep.redownload::{ep.number}")
        if downloaded:
            menu.append("Delete", f"ep.delete::{ep.number}")
        return Gtk.PopoverMenu.new_from_model(menu)

    def _play_episode(self, ep):
        path = self._ep_path(ep)
        start_sec = self.window.watch_store.resume_position(path)
        cfg = self.window.config
        play_file(
            path,
            start_sec=start_sec,
            player_mode=cfg.player_mode,
            player_command=cfg.player_command,
        )

    def _act_play(self, _action, param):
        number = param.get_string()
        ep = self._episode_by_number(number)
        if ep is not None:
            self._play_episode(ep)

    def _on_row_play(self, btn, ep):
        if self._ep_path(ep).exists():
            self._play_episode(ep)
            return
        if getattr(self.window.backend, "supports_streaming", False):
            self._stream_episode(ep, btn)

    def _stream_episode(self, ep, btn):
        if getattr(btn, "_streaming", False):
            return
        btn._streaming = True
        btn.set_sensitive(False)
        spinner = Gtk.Spinner()
        spinner.start()
        btn.set_child(spinner)
        anime = self.anime
        backend = self.window.backend
        cfg = self.window.config

        def worker():
            try:
                stream_info = backend.resolve_stream(
                    anime, ep, audio=cfg.audio_default
                )
                stream_media(
                    stream_info,
                    player_mode=cfg.player_mode,
                    player_command=cfg.player_command,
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
        return False

    def _act_mark_watched(self, _action, param):
        ep = self._episode_by_number(param.get_string())
        if ep is not None:
            self.window.watch_store.set_watched(self._ep_path(ep), True)
            self.refresh_download_states()

    def _act_mark_unwatched(self, _action, param):
        ep = self._episode_by_number(param.get_string())
        if ep is not None:
            self.window.watch_store.set_watched(self._ep_path(ep), False)
            self.refresh_download_states()

    def _act_redownload(self, _action, param):
        number = param.get_string()
        ep = self._episode_by_number(number)
        if ep is not None:
            self.window.manager.enqueue(self.anime, ep)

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
        self.window.navview.push(PickerPage(self.window, self.info, self))

    def reload_for_backend(self):
        self.anime = None
        self.download_btn.set_sensitive(False)
        self.list_spinner.set_visible(True)
        self._clear_list()
        threading.Thread(target=self._load, daemon=True).start()

    def load_from_anime(self, anime):
        self.anime = anime
        self.list_spinner.set_visible(True)
        self._clear_list()
        threading.Thread(target=self._load_chosen, args=(anime,), daemon=True).start()

    def _load_chosen(self, anime):
        try:
            anime = self._resolve_live(anime)
            episodes = self.window.backend.list_episodes(anime)
        except Exception as e:
            GLib.idle_add(self._on_error, str(e))
            return
        GLib.idle_add(self._on_loaded, anime, episodes)

    def _resolve_live(self, anime):
        target = norm_title(anime.title)
        try:
            results = self.window.backend.search(anime.title)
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

    def _load_detail_cover(self):
        info = self.info
        url = info.cover_url_large or info.cover_url
        if not url:
            return
        if info.anilist_id is not None:
            cache_file = COVER_CACHE / f"{info.anilist_id}_lg.img"
        else:
            cache_file = COVER_CACHE / (hashlib.md5(url.encode()).hexdigest() + "_lg.img")
        try:
            if cache_file.exists():
                data = cache_file.read_bytes()
            else:
                resp = requests.get(url, impersonate="chrome", timeout=15)
                resp.raise_for_status()
                data = resp.content
                cache_file.write_bytes(data)
            loader = GdkPixbuf.PixbufLoader()
            loader.write(data)
            loader.close()
            pixbuf = scale_crop(loader.get_pixbuf(), 168, 240)
            texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        except Exception:
            return
        GLib.idle_add(self._detail_cover.set_paintable, texture)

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
        for row in self._rows():
            ep = row._episode
            st = self.window.manager.status_for(self.anime, ep)
            is_dl = ep.number in downloaded
            watched = False
            resume_sec = 0.0
            if is_dl and watch_store is not None:
                ep_path = self._ep_path(ep)
                watched = watch_store.is_watched(ep_path)
                resume_sec = watch_store.resume_position(ep_path)

            if st == Status.DOWNLOADING:
                row._status.set_visible_child_name("busy")
                row._status_spinner.start()
            elif st == Status.QUEUED:
                row._status.set_visible_child_name("queued")
                row._status_spinner.stop()
            elif is_dl:
                row._status.set_visible_child_name("done")
                row._status_spinner.stop()
            else:
                row._status.set_visible_child_name("select")
                row._status_spinner.stop()

            base_sub = getattr(row, "_base_subtitle", "")
            sub_parts = [base_sub] if base_sub else []
            if is_dl and watched:
                sub_parts.append("Watched")
            elif is_dl and resume_sec >= 5.0:
                sub_parts.append(f"Resume {format_timestamp(resume_sec)}")
            row.set_subtitle(" · ".join(sub_parts))

            can_stream = getattr(self.window.backend, "supports_streaming", False)
            row._menu_btn.set_visible(
                st in (Status.DOWNLOADING, Status.QUEUED) or is_dl
            )
            row._play_btn.set_visible(is_dl or can_stream)
            if is_dl and resume_sec >= 5.0:
                row._play_btn.set_tooltip_text(f"Resume from {format_timestamp(resume_sec)}")
            elif is_dl:
                row._play_btn.set_tooltip_text("Play")
            elif can_stream:
                row._play_btn.set_tooltip_text(f"Stream via {self.window.backend.name}")

            menu_state = (is_dl, watched)
            if getattr(row, "_menu_state", None) != menu_state:
                row._menu_btn.set_popover(self._make_episode_menu(ep, is_dl, watched))
                row._menu_state = menu_state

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
