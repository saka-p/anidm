"""Shared UI helpers, constants, and custom widgets."""

import math
import re
import shlex
import shutil
import subprocess
from difflib import SequenceMatcher
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import GdkPixbuf, Gio, Gtk

COVER_CACHE = Path.home() / ".cache" / "ani-dm" / "covers"
COVER_W, COVER_H = 140, 199
COVER_MARGIN = 6


def norm_title(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def title_similarity(a, b):
    return SequenceMatcher(None, norm_title(a), norm_title(b)).ratio()


def scale_crop(pixbuf, tw, th):
    sw, sh = pixbuf.get_width(), pixbuf.get_height()
    scale = max(tw / sw, th / sh)
    nw, nh = round(sw * scale), round(sh * scale)
    scaled = pixbuf.scale_simple(nw, nh, GdkPixbuf.InterpType.BILINEAR)
    cropped = GdkPixbuf.Pixbuf.new(
        scaled.get_colorspace(),
        scaled.get_has_alpha(),
        scaled.get_bits_per_sample(),
        tw,
        th,
    )
    scaled.copy_area((nw - tw) // 2, (nh - th) // 2, tw, th, cropped, 0, 0)
    return cropped


def format_timestamp(seconds):
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def score_css_class(score):
    if score is None:
        return "score-low"
    try:
        val = float(score)
    except (TypeError, ValueError):
        return "score-low"
    if val >= 80:
        return "score-high"
    if val >= 70:
        return "score-mid"
    return "score-low"


def format_media_type(fmt):
    return {
        "TV": "TV",
        "TV_SHORT": "Short",
        "MOVIE": "Movie",
        "OVA": "OVA",
        "ONA": "ONA",
        "SPECIAL": "Special",
    }.get((fmt or "").upper(), fmt or "")


def play_file(path, start_sec=0.0, player_mode="default", player_command=""):
    file_path = Path(path)
    if player_mode == "custom" and (player_command or "").strip():
        try:
            cmd = shlex.split(player_command.strip())
            if cmd:
                exe = Path(cmd[0]).name
                if start_sec and start_sec >= 5.0:
                    if exe == "mpv" and not any(a.startswith("--start=") for a in cmd[1:]):
                        cmd.append(f"--start={int(start_sec)}")
                    elif exe == "vlc" and not any(a.startswith("--start-time=") for a in cmd[1:]):
                        cmd.append(f"--start-time={int(start_sec)}")
                cmd.append(str(file_path))
                subprocess.Popen(cmd, start_new_session=True)
                return
        except Exception:
            pass

    if start_sec and start_sec >= 5.0:
        try:
            app = Gio.AppInfo.get_default_for_type("video/mp4", False)
            exe = Path(app.get_executable()).name if app and app.get_executable() else ""
            if exe == "mpv":
                subprocess.Popen(
                    ["mpv", f"--start={int(start_sec)}", str(file_path)],
                    start_new_session=True,
                )
                return
            if exe == "vlc":
                subprocess.Popen(
                    ["vlc", f"--start-time={int(start_sec)}", str(file_path)],
                    start_new_session=True,
                )
                return
        except Exception:
            pass
    Gio.AppInfo.launch_default_for_uri(file_path.as_uri(), None)


def build_stream_command(
    stream_info,
    player_mode="default",
    player_command="",
    start_sec=0.0,
    which_fn=shutil.which,
):
    """Build an argv list to stream an HLS/direct URL in mpv, vlc, or a custom player."""
    url = stream_info.get("url") or ""
    if not url:
        raise ValueError("stream_info is missing a stream url")

    referer = stream_info.get("referer") or ""
    origin = stream_info.get("origin") or ""
    sub_url = stream_info.get("sub_url") or ""
    title = stream_info.get("title") or ""
    is_hls = (stream_info.get("format") or "").lower() == "hls"

    if player_mode == "custom" and (player_command or "").strip():
        cmd = shlex.split(player_command.strip())
    else:
        exe = which_fn("mpv") or which_fn("vlc")
        if not exe:
            return None
        cmd = [exe]

    exe_name = Path(cmd[0]).name.lower()
    if "mpv" in exe_name:
        if title:
            cmd.append(f"--force-media-title={title}")
        if referer:
            cmd.append(f"--referrer={referer}")
        if origin:
            cmd.append(f"--http-header-fields=Origin: {origin}")
        if start_sec and start_sec >= 5.0 and not any(a.startswith("--start=") for a in cmd[1:]):
            cmd.append(f"--start={int(start_sec)}")
        if sub_url:
            cmd.append(f"--sub-file={sub_url}")
        elif is_hls:
            cmd.append("--demuxer-lavf-format=hls")
    elif "vlc" in exe_name:
        if title:
            cmd.append(f"--meta-title={title}")
        if referer:
            cmd.append(f"--http-referrer={referer}")
        if start_sec and start_sec >= 5.0 and not any(a.startswith("--start-time=") for a in cmd[1:]):
            cmd.append(f"--start-time={int(start_sec)}")
        if sub_url:
            cmd.append(f"--input-slave={sub_url}")

    cmd.append(url)
    return cmd


def stream_media(stream_info, player_mode="default", player_command="", start_sec=0.0):
    """Launch an external media player to stream stream_info."""
    cmd = build_stream_command(
        stream_info,
        player_mode=player_mode,
        player_command=player_command,
        start_sec=start_sec,
    )
    if cmd:
        subprocess.Popen(cmd, start_new_session=True)
        return
    Gio.AppInfo.launch_default_for_uri(stream_info["url"], None)


class ProgressRing(Gtk.DrawingArea):
    def __init__(self, size=40):
        super().__init__()
        self._fraction = 0.0
        self.set_content_width(size)
        self.set_content_height(size)
        self.set_draw_func(self._draw)

    def set_fraction(self, fraction):
        self._fraction = max(0.0, min(1.0, fraction))
        self.queue_draw()

    def _draw(self, _area, cr, width, height, *_):
        cx, cy = width / 2, height / 2
        radius = min(cx, cy) - 3
        cr.set_line_width(4)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_source_rgba(1, 1, 1, 0.2)
        cr.arc(cx, cy, radius, 0, 2 * math.pi)
        cr.stroke()
        if self._fraction > 0:
            cr.set_source_rgb(0.21, 0.52, 0.89)
            start = -math.pi / 2
            cr.arc(cx, cy, radius, start, start + 2 * math.pi * self._fraction)
            cr.stroke()
