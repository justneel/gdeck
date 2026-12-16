"""The Probe screen: GTK layout; behaviour is logic.py (ProbePanel).

Top: what to probe (a drop-down: X, Y and Z / X only / Y only; then Z only, hole center), with what
(probe block / the workpiece), which corner or edge (a top-view picture you tap; for a hole, a
picture of the touches), the hole diameter, and one line with the tool diameter and the live probe
test. Middle: the Start button and progress. Bottom: the shared jog pad to put the bit in place.
Start opens a confirmation with a 3D animation of the route (ui/probe/anim.py).
"""
import math

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from comm.routines.probing import CORNERS  # noqa: E402

from .. import widgets as W  # noqa: E402
from ..jogpad import JogPad  # noqa: E402
from ..topbar import TopBar  # noqa: E402
from ..tooling import fmt_dia, fmt_tool_dia  # noqa: E402
from .anim import ProbeAnim  # noqa: E402
from .logic import AXIS_MODES, MODES, SOURCES  # noqa: E402


SOURCE_HELP = {
    "block": "Probe using the touch plate / probe block placed on the corner.",
    "workpiece": "Probe directly on a conductive workpiece (metal), with the ground clip on it. "
                 "No block needed.",
}
MODE_HELP = {
    "Z": "Probe the top only: sets Z zero.",
    "HOLE": "Finds the centre of a hole in a conductive workpiece and sets X0 Y0 there.",
}
AXIS_MODE_HELP = {
    "XYZ": "Probe a corner: finds X, Y and Z and sets the work zero there.",
    "X": "Probe an X face only: sets X zero.",
    "Y": "Probe a Y face only: sets Y zero.",
}

