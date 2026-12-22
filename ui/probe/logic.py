"""The Probe screen's behaviour, without GTK (unit-tested).

Choices (remembered): X/Y/Z, X only, Y only, Z only, hole center or rod center; probe block or directly on a conductive
workpiece; which corner (front-left, front-right, back-left, back-right). Start runs
comm.routines.Probing. Hole center (conductive workpiece only) asks for the approximate hole
diameter, which limits how far each search goes, and runs comm.routines.HoleCenter. Rod center is
the same from the outside (comm.routines.RodCenter). Both can also be done by hand, on any
material (center_by_hand): the guide in ui/probe/hand.py.

Tool diameter for X/Y (ui/tooling.py): with "Use tool diameter for probing" on, the loaded tool's
diameter. If it has none, the screen asks at Start (ask_diameter()); in table / diameter mode the
answer can also be saved to the tool (checkbox, default off), otherwise it's used for that run
only. With the setting off: the diameter typed in on this screen (remembered while the UI runs).

"Spin the bit in reverse for X/Y probing" (Setup → General → Probe, probe_reverse_spin): X/Y/Z
and Hole center pass probe_reverse_rpm to the routine, which spins the bit backwards only while
it moves toward the face and switches the spindle off on contact. Z never spins.

Stock rotation (ui/stock_rotation.py, Setup > General > Probe can turn it off): "Measure…"
swaps the top of the screen for a guided two-touch measurement on one edge the owner picks
(back / front: Y touches, left / right: X touches), with the probe block slid along the edge or
on the workpiece. Position 1 near one end, jog to near the other end, position 2; the angle then
waits for the owner's confirmation (angle_pending), a warning above probe.angle_warn. After an
X / Y / X-Y-Z probe from a corner, its touches are position 1 on the two edges at that corner
(owner, 2026-12-17): Measure starts at position 2, with the corner's edge, and 1 drawn at that
corner; only the two edges at that corner can be picked then. Tapping "1" probes position 1
again. Only with the same source and tool diameter. Each Touch first shows the route animation
(angle_sequence()), like Probe. Any X / Y / hole
probe sets a new X / Y zero and so clears the stock rotation; Z only keeps it.

Also a live "probe test": while the screen is open the probe input is read every 0.25 s,
so touching the block to the bit shows "Touching". Check it before every probe run.
"""
from comm import state as P
from comm.state import REVERSIBLE
from comm.state import MANUAL_OK
from comm.routines import EdgeTouch, HoleCenter, Probing, RodCenter, SetCenter
from comm.routines.angle import EDGES, EDGE_NAMES, corner_edges, edge_angle, edge_axis
from comm.routines.probing import CORNERS, single_lower_to
from comm.routines.probing import plan as probing_plan

from .. import features
from . import sequence as seqmod
from .hand import HandCenter
from ..stock_rotation import StockRotation
from ..tooling import Tooling

SOURCES = (("block", "Probe block"), ("workpiece", "On the workpiece"))
MODES = (("XYZ", "X, Y and Z"), ("X", "X only"), ("Y", "Y only"), ("HOLE", "Hole center"),
         ("ROD", "Rod center"),
         ("Z", "Z only"))
CENTER_MODES = ("HOLE", "ROD")
AXIS_MODES = ("XYZ", "X", "Y", "HOLE", "ROD")     # the drop-down's choices (they set X and / or Y zero)
GRID = (("BL", "BR"), ("FL", "FR"))       # top view: back row, front row


