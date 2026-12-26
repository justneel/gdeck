"""Place stock's controls on the Run screen (GTK layout only; behaviour in placestock.py). Like Move
job's, they take the place of the file card, overrides and Start / Hold / Abort meanwhile."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from .. import widgets as W  # noqa: E402

LIFTS = "The bit goes all the way up first, then over. Keep your hands clear."


class PlacePanel(Gtk.Box):
    def __init__(self, run, panel, popups, on_change):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.run, self.panel, self.popups, self.on_change = run, panel, popups, on_change
        self.place = run.place
        v = W.vbox(12)
        head = Gtk.Box(spacing=12)
        head.pack_start(W.label("Place stock", "title"), True, True, 0)
        self.stop_btns = []
        for i in range(3):
            b = W.button("Point %d" % (i + 1), lambda i=i: self._go(i), "seg",
                         help="Moves the bit to point %d, to check the stock there again. %s"
                         % (i + 1, LIFTS))
            self.stop_btns.append(b)
            head.pack_start(b, False, False, 0)
        v.pack_start(head, False, False, 0)
        self.text = W.label("", wrap=True)
        v.pack_start(self.text, False, False, 0)
        self.warn = W.label("", "danger", wrap=True)
        self.warn.set_no_show_all(True)
        v.pack_start(self.warn, False, False, 0)
        row = Gtk.Box(spacing=12)
        self.down = W.button("Z−", lambda: self._z(-1), "jog", "compact", help=(
            "Lowers the bit one step. Watch that nothing is under it."))
        self.halt = W.button("Stop", self._halt, "jog", "compact", "stop", help=(
            "Stops the movement now."))
        self.up = W.button("Z+", lambda: self._z(1), "jog", "compact",
                           help="Raises the bit one step.")
        for b in (self.down, self.halt, self.up):
            row.pack_start(b, True, True, 0)
        v.pack_start(row, False, False, 0)
        steps = Gtk.Box(spacing=10, homogeneous=True)
        self.steps = []
        for i in range(4):
            b = W.button("", lambda i=i: self._size(i), "seg", help="How far one tap on Z moves.")
            self.steps.append(b)
            steps.pack_start(b, True, True, 0)
        v.pack_start(steps, False, False, 0)
        self.pack_start(W.section(v), False, False, 0)
        row = Gtk.Box(spacing=14, homogeneous=True)
        self.cancel_btn = W.button("Cancel", self._cancel, "abort", "calm", help=(
            "Closes the guide. The bit stays where it is, and the work zero doesn't change."))
        self.next_btn = W.button("", self._next, "go", help=LIFTS)
        row.pack_start(self.cancel_btn, True, True, 0)
        row.pack_start(self.next_btn, True, True, 0)
        row.set_margin_bottom(8)
        self.pack_start(row, False, False, 0)

    # ------------------------------------------------------------ actions

    def _report(self, why):
        if why:
            self.popups.message("Place stock", why)
        self.on_change()

    def begin(self):
        pl = self.place
        ok, why = pl.can_begin()
        fences = pl.fences_here() if ok else {}
        if not fences:
            self._begin(None)
            return
        self.popups.choose(
            "Place stock", "The job's zero is at a saved one: %s. Is there a fence or stop there now? "
            "Then the stock rests on it, and the bit isn't sent to that edge." % pl.fence_text(fences),
            [("Yes, use it", lambda: self._begin(fences), "The bit only goes to the other edge."),
             ("No, use the bit", lambda: self._begin(None), "The bit is the stop at every edge.")])

    def _begin(self, fences):
        why = self.place.begin(fences)
        if not why and self.panel.distance_index >= 3:
            self.panel.set_distance(2)           # not the biggest step, left from jogging about
        self._report(why)

    def _go(self, i):
        self._report(self.place.go(i))

    def _next(self):
        i = self.place.next_stop()
        self._report(self.place.finish() if i is None else self.place.go(i))

    def _halt(self):
        self.place.stop()
        self.on_change()

    def _cancel(self):
        self.place.stop()
        self.place.end()
        self.on_change()

    def _z(self, sign):
        self._report(self.panel.step(dz=sign))

    def _size(self, i):
        self.panel.set_distance(i)
        self.refresh()

    # ------------------------------------------------------------ refresh

    def refresh(self):
        pl = self.place
        if not pl.active():
            return
        moving, why = pl.moving(), pl.why_not()
        busy = moving or (self.run.panel is not None and self.run.panel.jogging())
        there = pl.at_stop()
        for i, b in enumerate(self.stop_btns):
            W.set_class(b, "selected", i == pl.i and (moving or there))
            b.set_sensitive(not why and pl.i is not None)
            b.set_visible(i < len(pl.stops))
        text = pl.text()
        if self.text.get_text() != text:             # the same text would lay out again
            self.text.set_text(text)
        warn = "" if busy else why
        if self.warn.get_text() != warn:
            self.warn.set_text(warn)
        self.warn.set_visible(bool(warn))
        units = self.panel.units()
        for i, (b, d) in enumerate(zip(self.steps, self.panel._distances(units))):
            t = self.panel._fmt_dist(d, units) + ("" if units == "in" else " mm")
            if b.get_label() != t:
                b.set_label(t)
            W.set_class(b, "selected", i == self.panel.distance_index)
        jog = there and (not why or busy)
        self.down.set_sensitive(jog)
        self.up.set_sensitive(jog)
        self.halt.set_sensitive(busy)
        i = pl.next_stop()
        t = "Lift and finish" if i is None else "Go to point %d" % (i + 1)
        if self.next_btn.get_label() != t:
            self.next_btn.set_label(t)
        self.next_btn.set_sensitive(not why)
