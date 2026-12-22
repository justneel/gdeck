"""The Probe screen: GTK layout; behaviour is logic.py (ProbePanel).

Top: what to probe (a drop-down: X, Y and Z / X only / Y only / Hole center / Rod center; then Z only; the
drop-down button's first tap picks what it shows, a tap while it's picked opens the list), with what
(probe block / the workpiece), which corner or edge (a top-view picture you tap; for a hole, a
picture of the touches), the hole diameter, and one line with the tool diameter and the live probe
test. Middle: the Start button and progress. Bottom: the shared jog pad to put the bit in place.
Start opens a confirmation with a 3D animation of the route (ui/probe/anim.py).

Hole / Rod center: "With the probe" (conductive) or "By hand" (any material). By hand, Start swaps
the top section for a guide (ui/probe/hand.py): a picture with the side to touch next, Mark point
1..4 on the green button, and a result card that sets X0 Y0. Nothing moves but the owner's jogs.

Under Start: the "Stock rotation" strip (None / the angle, Clear, Measure stock rotation), unless Setup turns
the feature off. Measure… swaps the top section for the guided two-touch measurement (four
named edges around a picture of the stock, Position 1 / 2, block or workpiece, Touch 1 / Touch 2;
after a corner probe position 1 is that probe's touch, see ui/probe/logic.py); the result is
always confirmed in a dialog, which is a warning above the limit (owner, 2026-12-16).
"""
import math

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from comm.routines.angle import EDGE_NAMES, edge_axis  # noqa: E402
from comm.routines.probing import CORNERS  # noqa: E402

from .. import widgets as W  # noqa: E402
from ..jogpad import JogPad  # noqa: E402
from ..topbar import TopBar  # noqa: E402
from ..tooling import fmt_dia, fmt_tool_dia  # noqa: E402
from .anim import ProbeAnim  # noqa: E402
from . import topview as TV  # noqa: E402
from .hand import ANGLES, NEEDED  # noqa: E402
from .logic import AXIS_MODES, CENTER_MODES, MODES, SOURCES  # noqa: E402


SOURCE_HELP = {
    "block": "Probe using the touch plate / probe block placed on the corner.",
    "workpiece": "Probe directly on a conductive workpiece (metal), with the ground clip on it. "
                 "No block needed.",
}
MODE_HELP = {
    "Z": "Probe the top only: sets Z zero.",
    "HOLE": "Finds the centre of a hole and sets X0 Y0 there: with the probe (conductive "
            "workpiece) or by hand (any material).",
    "ROD": "Finds the centre of a round rod from the outside and sets X0 Y0 there: with the probe "
           "(conductive rod) or by hand (any material).",
}
AXIS_MODE_HELP = {
    "XYZ": "Probe a corner: finds X, Y and Z and sets the work zero there.",
    "X": "Probe an X face only: sets X zero.",
    "Y": "Probe a Y face only: sets Y zero.",
    "HOLE": MODE_HELP["HOLE"],
    "ROD": MODE_HELP["ROD"],
}
EDGE_HELP = {
    "back": "Measure along the back edge: two touches moving in Y.",
    "front": "Measure along the front edge: two touches moving in Y.",
    "left": "Measure along the left edge: two touches moving in X (for stock standing up and down).",
    "right": "Measure along the right edge: two touches moving in X (for stock standing up and down).",
}


HAND_HELP = {
    False: "The machine touches it with the bit. It must conduct: probe clip on the bit, ground "
           "clip on the workpiece.",
    True: "You turn the bit by hand and mark four points where it touches. Works on any material; "
          "no probe needed.",
}


