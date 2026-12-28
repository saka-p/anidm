"""MPRIS2 session D-Bus monitor for tracking external video playback."""

import threading
import urllib.parse
from pathlib import Path

from .library import LIBRARY_DIR

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"
MPRIS_PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
DBUS_PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"


def file_uri_to_path(uri):
    """Convert a file:// URI to a local Path, or None for non-file URIs."""
    if not uri or not isinstance(uri, str):
        return None
    parsed = urllib.parse.urlparse(uri)
    if parsed.scheme != "file":
        return None
    if parsed.netloc and parsed.netloc not in ("localhost", ""):
        return None
    raw_path = urllib.parse.unquote(parsed.path)
    if not raw_path:
        return None
    return Path(raw_path)


def is_under_library(path, library_dir=LIBRARY_DIR):
    """Return True if path resides inside library_dir."""
    try:
        resolved = Path(path).resolve(strict=False)
        lib = Path(library_dir).resolve(strict=False)
        resolved.relative_to(lib)
        return True
    except (ValueError, OSError):
        return False


def extract_mpris_media(metadata):
    """Extract (uri, duration_sec) from an MPRIS Metadata dict."""
    if not isinstance(metadata, dict):
        return None, 0.0
    uri = metadata.get("xesam:url")
    length_us = metadata.get("mpris:length") or 0
    try:
        duration_sec = max(0.0, float(length_us) / 1_000_000.0)
    except (TypeError, ValueError):
        duration_sec = 0.0
    return (uri if isinstance(uri, str) else None), duration_sec


def parse_player_props(props, library_dir=LIBRARY_DIR):
    """Parse MPRIS Player properties into (path, pos_sec, dur_sec) or None."""
    if not isinstance(props, dict):
        return None
    status = props.get("PlaybackStatus")
    if status not in ("Playing", "Paused"):
        return None
    uri, duration_sec = extract_mpris_media(props.get("Metadata"))
    path = file_uri_to_path(uri)
    if path is None or not is_under_library(path, library_dir):
        return None
    pos_us = props.get("Position") or 0
    try:
        pos_sec = max(0.0, float(pos_us) / 1_000_000.0)
    except (TypeError, ValueError):
        pos_sec = 0.0
    return path, pos_sec, duration_sec


class MprisMonitor:
    """Polls session D-Bus MPRIS2 players in a background thread."""

    def __init__(self, watch_store, library_dir=LIBRARY_DIR, on_update=None, poll_interval=5.0):
        self.watch_store = watch_store
        self.library_dir = Path(library_dir)
        self.on_update = on_update
        self.poll_interval = poll_interval
        self._stop = threading.Event()
        self._thread = None
        self._last_pos = {}

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        try:
            from gi.repository import Gio, GLib
        except Exception:
            return

        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception:
            return

        while not self._stop.is_set():
            try:
                self._poll_once(bus, Gio, GLib)
            except Exception:
                pass
            self._stop.wait(self.poll_interval)

    def _poll_once(self, bus, Gio, GLib):
        res = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "ListNames",
            None,
            GLib.VariantType.new("(as)"),
            Gio.DBusCallFlags.NONE,
            1500,
            None,
        )
        names = [n for n in res.unpack()[0] if n.startswith(MPRIS_PREFIX)]
        for name in names:
            try:
                props_var = bus.call_sync(
                    name,
                    MPRIS_OBJECT_PATH,
                    DBUS_PROPERTIES_IFACE,
                    "GetAll",
                    GLib.Variant("(s)", (MPRIS_PLAYER_IFACE,)),
                    GLib.VariantType.new("(a{sv})"),
                    Gio.DBusCallFlags.NONE,
                    1500,
                    None,
                )
            except Exception:
                continue

            props = props_var.unpack()[0]
            parsed = parse_player_props(props, self.library_dir)
            if parsed is None:
                continue
            path, pos_sec, dur_sec = parsed
            key = str(path.resolve(strict=False))
            prev = self._last_pos.get(key)
            if prev is not None and abs(pos_sec - prev) < 1.0:
                continue
            self._last_pos[key] = pos_sec
            entry = self.watch_store.update_progress(path, pos_sec, dur_sec)
            if self.on_update:
                self.on_update(entry)