class CornerPicker(Gtk.DrawingArea):
    """Top view of the workpiece; tap near a corner to pick it. Draws the block (or the bit's
    touch points on the workpiece) at the chosen corner."""

    def __init__(self, probe, on_change):
        super().__init__()
        self.probe, self.on_change = probe, on_change
        self.set_size_request(-1, 300)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.TOUCH_MASK)
        self.connect("draw", self._draw)
        self.connect("button-press-event", self._press)

    def _geom(self):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        pw, ph = min(w * 0.62, 640), h * 0.66
        x0, y0 = (w - pw) / 2, (h - ph) / 2 + 6
        return x0, y0, pw, ph

    def _corner_xy(self, c):
        x0, y0, pw, ph = self._geom()
        ix, iy, _ = CORNERS[c]
        return (x0 if ix > 0 else x0 + pw), (y0 + ph if iy > 0 else y0)

    def _edge_xy(self, c):
        """Middle of the edge a one-axis mode probes for corner c (its X half for X only, its Y
        half for Y only)."""
        x0, y0, pw, ph = self._geom()
        ix, iy, _ = CORNERS[c]
        if self.probe.mode == "X":
            return (x0 if ix > 0 else x0 + pw), y0 + ph / 2
        return x0 + pw / 2, (y0 + ph if iy > 0 else y0)

    def _spots(self):
        """{corner: (x, y)} of what can be tapped now: corners, or the two edges."""
        if self.probe.mode in ("X", "Y"):
            return {c: self._edge_xy(c) for c in CORNERS}
        return {c: self._corner_xy(c) for c in CORNERS}

    def _press(self, _w, ev):
        if self.probe.mode in ("HOLE", "Z"):
            return
        if self.probe.mode in ("X", "Y"):
            x0, y0, pw, ph = self._geom()
            if self.probe.mode == "X":
                self.probe.set_side(0, +1 if ev.x < x0 + pw / 2 else -1)
            else:
                self.probe.set_side(1, +1 if ev.y > y0 + ph / 2 else -1)
            self.on_change()
            self.queue_draw()
            return
        best = min(CORNERS, key=lambda c: math.dist(self._corner_xy(c), (ev.x, ev.y)))
        self.probe.set_corner(best)
        self.on_change()
        self.queue_draw()

    def _draw(self, _w, cr):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        cr.set_source_rgb(0.05, 0.06, 0.07)
        cr.paint()
        if self.probe.mode == "HOLE":
            self._draw_hole(cr, w, h)
            return
        x0, y0, pw, ph = self._geom()
        metal = self.probe.source == "workpiece"     # probing on it: it conducts, so metal
        cr.set_source_rgb(*((0.55, 0.58, 0.62) if metal else (0.42, 0.33, 0.22)))
        cr.rectangle(x0, y0, pw, ph)
        cr.fill()
        cr.set_source_rgb(*((0.72, 0.75, 0.79) if metal else (0.62, 0.5, 0.33)))
        cr.set_line_width(3)
        cr.rectangle(x0, y0, pw, ph)
        cr.stroke()
        cr.select_font_face("Sans", 0, 0)
        cr.set_font_size(22)
        for text, (tx, ty) in (("Back", (x0 + pw / 2, y0 - 12)), ("Front", (x0 + pw / 2, y0 + ph + 30))):
            ext = cr.text_extents(text)
            cr.set_source_rgb(0.6, 0.65, 0.7)
            cr.move_to(tx - ext.width / 2, ty)
            cr.show_text(text)
        sel = self.probe.corner
        one = self.probe.mode in ("X", "Y")
        seen = set()
        for c, (cx, cy) in ({} if self.probe.mode == "Z" else self._spots()).items():
            if (round(cx), round(cy)) in seen:
                continue
            seen.add((round(cx), round(cy)))
            on = (cx, cy) == self._spots()[sel]
            cr.set_source_rgb(*((0.43, 0.84, 0.54) if on else (0.36, 0.42, 0.47)))
            cr.arc(cx, cy, 26 if on else 18, 0, 2 * math.pi)
            cr.fill()
        ix, iy, _ = CORNERS[sel]
        if self.probe.mode == "Z":
            pass
        elif one:
            ex, ey = self._edge_xy(sel)
            bw = min(pw, ph) * 0.32
            if self.probe.source == "block":
                # the block flush with the edge, the bit beside it on the workpiece side
                if self.probe.mode == "X":
                    bx, by = (ex if ix > 0 else ex - bw), ey - bw / 2
                    tx, ty = bx + (bw + 28 if ix > 0 else -28), ey
                else:
                    bx, by = ex - bw / 2, (ey - bw if iy > 0 else ey)
                    tx, ty = ex, by + (-28 if iy > 0 else bw + 28)
                cr.set_source_rgba(0.75, 0.78, 0.8, 0.95)
                cr.rectangle(bx, by, bw, bw)
                cr.fill()
            elif self.probe.mode == "X":
                tx, ty = ex - ix * 40, ey                # beside the edge, outside the workpiece
            else:
                tx, ty = ex, ey + iy * 40
            cr.set_source_rgb(1.0, 0.6, 0.15)            # the bit
            cr.arc(tx, ty, 12, 0, 2 * math.pi)
            cr.fill()
        else:
            cx, cy = self._corner_xy(sel)
            if self.probe.source == "block":
                # the block sits on the corner, lips over the two edges
                bw = min(pw, ph) * 0.32
                bx = cx if ix > 0 else cx - bw
                by = cy - bw if iy > 0 else cy
                cr.set_source_rgba(0.75, 0.78, 0.8, 0.95)
                cr.rectangle(bx, by, bw, bw)
                cr.fill()
                tx, ty = bx + bw / 2 + ix * bw * 0.15, by + bw / 2 - iy * bw * 0.15
            else:
                tx, ty = cx + ix * 40, cy - iy * 40
            cr.set_source_rgb(1.0, 0.6, 0.15)            # the bit
            cr.arc(tx, ty, 12, 0, 2 * math.pi)
            cr.fill()
        cr.set_source_rgb(0.9, 0.92, 0.94)
        cr.set_font_size(24)
        cr.move_to(16, 30)
        cr.show_text(self.probe.zero_text())

    def _draw_hole(self, cr, w, h):
        """Top view: a metal plate with a hole, the bit inside, arrows to the four touches."""
        x0, y0, pw, ph = self._geom()
        cr.set_source_rgb(0.55, 0.58, 0.62)          # the workpiece (metal: it must conduct)
        cr.rectangle(x0, y0, pw, ph)
        cr.fill()
        cx, cy, r = x0 + pw / 2, y0 + ph / 2, ph * 0.38
        cr.set_source_rgb(0.05, 0.06, 0.07)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.fill()
        bx, by = cx - r * 0.18, cy + r * 0.12        # the bit, a little off center
        cr.set_source_rgb(0.43, 0.84, 0.54)
        cr.set_line_width(3)
        for (ex, ey) in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if ex:
                tx = cx + ex * math.sqrt(max(r * r - (by - cy) ** 2, 0)) - ex * 16
                tip = (tx, by)
            else:
                ty = cy + ey * math.sqrt(max(r * r - (bx - cx) ** 2, 0)) - ey * 16
                tip = (bx, ty)
            cr.move_to(bx, by)
            cr.line_to(*tip)
            cr.stroke()
            cr.arc(tip[0], tip[1], 5, 0, 2 * math.pi)
            cr.fill()
        cr.set_source_rgb(1.0, 0.6, 0.15)            # the bit
        cr.arc(bx, by, 12, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(0.9, 0.92, 0.94)           # the center it finds
        cr.set_line_width(2)
        for dx, dy in ((1, 0), (0, 1)):
            cr.move_to(cx - dx * 14, cy - dy * 14)
            cr.line_to(cx + dx * 14, cy + dy * 14)
        cr.stroke()
        cr.select_font_face("Sans", 0, 0)
        cr.set_font_size(24)
        cr.move_to(16, 30)
        cr.show_text(self.probe.zero_text())


class ProbeScreen(Gtk.Box):
    def __init__(self, probe, panel, popups, tool_text=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        W.style(self, "screen")
        self.probe, self.panel, self.popups = probe, panel, popups
        self.tool_text = tool_text or (lambda: "")
        self.topbar = TopBar("Probe")
        self.pack_start(self.topbar, False, False, 0)
        body = W.margins(W.vbox(12))
        self.pack_start(body, True, True, 0)

        setup = W.vbox(10)
        self.mode_btns = self._modes(setup)
        self.src_btns = self._seg(setup, SOURCES, probe.set_source)
        self.src_row = next(iter(self.src_btns.values())).get_parent()
        # Show the buttons first: show_all() does nothing on a no_show_all widget, which left them
        # invisible (owner couldn't find "On the workpiece", 2026-11-24).
        self.src_row.show_all()
        self.src_row.set_no_show_all(True)        # hidden for a hole: always the workpiece
        self.picker = CornerPicker(probe, self.refresh)
        setup.pack_start(self.picker, False, False, 0)
        self.desc = W.label("", "small", wrap=True)
        self.desc.set_max_width_chars(60)
        setup.pack_start(self.desc, False, False, 0)
        self.hole_row = Gtk.Box(spacing=12)
        self.hole = W.label("", "small")
        self.hole.set_hexpand(True)
        self.hole_row.pack_start(self.hole, True, True, 0)
        self.hole_row.pack_end(W.button("Hole diameter…", self._hole_diameter, "seg", help=(
            "Roughly how big the hole is, so the search moves far enough.")),
                               False, False, 0)
        self.hole_row.show_all()
        self.hole_row.set_no_show_all(True)       # only for a hole
        setup.pack_start(self.hole_row, False, False, 0)
        self.shift = W.label("", "ok-text")       # after a run: how far each axis moved
        self.shift.set_no_show_all(True)
        setup.pack_start(self.shift, False, False, 0)
        row = Gtk.Box(spacing=12)                 # tool diameter (highlighted) ... probe test
        self.dia = W.label("", "dia-hl")
        row.pack_start(self.dia, False, False, 0)
        self.dia_btn = W.button("Change", self._diameter, "seg", help=(
            "Set the bit's diameter for this probe (X/Y probing needs it)."))
        self.dia_btn.set_no_show_all(True)        # only when probing doesn't use the tool's
        row.pack_start(self.dia_btn, False, False, 0)
        self.touch = W.label("", "pill")
        row.pack_end(self.touch, False, False, 0)
        row.pack_end(W.label("Probe test", "small"), False, False, 0)
        setup.pack_start(row, False, False, 0)
        body.pack_start(W.section(setup), False, False, 0)

        run = Gtk.Box(spacing=14, homogeneous=True)
        self.start_btn = W.button("Probe", self._start, "go", help=(
            "Runs the probe sequence shown above. The machine moves slowly until the bit touches. "
            "Probe clip on the bit first."))
        self.stop_btn = W.button("Stop", probe.stop, "abort",
                                 help="Stops the probing now.")
        run.pack_start(self.stop_btn, True, True, 0)       # positive on the right (owner, 2026-12-03)
        run.pack_start(self.start_btn, True, True, 0)
        body.pack_start(run, False, False, 0)
        self.status = W.label("", "small", wrap=True)
        body.pack_start(self.status, False, False, 0)
        self.jogpad = JogPad(panel, popups, compact=True, title="Move the bit")
        body.pack_start(self.jogpad, True, True, 0)
        body.set_margin_bottom(8)

    def _seg(self, parent, items, setter):
        row = Gtk.Box(spacing=0, homogeneous=True)
        btns = {}
        for key, text in items:
            b = W.button(text, lambda k=key: (setter(k), self.picker.queue_draw(), self.refresh()),
                         "seg", help=SOURCE_HELP.get(key))
            btns[key] = b
            row.pack_start(b, True, True, 0)
        parent.pack_start(row, False, False, 0)
        return btns

    def _modes(self, parent):
        """[X, Y and Z ▾] [Z only] [Hole center]: the first is a drop-down of X, Y and Z / X only /
        Y only."""
        row = Gtk.Box(spacing=0, homogeneous=True)
        names = dict(MODES)
        btns = {}
        self.axes_btn = W.button("", self._pick_axes, "seg", help=(
            "Probe a corner or an edge: choose X, Y and Z, X only or Y only."))
        row.pack_start(self.axes_btn, True, True, 0)
        for key in ("Z", "HOLE"):
            b = W.button(names[key], lambda k=key: (self.probe.set_mode(k), self.picker.queue_draw(),
                                                    self.refresh()), "seg", help=MODE_HELP[key])
            btns[key] = b
            row.pack_start(b, True, True, 0)
        parent.pack_start(row, False, False, 0)
        self.axes_mode = "XYZ"                    # what the drop-down shows while Z / hole is chosen
        return btns

    def _pick_axes(self):
        def pick(k):
            self.axes_mode = k
            self.probe.set_mode(k)
            self.picker.queue_draw()
            self.refresh()
        names = dict(MODES)
        self.popups.dropdown(self.axes_btn, [(k, names[k], (lambda k=k: pick(k)), AXIS_MODE_HELP[k])
                                             for k in AXIS_MODES],
                             current=self.probe.mode if self.probe.mode in AXIS_MODES else None)

    def _diameter(self):
        d, _src = self.probe.tool_diameter()
        imperial = self.panel.units() == "in"
        self.popups.diameter("Tool diameter", "Diameter of the bit in the spindle.",
                             lambda mm: (self.probe.set_diameter(mm), self.refresh()),
                             initial_mm=d or 0.0, imperial=imperial, allow_none=False)

    def _hole_diameter(self):
        self.popups.diameter("Hole diameter", "Approximate diameter of the hole. Each search goes at "
                             "most this far, so don't enter much more than it is.",
                             lambda mm: (self.probe.set_hole_diameter(mm), self.refresh()),
                             initial_mm=self.probe.hole_diameter() or 0.0,
                             imperial=self.panel.units() == "in", allow_none=False)

    def _start(self):
        ok, why = self.probe.can_start()
        if not ok:
            self.popups.message("Can't probe", why)
            return
        if self.probe.mode == "HOLE" and not self.probe.hole_diameter():
            self._hole_diameter()          # ask first; Start again after
            return
        if not self.probe.needs_diameter():
            self._confirm_start()
            return
        # no known diameter: ask (and maybe save it to the tool), then confirm
        imperial = self.panel.units() == "in"
        k = 25.4 if imperial else 1.0
        text, check = self.probe.ask_diameter()

        def got(mm, save=False):
            self._confirm_start(mm, save)
        self.popups.diameter("Tool diameter", text, got, imperial=imperial, allow_none=False,
                             check=check)

    def _confirm_start(self, diameter=None, save=False):
        """The last look before it moves: tool diameter, the route (3D, animated) and where it
        touches. Little text on purpose."""
        p = self.probe
        imperial = self.panel.units() == "in"
        dia = diameter if diameter else p.tool_diameter()[0]
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        chips = Gtk.Box(spacing=12)
        if dia:
            tl = p.tooling
            unit = tl.tool_unit(tl.current_tool()) if p.uses_tool_diameter() and not diameter \
                else ("in" if imperial else "mm")
            chips.pack_start(W.label("Tool ⌀ %s" % fmt_tool_dia(dia, unit, imperial), "dia-hl", "big"),
                             False, False, 0)
        if p.mode == "HOLE":
            chips.pack_start(W.label("Hole ⌀ %s" % fmt_dia(p.hole_diameter(), imperial), "chip"),
                             False, False, 0)
        chips.pack_start(W.label(p.zero_text(), "chip"), False, False, 0)
        box.pack_start(chips, False, False, 0)
        box.pack_start(ProbeAnim(p.sequence(diameter)), False, False, 0)
        box.pack_start(W.label("Clip on the bit. Probe test lights up when touched.", "hint"),
                       False, False, 0)
        # the title says block or workpiece (owner, 2026-12-16: a chip was too easy to miss)
        title = ("Probe the hole center" if p.mode == "HOLE" else
                 "Probe with the block" if p.source == "block" else
                 "Probe directly on the workpiece")
        self.popups.card(title, box,
                         lambda: self._report(self.probe.start(diameter, save)), yes="Probe")

    def _report(self, msg):
        if msg:
            self.popups.message("Can't probe", msg)

    def refresh(self):
        v = self.panel.view()
        self.topbar.refresh(v, self.tool_text())
        p = self.probe
        if p.mode in AXIS_MODES:
            self.axes_mode = p.mode
        self.axes_btn.get_child().set_text(dict(MODES)[self.axes_mode] + "  ▾")
        W.set_class(self.axes_btn, "selected", p.mode in AXIS_MODES)
        for k, b in self.mode_btns.items():
            W.set_class(b, "selected", k == p.mode)
        for k, b in self.src_btns.items():
            W.set_class(b, "selected", k == p.source)
        self.desc.set_text(p.description())
        d, src = p.tool_diameter()
        imperial = v.units == "in"
        tl = p.tooling
        unit = tl.tool_unit(tl.current_tool()) if p.uses_tool_diameter() else None
        txt = p.shift_text(imperial)
        self.shift.set_text(txt)
        self.shift.set_visible(bool(txt))
        self.dia.set_text("Tool ⌀ %s" % fmt_tool_dia(d, unit, imperial) if d else "Tool ⌀ not set")
        self.dia.set_visible(True)
        self.dia_btn.set_visible(not p.uses_tool_diameter())
        hole = p.mode == "HOLE"
        self.src_row.set_visible(not hole)
        self.hole_row.set_visible(hole)
        hd = p.hole_diameter()
        self.hole.set_text("Hole ⌀ %s" % fmt_dia(hd, imperial) if hd else "Hole ⌀ not set")
        t = p.touching()
        self.touch.set_text("TOUCHING" if t else "not touching" if t is not None else "?")
        for c in ("ready", "busy", "bad", "warn"):
            W.set_class(self.touch, c, False)
        W.set_class(self.touch, "ready" if t else "busy", True)
        running = p.running()
        ok, why = p.can_start()
        self.start_btn.set_sensitive(ok and not running)
        self.stop_btn.set_sensitive(running)
        st = p.status() or ("" if ok else why)
        self.status.set_text(st)
        res = p.result
        W.set_class(self.status, "danger", bool(res and not res[0]) and not running)
        W.set_class(self.status, "ok-text", bool(res and res[0]) and not running)
        self.jogpad.refresh(v)
        if not running:
            p.poll_input()