def draw_round(cr, w, h, rod, metal, spots=(), bit=None):
    """Top view of a hole in the stock, or of a rod standing on it. spots: [(degrees, label,
    'done' | 'next' | 'todo')] around the wall; bit: degrees where the bit touches, or None.
    Returns (center x, y, radius) on the screen."""
    pw, ph = min(w * 0.62, 640), h * 0.9
    x0, y0 = (w - pw) / 2, (h - ph) / 2
    TV.stock(cr, x0, y0, pw, ph, metal and not rod)
    cx, cy, rad = w / 2, h / 2, ph * (0.24 if rod else 0.38)
    cr.new_path()
    cr.arc(cx, cy, rad, 0, 2 * math.pi)
    if rod:
        cr.set_source_rgb(*(TV.METAL if metal else (0.72, 0.58, 0.38)))
        cr.fill_preserve()
        cr.set_source_rgb(*(TV.METAL_EDGE if metal else (0.88, 0.74, 0.52)))
        cr.set_line_width(3)
        cr.stroke()
    else:
        cr.set_source_rgb(0.05, 0.06, 0.07)
        cr.fill()
    cr.select_font_face("Sans", 0, 1)
    cr.set_font_size(24)
    for deg, label, state in spots:
        c, sn = math.cos(math.radians(deg)), -math.sin(math.radians(deg))
        cr.set_source_rgb(*((0.43, 0.84, 0.54) if state == "done" else (1.0, 0.6, 0.15)))
        cr.new_path()
        cr.arc(cx + c * rad, cy + sn * rad, 9, 0, 2 * math.pi)
        if state == "todo":
            cr.set_line_width(3)
            cr.stroke()
        else:
            cr.fill()
        # the number on the side of the wall the bit isn't on
        k = rad + (-26 if rod else 26)
        ext = cr.text_extents(label)
        cr.set_source_rgb(0.95, 0.96, 0.98)
        cr.move_to(cx + c * k - ext.width / 2 - ext.x_bearing,
                   cy + sn * k - ext.height / 2 - ext.y_bearing)
        cr.show_text(label)
    if bit is not None:
        br = 15
        k = rad + (br if rod else -br)
        cr.new_path()
        cr.arc(cx + math.cos(math.radians(bit)) * k, cy - math.sin(math.radians(bit)) * k, br, 0,
               2 * math.pi)
        cr.set_source_rgb(1.0, 0.6, 0.15)
        cr.fill()
    cr.set_source_rgb(0.9, 0.92, 0.94)                    # the center it finds
    cr.set_line_width(2)
    for dx, dy in ((1, 0), (0, 1)):
        cr.move_to(cx - dx * 14, cy - dy * 14)
        cr.line_to(cx + dx * 14, cy + dy * 14)
    cr.stroke()
    return cx, cy, rad


class RoundPicture(Gtk.DrawingArea):
    """The by-hand guide's picture: the points marked (green), the one to touch next with the
    bit on it (orange), the ones to come (outlines)."""

    def __init__(self, probe):
        super().__init__()
        self.probe = probe
        self.set_size_request(-1, 300)
        self.connect("draw", self._draw)

    def spots(self):
        """[(degrees, label, state)] for draw_round, and the bit's angle or None."""
        h = self.probe.hand
        n = len(h.points)
        out = [(a, str(i + 1), "done" if i < n else "next" if i == n else "todo")
               for i, a in enumerate(ANGLES)]
        if h.fit:
            x, y = h.fit["center"]                       # all marked: where they really are
            out = [(math.degrees(math.atan2(p[1] - y, p[0] - x)), str(i + 1), "done")
                   for i, p in enumerate(h.points)]
        return out, (ANGLES[n] if n < NEEDED else None)

    def _draw(self, _w, cr):
        cr.set_source_rgb(0.05, 0.06, 0.07)
        cr.paint()
        spots, bit = self.spots()
        draw_round(cr, self.get_allocated_width(), self.get_allocated_height(),
                   self.probe.hand.rod, False, spots, bit)


