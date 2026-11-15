"""The Machine (home) screen: GTK layout only; behaviour is in logic.py (MachinePanel).

Portrait 1080x1920 on the Redline's 15" screen. refresh() redraws from MachinePanel.view(); the app
calls it every ~100 ms and on machine events.
"""
import math

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .. import widgets as W  # noqa: E402
from .logic import MachinePanel  # noqa: E402

CSS = b"""
.pill { padding: 6px 18px; border-radius: 6px; font-weight: bold; font-size: 30px; }
.pill.ready { background-color: #138a6a; color: #ffffff; }
.pill.busy { background-color: #305578; color: #ffffff; }
.pill.warn { background-color: #c98a1b; color: #2b1d03; }
.pill.bad { background-color: #b3362c; color: #ffffff; }
.topbar { background-color: #1d2227; padding: 10px 16px; }
.section { border: 2px solid #2f3840; border-radius: 8px; padding: 12px; }
.section.attention { border-color: #c98a1b; background-color: #221d14; }
.check-ok { color: #6fd58a; }
.check-bad { color: #ffb547; }
.axis { font-size: 44px; font-weight: bold; color: #9aa7b2; }
.pos { font-size: 48px; font-family: monospace; }
.mpos { font-size: 30px; font-family: monospace; color: #9aa7b2; }
.colhead { font-size: 24px; color: #9aa7b2; }
button.cell { min-height: 62px; padding: 4px; }
button.cell label { font-size: 28px; }
button:disabled { background-color: #1f252b; border-color: #262d34; }
button:disabled label { color: #5f6b75; }
button.jog { min-width: 190px; min-height: 116px; background-color: #2a3036; border-color: #2a3036; }
button.jog label { font-size: 44px; }
button.stop { background-color: #b3362c; border-color: #b3362c; }
button.stop label { font-size: 32px; font-weight: bold; }
button.seg { min-height: 64px; padding: 6px 28px; }
button.seg label { font-size: 28px; }
button.home-all { background-color: #138a6a; border-color: #138a6a; min-height: 76px; }
button.home-all label { font-size: 38px; font-weight: bold; }
"""

MACRO_SLOTS = ["Macro 1", "Macro 2", "Macro 3", "+ Add"]   # placeholders until macros exist

ARROWS = [  # (label, dx, dy) in a 3x3 grid; None = the Stop button
    [("↖", -1, 1), ("Y+", 0, 1), ("↗", 1, 1)],
    [("X−", -1, 0), None, ("X+", 1, 0)],
    [("↙", -1, -1), ("Y−", 0, -1), ("↘", 1, -1)],
]


def install_css():
    css = Gtk.CssProvider()
    css.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)


def section(child, *classes):
    box = W.style(Gtk.EventBox(), "section", *classes)
    for m in ("top", "bottom", "start", "end"):
        getattr(child, "set_margin_" + m)(14)
    box.add(child)
    return box


