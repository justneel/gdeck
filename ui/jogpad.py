"""The jog area: Step / Joystick, shared by every screen that jogs (Machine, Probe, tool change).

Layout only; the behaviour is MachinePanel (ui/machine/logic.py). All JogPads use one panel, so
the movement method, step size and top speed chosen on one screen are what the next one shows
(and they are remembered across restarts).

While a program or routine runs, the whole area is dimmed and covered by a message
("Jogging disabled while a program is running"); the cover also swallows touches.
"""
import math

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from . import widgets as W  # noqa: E402

ARROWS = [  # (label, dx, dy) in a 3x3 grid; None = the Stop button
    [("↖", -1, 1), ("Y+", 0, 1), ("↗", 1, 1)],
    [("X−", -1, 0), None, ("X+", 1, 0)],
    [("↙", -1, -1), ("Y−", 0, -1), ("↘", 1, -1)],
]




MODE_HELP = {
    "step": "Jog in fixed steps: each tap of an arrow moves the step size below.",
    "joystick": "Jog continuously: drag the round pad (X/Y) or the slider (Z); further out is "
                "faster; let go to stop.",
}
AXIS_HELP = "Jogs %s one step (the step size below) in this direction."
DIAG_HELP = "Jogs diagonally, one step in X and Y."

class Stick(Gtk.DrawingArea):
    """Drag stick: a round XY pad (kind='xy') or a vertical slider (kind='z'/'a'). Reports deflection
    -1..1 (up and right positive) while touched, and 0 on release; springs back to center."""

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