class EdgePicture(Gtk.DrawingArea):
    """Top view of the stock for the stock-rotation measurement: the chosen edge in green, the
    two touch spots along it (done = green, next = orange, later = an outline; 1 at the corner the
    last probe was from), and for the probe
    block the block flush with the edge at the next spot with the bit beside it over the stock
    (as X only / Y only with the block). Tall for a left / right edge, wide for back / front."""

    def __init__(self, probe):
        super().__init__()
        self.probe = probe
        self.set_size_request(380, 210)
        self.connect("draw", self._draw)

    def _draw(self, _w, cr):
        p = self.probe
        w, h = self.get_allocated_width(), self.get_allocated_height()
        cr.set_source_rgb(0.05, 0.06, 0.07)
        cr.paint()
        edge = p.angle_edge
        tall = edge_axis(edge) == "X"
        pw, ph = (w * 0.42, h * 0.76) if tall else (w * 0.74, h * 0.5)
        x0, y0 = (w - pw) / 2, (h - ph) / 2
        metal = p.source == "workpiece"
        TV.stock(cr, x0, y0, pw, ph, metal)
        ends = {"front": ((x0, y0 + ph), (x0 + pw, y0 + ph)), "back": ((x0, y0), (x0 + pw, y0)),
                "left": ((x0, y0 + ph), (x0, y0)), "right": ((x0 + pw, y0 + ph), (x0 + pw, y0))}
        (ax, ay), (bx, by) = ends[edge]
        cr.set_source_rgb(0.43, 0.84, 0.54)
        cr.set_line_width(8)
        cr.move_to(ax, ay)
        cr.line_to(bx, by)
        cr.stroke()
        out = {"front": (0, 1), "back": (0, -1), "left": (-1, 0), "right": (1, 0)}[edge]
        step = p.angle_step()
        cr.select_font_face("Sans", 0, 1)
        cr.set_font_size(24)
        # position 1 at the end where the corner probe was (front / back: L or R; sides: F or B;
        # the ends above run left -> right and front -> back)
        first = 0.8 if p.angle_end() in ("R", "B") else 0.2
        for k, f in ((1, first), (2, 1.0 - first)):
            ex, ey = ax + (bx - ax) * f, ay + (by - ay) * f
            done = p.angle_pts[k] is not None and k != step
            if p.source == "block":
                # the block on the stock, flush with the edge; the bit beside it, over the stock
                bw = 40
                if k == step:
                    cr.new_path()
                    TV.block(cr, ex - bw / 2 - out[0] * bw / 2, ey - bw / 2 - out[1] * bw / 2,
                             bw, bw, out=[out])
                tx, ty = ex - out[0] * (bw + 22), ey - out[1] * (bw + 22)
            else:
                tx, ty = ex + out[0] * 30, ey + out[1] * 30     # beside the edge, outside
            cr.new_path()
            cr.arc(tx, ty, 13, 0, 2 * math.pi)
            if done:
                cr.set_source_rgb(0.43, 0.84, 0.54)
                cr.fill()
            elif k == step:
                cr.set_source_rgb(1.0, 0.6, 0.15)
                cr.fill()
            else:
                cr.set_source_rgb(1.0, 0.6, 0.15)
                cr.set_line_width(3)
                cr.stroke()
            label = str(k)
            ext = cr.text_extents(label)
            # the number beside the dot, along the edge (away from the other dot)
            along = (-1 if f < 0.5 else 1)
            dx, dy = (bx - ax), (by - ay)
            n = math.hypot(dx, dy) or 1.0
            lx = tx + along * dx / n * 30 - ext.width / 2 - ext.x_bearing
            ly = ty + along * dy / n * 30 + ext.height / 2
            cr.set_source_rgb(0.9, 0.92, 0.94)
            cr.move_to(lx, ly)
            cr.show_text(label)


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
        if self.probe.mode in CENTER_MODES + ("Z",):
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
        if self.probe.mode in CENTER_MODES and (self.probe.by_hand() or self.probe.mode == "ROD"):
            hand = self.probe.by_hand()
            draw_round(cr, w, h, self.probe.mode == "ROD", not hand,
                       [(a, str(i + 1) if hand else "", "todo") for i, a in enumerate(ANGLES)])
            cr.set_source_rgb(0.9, 0.92, 0.94)
            cr.select_font_face("Sans", 0, 0)
            cr.set_font_size(24)
            cr.move_to(16, 30)
            cr.show_text(self.probe.zero_text())
            return
        if self.probe.mode == "HOLE":
            self._draw_hole(cr, w, h)
            return
        x0, y0, pw, ph = self._geom()
        metal = self.probe.source == "workpiece"     # probing on it: it conducts, so metal
        TV.stock(cr, x0, y0, pw, ph, metal)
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
                    out = [(-ix, 0)]
                else:
                    bx, by = ex - bw / 2, (ey - bw if iy > 0 else ey)
                    tx, ty = ex, by + (-28 if iy > 0 else bw + 28)
                    out = [(0, iy)]
                TV.block(cr, bx, by, bw, bw, out=out)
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
                tx, ty = bx + bw / 2 + ix * bw * 0.15, by + bw / 2 - iy * bw * 0.15
                # lips over the two outside edges; the circle where the bit touches down
                TV.block(cr, bx, by, bw, bw, out=[(-ix, 0), (0, iy)], engrave=(tx, ty))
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
        TV.stock(cr, x0, y0, pw, ph, True)            # the workpiece (metal: it must conduct)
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

        top = W.vbox(10)                   # zeroing (setup) or the stock-rotation measurement
        setup = W.vbox(10)
        top.pack_start(setup, False, False, 0)
        self.setup_box = setup
        self.mode_btns = self._modes(setup)
        self.src_btns = self._seg(setup, SOURCES, probe.set_source)
        self.src_row = next(iter(self.src_btns.values())).get_parent()
        # Show the buttons first: show_all() does nothing on a no_show_all widget, which left them
        # invisible (owner couldn't find "On the workpiece", 2026-11-24).
        self.src_row.show_all()
        self.src_row.set_no_show_all(True)        # hidden for a hole: always the workpiece
        self.hand_btns = self._seg(setup, ((False, "With the probe"), (True, "By hand")),
                                   probe.set_by_hand, HAND_HELP)
        self.hand_row = self.hand_btns[True].get_parent()
        self.hand_row.show_all()
        self.hand_row.set_no_show_all(True)       # only for a hole / rod center
        self.hand_row.hide()                      # now: hidden pages count for the window's height
        self.picker = CornerPicker(probe, self.refresh)
        setup.pack_start(self.picker, False, False, 0)
        self.desc = W.label("", "small", wrap=True)
        self.desc.set_max_width_chars(60)
        setup.pack_start(self.desc, False, False, 0)
        self.rot_note = W.label("", "note", wrap=True)     # "This also clears the stock rotation"
        self.rot_note.set_no_show_all(True)
        setup.pack_start(self.rot_note, False, False, 0)
        self.hole_row = Gtk.Box(spacing=12)
        self.hole = W.label("", "small")
        self.hole.set_hexpand(True)
        self.hole_row.pack_start(self.hole, True, True, 0)
        self.hole_btn = W.button("Hole diameter…", self._hole_diameter, "seg", help=(
            "Roughly how big the hole or rod is, so the bit moves far enough."))
        self.hole_row.pack_end(self.hole_btn, False, False, 0)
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
        self.touch_label = W.label("Probe test", "small")
        row.pack_end(self.touch_label, False, False, 0)
        self.angle_box = self._angle_section()
        top.pack_start(self.angle_box, False, False, 0)
        self.angle_box.show_all()
        self.angle_box.set_no_show_all(True)
        self.angle_box.hide()                     # until Measure… (also keeps the screen's height)
        self.hand_box = self._hand_section()
        top.pack_start(self.hand_box, False, False, 0)
        self.hand_box.show_all()
        self.hand_box.set_no_show_all(True)
        self.hand_box.hide()                      # until Start, by hand
        top.pack_start(row, False, False, 0)
        body.pack_start(W.section(top), False, False, 0)

        run = Gtk.Box(spacing=14, homogeneous=True)
        self.start_btn = W.button("Probe", self._start, "go", help=(
            "Runs the probe sequence shown above. The machine moves slowly until the bit touches. "
            "Probe clip on the bit first. Measuring the stock rotation: the next touch."))
        self.stop_btn = W.button("Stop", self._stop, "abort",
                                 help="Stops the probing now. Measuring the stock rotation: "
                                      "Cancel leaves the measurement (nothing changes).")
        run.pack_start(self.stop_btn, True, True, 0)       # positive on the right (owner, 2026-12-03)
        run.pack_start(self.start_btn, True, True, 0)
        body.pack_start(run, False, False, 0)
        self.status = W.label("", "small", wrap=True)
        body.pack_start(self.status, False, False, 0)
        self.rot_strip = self._rotation_strip()
        body.pack_start(self.rot_strip, False, False, 0)
        self.rot_strip.show_all()
        self.rot_strip.set_no_show_all(True)
        self._angle_asked = None                  # the pending result a dialog was shown for
        self.jogpad = JogPad(panel, popups, compact=True, title="Move the bit")
        body.pack_start(self.jogpad, True, True, 0)
        body.set_margin_bottom(8)

    def _seg(self, parent, items, setter, helps=SOURCE_HELP):
        row = Gtk.Box(spacing=0, homogeneous=True)
        btns = {}
        for key, text in items:
            b = W.button(text, lambda k=key: (setter(k), self.picker.queue_draw(), self.refresh()),
                         "seg", help=helps.get(key))
            btns[key] = b
            row.pack_start(b, True, True, 0)
        parent.pack_start(row, False, False, 0)
        return btns

    def _modes(self, parent):
        """[X, Y and Z ▾] [Z only]: the first is a drop-down of X, Y and Z / X only / Y only /
        Hole center / Rod center (owner, 2026-12-16: fewer buttons on top)."""
        row = Gtk.Box(spacing=0, homogeneous=True)
        names = dict(MODES)
        btns = {}
        self.axes_btn = W.button("", self._pick_axes, "seg", help=(
            "Probe a corner, an edge, a hole or a rod. First tap picks what it shows; tap it again to "
            "choose X, Y and Z, X only, Y only, Hole center or Rod center."))
        row.pack_start(self.axes_btn, True, True, 0)
        for key in ("Z",):
            b = W.button(names[key], lambda k=key: (self.probe.set_mode(k), self.picker.queue_draw(),
                                                    self.refresh()), "seg", help=MODE_HELP[key])
            btns[key] = b
            row.pack_start(b, True, True, 0)
        parent.pack_start(row, False, False, 0)
        self.axes_mode = "XYZ"                    # what the drop-down shows while Z / hole is chosen
        return btns

    def _pick_axes(self):
        """Not picked: picks what it shows. Picked: opens the list (owner, 2026-12-16)."""
        if self.probe.mode not in AXIS_MODES:
            self.probe.set_mode(self.axes_mode)
            self.picker.queue_draw()
            self.refresh()
            return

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
        rod = self.probe.mode == "ROD"
        text = ("Approximate diameter of the rod. The bit goes down beside it at this size plus some "
                "room, so don't enter less than it is." if rod else
                "Approximate diameter of the hole. Each search goes at "
                "most this far, so don't enter much more than it is.")
        self.popups.diameter("Rod diameter" if rod else "Hole diameter", text,
                             lambda mm: (self.probe.set_round_diameter(mm), self.refresh()),
                             initial_mm=self.probe.round_diameter(),
                             imperial=self.panel.units() == "in", allow_none=False)

    def _start(self):
        if self.probe.angle_on:
            self._angle_touch()
            return
        if self.probe.hand.on:
            self._report_hand(self.probe.hand.mark())
            return
        if self.probe.by_hand():
            self._report_hand(self.probe.hand_begin())
            return
        ok, why = self.probe.can_start()
        if not ok:
            self.popups.message("Can't probe", why)
            return
        if self.probe.mode in CENTER_MODES and not self.probe.round_diameter():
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
        if p.mode in CENTER_MODES:
            chips.pack_start(W.label("%s ⌀ %s" % ("Rod" if p.mode == "ROD" else "Hole", fmt_dia(
                p.round_diameter(), imperial)), "chip"),
                             False, False, 0)
        chips.pack_start(W.label(p.zero_text(), "chip"), False, False, 0)
        box.pack_start(chips, False, False, 0)
        box.pack_start(ProbeAnim(p.sequence(diameter)), False, False, 0)
        box.pack_start(W.label("Clip on the bit. Probe test lights up when touched.", "hint"),
                       False, False, 0)
        # the title says block or workpiece (owner, 2026-12-16: a chip was too easy to miss)
        title = ("Probe the hole center" if p.mode == "HOLE" else
                 "Probe the rod center" if p.mode == "ROD" else
                 "Probe with the block" if p.source == "block" else
                 "Probe directly on the workpiece")
        self.popups.card(title, box,
                         lambda: self._report(self.probe.start(diameter, save)), yes="Probe")

    def _report(self, msg):
        if msg:
            self.popups.message("Can't probe", msg)

    # ------------------------------------------------------------ center by hand

    def _report_hand(self, msg):
        if msg:
            self.popups.message("Can't mark points now", msg)
        self.refresh()

    def _hand_section(self):
        """The top section during the by-hand guide."""
        v = W.vbox(10)
        head = Gtk.Box(spacing=16)
        self.hand_title = W.label("", "title")
        head.pack_start(self.hand_title, False, False, 0)
        self.hand_step = W.label("", "small")
        self.hand_step.set_valign(Gtk.Align.END)
        head.pack_end(self.hand_step, False, False, 0)
        v.pack_start(head, False, False, 0)
        self.hand_pic = RoundPicture(self.probe)
        v.pack_start(self.hand_pic, False, False, 0)
        self.hand_text = W.label("", wrap=True)
        self.hand_text.set_max_width_chars(60)
        v.pack_start(self.hand_text, False, False, 0)
        row = Gtk.Box(spacing=10, homogeneous=True)
        self.hand_undo = W.button("Remove last point", lambda: (self.probe.hand.undo(),
                                                                self.refresh()), "seg",
                                  help="Takes back the last point you marked.")
        self.hand_again = W.button("Start again", lambda: (self.probe.hand.restart(),
                                                           self.refresh()), "seg",
                                   help="Clears all the points and starts at point 1.")
        self.hand_show = W.button("Show result", lambda: (self.probe.hand.show_result(),
                                                          self.refresh()), "seg",
                                  help="Shows the center worked out from the points.")
        for b in (self.hand_undo, self.hand_again, self.hand_show):
            row.pack_start(b, True, True, 0)
        v.pack_start(row, False, False, 0)
        return v

    def _hand_cancel(self):
        def leave():
            self.probe.hand_cancel()
            self.refresh()
        n = len(self.probe.hand.points)
        if not n:
            leave()
            return
        self.popups.confirm("Discard the points?", "The %d point%s you marked will be lost. X0 Y0 "
                            "stays as it is." % (n, "" if n == 1 else "s"), leave,
                            yes="Discard", no="Keep marking")

    def _show_hand_result(self):
        """The center worked out from the marks: always confirmed; a warning when one is off."""
        h = self.probe.hand
        f = h.fit
        imperial = self.panel.units() == "in"
        k, u, nd = (25.4, "in", 4) if imperial else (1.0, "mm", 3)
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        title = W.label(("⚠ Check the points" if f["warn"] else "%s center found" %
                         h.what().capitalize()), "title")
        W.set_class(title, "warn-title", f["warn"])
        v.pack_start(title, False, False, 0)
        if f["diameter"] is not None:
            v.pack_start(W.label("⌀ %.*f %s" % (nd, f["diameter"] / k, u), "big-angle", xalign=0.5),
                         False, False, 0)
        v.pack_start(W.label("Machine position X %.*f  Y %.*f %s. The worst of %d points is "
                             "%.*f %s off the circle." % (
                                 nd, f["center"][0] / k, nd, f["center"][1] / k, u, len(h.points),
                                 nd, f["worst"] / k, u), wrap=True), False, False, 0)
        for line in h.result_notes():
            v.pack_start(W.label(line, "small", wrap=True), False, False, 0)
        note = self.probe.rotation.zero_note() if self.probe.rotation.active() else ""
        if note:
            v.pack_start(W.label(note, "note", wrap=True), False, False, 0)

        def back():
            self.popups.close()
            self.refresh()

        def use():
            self.popups.close()
            self._report_hand(self.probe.hand_use())
        v.pack_start(self.popups._buttons(
            ("Back to points", back, (), "Nothing is set. Remove or add points."),
            ("Set X0 Y0 anyway" if f["warn"] else "Set X0 Y0", use,
             ("warn-yes",) if f["warn"] else ("yes",),
             "Makes this center X0 Y0. The bit doesn't move.")), False, False, 0)
        W.set_class(self.popups._show(v), "warn-card", f["warn"])

    def _refresh_hand(self, running):
        h = self.probe.hand
        n = len(h.points)
        self.hand_title.set_text("%s center by hand" % h.what().capitalize())
        self.hand_step.set_text("Point %d of %d" % (n + 1, NEEDED) if n < NEEDED else
                                "%d points marked" % n)
        self.hand_text.set_text(h.text())
        self.hand_undo.set_sensitive(n > 0 and not running)
        self.hand_again.set_sensitive(n > 0 and not running)
        self.hand_show.set_sensitive(h.fit is not None and not running)
        self.hand_pic.queue_draw()
        self.start_btn.get_child().set_text("Mark point %d" % (n + 1))
        self.stop_btn.get_child().set_text("Cancel")
        W.set_class(self.stop_btn, "calm", True)
        self.start_btn.set_sensitive(h.reading is None and not running)
        self.stop_btn.set_sensitive(not running)
        if h.fit is not None and not h.shown and self.popups.current is None:
            h.shown = True
            self._show_hand_result()

    # ------------------------------------------------------------ stock rotation

    def _rotation_strip(self):
        """Stock rotation: None / 0.412° (front edge) · Clear · Measure…"""
        v = Gtk.Box(spacing=12)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        col.pack_start(W.label("Stock rotation", "colhead"), False, False, 0)
        self.rot_value = W.label("", "small")
        col.pack_start(self.rot_value, False, False, 0)
        v.pack_start(col, True, True, 0)
        self.rot_clear = W.button("Clear", self._ask_clear_rotation, "seg", help=(
            "Stop turning jobs by the measured stock rotation (asks first)."))
        self.rot_measure = W.button("Measure stock rotation", self._angle_begin, "seg", help=(
            "Measure how far the stock is turned on the bed: two touches along one edge. Jobs are "
            "then turned to match, about X0 Y0. Set X0 Y0 first: a new X or Y zero clears it."))
        v.pack_end(self.rot_measure, False, False, 0)
        v.pack_end(self.rot_clear, False, False, 0)
        return W.section(v)

    def _angle_section(self):
        """The top section while measuring: edges around a picture, block / workpiece, the step."""
        v = W.vbox(10)
        head = Gtk.Box(spacing=16)
        head.pack_start(W.label("Measure stock rotation", "title"), False, False, 0)
        hint = W.label("Pick the edge you touch", "small")
        hint.set_valign(Gtk.Align.END)
        head.pack_start(hint, False, False, 0)
        v.pack_start(head, False, False, 0)
        grid = Gtk.Grid(row_spacing=8, column_spacing=8)
        grid.set_halign(Gtk.Align.CENTER)
        self.edge_btns = {}
        where = {"back": (1, 0), "left": (0, 1), "right": (2, 1), "front": (1, 2)}
        for edge, (c, r) in where.items():
            text = "%s\n%s touches" % (EDGE_NAMES[edge].capitalize(), edge_axis(edge))
            b = W.button(text, lambda e=edge: self._set_edge(e), "seg", help=EDGE_HELP[edge])
            b.get_child().set_justify(Gtk.Justification.CENTER)
            b.set_valign(Gtk.Align.CENTER)
            self.edge_btns[edge] = b
            grid.attach(b, c, r, 1, 1)
        self.edge_pic = EdgePicture(self.probe)
        grid.attach(self.edge_pic, 1, 1, 1, 1)
        v.pack_start(grid, False, False, 0)
        pos = Gtk.Box(spacing=0, homogeneous=True)
        self.pos_btns = {}
        for n in (1, 2):
            b = W.button(str(n), lambda n=n: (self.probe.angle_select(n), self.refresh()), "seg",
                         help="Probe position %d next." % n)
            self.pos_btns[n] = b
            pos.pack_start(b, True, True, 0)
        prow = Gtk.Box(spacing=12)
        prow.pack_start(W.label("Position", "small"), False, False, 0)
        prow.pack_start(pos, True, True, 0)
        v.pack_start(prow, False, False, 0)
        row = Gtk.Box(spacing=0, homogeneous=True)
        self.angle_src_btns = {}
        for key, text in SOURCES:
            b = W.button(text, lambda k=key: (self.probe.set_source(k), self.refresh()), "seg",
                         help=SOURCE_HELP.get(key) if key == "workpiece" else
                         "Probe block: hook its lip on the edge; slide it along the edge for the "
                         "second touch.")
            self.angle_src_btns[key] = b
            row.pack_start(b, True, True, 0)
        v.pack_start(row, False, False, 0)
        self.angle_desc = W.label("", "small", wrap=True)
        self.angle_desc.set_max_width_chars(60)
        v.pack_start(self.angle_desc, False, False, 0)
        return v

    def _set_edge(self, edge):
        self.probe.set_angle_edge(edge)
        self.refresh()

    def _angle_begin(self):
        self.probe.angle_begin()
        self.refresh()

    def _stop(self):
        p = self.probe
        if p.hand.on:
            self._hand_cancel()
            return
        if p.angle_on and not p.running():
            p.angle_cancel()                       # Cancel: back to zeroing, nothing changed
            self.refresh()
            return
        p.stop()

    def _ask_clear_rotation(self):
        rot = self.probe.rotation
        self.popups.confirm(
            "Clear stock rotation?",
            "Jobs will run as in the file again, not turned by %s. To get it back you'll have "
            "to measure it again." % rot.fmt(rot.angle()),
            lambda: (rot.clear(), self.refresh()), yes="Clear rotation", no="Keep it")

    def _angle_touch(self):
        """Like Probe: the route animation first, then Touch n drives it."""
        p = self.probe
        ok, why = p.can_start()
        if not ok:
            self.popups.message("Can't probe", why)
            return
        n = p.angle_step()
        imperial = self.panel.units() == "in"
        dia = p.tool_diameter()[0]
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        chips = Gtk.Box(spacing=12)
        if dia:
            tl = p.tooling
            unit = tl.tool_unit(tl.current_tool()) if p.uses_tool_diameter() else \
                ("in" if imperial else "mm")
            chips.pack_start(W.label("Tool ⌀ %s" % fmt_tool_dia(dia, unit, imperial), "dia-hl",
                                     "big"), False, False, 0)
        chips.pack_start(W.label("Position %d · %s" % (n, EDGE_NAMES[p.angle_edge]), "chip"),
                         False, False, 0)
        box.pack_start(chips, False, False, 0)
        box.pack_start(ProbeAnim(p.angle_sequence()), False, False, 0)
        box.pack_start(W.label("Clip on the bit. Probe test lights up when touched. Measuring "
                               "only: no zero is set.", "hint", wrap=True), False, False, 0)
        title = ("Touch %d with the block" if p.source == "block" else
                 "Touch %d directly on the workpiece") % n
        self.popups.card(title, box, lambda: self._report(p.angle_touch()), yes="Touch %d" % n)

    def _show_angle_result(self):
        """The measured angle, always confirmed; a warning card above the limit."""
        p, rot = self.probe, self.probe.rotation
        deg, span = p.angle_pending
        large = rot.is_large(deg)
        imperial = self.panel.units() == "in"
        k, u = (25.4, "in") if imperial else (1.0, "mm")
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        title = W.label("⚠ Large stock angle" if large else "Stock angle", "title")
        W.set_class(title, "warn-title", large)
        v.pack_start(title, False, False, 0)
        v.pack_start(W.label("%s  %s" % (rot.fmt(deg), rot.direction(deg)), "big-angle",
                             xalign=0.5), False, False, 0)
        across = span * math.sin(math.radians(abs(deg)))
        detail = ("%s, touches %.*f %s apart (%.*f %s across)." % (
            EDGE_NAMES[p.angle_edge].capitalize(), 3 if imperial else 1, span / k, u,
            4 if imperial else 3, across / k, u))
        if large:
            text = ("More than %s. A touch may have missed the edge or hit a clamp, or the stock "
                    "is far from square. Check it before using it.\n%s" % (
                        rot.fmt(rot.warn_limit()), detail))
        else:
            text = ("%s Jobs are turned by this angle about X0 Y0 until you set a new X or Y "
                    "zero." % detail)
        v.pack_start(W.label(text, wrap=True), False, False, 0)

        def no():
            self.popups.close()
            p.angle_reject()
            self.refresh()

        def yes():
            self.popups.close()
            p.angle_confirm()
            self.refresh()
        use = ("Use %s anyway" if large else "Use %s") % rot.fmt(deg)
        v.pack_start(self.popups._buttons(
            ("Cancel", no, (), "Doesn't use this angle; measure again from touch 1."),
            (use, yes, ("warn-yes",) if large else ("yes",),
             "Turns every job by this angle about X0 Y0 until a new X or Y zero is set.")),
            False, False, 0)
        box = self.popups._show(v)
        W.set_class(box, "warn-card", large)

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
        note = p.rotation_note()
        self.rot_note.set_text(note)
        self.rot_note.set_visible(bool(note))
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
        p.hand.check()
        # smaller for a hole / rod, whose page has more rows (it must fit 1920 px)
        want = 200 if p.mode in CENTER_MODES else 300
        if self.picker.get_size_request()[1] != want:
            self.picker.set_size_request(-1, want)
        center, by_hand = p.mode in CENTER_MODES, p.by_hand()
        self.src_row.set_visible(not center)
        self.hand_row.set_visible(center)
        for k, b in self.hand_btns.items():
            W.set_class(b, "selected", k == by_hand)
        self.hole_row.set_visible(center and not by_hand)
        hd, what = p.round_diameter(), "Rod" if p.mode == "ROD" else "Hole"
        self.hole.set_text("%s ⌀ %s" % (what, fmt_dia(hd, imperial)) if hd else
                           "%s ⌀ not set" % what)
        self.hole_btn.get_child().set_text("%s diameter…" % what)
        self.touch.set_visible(not by_hand or p.angle_on)
        self.touch_label.set_visible(not by_hand or p.angle_on)
        t = p.touching()
        self.touch.set_text("TOUCHING" if t else "not touching" if t is not None else "?")
        for c in ("ready", "busy", "bad", "warn"):
            W.set_class(self.touch, c, False)
        W.set_class(self.touch, "ready" if t else "busy", True)
        running = p.running()
        ok, why = p.can_start()
        rot = p.rotation
        angle = p.angle_on and rot.enabled()
        if p.angle_on and not rot.enabled():
            p.angle_cancel()
        hand = p.hand.on and not angle
        self.setup_box.set_visible(not angle and not hand)
        self.hand_box.set_visible(hand)
        self.angle_box.set_visible(angle)
        self.rot_strip.set_visible(rot.enabled() and not angle and not hand)
        self.rot_value.set_text(("%s (%s)" % (rot.fmt(rot.angle()), EDGE_NAMES.get(
            (rot.info() or {}).get("edge"), "measured"))) if rot.active() else "None")
        self.rot_clear.set_visible(rot.active())
        self.rot_measure.set_sensitive(not running)
        if angle:
            free = not running and p.angle_pending is None
            allowed = p.angle_edges_allowed()
            for e, b in self.edge_btns.items():
                W.set_class(b, "selected", e == p.angle_edge)
                b.set_sensitive(free and e in allowed)
            for k, b in self.angle_src_btns.items():
                W.set_class(b, "selected", k == p.source)
                b.set_sensitive(free)
            for n, b in self.pos_btns.items():
                done = p.angle_pts[n] is not None
                text = str(n)
                if n == 1 and p.angle_from_corner:
                    text = "1 ✓ from corner probe"
                elif done:
                    text = "%d ✓" % n
                b.get_child().set_text(text)
                W.set_class(b, "selected", n == p.angle_step())
                b.set_sensitive(free)
            self.angle_desc.set_text(p.angle_description())
            self.edge_pic.queue_draw()
            self.start_btn.get_child().set_text("Touch %d" % p.angle_step())
            self.stop_btn.get_child().set_text("Stop" if running else "Cancel")
            W.set_class(self.stop_btn, "calm", not running)   # Cancel isn't red: nothing moves
            self.start_btn.set_sensitive(ok and not running and p.angle_pending is None)
            self.stop_btn.set_sensitive(True)
            if p.angle_pending is not None and self._angle_asked is not p.angle_pending:
                self._angle_asked = p.angle_pending
                self._show_angle_result()
        elif hand:
            self._refresh_hand(running)
        else:
            self.start_btn.get_child().set_text("Start" if by_hand else "Probe")
            self.stop_btn.get_child().set_text("Stop")
            W.set_class(self.stop_btn, "calm", False)
            self.start_btn.set_sensitive(ok and not running)
            self.stop_btn.set_sensitive(running)
        st = p.status() or ("" if ok else why)
        res = p.result
        if hand and not running and not (res and not res[0]):
            st = p.hand.error or p.hand.why_not()
            res = (False, st) if p.hand.error else None
        self.status.set_text(st)
        W.set_class(self.status, "danger", bool(res and not res[0]) and not running)
        W.set_class(self.status, "ok-text", bool(res and res[0]) and not running)
        self.jogpad.refresh(v)
        if not running:
            p.poll_input()
