"""The Probe screen: GTK layout; behaviour is logic.py (ProbePanel).

Top: what to probe (X, Y and Z / Z only / hole center), with what (probe block / the workpiece),
which corner (a top-view picture you tap; for a hole, a picture of the touches), the hole and
tool diameters, and a live probe test. Middle: the Start button
and progress. Bottom: the shared jog pad to put the bit in place.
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
from .logic import MODES, SOURCES  # noqa: E402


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

    def _press(self, _w, ev):
        if self.probe.mode == "HOLE":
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
        cr.set_source_rgb(0.42, 0.33, 0.22)          # the workpiece (wood)
        cr.rectangle(x0, y0, pw, ph)
        cr.fill()
        cr.set_source_rgb(0.62, 0.5, 0.33)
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
        for c in CORNERS:
            cx, cy = self._corner_xy(c)
            on = c == sel
            cr.set_source_rgb(*((0.43, 0.84, 0.54) if on else (0.36, 0.42, 0.47)))
            cr.arc(cx, cy, 26 if on else 18, 0, 2 * math.pi)
            cr.fill()
        cx, cy = self._corner_xy(sel)
        ix, iy, _ = CORNERS[sel]
        if self.probe.mode == "XYZ" or self.probe.source == "block":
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
        text = "X0 Y0 = " + CORNERS[sel][2].lower() if self.probe.mode == "XYZ" else "Z only"
        cr.move_to(16, 30)
        cr.show_text(text)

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
        cr.show_text("X0 Y0 = hole center")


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
        self.mode_btns = self._seg(setup, MODES, probe.set_mode)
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
        self.hole_row.pack_end(W.button("Hole diameter…", self._hole_diameter, "seg"),
                               False, False, 0)
        self.hole_row.show_all()
        self.hole_row.set_no_show_all(True)       # only for a hole
        setup.pack_start(self.hole_row, False, False, 0)
        row = Gtk.Box(spacing=12)
        self.dia = W.label("", "small")
        self.dia.set_hexpand(True)
        row.pack_start(self.dia, True, True, 0)
        self.dia_btn = W.button("Tool diameter…", self._diameter, "seg")
        self.dia_btn.set_no_show_all(True)        # only when probing doesn't use the tool's
        row.pack_end(self.dia_btn, False, False, 0)
        setup.pack_start(row, False, False, 0)
        test = Gtk.Box(spacing=12)
        test.pack_start(W.label("Probe test:", "small"), False, False, 0)
        self.touch = W.label("", "pill")
        test.pack_start(self.touch, False, False, 0)
        self.test_hint = W.label("", "hint")
        test.pack_start(self.test_hint, False, False, 0)
        setup.pack_start(test, False, False, 0)
        body.pack_start(W.section(setup), False, False, 0)

        run = Gtk.Box(spacing=14, homogeneous=True)
        self.start_btn = W.button("Start probing", self._start, "go")
        self.stop_btn = W.button("Stop", probe.stop, "abort")
        run.pack_start(self.start_btn, True, True, 0)
        run.pack_start(self.stop_btn, True, True, 0)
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
                         "seg")
            btns[key] = b
            row.pack_start(b, True, True, 0)
        parent.pack_start(row, False, False, 0)
        return btns

    def _diameter(self):
        d, _src = self.probe.tool_diameter()
        imperial = self.panel.units() == "in"
        self.popups.diameter("Tool diameter", "Diameter of the bit in the spindle.",
                             lambda mm: (self.probe.set_diameter(mm), self.refresh()),
                             initial_mm=d or 0.0, imperial=imperial, allow_none=False)

    def _hole_diameter(self):
        d = self.probe.hole_diameter()
        imperial = self.panel.units() == "in"
        k = 25.4 if imperial else 1.0
        self.popups.number("Hole diameter", "Approximate diameter of the hole (%s). Each search "
                           "goes at most this far, so don't enter much more than it is."
                           % ("in" if imperial else "mm"),
                           lambda v: (self.probe.set_hole_diameter(v * k), self.refresh()),
                           initial=("%g" % round(d / k, 4)) if d else "", negative=False)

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
        # X/Y with no known diameter: ask (and maybe save it to the tool), then confirm
        imperial = self.panel.units() == "in"
        k = 25.4 if imperial else 1.0
        text, check = self.probe.ask_diameter()

        def got(mm, save=False):
            self._confirm_start(mm, save)
        self.popups.diameter("Tool diameter", text, got, imperial=imperial, allow_none=False,
                             check=check)

    def _confirm_start(self, diameter=None, save=False):
        what = "the block" if self.probe.source == "block" and self.probe.mode != "HOLE" \
            else "the ground lead"
        self.popups.confirm("Start probing", "%s\n\nThe probe clip is on the bit and the test "
                            "above lights up when you touch %s to it?"
                            % (self.probe.description(), what),
                            lambda: self._report(self.probe.start(diameter, save)), yes="Probe")

    def _report(self, msg):
        if msg:
            self.popups.message("Can't probe", msg)

    def refresh(self):
        v = self.panel.view()
        self.topbar.refresh(v, self.tool_text())
        p = self.probe
        for k, b in self.mode_btns.items():
            W.set_class(b, "selected", k == p.mode)
        for k, b in self.src_btns.items():
            W.set_class(b, "selected", k == p.source)
        self.desc.set_text(p.description())
        d, src = p.tool_diameter()
        imperial = v.units == "in"
        tl = p.tooling
        unit = tl.tool_unit(tl.current_tool()) if p.uses_tool_diameter() else None
        self.dia.set_text("Tool diameter: %s (%s)" % (fmt_tool_dia(d, unit, imperial), src) if d else
                          "Tool diameter: not set" + (" (asked at Start)" if p.mode == "XYZ" else ""))
        if p.mode == "HOLE" and not d:
            self.dia.set_text("Tool diameter: not set (only the measured size needs it)")
        self.dia_btn.set_visible(not p.uses_tool_diameter())
        hole = p.mode == "HOLE"
        self.src_row.set_visible(not hole)
        self.hole_row.set_visible(hole)
        hd = p.hole_diameter()
        self.hole.set_text("Hole diameter: %s (approximate)" % fmt_dia(hd, imperial) if hd else
                           "Hole diameter: not set")
        self.test_hint.set_text("touch %s to the bit: it should light up" % (
            "the block" if p.source == "block" and not hole else "the ground lead"))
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
