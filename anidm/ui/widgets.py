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
MPV_SKIP_SCRIPT = (
    Path(__file__).resolve().parent.parent / "data" / "mpv" / "anidm_skip.lua"
)


def _mpv_skip_args(skip_mode="prompt", skip_intro=None, skip_outro=None):
    """Build mpv CLI args loading the bundled intro/outro skipper Lua script."""
    if skip_mode == "off" or not MPV_SKIP_SCRIPT.is_file():
        return []
    parts = [f"anidm_skip-mode={skip_mode}"]
    if skip_intro and len(skip_intro) == 2:
        s, e = float(skip_intro[0]), float(skip_intro[1])
        if e > s + 5.0:
            parts.append(f"anidm_skip-intro={s:.2f}-{e:.2f}")
    if skip_outro and len(skip_outro) == 2:
        s, e = float(skip_outro[0]), float(skip_outro[1])
        if e > s + 5.0:
            parts.append(f"anidm_skip-outro={s:.2f}-{e:.2f}")
    return [
        f"--script={MPV_SKIP_SCRIPT}",
        f"--script-opts-append={','.join(parts)}",
    ]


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


def play_file(
    path,
    start_sec=0.0,
    player_mode="default",
    player_command="",
    skip_mode="prompt",
    skip_intro=None,
    skip_outro=None,
):
    file_path = Path(path)
    skip_args = _mpv_skip_args(
        skip_mode=skip_mode, skip_intro=skip_intro, skip_outro=skip_outro
    )
    if player_mode == "custom" and (player_command or "").strip():
        try:
            cmd = shlex.split(player_command.strip())
            if cmd:
                exe = Path(cmd[0]).name.lower()
                if "mpv" in exe:
                    if start_sec and start_sec >= 5.0 and not any(a.startswith("--start=") for a in cmd[1:]):
                        cmd.append(f"--start={int(start_sec)}")
                    cmd.extend(skip_args)
                elif "vlc" in exe and start_sec and start_sec >= 5.0:
                    if not any(a.startswith("--start-time=") for a in cmd[1:]):
                        cmd.append(f"--start-time={int(start_sec)}")
                cmd.append(str(file_path))
                subprocess.Popen(cmd, start_new_session=True)
                return
        except Exception:
            pass

    try:
        app = Gio.AppInfo.get_default_for_type("video/mp4", False)
        exe = Path(app.get_executable()).name.lower() if app and app.get_executable() else ""
        if exe == "mpv" and (skip_args or (start_sec and start_sec >= 5.0)):
            cmd = ["mpv"]
            if start_sec and start_sec >= 5.0:
                cmd.append(f"--start={int(start_sec)}")
            cmd.extend(skip_args)
            cmd.append(str(file_path))
            subprocess.Popen(cmd, start_new_session=True)
            return
        if exe == "vlc" and start_sec and start_sec >= 5.0:
            subprocess.Popen(
                ["vlc", f"--start-time={int(start_sec)}", str(file_path)],
                start_new_session=True,
            )
            return
    except Exception:
        pass
    if skip_args and shutil.which("mpv"):
        cmd = [shutil.which("mpv")]
        if start_sec and start_sec >= 5.0:
            cmd.append(f"--start={int(start_sec)}")
        cmd.extend(skip_args)
        cmd.append(str(file_path))
        subprocess.Popen(cmd, start_new_session=True)
        return
    Gio.AppInfo.launch_default_for_uri(file_path.as_uri(), None)


def build_stream_command(
    stream_info,
    player_mode="default",
    player_command="",
    start_sec=0.0,
    skip_mode="prompt",
    skip_intro=None,
    skip_outro=None,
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
        cmd.extend(
            _mpv_skip_args(
                skip_mode=skip_mode, skip_intro=skip_intro, skip_outro=skip_outro
            )
        )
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


def stream_media(
    stream_info,
    player_mode="default",
    player_command="",
    start_sec=0.0,
    skip_mode="prompt",
    skip_intro=None,
    skip_outro=None,
):
    """Launch an external media player to stream stream_info."""
    cmd = build_stream_command(
        stream_info,
        player_mode=player_mode,
        player_command=player_command,
        start_sec=start_sec,
        skip_mode=skip_mode,
        skip_intro=skip_intro,
        skip_outro=skip_outro,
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
