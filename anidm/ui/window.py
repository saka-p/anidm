"""Main application window and Adw.Application lifecycle."""

import hashlib
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from curl_cffi import requests
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk

from .. import catalog, flaresolverr
from ..anilist_sync import AniListSyncClient
from ..backends.anicli import AniCliBackend
from ..backends.animepahe import AnimepaheBackend
from ..bookmarks import BookmarkStore
from ..config import load_config, save_config
from ..downloads import DownloadManager
from ..jellyfin_sync import JellyfinClient
from ..library import write_sidecar
from ..metadata.anilist import AniListClient
from ..mpris import MprisMonitor
from ..tracked import TrackedStore
from ..watch_state import WatchStore
from .continue_view import ContinueView
from .episode_page import EpisodePage
from .home_view import HomeView
from .library_view import LibraryView
from .preferences import PreferencesDialog
from .queue_popover import QueuePopover
from .search_view import SearchView
from .widgets import COVER_CACHE, COVER_H, COVER_MARGIN, COVER_W, scale_crop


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

        self.bookmarks = BookmarkStore()
        self.tracked = TrackedStore()
        self._jellyfin = self._build_jellyfin_client()
        self._anilist_sync = self._build_anilist_sync_client()

        self.manager = DownloadManager(
            self.backend,
            self.library_dir,
            on_change=lambda: GLib.idle_add(self._refresh_downloads),
            layout=self.library_layout,
            audio=self.config.audio_default,
            quality=self.config.quality_default,
            embed_chapters=self.config.embed_intro_chapters,
            max_workers=self.config.max_concurrent_downloads,
            fallback_backend=self.fallback_backend,
            auto_fallback=self.config.auto_fallback_backend,
            on_episode_done=self._on_download_episode_done,
        )
        self.watch_store = WatchStore(
            watched_threshold=self.config.watched_threshold / 100.0,
            resume_min_seconds=self.config.resume_min_seconds,
        )
        self.mpris = MprisMonitor(
            self.watch_store,
            self.library_dir,
            on_update=lambda entry: GLib.idle_add(self._on_watch_updated, entry),
        )
        if self.config.track_watch_history:
            self.mpris.start()
        self.connect("close-request", self._on_close_request)
        self.skip_delete_confirm = not self.config.confirm_delete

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
        self.search_view = SearchView(self)
        # Backwards-compatible aliases for tests & external callers
        self.search_entry = self.search_view.search_entry
        self.genre_dd = self.search_view.genre_dd
        self.season_dd = self.search_view.season_dd
        self.year_dd = self.search_view.year_dd
        self.format_dd = self.search_view.format_dd
        self.sort_dd = self.search_view.sort_dd
        self.filter_reset_btn = self.search_view.filter_reset_btn
        self.load_more_btn = self.search_view.load_more_btn
        self.search_stack = self.search_view.search_stack
        self.results = self.search_view.results
        self.view_stack.add_titled_with_icon(
            self.search_view, "search", "Search", "system-search-symbolic"
        )

        self.library = LibraryView(self)
        self.view_stack.add_titled_with_icon(
            self.library, "library", "Library", "folder-videos-symbolic"
        )
        self.view_stack.connect("notify::visible-child-name", self._on_view_changed)
        self.home.ensure_loaded()

        switcher = Adw.ViewSwitcher()
        switcher.set_stack(self.view_stack)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)

        shortcuts_btn = Gtk.Button(
            icon_name="preferences-desktop-keyboard-shortcuts-symbolic"
        )
        shortcuts_btn.set_tooltip_text("Keyboard Shortcuts (Ctrl+?)")
        shortcuts_btn.connect("clicked", lambda _b: self.show_shortcuts_dialog())

        prefs_btn = Gtk.Button(icon_name="preferences-system-symbolic")
        prefs_btn.set_tooltip_text("Preferences (Ctrl+,)")
        prefs_btn.connect("clicked", self._on_open_preferences)

        root_header = Adw.HeaderBar()
        root_header.set_title_widget(switcher)
        root_header.pack_start(self._make_queue_btn())
        root_header.pack_end(prefs_btn)
        root_header.pack_end(shortcuts_btn)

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

        self._setup_shortcuts(app)

        if self._jellyfin is not None:
            self.sync_jellyfin_pull(silent=True)
        if self._anilist_sync is not None:
            self.sync_anilist_bookmarks(silent=True)
        if self.config.auto_sync_tracked_on_launch and self.tracked.count() > 0:
            threading.Thread(target=self._auto_sync_tracked, daemon=True).start()

    def _build_jellyfin_client(self):
        cfg = self.config
        if (
            cfg.jellyfin_sync_enabled
            and (cfg.jellyfin_url or "").strip()
            and (cfg.jellyfin_api_key or "").strip()
        ):
            return JellyfinClient(
                cfg.jellyfin_url,
                cfg.jellyfin_api_key,
                user_id=cfg.jellyfin_user_id or "",
            )
        return None

    def _build_anilist_sync_client(self):
        cfg = self.config
        if cfg.anilist_sync_enabled and (cfg.anilist_token or "").strip():
            return AniListSyncClient(
                cfg.anilist_token,
                user_id=cfg.anilist_user_id or 0,
                username=cfg.anilist_username or "",
            )
        return None

    def _setup_shortcuts(self, app):
        def add_action(name, callback, accels=None):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p: callback())
            self.add_action(action)
            if app is not None and accels:
                app.set_accels_for_action(f"win.{name}", accels)

        add_action("focus-search", self.focus_search, ["<Control>f"])
        add_action(
            "preferences",
            lambda: self._on_open_preferences(None),
            ["<Control>comma"],
        )
        add_action("go-back", self.go_back, ["<Alt>Left"])
        add_action("refresh", self.refresh_current_view, ["F5", "<Control>r"])
        add_action("shortcuts", self.show_shortcuts_dialog, ["<Control>question"])
        add_action("tab-home", lambda: self.switch_tab("home"), ["<Control>1"])
        add_action(
            "tab-continue", lambda: self.switch_tab("continue"), ["<Control>2"]
        )
        add_action("tab-search", lambda: self.switch_tab("search"), ["<Control>3"])
        add_action(
            "tab-library", lambda: self.switch_tab("library"), ["<Control>4"]
        )

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_window_key_pressed)
        self.add_controller(key_ctrl)

    def _on_window_key_pressed(self, _ctrl, keyval, _keycode, state):
        if keyval == Gdk.KEY_Escape and not (
            state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK)
        ):
            if self.go_back():
                return True
        return False

    def switch_tab(self, tab_name):
        while self.navview.pop():
            pass
        self.view_stack.set_visible_child_name(tab_name)

    def focus_search(self):
        self.switch_tab("search")
        self.search_entry.grab_focus()
        self.search_entry.select_region(0, -1)

    def go_back(self):
        return bool(self.navview.pop())

    def refresh_current_view(self):
        page = self.navview.get_visible_page()
        if isinstance(page, EpisodePage):
            page.reload_for_backend(keep_source=True)
            return
        name = self.view_stack.get_visible_child_name()
        if name == "home":
            self.home.load(force_refresh=True)
        elif name == "continue":
            self.continue_view.refresh()
            if self._jellyfin is not None:
                self.sync_jellyfin_pull(silent=False)
        elif name == "search":
            self.search_view._start_search_or_browse(page=1)
        elif name == "library":
            self.library.refresh()

    def build_shortcuts_dialog(self):
        dialog = Adw.ShortcutsDialog()

        nav = Adw.ShortcutsSection(title="Navigation")
        nav.add(Adw.ShortcutsItem.new("Focus Search", "<Control>f"))
        nav.add(Adw.ShortcutsItem.new("Go Back", "<Alt>Left Escape"))
        nav.add(Adw.ShortcutsItem.new("Home Tab", "<Control>1"))
        nav.add(Adw.ShortcutsItem.new("Continue Watching Tab", "<Control>2"))
        nav.add(Adw.ShortcutsItem.new("Search & Browse Tab", "<Control>3"))
        nav.add(Adw.ShortcutsItem.new("Library Tab", "<Control>4"))
        dialog.add(nav)

        view = Adw.ShortcutsSection(title="Views & Sync")
        view.add(Adw.ShortcutsItem.new("Refresh Current Page", "F5 <Control>r"))
        dialog.add(view)

        app_sec = Adw.ShortcutsSection(title="Application")
        app_sec.add(Adw.ShortcutsItem.new("Preferences", "<Control>comma"))
        app_sec.add(Adw.ShortcutsItem.new("Keyboard Shortcuts", "<Control>question"))
        dialog.add(app_sec)
        return dialog

    def show_shortcuts_dialog(self):
        self.build_shortcuts_dialog().present(self)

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

    def _on_view_changed(self, *_args):
        name = self.view_stack.get_visible_child_name()
        if name == "library":
            self.library.refresh()
        elif name == "continue":
            self.continue_view.refresh()
            if self._jellyfin is not None:
                self.sync_jellyfin_pull(silent=True)
        elif name == "home":
            self.home.ensure_loaded()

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

    def _on_resize(self, *_args):
        pass

    def _refresh_downloads(self):
        page = self.navview.get_visible_page()
        if isinstance(page, EpisodePage):
            page.refresh_download_states()

        for job in self.manager.drain_errors():
            lines = [line for line in (job.error or "").strip().splitlines() if line.strip()]
            reason = lines[-1] if lines else "unknown error"
            self.toasts.add_toast(
                Adw.Toast(title=f"Episode {job.episode.number} failed: {reason}")
            )

        jobs = self.manager.snapshot()
        paused = self.manager.is_paused()
        self._update_queue_btns(jobs, paused=paused)
        return False

    def _on_download_episode_done(self, _anime, _episode):
        jf = self._jellyfin
        if jf is not None:
            threading.Thread(target=jf.trigger_library_scan, daemon=True).start()

    @property
    def backend(self):
        return self._backends.get(self.config.backend, self._backends["animepahe"])

    @property
    def fallback_backend(self):
        other = "animepahe" if self.config.backend == "ani-cli" else "ani-cli"
        return self._backends.get(other)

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
        self.manager.fallback_backend = self.fallback_backend
        self.manager.auto_fallback = self.config.auto_fallback_backend
        self.manager.library_dir = self.library_dir
        self.manager.layout = self.library_layout
        self.manager.audio = self.config.audio_default
        self.manager.quality = self.config.quality_default
        self.manager.embed_chapters = self.config.embed_intro_chapters
        self.manager.set_max_workers(self.config.max_concurrent_downloads)
        self.mpris.library_dir = self.library_dir
        self.watch_store.configure(
            watched_threshold=self.config.watched_threshold / 100.0,
            resume_min_seconds=self.config.resume_min_seconds,
        )
        if any(
            k in kwargs
            for k in (
                "jellyfin_sync_enabled",
                "jellyfin_url",
                "jellyfin_api_key",
                "jellyfin_user_id",
            )
        ):
            self._jellyfin = self._build_jellyfin_client()
            if self._jellyfin is not None and kwargs.get("jellyfin_sync_enabled"):
                self.sync_jellyfin_pull(silent=False)

        if any(
            k in kwargs
            for k in (
                "anilist_sync_enabled",
                "anilist_token",
                "anilist_username",
                "anilist_user_id",
            )
        ):
            self._anilist_sync = self._build_anilist_sync_client()
            if self._anilist_sync is not None and kwargs.get("anilist_sync_enabled"):
                self.sync_anilist_bookmarks(silent=True)

        if "track_watch_history" in kwargs:
            if self.config.track_watch_history:
                self.mpris.start()
            else:
                self.mpris.stop()
        if "backend" in kwargs:
            self._warm_active_backend()
            page = self.navview.get_visible_page()
            if isinstance(page, EpisodePage):
                page.reload_for_backend()
        self.skip_delete_confirm = not self.config.confirm_delete
        if self.view_stack.get_visible_child_name() == "library":
            self.library.refresh()
        elif self.view_stack.get_visible_child_name() == "continue":
            self.continue_view.refresh()
        if self.home._loaded_once:
            self.home.refresh_continue_shelf()

    def clear_watch_history(self):
        self.watch_store.clear_all()
        if self.view_stack.get_visible_child_name() == "library":
            self.library.refresh()
        elif self.view_stack.get_visible_child_name() == "continue":
            self.continue_view.refresh()
        page = self.navview.get_visible_page()
        if isinstance(page, EpisodePage):
            page.refresh_download_states()
        if self.home._loaded_once:
            self.home.refresh_continue_shelf()
        self.toasts.add_toast(Adw.Toast(title="Watch history cleared"))

    def toggle_bookmark(self, info):
        """Toggle an AnimeInfo in Plan to Watch and refresh dependent views."""
        if info is None or not info.anilist_id:
            self.toasts.add_toast(Adw.Toast(title="Couldn't bookmark: missing AniList ID"))
            return False
        added = self.bookmarks.toggle(info)
        if added:
            self.push_anilist_planning(info.anilist_id)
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

    def toggle_tracked(self, info):
        """Toggle an AnimeInfo in Auto-Download tracked shows."""
        if info is None or not info.anilist_id:
            self.toasts.add_toast(Adw.Toast(title="Couldn't track: missing AniList ID"))
            return False
        added = self.tracked.toggle(info)
        label = info.title or info.romaji or "Anime"
        self.toasts.add_toast(
            Adw.Toast(
                title=f"Auto-download enabled for {label}"
                if added
                else f"Auto-download turned off for {label}"
            )
        )
        if self.view_stack.get_visible_child_name() == "library":
            self.library.refresh()
        return added

    def sync_jellyfin_pull(self, silent=True):
        jf = self._jellyfin
        if jf is None:
            if not silent:
                self.toasts.add_toast(Adw.Toast(title="Jellyfin sync is not configured"))
            return

        def worker():
            try:
                updated = jf.pull_watch_state(self.watch_store, self.library_dir)
            except Exception:
                updated = -1
            GLib.idle_add(self._on_jellyfin_synced, updated, silent)

        threading.Thread(target=worker, daemon=True).start()

    def _on_jellyfin_synced(self, updated, silent):
        if updated < 0:
            if not silent:
                self.toasts.add_toast(Adw.Toast(title="Jellyfin sync failed"))
            return False
        if updated > 0:
            self._on_watch_updated(None, push_remote=False)
        if not silent:
            msg = (
                f"Synced {updated} watch {'entry' if updated == 1 else 'entries'} from Jellyfin"
                if updated > 0
                else "Watch history is already up to date with Jellyfin"
            )
            self.toasts.add_toast(Adw.Toast(title=msg))
        return False

    def push_jellyfin_watch(self, entry):
        jf = self._jellyfin
        if jf is None or entry is None:
            return
        threading.Thread(target=jf.push_entry, args=(entry,), daemon=True).start()

    def push_anilist_progress(self, anilist_id, episode_number, total_episodes=None):
        al = self._anilist_sync
        if al is None or not anilist_id or not episode_number:
            return
        threading.Thread(
            target=al.push_progress,
            args=(anilist_id, episode_number),
            kwargs={"total_episodes": total_episodes},
            daemon=True,
        ).start()

    def push_anilist_planning(self, anilist_id):
        al = self._anilist_sync
        if al is None or not anilist_id:
            return
        threading.Thread(
            target=al.push_planning,
            args=(anilist_id,),
            daemon=True,
        ).start()

    def sync_anilist_bookmarks(self, silent=False):
        al = self._anilist_sync
        if al is None:
            if not silent:
                self.toasts.add_toast(
                    Adw.Toast(title="AniList sync is not configured")
                )
            return

        def worker():
            try:
                pulled, pushed = al.sync_bookmarks(self.bookmarks)
            except Exception:
                pulled, pushed = -1, -1
            GLib.idle_add(self._on_anilist_bookmarks_synced, pulled, pushed, silent)

        threading.Thread(target=worker, daemon=True).start()

    def _on_anilist_bookmarks_synced(self, pulled, pushed, silent):
        if pulled < 0:
            if not silent:
                self.toasts.add_toast(Adw.Toast(title="AniList bookmark sync failed"))
            return False
        if pulled > 0:
            if self.home._loaded_once:
                self.home.refresh_bookmarks()
            if self.view_stack.get_visible_child_name() == "library":
                self.library.refresh()
        if not silent:
            if pulled > 0 or pushed > 0:
                msg = f"AniList synced: {pulled} pulled, {pushed} pushed"
            else:
                msg = "Plan to Watch is already up to date with AniList"
            self.toasts.add_toast(Adw.Toast(title=msg))
        return False

    def _auto_sync_tracked(self):
        try:
            from ..sync import find_missing_episodes

            tracked_items = self.tracked.all_items()
            if not tracked_items:
                return
            actions = find_missing_episodes(
                tracked_items,
                self.backend,
                self.library_dir,
                fallback_backend=self.fallback_backend,
                auto_fallback=self.config.auto_fallback_backend,
                layout=self.library_layout,
                anilist_client=self.anilist,
            )
            if not actions:
                return

            def enqueue_all():
                for action in actions:
                    action.dest_path.parent.mkdir(parents=True, exist_ok=True)
                    write_sidecar(action.dest_path.parent, action.info)
                    self.manager.enqueue(
                        action.anime, action.episode, backend=action.backend
                    )
                    self.tracked.mark_checked(action.info.anilist_id)
                noun = "episode" if len(actions) == 1 else "episodes"
                self.toasts.add_toast(
                    Adw.Toast(title=f"Auto-queued {len(actions)} new {noun} from tracked shows")
                )
                return False

            GLib.idle_add(enqueue_all)
        except Exception:
            pass

    def _on_open_preferences(self, _btn):
        PreferencesDialog(self).present(self)

    def _on_close_request(self, _win):
        self.home.stop_timers()
        self.mpris.stop()
        return False

    def _on_watch_updated(self, entry=None, push_remote=True):
        if push_remote and entry is not None:
            self.push_jellyfin_watch(entry)
            if entry.watched and entry.anilist_id and entry.episode_number:
                self.push_anilist_progress(
                    entry.anilist_id,
                    entry.episode_number,
                    total_episodes=entry.total_episodes,
                )
        page = self.navview.get_visible_page()
        if isinstance(page, EpisodePage):
            page.refresh_download_states()
        elif self.view_stack.get_visible_child_name() == "library":
            self.library.refresh()
        elif self.view_stack.get_visible_child_name() == "continue":
            self.continue_view.refresh()
        if self.home._loaded_once:
            self.home.refresh_continue_shelf()
        return False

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
        data_dir = Path(__file__).resolve().parent.parent / "data"
        icons_dir = data_dir / "icons"
        display = Gdk.Display.get_default()
        if display is not None and icons_dir.is_dir():
            Gtk.IconTheme.get_for_display(display).add_search_path(str(icons_dir))
        self._load_css(data_dir / "style.css")
        if load_config().backend == "animepahe":
            flaresolverr.start()

    def _load_css(self, css_path=None):
        provider = Gtk.CssProvider()
        if css_path is None:
            css_path = Path(__file__).resolve().parent.parent / "data" / "style.css"
        provider.load_from_path(str(css_path))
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