class JogPad(Gtk.Overlay):
    """compact=True: smaller buttons and stick, for the Probe and tool-change screens.
    rotation_box=True (Machine screen only): while a stock rotation is set, Step mode shows an
    "Account for stock rotation" checkbox (off by default, reset when the angle changes) that
    turns X / Y steps with the stock. Joystick jogs never follow it (owner, 2026-12-16)."""

    def __init__(self, panel, popups, compact=False, title="Jog", rotation_box=False):
        super().__init__()
        self.panel, self.popups, self.compact = panel, popups, compact
        self.rotation_box = rotation_box
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        head = Gtk.Box(spacing=0)
        head.pack_start(W.label(title, "title"), False, False, 0)
        self.mode_btns = {}
        seg = Gtk.Box(spacing=0)
        for mode, text in (("step", "Step"), ("joystick", "Joystick")):
            b = W.button(text, lambda m=mode: self.set_mode(m), "seg", help=MODE_HELP[mode])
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
        self.content = W.section(v)
        self.add(self.content)

        self.cover = W.style(Gtk.EventBox(), "jog-cover")
        self.cover_label = W.label("", "jog-cover-text", xalign=0.5, wrap=True)
        self.cover_label.set_justify(Gtk.Justification.CENTER)
        self.cover_label.set_valign(Gtk.Align.CENTER)
        self.cover.add(self.cover_label)
        self.cover.set_no_show_all(True)
        self.add_overlay(self.cover)
        self.set_mode(panel.mode, remember=False)

    # ------------------------------------------------------------ building

    def _step_button(self, text, on_tap, cls="jog", help=None):
        """A jog arrow: each tap moves one step of the selected size."""
        b = W.button(text, lambda: self._report(on_tap()), cls, help=help)
        if self.compact:
            W.set_class(b, "compact", True)
        return b

    def _step_page(self):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14 if self.compact else 18)
        pads = Gtk.Box(spacing=24 if self.compact else 40)
        pads.set_halign(Gtk.Align.CENTER)
        grid = Gtk.Grid(row_spacing=10, column_spacing=10)
        self.arrow_buttons = []
        for r, row in enumerate(ARROWS):
            for c, cell in enumerate(row):
                if cell is None:
                    b = self._step_button("Stop", lambda: self.panel.stop(), "jog",
                                           help="Stops the current movement now (the jog, probe or routine).")
                    W.set_class(b, "stop", True)
                else:
                    text, dx, dy = cell
                    b = self._step_button(text, lambda dx=dx, dy=dy: self.panel.step(
                                               dx=dx, dy=dy, follow_rotation=self.rotation_box),
                                           help=DIAG_HELP if dx and dy else AXIS_HELP % (
                                               "X" if dx else "Y"))
                    self.arrow_buttons.append(b)
                grid.attach(b, c, r, 1, 1)
        pads.pack_start(grid, False, False, 0)
        self.z_col = Gtk.Grid(row_spacing=10)
        zp = self._step_button("Z+", lambda: self.panel.step(dz=1), help=AXIS_HELP % "Z")
        zm = self._step_button("Z−", lambda: self.panel.step(dz=-1), help=AXIS_HELP % "Z")
        self.z_col.attach(zp, 0, 0, 1, 1)
        self.z_col.attach(W.label("Z", "axis", xalign=0.5), 0, 1, 1, 1)
        self.z_col.attach(zm, 0, 2, 1, 1)
        self.arrow_buttons += [zp, zm]
        pads.pack_start(self.z_col, False, False, 0)
        self.a_col = Gtk.Grid(row_spacing=10)
        ap = self._step_button("A+", lambda: self.panel.step(da=1), help=AXIS_HELP % "A")
        am = self._step_button("A−", lambda: self.panel.step(da=-1), help=AXIS_HELP % "A")
        self.a_col.attach(ap, 0, 0, 1, 1)
        self.a_col.attach(W.label("A", "axis", xalign=0.5), 0, 1, 1, 1)
        self.a_col.attach(am, 0, 2, 1, 1)
        self.arrow_buttons += [ap, am]
        pads.pack_start(self.a_col, False, False, 0)
        v.pack_start(pads, False, False, 0)
        self.rot_check = Gtk.CheckButton(label="")
        self.rot_check.connect("toggled", self._rot_toggled)
        self.rot_check.set_no_show_all(True)
        W.set_help(self.rot_check, "On: the X and Y arrows move along the stock's edges, turned by "
                   "the measured stock rotation (each step moves X and Y a little). Off: along the "
                   "machine's axes. Turns itself off when the angle changes.")
        v.pack_start(self.rot_check, False, False, 0)

        v.pack_start(W.label("Step size", "colhead"), False, False, 0)
        self.dist_row = Gtk.Box(spacing=10, homogeneous=True)
        v.pack_start(self.dist_row, False, False, 0)
        self.dist_btns = []
        return v

    def _stick_page(self):
        """The stick fills whatever height is left."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        pads = Gtk.Box(spacing=40)
        side = 320 if self.compact else 410   # a minimum: it grows to fill (410: room for the gap
                                              # above the bottom bar in the tallest Machine state)
        self.xy_stick = Stick("xy", lambda x, y: self._report(self.panel.stick(x=x, y=y)),
                              (side, side))
        self.z_stick = Stick("z", lambda _x, z: self._report(self.panel.stick(z=z)), (130, side))
        self.a_stick = Stick("a", lambda _x, a: self._report(self.panel.stick(a=a)), (130, side))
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
            b = W.button(name, lambda i=i: self._set_speed(i), "seg",
                         help="Top speed for the joystick and gamepad: %s." % name)
            self.speed_btns.append(b)
            row.pack_start(b, True, True, 0)
        v.pack_start(row, False, False, 0)
        return v

    # ------------------------------------------------------------ actions

    def _report(self, msg):
        if msg:
            self.popups.message("Can't do that", msg)

    def set_mode(self, mode, remember=True):
        if remember:
            self.panel.set_mode(mode)
        else:
            self.panel.stop()
        self.jog_stack.set_visible_child_name(mode)
        for m, b in self.mode_btns.items():
            W.set_class(b, "selected", m == mode)

    def _rot_toggled(self, b):
        if not getattr(self, "_rot_refreshing", False):
            self.panel.rotation.jog_follows = b.get_active()

    def _set_speed(self, i):
        self.panel.set_speed_level(i)
        self.refresh()

    def _set_dist(self, i):
        self.panel.set_distance(i)
        self.refresh()

    def stop(self):
        for s in (self.xy_stick, self.z_stick, self.a_stick):
            s.release()
        self.panel.stop()

    # ------------------------------------------------------------ refresh

    def refresh(self, v=None):
        v = v or self.panel.view()
        if self.jog_stack.get_visible_child_name() != self.panel.mode:
            self.set_mode(self.panel.mode, remember=False)
        locked = bool(v.jog_locked)
        if locked and not getattr(self, "_was_locked", False):
            # Once, when the lock starts (not on every refresh: a stream of jog stops
            # knocked the controller out of homing mode, 2026-11-23).
            self.stop()
        self._was_locked = locked
        self.cover_label.set_text(v.jog_locked)
        self.cover.set_visible(locked)
        self.cover_label.set_visible(locked)
        self.content.set_sensitive(not locked)
        can = v.can_jog and not locked
        for b in self.arrow_buttons:
            b.set_sensitive(can)
        for s in (self.xy_stick, self.z_stick, self.a_stick):
            s.enabled = can
            s.queue_draw()
        rotary = any(r.axis == "A" for r in v.rows)
        self.a_col.set_visible(rotary)
        self.a_stick.set_visible(rotary)
        rot = self.panel.rotation
        show = self.rotation_box and rot.active()
        if show:
            self._rot_refreshing = True
            label = "Account for stock rotation (%s)" % rot.fmt(rot.angle())
            if self.rot_check.get_label() != label:
                # set_label rebuilds the label even when it's the same text: done every refresh,
                # the whole screen was laid out again 10 times a second (2026-12-17).
                self.rot_check.set_label(label)
            self.rot_check.set_active(rot.jog_follows)
            self._rot_refreshing = False
        self.rot_check.set_visible(show)
        self.jog_note.set_text(v.jog_note)
        self.jog_note.set_visible(bool(v.jog_note))

        labels = list(v.distances)
        if [b.get_label() for b in self.dist_btns] != labels:
            for b in self.dist_btns:
                self.dist_row.remove(b)
            self.dist_btns = []
            for i, text in enumerate(labels):
                b = W.button(text, lambda k=i: self._set_dist(k), "seg",
                             help="Step size: each tap of an arrow moves %s." % text)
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
