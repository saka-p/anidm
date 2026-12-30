"""Native GNOME Download Queue Popover with per-item cancel, retry, and live progress."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Gtk, Pango

from ..downloads import Status


class QueuePopover(Gtk.Popover):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.set_autohide(True)
        self.set_size_request(380, -1)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_margin_top(12)
        root.set_margin_bottom(12)
        root.set_margin_start(12)
        root.set_margin_end(12)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        title_box.set_hexpand(True)

        title = Gtk.Label(label="Downloads", xalign=0)
        title.add_css_class("heading")
        self.summary_lbl = Gtk.Label(label="No active downloads", xalign=0)
        self.summary_lbl.add_css_class("dim-label")
        self.summary_lbl.add_css_class("caption")
        title_box.append(title)
        title_box.append(self.summary_lbl)

        self.pause_btn = Gtk.Button(icon_name="media-playback-pause-symbolic")
        self.pause_btn.add_css_class("flat")
        self.pause_btn.add_css_class("circular")
        self.pause_btn.set_valign(Gtk.Align.CENTER)
        self.pause_btn.set_tooltip_text("Pause downloads")
        self.pause_btn.connect("clicked", self._on_pause_toggle)

        self.stop_btn = Gtk.Button(icon_name="media-playback-stop-symbolic")
        self.stop_btn.add_css_class("flat")
        self.stop_btn.add_css_class("circular")
        self.stop_btn.set_valign(Gtk.Align.CENTER)
        self.stop_btn.set_tooltip_text("Stop all downloads")
        self.stop_btn.connect("clicked", self._on_stop_all)

        self.clear_btn = Gtk.Button(icon_name="edit-clear-all-symbolic")
        self.clear_btn.add_css_class("flat")
        self.clear_btn.add_css_class("circular")
        self.clear_btn.set_valign(Gtk.Align.CENTER)
        self.clear_btn.set_tooltip_text("Clear finished and failed items")
        self.clear_btn.connect("clicked", self._on_clear_finished)

        header.append(title_box)
        header.append(self.pause_btn)
        header.append(self.stop_btn)
        header.append(self.clear_btn)
        root.append(header)

        sep = Gtk.Separator()
        root.append(sep)

        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(400)
        scroller.set_child(self.list_box)
        root.append(scroller)

        self.set_child(root)
        self.connect("show", lambda *_: self.refresh())

    def _clear_list(self):
        child = self.list_box.get_first_child()
        while child is not None:
            self.list_box.remove(child)
            child = self.list_box.get_first_child()

    def _on_pause_toggle(self, _btn):
        if self.window.manager.is_paused():
            self.window.manager.resume()
        else:
            self.window.manager.pause()
        self.refresh()

    def _on_stop_all(self, _btn):
        self.window.manager.stop()
        self.refresh()

    def _on_clear_finished(self, _btn):
        self.window.manager.clear_finished()
        self.refresh()

    def refresh(self):
        jobs = self.window.manager.snapshot()
        paused = self.window.manager.is_paused()

        active = [j for j in jobs if j.status == Status.DOWNLOADING]
        queued = [j for j in jobs if j.status == Status.QUEUED]
        failed = [j for j in jobs if j.status == Status.ERROR]
        done = [j for j in jobs if j.status == Status.DONE]

        has_pending = bool(active or queued)
        self.pause_btn.set_visible(has_pending)
        self.stop_btn.set_visible(has_pending)
        self.clear_btn.set_visible(bool(failed or done))

        if paused:
            self.pause_btn.set_icon_name("media-playback-start-symbolic")
            self.pause_btn.set_tooltip_text("Resume downloads")
        else:
            self.pause_btn.set_icon_name("media-playback-pause-symbolic")
            self.pause_btn.set_tooltip_text("Pause downloads")

        bits = []
        if paused and has_pending:
            bits.append("Paused")
        elif active:
            bits.append("1 downloading")
        if queued:
            bits.append(f"{len(queued)} queued")
        if failed:
            bits.append(f"{len(failed)} failed")
        if done:
            bits.append(f"{len(done)} done")
        self.summary_lbl.set_label(" · ".join(bits) if bits else "Queue is empty")

        self._clear_list()
        if not jobs:
            empty = Gtk.Label(label="No downloads in the queue.")
            empty.add_css_class("dim-label")
            empty.set_margin_top(16)
            empty.set_margin_bottom(16)
            self.list_box.append(empty)
            return

        for job in active:
            self.list_box.append(self._make_active_row(job, paused))

        if queued:
            self.list_box.append(self._make_section_label(f"Up Next ({len(queued)})"))
            for job in queued:
                self.list_box.append(self._make_queued_row(job))

        if failed:
            self.list_box.append(self._make_section_label(f"Failed ({len(failed)})"))
            for job in failed:
                self.list_box.append(self._make_failed_row(job))

        if done:
            self.list_box.append(self._make_section_label(f"Completed ({len(done)})"))
            for job in reversed(done[-8:]):
                self.list_box.append(self._make_done_row(job))

    def _make_section_label(self, text):
        lbl = Gtk.Label(label=text, xalign=0)
        lbl.add_css_class("caption")
        lbl.add_css_class("dim-label")
        lbl.set_margin_top(4)
        return lbl

    def _make_active_row(self, job, paused):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class("queue-active-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = Gtk.Label(
            label=f"{job.anime.title} · Ep {job.episode.number}",
            xalign=0,
        )
        title.add_css_class("heading")
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_hexpand(True)

        cancel_btn = Gtk.Button(icon_name="window-close-symbolic")
        cancel_btn.add_css_class("flat")
        cancel_btn.add_css_class("circular")
        cancel_btn.set_tooltip_text("Cancel this download")
        cancel_btn.connect("clicked", lambda _b, jid=job.id: self._cancel_job(jid))

        top.append(title)
        top.append(cancel_btn)

        bar = Gtk.ProgressBar()
        bar.set_fraction(max(0.0, min(1.0, (job.percent or 0.0) / 100.0)))

        stat_bits = []
        if paused:
            stat_bits.append("Paused")
        else:
            stat_bits.append(f"{job.percent:.0f}%")
            if job.speed:
                stat_bits.append(job.speed)
            if job.eta:
                stat_bits.append(f"ETA {job.eta}")
        stats = Gtk.Label(label=" · ".join(stat_bits), xalign=0)
        stats.add_css_class("dim-label")
        stats.add_css_class("caption")

        box.append(top)
        box.append(bar)
        box.append(stats)
        return box

    def _make_queued_row(self, job):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.add_css_class("queue-row")

        lbl = Gtk.Label(
            label=f"{job.anime.title} · Ep {job.episode.number}",
            xalign=0,
        )
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        lbl.set_hexpand(True)

        tag = Gtk.Label(label="Queued")
        tag.add_css_class("dim-label")
        tag.add_css_class("caption")

        cancel_btn = Gtk.Button(icon_name="window-close-symbolic")
        cancel_btn.add_css_class("flat")
        cancel_btn.add_css_class("circular")
        cancel_btn.set_tooltip_text("Remove from queue")
        cancel_btn.connect("clicked", lambda _b, jid=job.id: self._cancel_job(jid))

        row.append(lbl)
        row.append(tag)
        row.append(cancel_btn)
        return row

    def _make_failed_row(self, job):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.add_css_class("queue-row")

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_hexpand(True)

        title = Gtk.Label(
            label=f"{job.anime.title} · Ep {job.episode.number}",
            xalign=0,
        )
        title.set_ellipsize(Pango.EllipsizeMode.END)

        lines = [line.strip() for line in (job.error or "").splitlines() if line.strip()]
        reason = lines[-1] if lines else "Download failed"
        err_lbl = Gtk.Label(label=reason, xalign=0)
        err_lbl.add_css_class("error")
        err_lbl.add_css_class("caption")
        err_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        text_box.append(title)
        text_box.append(err_lbl)

        retry_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        retry_btn.add_css_class("flat")
        retry_btn.add_css_class("circular")
        retry_btn.set_valign(Gtk.Align.CENTER)
        retry_btn.set_tooltip_text("Retry download")
        retry_btn.connect("clicked", lambda _b, jid=job.id: self._retry_job(jid))

        row.append(text_box)
        row.append(retry_btn)
        return row

    def _make_done_row(self, job):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.add_css_class("queue-row")

        icon = Gtk.Image(icon_name="object-select-symbolic")
        icon.add_css_class("success")

        lbl = Gtk.Label(
            label=f"{job.anime.title} · Ep {job.episode.number}",
            xalign=0,
        )
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        lbl.set_hexpand(True)

        row.append(icon)
        row.append(lbl)
        return row

    def _cancel_job(self, job_id):
        self.window.manager.cancel(job_id)
        self.refresh()

    def _retry_job(self, job_id):
        self.window.manager.retry(job_id)
        self.refresh()