class Stick(Gtk.DrawingArea):
    """Drag stick: a round XY pad (kind='xy') or a vertical slider (kind='z'/'a'). Reports deflection
    -1..1 (up and right positive) while touched, and 0 on release; springs back to center
    (RTS-X AnalogStickWidget / AnalogSliderWidget)."""

    HANDLE = 0.22   # handle radius as a fraction of the short side

    def __init__(self, kind, on_move, size):
        super().__init__()
        self.kind, self.on_move = kind, on_move
        self.set_size_request(*size)
        self.pos = (0.0, 0.0)
        self.grabbed = False
        self.enabled = True
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.TOUCH_MASK)
        self.connect("draw", self._draw)
        self.connect("button-press-event", lambda _w, e: self._press(e.x, e.y))
        self.connect("motion-notify-event", lambda _w, e: self.grabbed and self._move(e.x, e.y))
        self.connect("button-release-event", lambda *_a: self.release())
        self.connect("unmap", lambda *_a: self.release())

    def _geom(self):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        r = min(w, h) * self.HANDLE
        if self.kind == "xy":
            return w / 2, h / 2, min(w, h) / 2 - r, r      # cx, cy, travel, handle
        r = w * 0.42                                      # slider: handle nearly as wide as it
        return w / 2, h / 2, h / 2 - r, r

    def _press(self, x, y):
        if not self.enabled:
            return
        if self.kind == "xy":                   # only grab on the pad itself, not beside it
            cx, cy, travel, r = self._geom()
            if math.hypot(x - cx, y - cy) > travel + r:
                return
        self.grabbed = True
        self._move(x, y)

    def _move(self, x, y):
        cx, cy, travel, _ = self._geom()
        dx, dy = (x - cx) / travel, (cy - y) / travel
        if self.kind != "xy":
            dx, dy = 0.0, max(-1.0, min(1.0, dy))
        n = math.hypot(dx, dy)
        if n > 1.0:
            dx, dy = dx / n, dy / n
        self.pos = (dx, dy)
        self.on_move(dx, dy)
        self.queue_draw()

    def release(self):
        if self.grabbed or self.pos != (0.0, 0.0):
            self.grabbed = False
            self.pos = (0.0, 0.0)
            self.on_move(0.0, 0.0)
            self.queue_draw()

    def _draw(self, _w, cr):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        cx, cy, travel, r = self._geom()
        cr.set_source_rgb(0.05, 0.06, 0.07)
        if self.kind == "xy":
            cr.arc(cx, cy, min(w, h) / 2 - 2, 0, 2 * math.pi)
        else:
            x0 = cx - r * 0.75
            cr.rectangle(x0, 2, r * 1.5, h - 4)
        cr.fill_preserve()
        cr.set_source_rgb(0.23, 0.29, 0.35)
        cr.set_line_width(2)
        cr.stroke()
        cr.set_dash([6, 6])
        if self.kind == "xy":
            cr.move_to(cx, cy - travel - r)
            cr.line_to(cx, cy + travel + r)
            cr.move_to(cx - travel - r, cy)
            cr.line_to(cx + travel + r, cy)
        else:
            cr.move_to(cx - r, cy)
            cr.line_to(cx + r, cy)
        cr.stroke()
        cr.set_dash([])
        hx, hy = cx + self.pos[0] * travel, cy - self.pos[1] * travel
        if not self.enabled:
            cr.set_source_rgb(0.2, 0.23, 0.26)
        elif self.grabbed:
            cr.set_source_rgb(0.07, 0.54, 0.42)
        else:
            cr.set_source_rgb(0.36, 0.42, 0.47)
        cr.arc(hx, hy, r * 0.95, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.select_font_face("Sans", 0, 1)
        cr.set_font_size(r * 0.6)
        text = self.kind.upper()
        ext = cr.text_extents(text)
        cr.move_to(hx - ext.width / 2 - ext.x_bearing, hy - ext.height / 2 - ext.y_bearing)
        cr.show_text(text)


class MachineScreen(Gtk.Box):
    def __init__(self, panel: MachinePanel, popups, on_system=None, on_setup=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        install_css()
        W.style(self, "screen")
        self.panel, self.popups = panel, popups
        self.on_setup = on_setup
        self._last_ready = None

        self.pack_start(self._topbar(on_system), False, False, 0)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("start", "end"):
            getattr(body, "set_margin_" + m)(16)
        self.pack_start(body, True, True, 0)
        self.ready_box = self._readiness()
        body.pack_start(self.ready_box, False, False, 0)
        body.pack_start(self._positions(), False, False, 0)
        body.pack_start(self._jog(), True, True, 0)
        body.pack_start(self._macros_section(), False, False, 0)
        self.set_mode("step")

    # ------------------------------------------------------------ building

    def _topbar(self, on_system):
        bar = W.style(Gtk.Box(spacing=18), "topbar")
        self.pill = W.label("", "pill", xalign=0.5)
        bar.pack_start(self.pill, False, False, 0)
        self.wcs_label = W.label("", "hint")
        bar.pack_start(self.wcs_label, False, False, 0)
        self.conn_label = W.label("", "hint")
        bar.pack_end(W.button("Exit", on_system, "seg") if on_system else Gtk.Box(), False, False, 0)
        bar.pack_end(self.conn_label, False, False, 0)
        return bar

    def _readiness(self):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.ready_title = W.label("", "title")
        W.set_class(self.ready_title, "check-bad", True)
        v.pack_start(self.ready_title, False, False, 0)
        self.check_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        v.pack_start(self.check_box, False, False, 0)
        row = Gtk.Box(spacing=12)
        self.home_all_big = W.button("⌂  Home all", lambda: self._home("all"), "home-all")
        row.pack_start(self.home_all_big, True, True, 0)
        self.setup_btn = W.button("Spindle settings", self.on_setup, "seg")
        row.pack_start(self.setup_btn, False, False, 0)
        v.pack_start(row, False, False, 0)
        return section(v, "attention")

    def _positions(self):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        g = Gtk.Grid(column_spacing=12, row_spacing=8)
        for c, text in enumerate(("", "Work", "Machine", "", "", "")):
            g.attach(W.label(text, "colhead", xalign=1.0 if c in (1, 2) else 0.0), c, 0, 1, 1)
        self.rows = {}
        for r, axis in enumerate("XYZA", start=1):
            name = W.label(axis, "axis")
            work = W.label("", "pos", xalign=1.0)
            work.set_hexpand(True)
            mach = W.label("", "mpos", xalign=1.0)
            mach.set_size_request(200, -1)
            zero = W.button("Zero", lambda a=axis: self._act("zero", a), "cell")
            go = W.button("Go 0", lambda a=axis: self._act("go_zero", a), "cell")
            home = W.button("Home", lambda a=axis: self._home(a), "cell")
            for b in (zero, go, home):
                b.set_size_request(150, -1)
            for c, wdg in enumerate((name, work, mach, zero, go, home)):
                g.attach(wdg, c, r, 1, 1)
            self.rows[axis] = (name, work, mach, zero, go, home)
        v.pack_start(g, False, False, 0)
        row = Gtk.Box(spacing=10, homogeneous=True)
        self.move_buttons = []
        for text, fn in (("Zero XY", lambda: self._act("zero", "XY")),
                         ("Zero all", lambda: self._act("zero", self.panel.axes())),
                         ("Go to XY 0", lambda: self._act("go_zero", "XY")),
                         ("Park", lambda: self._act("park")),
                         ("Home all", lambda: self._home("all"))):
            b = W.button(text, fn, "cell")
            row.pack_start(b, True, True, 0)
            self.move_buttons.append((text, b))
        v.pack_start(row, False, False, 0)
        self.move_reason = W.label("", "hint")
        v.pack_start(self.move_reason, False, False, 0)
        return section(v)

    def _jog(self):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        head = Gtk.Box(spacing=0)
        head.pack_start(W.label("Jog", "title"), False, False, 0)
        self.mode_btns = {}
        seg = Gtk.Box(spacing=0)
        for mode, text in (("step", "Step"), ("joystick", "Joystick")):
            b = W.button(text, lambda m=mode: self.set_mode(m), "seg")
            self.mode_btns[mode] = b
            seg.pack_start(b, False, False, 0)
        head.pack_end(seg, False, False, 0)
        v.pack_start(head, False, False, 0)

        self.jog_stack = Gtk.Stack()
        self.jog_stack.set_vhomogeneous(False)      # Step page is shorter than Joystick
        self.jog_stack.add_named(self._step_page(), "step")
        self.jog_stack.add_named(self._stick_page(), "joystick")
        v.pack_start(self.jog_stack, True, True, 0)
        self.jog_note = W.label("", "hint", wrap=True)
        v.pack_start(self.jog_note, False, False, 0)
        return section(v)

    def _step_button(self, text, on_tap, cls="jog"):
        """A jog arrow: each tap moves one step of the selected size."""
        return W.button(text, lambda: self._report(on_tap()), cls)

    def _step_page(self):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        pads = Gtk.Box(spacing=40)
        pads.set_halign(Gtk.Align.CENTER)
        grid = Gtk.Grid(row_spacing=10, column_spacing=10)
        self.arrow_buttons = []
        for r, row in enumerate(ARROWS):
            for c, cell in enumerate(row):
                if cell is None:
                    b = W.button("Stop", self.panel.stop, "jog", "stop")
                else:
                    text, dx, dy = cell
                    b = self._step_button(text, lambda dx=dx, dy=dy: self.panel.step(dx=dx, dy=dy))
                    self.arrow_buttons.append(b)
                grid.attach(b, c, r, 1, 1)
        pads.pack_start(grid, False, False, 0)
        self.z_col = Gtk.Grid(row_spacing=10)
        zp = self._step_button("Z+", lambda: self.panel.step(dz=1))
        zm = self._step_button("Z−", lambda: self.panel.step(dz=-1))
        self.z_col.attach(zp, 0, 0, 1, 1)
        self.z_col.attach(W.label("Z", "axis", xalign=0.5), 0, 1, 1, 1)
        self.z_col.attach(zm, 0, 2, 1, 1)
        self.arrow_buttons += [zp, zm]
        pads.pack_start(self.z_col, False, False, 0)
        self.a_col = Gtk.Grid(row_spacing=10)
        ap = self._step_button("A+", lambda: self.panel.step(da=1))
        am = self._step_button("A−", lambda: self.panel.step(da=-1))
        self.a_col.attach(ap, 0, 0, 1, 1)
        self.a_col.attach(W.label("A", "axis", xalign=0.5), 0, 1, 1, 1)
        self.a_col.attach(am, 0, 2, 1, 1)
        self.arrow_buttons += [ap, am]
        pads.pack_start(self.a_col, False, False, 0)
        v.pack_start(pads, False, False, 0)

        v.pack_start(W.label("Step size", "colhead"), False, False, 0)
        self.dist_row = Gtk.Box(spacing=10, homogeneous=True)
        v.pack_start(self.dist_row, False, False, 0)
        self.dist_btns = []
        return v

    def _stick_page(self):
        """The stick fills whatever height is left (smaller while the checklist shows)."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        pads = Gtk.Box(spacing=40)
        pads.set_halign(Gtk.Align.CENTER)
        self.xy_stick = Stick("xy", lambda x, y: self._report(self.panel.stick(x=x, y=y)),
                              (440, 440))
        self.z_stick = Stick("z", lambda _x, z: self._report(self.panel.stick(z=z)), (150, 440))
        self.a_stick = Stick("a", lambda _x, a: self._report(self.panel.stick(a=a)), (150, 440))
        pads.set_halign(Gtk.Align.FILL)
        pads.pack_start(self.xy_stick, True, True, 0)       # draws a circle in what it gets
        pads.pack_start(self.z_stick, False, True, 0)
        pads.pack_start(self.a_stick, False, True, 0)
        v.pack_start(pads, True, True, 0)
        self.stick_info = W.label("Drag to move; further out is faster. Let go to stop.", "hint",
                                  xalign=0.5)
        v.pack_start(self.stick_info, False, False, 0)
        v.pack_start(W.label("Top speed", "colhead"), False, False, 0)
        row = Gtk.Box(spacing=10, homogeneous=True)
        self.speed_btns = []
        for i, name in enumerate(self.panel.view().speed_names):
            b = W.button(name, lambda i=i: self._set_speed(i), "seg")
            self.speed_btns.append(b)
            row.pack_start(b, True, True, 0)
        v.pack_start(row, False, False, 0)
        return v

    # ------------------------------------------------------------ actions

    def _report(self, msg):
        if msg:
            self.popups.message("Can't do that", msg)

    def _act(self, action, axes=""):
        def go():
            fn = getattr(self.panel, action)
            self._report(fn(axes) if axes else fn())
        text = self.panel.confirm_text(action, axes)
        if text:
            self.popups.confirm("Confirm", text, go, yes="Go")
        else:
            go()

    def _macros_section(self):
        """Macros under the jog area (as in the mockup). Placeholder slots until macros are
        hooked up: every button says so."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        v.pack_start(W.label("Macros", "colhead"), False, False, 0)
        row = Gtk.Box(spacing=10, homogeneous=True)
        self.macro_btns = []
        for text in MACRO_SLOTS:
            b = W.button(text, self._macros, "cell")
            self.macro_btns.append(b)
            row.pack_start(b, True, True, 0)
        v.pack_start(row, False, False, 0)
        box = section(v)
        for m in ("top", "bottom"):
            getattr(v, "set_margin_" + m)(4)
        return box

    def _macros(self):
        """Placeholder until macros are hooked up."""
        self.popups.message("Macros", "Macros aren't hooked up yet.")

    def _home(self, axis):
        self._report(self.panel.home(axis))

    def set_mode(self, mode):
        self.panel.stop()
        self.panel.mode = mode
        self.jog_stack.set_visible_child_name(mode)
        for m, b in self.mode_btns.items():
            W.set_class(b, "selected", m == mode)

    def _set_speed(self, i):
        self.panel.set_speed_level(i)
        self.refresh()

    def _set_dist(self, i):
        self.panel.set_distance(i)
        self.refresh()

    # ------------------------------------------------------------ refresh

    def refresh(self):
        v = self.panel.view()
        self.pill.set_text(v.state)
        for t in ("ready", "busy", "warn", "bad"):
            W.set_class(self.pill, t, t == v.tone)
        self.wcs_label.set_text("%s · %s" % (v.wcs, v.units))
        self.conn_label.set_text(v.connection)

        if v.ready != self._last_ready or not v.ready:
            self._refresh_checks(v)
        self._last_ready = v.ready

        shown = {r.axis for r in v.rows}
        for axis, (name, work, mach, zero, go, home) in self.rows.items():
            vis = axis in shown
            for w in (name, work, mach, zero, go, home):
                w.set_visible(vis)
        for r in v.rows:
            name, work, mach, zero, go, home = self.rows[r.axis]
            work.set_text(r.work)
            mach.set_text(r.machine)
            zero.set_sensitive(v.can_move)
            go.set_sensitive(v.can_move)
        for text, b in self.move_buttons:
            b.set_sensitive(v.can_move or text == "Home all")
        self.move_reason.set_text("" if v.can_move else "Zero, Go and Park: " + v.move_reason)

        for b in self.arrow_buttons:
            b.set_sensitive(v.can_jog)
        for s in (self.xy_stick, self.z_stick, self.a_stick):
            s.enabled = v.can_jog
            s.queue_draw()
        rotary = "A" in shown
        self.a_col.set_visible(rotary)
        self.a_stick.set_visible(rotary)
        self.jog_note.set_text(v.jog_note)

        labels = list(v.distances)
        if [b.get_label() for b in self.dist_btns] != labels:
            for b in self.dist_btns:
                self.dist_row.remove(b)
            self.dist_btns = []
            for i, text in enumerate(labels):
                b = W.button(text, lambda k=i: self._set_dist(k), "seg")
                self.dist_btns.append(b)
                self.dist_row.pack_start(b, True, True, 0)
            self.dist_row.show_all()
        for i, b in enumerate(self.dist_btns):
            W.set_class(b, "selected", i == self.panel.distance_index)
        for i, b in enumerate(self.speed_btns):
            W.set_class(b, "selected", i == v.speed_level)
        sp = self.panel.stick_speeds()
        unit = "in/min" if v.units == "in" else "mm/min"
        self.stick_info.set_text(
            "Drag to move; further out is faster. Let go to stop." if sp is None else
            "  ".join("%s %+.0f" % (a, s) for a, s in zip("XYZA", sp) if s) + " " + unit)

    def _refresh_checks(self, v):
        for c in self.check_box.get_children():
            self.check_box.remove(c)
        left = sum(1 for c in v.checks if not c.ok)
        self.ready_title.set_text("Before you can cut: %d left" % left)
        spindle_bad = False
        passed = [c.title for c in v.checks if c.ok]
        if passed:     # passed checks share one line so the screen fits 1920 px
            row = Gtk.Box(spacing=12)
            row.pack_start(W.label("✓", "check-ok"), False, False, 0)
            row.pack_start(W.label(" · ".join(passed), "small", wrap=True), True, True, 0)
            self.check_box.pack_start(row, False, False, 0)
        for c in v.checks:
            if c.ok:
                continue
            row = Gtk.Box(spacing=12)
            row.pack_start(W.label("!", "check-bad"), False, False, 0)
            row.pack_start(W.label("%s: %s" % (c.title, c.fix), "small", wrap=True), True, True, 0)
            self.check_box.pack_start(row, False, False, 0)
            if c.title == "Spindle answering":
                spindle_bad = True
        self.check_box.show_all()
        self.ready_box.set_visible(not v.ready)
        self.setup_btn.set_visible(spindle_bad and self.on_setup is not None)
        homed = all(c.ok for c in v.checks if c.title == "Machine homed")
        self.home_all_big.set_visible(not homed and len(v.checks) > 1)
