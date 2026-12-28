"""Shared UI helpers, constants, and custom widgets."""

import math
import re
from difflib import SequenceMatcher
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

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


def play_file(path):
    Gio.AppInfo.launch_default_for_uri(Path(path).as_uri(), None)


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
