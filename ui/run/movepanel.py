"""Move job's controls on the Run screen (GTK layout only; behaviour in movejob.py). They take the
place of the file card, overrides and Start / Hold / Abort while the job is being moved."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from .. import widgets as W  # noqa: E402

MM_PER_IN = 25.4


class MovePanel(Gtk.Box):
    def __init__(self, run, panel, popups, on_change, on_stock):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.run, self.panel, self.popups, self.on_change = run, panel, popups, on_change
        self.move = run.move
        self.size = 1                                # which of the four step sizes
        v = W.vbox(12)
        head = Gtk.Box(spacing=12)
        head.pack_start(W.label("Move job", "title"), True, True, 0)
        self.steps = []
        for i in range(4):
            b = W.button("", lambda i=i: self._pick(i), "seg", help=(
                "How far one tap on − or + moves the job. The same distances as the Machine "
                "screen's step jogs."))
            self.steps.append(b)
            head.pack_start(b, False, False, 0)
        v.pack_start(head, False, False, 0)
        self.values, self.nudges = [], {"X": [], "Y": []}
        axes = Gtk.Box(spacing=28, homogeneous=True)
        for i, a in enumerate("XY"):
            row = Gtk.Box(spacing=10)
            row.pack_start(W.label(a, "axis"), False, False, 0)
            minus = W.button("−", lambda i=i: self._step(i, -1), "key",
                             help="Moves the job one step towards −%s." % a)
            row.pack_start(minus, False, False, 0)
            val = W.button("", lambda i=i: self._type(i), "setval", "cellval", help=(
                "How far the job is from where it was along %s. Tap to type it." % a))
            self.values.append(val)
            row.pack_start(val, True, True, 0)
            plus = W.button("+", lambda i=i: self._step(i, 1), "key",
                            help="Moves the job one step towards +%s." % a)
            row.pack_start(plus, False, False, 0)
            self.nudges[a] = [minus, val, plus]
            axes.pack_start(row, True, True, 0)
        v.pack_start(axes, False, False, 0)
        place = Gtk.Box(spacing=12)
        self.where = W.label("", "hint", wrap=True)
        place.pack_start(self.where, True, True, 0)
        self.zeros_btn = W.button("Saved zeros", self._zeros, "seg", help=(
            "Puts the job's X or Y zero at one you saved on the Machine screen, such as a fence, and "
            "keeps it there while you slide the job along it."))
        place.pack_end(self.zeros_btn, False, False, 0)
        v.pack_start(place, False, False, 0)
        holes = Gtk.Box(spacing=12)
        self.holes = W.label("", "small", wrap=True)
        holes.pack_start(self.holes, True, True, 0)
        self.stock_btn = W.button("Stock…", on_stock, "seg", help=(
            "Enter the size of your piece of material and where the job's zero is on it."))
        self.stock_btn.set_no_show_all(True)
        holes.pack_end(self.stock_btn, False, False, 0)
        v.pack_start(holes, False, False, 0)
        self.warn = W.label("", "danger", wrap=True)
        self.warn.set_no_show_all(True)
        v.pack_start(self.warn, False, False, 0)
        self.pack_start(W.section(v), False, False, 0)
        row = Gtk.Box(spacing=14, homogeneous=True)
        self.cancel_btn = W.button("Cancel", self._cancel, "abort", "calm", help=(
            "Puts the job and the screws you marked back as they were. The work zero stays."))
        self.use_btn = W.button("Use this position", self._use, "go", help=(
            "Sets X0 Y0 to where the job is now. The machine doesn't move, and Z zero stays."))
        row.pack_start(self.cancel_btn, True, True, 0)
        row.pack_start(self.use_btn, True, True, 0)
        self.pack_start(row, False, False, 0)
        note = W.label("Sets X0 Y0 here. The machine doesn't move.", "hint", xalign=0.5)
        note.set_margin_bottom(8)
        self.pack_start(note, False, False, 0)

    # ------------------------------------------------------------ actions

    def _k(self):
        return MM_PER_IN if self.panel.units() == "in" else 1.0

    def _pick(self, i):
        self.size = i
        self.refresh()

    def _step(self, axis, sign):
        units = self.panel.units()
        d = self.panel._distances(units)[self.size] * self._k() * sign
        self.move.step(*((d, 0.0) if axis == 0 else (0.0, d)))
        self.on_change()

    def _type(self, axis):
        k, unit, a = self._k(), "in" if self._k() != 1.0 else "mm", "XY"[axis]

        def got(v):
            self.move.set_moved(**{a.lower(): v * k})
            self.on_change()
        self.popups.number("Move job along %s" % a, "How far from where it was, in %s. Minus moves "
                           "it towards −%s." % (unit, a), got,
                           initial="%g" % round(self.move.moved()[axis] / k, 4))

    def _zeros(self):
        mv, zeros = self.move, self.run.zeros
        entries = zeros.all() if zeros is not None else []
        if not entries:
            self.popups.message("Saved zeros", "None yet. Save one on the Machine screen: probe or zero "
                                "X or Y at the fence, then Saved zeros → Save current zero.")
            return

        def then(fn, *args):
            return lambda: (fn(*args), self.on_change())
        opts = [("Release %s (%s)" % (a, n), then(mv.release, a), "Lets %s move again." % a)
                for a, n in sorted(mv.held.items())]
        opts += [("%s · %s" % (n, " and ".join(pos)), then(mv.hold, n, pos),
                  "Zero at machine %s." % zeros.text(pos)) for n, pos in entries]
        self.popups.choose("Saved zeros", "Put the job's zero at a saved one. It stays there while you "
                           "slide the job the other way.", opts)

    def _cancel(self):
        self.move.cancel()
        self.on_change()

    def _use(self):
        why = self.move.save()
        if why:
            self.popups.message("Can't set the zero", why)
        self.on_change()

    # ------------------------------------------------------------ refresh

    @staticmethod
    def _text(lbl, text):
        if lbl.get_text() != text:                   # setting the same text still lays out again
            lbl.set_text(text)

    def refresh(self):
        mv = self.move
        if not mv.active():
            return
        units, k = self.panel.units(), self._k()
        d = 3 if units == "in" else 2
        for i, (b, dist) in enumerate(zip(self.steps, self.panel._distances(units))):
            text = self.panel._fmt_dist(dist, units)
            if b.get_label() != text:
                b.set_label(text)
            W.set_class(b, "selected", i == self.size)
        for b, v in zip(self.values, mv.moved()):
            text = "%+.*f %s" % (d, v / k + 0.0, units)
            if b.get_label() != text:
                b.set_label(text)
        held = " ".join("%s stays at %s." % (a, n) for a, n in sorted(mv.held.items()))
        self._text(self.where, "%s Zero will be at machine X%.*f Y%.*f %s."
                   % (held or "Drag the job, or use − and +.", d, mv.pos[0] / k, d, mv.pos[1] / k, units))
        for a, buttons in self.nudges.items():
            for b in buttons:
                b.set_sensitive(a not in mv.held)
        self.zeros_btn.set_sensitive(not mv.saving())
        ids, why = mv.usable()
        has_holes = self.run.bedholes.map() is not None
        if not has_holes:
            text = "No bed holes loaded (Setup → Preferences → Bed holes)."
        elif mv.dragging:
            text = "Lift your finger to check the holes."
        elif why:
            text = why
        else:
            text = ("%d usable hole%s (green). Tap a hole to mark a screw in it."
                    % (len(ids), "" if len(ids) == 1 else "s"))
        self._text(self.holes, text)
        self.stock_btn.set_visible(self.run.stock() is None)
        warn = "" if mv.dragging else "\n\n".join(
            t for t in (self.run.travel_problem(), self.run.screw_problem()) if t)
        self._text(self.warn, warn)
        self.warn.set_visible(bool(warn))
        self.use_btn.set_sensitive(not mv.saving())
        self.cancel_btn.set_sensitive(not mv.saving())