class ProbePanel:
    def __init__(self, machine, store, tools=None, rotation=None):
        self._machine = machine
        self.store = store
        self.rotation = rotation or StockRotation(store)
        self.angle_on = False              # the screen shows "Measure stock rotation"
        self.angle_edge = store.get("angle_edge") if store.get("angle_edge") in EDGES else "front"
        self.angle_pts = {1: None, 2: None}   # machine (x, y, z) of each touch, once done
        self.angle_target = 1              # which position Touch probes next
        self.angle_from_corner = False     # position 1 is the last corner probe's touch
        self.corner_touches = None         # last X / Y probe: corner, source, tool, edge -> point
        self.angle_pending = None          # (deg, span mm): measured, waiting for the owner's OK
        self.angle_error = None            # why the last measurement gave no angle
        self.tools = tools                 # ToolsPanel (unused now; kept for the callers)
        self.tooling = tools.tooling if tools is not None else Tooling(store)
        self.mode = store.get("probe_mode") if store.get("probe_mode") in dict(MODES) else "XYZ"
        self.source = store.get("probe_source") if store.get("probe_source") in ("block", "workpiece") \
            else "block"
        self.corner = store.get("probe_corner") if store.get("probe_corner") in CORNERS else "FL"
        self.diameter = None               # typed-in diameter (mm), when not using the tool's
        self.routine = None
        self.result = None                 # (ok, text) of the last run
        self.shifts = {}                   # last run: axis -> how far zero moved, mm
        self.hand = HandCenter(machine, store, lambda: self.tool_diameter()[0])

    @property
    def machine(self):
        return self._machine()

    # ------------------------------------------------------------ choices

    def set_mode(self, mode):
        self.mode = mode
        self.store.set("probe_mode", mode)

    def set_source(self, source):
        self.source = source
        self.store.set("probe_source", source)
        if self.angle_on and not self.running():
            if self.angle_edge not in self.angle_edges_allowed():
                self.angle_edge = self.angle_edges_allowed()[0]
            self._load_edge()                # a corner touch only counts with its own source

    def set_corner(self, corner):
        self.corner = corner
        self.store.set("probe_corner", corner)

    def set_side(self, axis, inward):
        """One-axis modes: pick the left/right (axis 0) or front/back (axis 1) side by the
        direction into the workpiece (+1 = the workpiece is at +X / +Y of the bit), keeping the
        other half of the corner."""
        ix, iy, _ = CORNERS[self.corner]
        want = (inward, iy) if axis == 0 else (ix, inward)
        for c, (cx, cy, _n) in CORNERS.items():
            if (cx, cy) == want:
                self.set_corner(c)
                return

    def edge_name(self):
        """'left edge' / 'right edge' / 'front edge' / 'back edge' for X only / Y only, else ''."""
        ix, iy, _ = CORNERS[self.corner]
        if self.mode == "X":
            return "left edge" if ix > 0 else "right edge"
        if self.mode == "Y":
            return "front edge" if iy > 0 else "back edge"
        return ""

    def hole_diameter(self):
        return self.store.get("probe_hole_diameter")

    def set_hole_diameter(self, mm):
        self.store.set("probe_hole_diameter", float(mm) if mm else 0.0)

    def rod_diameter(self):
        return self.store.get("probe_rod_diameter")

    def set_rod_diameter(self, mm):
        self.store.set("probe_rod_diameter", float(mm) if mm else 0.0)

    def round_diameter(self):
        """The approximate diameter of what the mode probes (hole or rod), 0 = not set."""
        return (self.rod_diameter() if self.mode == "ROD" else self.hole_diameter()) or 0.0

    def set_round_diameter(self, mm):
        (self.set_rod_diameter if self.mode == "ROD" else self.set_hole_diameter)(mm)

    def by_hand(self):
        """Hole / Rod center marked by hand instead of probed."""
        return self.mode in CENTER_MODES and bool(self.store.get("probe_center_by_hand"))

    def set_by_hand(self, on):
        self.store.set("probe_center_by_hand", bool(on))

    def set_diameter(self, mm):
        self.diameter = float(mm) if mm else None

    def uses_tool_diameter(self):
        return self.tooling.probe_uses_diameter()

    def tool_diameter(self):
        """(mm, where it came from); 0.0 = not known (Start will ask)."""
        tl = self.tooling
        if tl.probe_uses_diameter():
            d = tl.current_diameter()
            if d:
                where = tl.label(tl.current_tool())
                return d, where
            return 0.0, "not set"
        if self.diameter:
            return self.diameter, "typed in"
        return 0.0, "not set"

    def needs_diameter(self):
        """An X / Y / hole probe with no known tool diameter: ask for one at Start (never
        guessed). Z only never asks: the touch is straight down, the diameter isn't used."""
        return self.mode != "Z" and not self.by_hand() and self.tool_diameter()[0] <= 0

    def ask_diameter(self):
        """What to ask when the diameter is missing: (text, checkbox label or None)."""
        tl = self.tooling
        if not tl.probe_uses_diameter():
            return "Diameter of the bit in the spindle.", None
        if tl.can_save_diameter():
            what = tl.label(tl.current_tool())
            return ("%s has no diameter. Diameter of the bit in the spindle:" % what,
                    "Set this diameter on %s" % what)
        return "Diameter of the bit in the spindle (used for this probe):", None

    def reverse_rpm(self):
        """rpm for the X/Y reverse spin, or 0 (setting off, or Z only)."""
        if not features.PROBE_SPIN or self.mode == "Z" or self.by_hand() or not self.store.get("probe_reverse_spin"):
            return 0
        return int(self.store.get("probe_reverse_rpm"))

    def description(self):
        """What to set up, in one short line for under the choices."""
        text = self._description()
        if self.reverse_rpm():
            text += " Bit spins in reverse at %d rpm while probing." % self.reverse_rpm()
        return text

    def _description(self):
        name = CORNERS[self.corner][2].lower()
        if self.by_hand():
            return ("Any material, no probe needed: you turn the bit by hand and mark four points "
                    "where it touches. Start guides you.")
        if self.mode == "ROD":
            return "Bit over the rod, near its middle. It touches the top, then the sides."
        if self.mode == "HOLE":
            return "Bit in the hole, near the middle and below its top edge."
        if self.mode == "Z":
            return ("Block on the workpiece, bit above it." if self.source == "block"
                    else "Bit above the workpiece.")
        if self.mode in ("X", "Y"):
            edge = self.edge_name()
            return ("Block flush with the %s, bit beside it, low enough to touch it." % edge
                    if self.source == "block" else
                    "Bit beside the %s, low enough to touch it." % edge)
        return ("Block on the %s corner, bit over it." % name if self.source == "block" else
                "Bit over the workpiece, near the %s corner." % name)

    def sequence(self, diameter=None):
        """The route Start will drive, for the confirmation's animation (diameter: the answer
        to ask_diameter(), if any)."""
        dia = float(diameter) if diameter and diameter > 0 else self.tool_diameter()[0]
        return seqmod.build(self.mode, self.source, self.corner, dia,
                            self.store.get("probe_dimensions"), self.round_diameter(),
                            settings=self.store)

    def rotation_note(self):
        """Under the picture: what a run of this mode does to the stock rotation, or ''."""
        if self.mode == "Z" or not self.rotation.active():
            return ""
        return self.rotation.zero_note()

    def zero_text(self):
        """Where zero ends up, short: 'X0 Y0 Z0 = front left corner'."""
        name = CORNERS[self.corner][2].lower()
        return {"XYZ": "X0 Y0 Z0 = %s corner" % name, "X": "X0 = %s" % self.edge_name(),
                "Y": "Y0 = %s" % self.edge_name(), "Z": "Z0 = top of the workpiece",
                "HOLE": "X0 Y0 = hole center", "ROD": "X0 Y0 = rod center"}[self.mode]

    # ------------------------------------------------------------ run

    def can_start(self):
        m = self.machine
        if m is None or m.status["state"] is None:
            return False, "Not connected"
        if m.busy:
            return False, "Machine busy"
        if m.status["state"] not in MANUAL_OK:
            return False, "Machine not ready"
        if m.homed is None or not all(m.homed[:3]):
            return False, "Home the machine first: probing moves to the travel limits."
        return True, ""

    def start(self, diameter=None, save=False):
        """diameter: the answer to ask_diameter() (mm), when needs_diameter(); save: its checkbox.
        Returns None or a message. MOVES THE MACHINE: air-cut test first."""
        ok, why = self.can_start()
        if not ok:
            return why
        dia = self.tool_diameter()[0]
        if diameter is not None and diameter > 0:
            dia = float(diameter)
            if not self.tooling.probe_uses_diameter():
                self.diameter = dia                  # the typed-in one: remembered
            elif save:
                msg = self.tooling.save_current_diameter(dia)
                if msg:
                    return msg
        if dia <= 0 and self.mode != "Z":
            return "Enter the tool diameter."
        rpm = self.reverse_rpm()
        if rpm and self.store.get("spindle_mode") not in REVERSIBLE:
            return ("Reverse spin while probing needs a VFD spindle: turn it off in Setup → "
                    "General → Probe, or set the Spindle Mode.")
        if self.mode in CENTER_MODES:
            cls = RodCenter if self.mode == "ROD" else HoleCenter
            try:
                r = cls(self.store, self.round_diameter(), dia, reverse_rpm=rpm)
            except ValueError as e:
                return str(e)
        else:
            r = Probing(self.store, self.mode, self.source, self.corner, dia, reverse_rpm=rpm)
        try:
            self.machine.run_routine(r)
        except RuntimeError as e:
            return str(e)
        self.routine = r
        self.result = None
        self.shifts = {}
        self._probe_tool = dia
        if self.mode != "Z":
            self.corner_touches = None       # the stock or the zero may have moved
            # a new X / Y zero: the stock rotation belongs to the old one (the screen said so)
            self.rotation.clear()
        return None

    # ------------------------------------------------------------ center by hand

    def hand_begin(self):
        """Start opens the guide. Returns None or a message. Nothing moves."""
        why = self.hand.begin(self.mode == "ROD")
        if why is None:
            self.result, self.shifts = None, {}
        return why

    def hand_cancel(self):
        self.hand.cancel()
        self.result = None

    def hand_use(self):
        """X0 Y0 at the marked center (nothing moves). Returns None or a message."""
        h = self.hand
        if h.fit is None:
            return "Mark the points first."
        why = h.why_not()
        if why:
            return why
        text = "%s center set as X0 Y0." % h.what().capitalize()
        if h.fit["diameter"] is not None:
            text += " Diameter %.3f mm." % h.fit["diameter"]
        r = SetCenter(self.store, h.fit["center"], text)
        try:
            self.machine.run_routine(r)
        except RuntimeError as e:
            return str(e)
        self.routine = r
        self.result, self.shifts = None, {}
        self.corner_touches = None           # a new X / Y zero, as after a probe
        self.rotation.clear()
        return None

    # ------------------------------------------------------------ stock rotation

    @property
    def angle_touch1(self):
        return self.angle_pts[1]

    def _corner_touch(self, edge):
        """The last corner probe's touch on `edge`, if it can be position 1 now (same source and
        tool diameter), else None."""
        ct = self.corner_touches
        if not ct or ct["source"] != self.source or edge not in ct["edges"]:
            return None
        now = self.tool_diameter()[0] or 0.0
        if now > 0 and abs(ct["tool"] - now) > 1e-6:
            return None                      # another bit: its radius wouldn't cancel
        return ct["edges"][edge]

    def _load_edge(self):
        """Fresh touches for the chosen edge: position 1 from the corner probe when it has one."""
        t1 = self._corner_touch(self.angle_edge)
        self.angle_pts = {1: t1, 2: None}
        self.angle_from_corner = t1 is not None
        self.angle_target = 2 if t1 is not None else 1
        self.angle_pending = None
        self.angle_error = None

    def angle_begin(self):
        self.angle_on = True
        ct = self.corner_touches
        if ct and self.angle_edge not in ct["edges"]:
            # an edge at the probed corner: the front / back one first, else the side
            for e in sorted(ct["edges"], key=lambda e: edge_axis(e) != "Y"):
                if self._corner_touch(e) is not None:
                    self.angle_edge = e
                    break
        if self.angle_edge not in self.angle_edges_allowed():
            self.angle_edge = self.angle_edges_allowed()[0]
        self._load_edge()
        self.result = None
        self.shifts = {}

    def angle_cancel(self):
        self.stop()
        self.angle_on = False
        self.angle_pts = {1: None, 2: None}
        self.angle_target = 1
        self.angle_from_corner = False
        self.angle_pending = None
        self.angle_error = None

    def angle_edges_allowed(self):
        """The edges Measure may use: after a corner probe whose touch can be position 1, only
        the two edges meeting at that corner (owner, 2026-12-17); otherwise all four."""
        ct = self.corner_touches
        if ct:
            edges = [e for e in EDGES if e in ct["edges"] and self._corner_touch(e) is not None]
            if edges:
                return tuple(edges)
        return EDGES

    def set_angle_edge(self, edge):
        if self.running() or self.angle_pending is not None or \
                edge not in self.angle_edges_allowed():
            return
        self.angle_edge = edge
        self.store.set("angle_edge", edge)
        self._load_edge()

    def angle_select(self, n):
        """The owner tapped position 1 or 2: Touch probes that one next."""
        if n in (1, 2) and not self.running() and self.angle_pending is None:
            self.angle_target = n

    def angle_step(self):
        """The position Touch probes next (1 or 2)."""
        return self.angle_target

    def angle_corner(self, n=None):
        """The corner at the end of the edge where position n (default: the next) is, e.g. 'FR'
        for position 2 on the front edge when 1 is at the left end."""
        n = n or self.angle_target
        end = self.angle_end()
        if n == 2:
            end = {"L": "R", "R": "L", "F": "B", "B": "F"}[end]
        side = {"front": "F", "back": "B", "left": "L", "right": "R"}[self.angle_edge]
        return side + end if edge_axis(self.angle_edge) == "Y" else end + side

    def angle_lowers(self):
        """True when Touch will first lower the bit (it is above the top of what it touches and
        Z is set), as the route animation then shows."""
        m = self.machine
        if m is None:
            return False
        plan = probing_plan(self.source, self.angle_corner(), self.store.get("probe_dimensions"),
                            self.store)
        return single_lower_to(m, plan, float(m.status["mpos"][2])) is not None

    def angle_sequence(self):
        """The route Touch will drive, for the confirmation's animation: an X only / Y only
        touch at the position's end of the edge. Nothing is set, so no zero is drawn."""
        dia = self.tool_diameter()[0] or 6.35
        seq = seqmod.build(edge_axis(self.angle_edge), self.source, self.angle_corner(), dia,
                           self.store.get("probe_dimensions"), settings=self.store,
                           lower_first=self.angle_lowers())
        seq.origin = None
        return seq

    def angle_end(self):
        """Which end of the edge position 1 is at: 'L' / 'R' on the front / back edge, 'F' / 'B'
        on the left / right one. The corner of the last corner probe, else the chosen corner."""
        corner = (self.corner_touches or {}).get("corner") or self.corner
        return corner[1] if edge_axis(self.angle_edge) == "Y" else corner[0]

    def xy_zero_unset(self):
        """True when the active X and Y work offsets are both 0 (no X0 Y0 set): the rotation
        turns jobs about X0 Y0, so it should be set first."""
        off = getattr(self.machine, "work_offset", None)
        return off is not None and abs(off[0]) < 1e-6 and abs(off[1]) < 1e-6

    def angle_description(self):
        edge = EDGE_NAMES[self.angle_edge]
        block = self.source == "block"
        end = {"L": "left", "R": "right", "F": "front", "B": "back"}[self.angle_end()]
        other = {"L": "right", "R": "left", "F": "back", "B": "front"}[self.angle_end()]
        if self.angle_step() == 1:
            first = ("Set X0 Y0 first (the job turns about it), then measure. "
                     if self.xy_zero_unset() else "")
            return first + ("Position 1: block flush with the %s at its %s end, bit beside it, low "
                            "enough to touch it." % (edge, end) if block else
                            "Position 1: bit beside the %s at its %s end, low enough to touch it."
                            % (edge, end))
        if self.angle_from_corner and self.angle_pts[2] is None:
            head = "Position 1 = your corner probe. "
        elif self.angle_pts[1] is not None:
            head = "Position 1 done. "
        else:
            head = ""
        return head + ("Slide the block to the %s end of the %s (same way round, flush), bit "
                       "beside it, then Touch 2. Farther apart is more accurate." % (other, edge)
                       if block else
                       "Jog the bit beside the %s end of the %s, then Touch 2. Farther apart is "
                       "more accurate." % (other, edge))

    def angle_touch(self):
        """Runs the next touch. Returns None or a message. MOVES THE MACHINE: air-cut test first."""
        ok, why = self.can_start()
        if not ok:
            return why
        rpm = self.reverse_rpm()
        if rpm and self.store.get("spindle_mode") not in REVERSIBLE:
            return ("Reverse spin while probing needs a VFD spindle: turn it off in Setup → "
                    "General → Probe, or set the Spindle Mode.")
        r = EdgeTouch(self.store, self.angle_edge, self.source, self.tool_diameter()[0],
                      reverse_rpm=rpm, corner=self.angle_corner())
        try:
            self.machine.run_routine(r)
        except RuntimeError as e:
            return str(e)
        self.routine = r
        self.result = None
        self.angle_error = None
        return None

    def _angle_done(self, r, ok, message):
        if not ok or r.touch is None:
            self.result = (False, message or "Probing failed")
            return
        n = self.angle_target
        self.angle_pts[n] = r.touch
        if n == 1:
            self.angle_from_corner = False
        if self.angle_pts[1] is None or self.angle_pts[2] is None:
            self.angle_target = 1 if self.angle_pts[1] is None else 2
            self.result = (True, "Position %d done." % n)
            return
        try:
            deg, span = edge_angle(self.angle_edge, self.angle_pts[1], self.angle_pts[2])
        except ValueError as e:
            self.angle_error = str(e)
            self.result = (False, str(e))
            self.angle_target = 2
            return
        self.angle_pending = (deg, span)
        self.result = (True, "Measured %s." % self.rotation.fmt(deg))

    def angle_confirm(self):
        """The owner accepted the measured angle: it becomes the stock rotation."""
        if self.angle_pending is None:
            return
        deg, span = self.angle_pending
        m = self.machine
        self.rotation.set(deg, self.angle_edge, span, getattr(m, "work_offset", None))
        self.angle_on = False
        self.angle_pts = {1: None, 2: None}
        self.angle_pending = None
        self.result = (True, "Stock rotation set: %s." % self.rotation.fmt(deg))

    def angle_reject(self):
        """Cancel on the result: nothing changes; measure again (position 1 from the corner probe
        again when it has one; tap 1 to probe it instead)."""
        self._load_edge()
        self.result = None

    def stop(self):
        m = self.machine
        if m is not None and self.routine is not None and m.routine is self.routine:
            m.abort()

    def running(self):
        m = self.machine
        return self.routine is not None and m is not None and m.routine is self.routine

    def status(self):
        if self.running():
            return self.routine.status
        if self.result:
            return self.result[1]
        return ""

    def on_event(self, kind, **info):
        self.hand.on_event(kind, info)
        if kind == "routine_done" and info.get("name") == "probing" and \
                isinstance(self.routine, EdgeTouch):
            r, self.routine = self.routine, None
            self._angle_done(r, info["ok"], info.get("message", ""))
            return
        if kind == "routine_done" and info.get("name") == "probing" and self.routine is not None:
            r, self.routine = self.routine, None
            if isinstance(r, SetCenter) and info["ok"]:
                self.hand.cancel()             # done; after a failure the points are still there
            self.shifts = dict(getattr(r, "shifts", {})) if info["ok"] else {}
            if info["ok"] and isinstance(r, Probing) and r.mode in ("XYZ", "X", "Y"):
                edges = corner_edges(r.corner)
                pts = {edges[a]: pt for a, pt in getattr(r, "touches", {}).items() if a in edges}
                if pts:
                    self.corner_touches = dict(corner=r.corner, source=r.source,
                                               tool=getattr(self, "_probe_tool", r.tool_diameter),
                                               edges=pts)
            if info["ok"] and hasattr(r, "summary"):
                self.result = (True, "Done. " + r.summary())
            elif info["ok"]:
                vals = ", ".join("%s%s" % (a, "0" if abs(v) < 1e-9 else "=%g" % v)
                                 for a, v in sorted(r.results.items()))
                self.result = (True, "Done. Set %s at the touched point%s." %
                               (vals, "s" if len(r.results) > 1 else ""))
            else:
                self.result = (False, info.get("message", "Probing failed"))

    def shift_text(self, imperial=False):
        """After a run: how far each probed axis's position moved, 'X +0.120   Y -0.050   Z +0.300 mm'
        (only the axes that run set; '' when there's nothing to show)."""
        if not self.shifts or self.running():
            return ""
        unit, k, nd = ("in", 1 / 25.4, 4) if imperial else ("mm", 1.0, 3)
        parts = ["%s %+.*f" % (a, nd, self.shifts[a] * k) for a in "XYZ" if a in self.shifts]
        return "Moved from old position:  " + "   ".join(parts) + " " + unit

    # ------------------------------------------------------------ probe test

    def poll_input(self):
        m = self.machine
        if m is not None and not m.busy:
            m.request_probe_state()

    def touching(self):
        m = self.machine
        return None if m is None else m.probe_input
