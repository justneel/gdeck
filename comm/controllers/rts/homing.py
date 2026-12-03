"""Homing on the stock firmware, run step by step from the Pi.

Order for "all": Z, X, Y, then A when the rotary axis is enabled. Per axis:
  1. Sensor check (switch hardware only, IDENT type 2): if the switch is already pressed, back off
     (X +10, Y +10, Z -10, A -30 mm/deg) first.
  2. Coarse: (stepper hardware: stall threshold #27 = stall_threshold_coarse) 0x10 <axis>, then
     0x20 toward the switch over the whole travel + 25 mm (Z: travel + 5, A: 360 deg) at
     |axis_home_coarse|.
  3. Check: switch hardware: the switch must be pressed (Y: both Y1 and Y2); otherwise the
     controller must report the axis homed (stall detected). Back off 5 mm.
  4. The switch must have released (switch hardware). Fine: stall threshold fine, 0x10 again,
     0x20 15 mm toward the switch (A 20 deg) at |axis_home_fine|; check as in 3.
The controller sets the axis position when it sees the switch / stall (it marks the axis homed).

Ours (forum request, 2026-11-25): "X and Y travel home together". In Home all, when X and Y are
still homed from before (so their machine position is known) and setting `home_xy_together` is
on, after Z is done X and Y move together (0x20, one diagonal move at half the slower axis's top
speed) to home.xy_clearance (20 mm) from the home end of their travel (axis_min_travel), then each homes as
usual over the short distance left. RTS-X homes them one after the other over the full travel.
Skipped (normal homing) when either axis isn't homed, the position moved since homing began, or
both are already that close. The controller can only home one axis at a time (0x10 takes one),
so this is the part that can be shared.

Ours (owner, 2026-11-25): after Exit's "Park near home first" (ui MachinePanel.park_near_home)
the machine sits at the coarse back-off distance (5 mm) from each home end, where the fine pass
normally starts. The UI remembers that and passes `parked` (axes) to the next homing: those axes
skip the coarse seek and run the fine pass (slow, 15 mm) straight away. If it finds no switch /
stall within those 15 mm (the machine was moved while off), that axis homes the usual way, coarse
at full speed. Each parked axis gets one quick try.

Ours (owner, 2026-12-03): `slow_only` (the automatic homing after power-on, ui/autohome.py) keeps
every move to the slow pass: each axis must be parked, and an axis whose slow pass finds nothing,
whose switch is already pressed at the start (the switch back-off runs at the controller's default
speed), or that isn't parked fails the homing instead of falling back to the fast seek. X and Y
never travel together.

Each move has a timeout (travel time at the set speed + 10 s), so a missing STEPPERS_STOPPED can't
hang the screen. Back-offs go at speed 0 (the controller's default).

TODO(hw): which IDENT hardware type the owner's Redline reports, and that 0x20 distances are mm.
MOVES THE MACHINE: air-cut test with the spindle unplugged first.
"""
from ... import params as PARAMS
from ...routines import Routine
from . import protocol as P
from .settings import Hardware

# axis -> (index, switch bits, sensor backoff, coarse backoff, fine move); the move's sign is toward
# the switch for the fine move. X / Y / Z distances are Setup > Parameters > Homing (moves());
# these are their defaults. A (rotary, not in this version) keeps fixed values.
AXES = {
    "X": (0, (0,), 10.0, 5.0, -15.0),
    "Y": (1, (1, 2), 10.0, 5.0, -15.0),
    "Z": (2, (3,), -10.0, -5.0, 15.0),
    "A": (3, (4,), -30.0, -5.0, 20.0),
}
NEXT_AXIS = {"Z": "X", "X": "Y", "Y": "A"}


def moves(axis, settings=None):
    """(sensor back-off, coarse back-off, fine move), signed, for one axis."""
    _i, _bits, sensor, coarse, fine = AXES[axis]
    if axis == "A":
        return sensor, coarse, fine
    g = "z" if axis == "Z" else "xy"

    def P(name, sign):
        return (1 if sign > 0 else -1) * PARAMS.value("home.%s_%s" % (name, g), settings)
    return P("switch_backoff", sensor), P("backoff", coarse), P("fine", fine)


def _vec(index, value):
    v = [0.0] * 4
    v[index] = value
    return v


class Homing(Routine):
    NAME = "homing"
    SYSTEM_MODE = P.SystemMode.HOMING

    def __init__(self, settings, axis="all", rotary=True, parked="", slow_only=False):
        super().__init__(settings)
        self.parked = set(parked)     # axes parked near home before power-off: try fine first
        self.slow_only = slow_only    # never move faster than the slow pass: fail instead
        self.quick = False            # the current axis's fine pass is the parked quick try
        self.quick_axes = []          # axes homed by the quick try
        self.allow_rotary = rotary    # False: never home A, whatever rotary_enable says
        self.home_all = axis == "all"
        self.axis = "Z" if self.home_all else axis
        self.switches = None          # latest HOME_SWITCHES (5 bools), None = not fresh
        self.done_axes = []
        self.xy_start = None          # (x, y) machine position at the start, if X and Y were homed
        self.xy_moved = False         # the shared X/Y move was made

    # ------------------------------------------------------------ events

    def on_event(self, kind, **info):
        if kind == "home_switches":
            self.switches = info["switches"]

    def attach(self, machine):
        super().attach(machine)
        if machine.status["state"] not in (P.MachState.IDLE, P.MachState.SPINDLE_ERROR, None):
            self.fail("Machine not ready")
            return
        errs = machine.motor_errors
        axes = ("ZXYA" if self.rotary() else "ZXY") if self.home_all else self.axis
        if errs:
            for a in axes:          # motor error bits use the switch numbering (X, Y1, Y2, Z, A)
                if any(errs[b] for b in AXES[a][1]):
                    self.fail("Unable to home: axis %s is in error state." % a)
                    return
        h = machine.homed
        if self.home_all and h and h[0] and h[1] and self.cfg("home_xy_together") \
                and not self.slow_only:
            self.xy_start = tuple(machine.status["mpos"][:2])
        self.enter_mode()
        self.set_timeout(2, "Failed to enter homing mode")
        self.state = "START"
        self.status = "Homing %s" % ("all axes" if self.home_all else self.axis)

    # ------------------------------------------------------------ helpers

    def rotary(self):
        return self.allow_rotary and bool(self.cfg("rotary_enable"))

    def hw(self):
        return self.m.hardware

    def switch_on(self):
        """The current axis's switch(es) pressed (Y: both)."""
        _, bits, *_ = AXES[self.axis]
        return all(self.switches[b] for b in bits)

    def switch_any(self):
        _, bits, *_ = AXES[self.axis]
        return any(self.switches[b] for b in bits)

    def homed_flag(self):
        h = self.m.homed
        return bool(h and h[AXES[self.axis][0]])

    def need_switches(self):
        if self.switches is None:
            self.m.send(P.request_homed())          # answered first, so homed is fresh too
            self.m.send(P.request_home_switches())
            return True
        return False

    def stall_threshold(self, which):
        if self.hw() == Hardware.STEPPER and self.axis != "A":
            i = AXES[self.axis][0]
            self.m.send(P.modify_setting(27, i, int(self.cfg("stall_threshold_" + which)[i])))

    def travel_timeout(self, distance, speed):
        speed = abs(speed) or 1000.0
        return abs(distance) / (speed / 60.0) + self.param("home.timeout_margin")

    # ------------------------------------------------------------ state machine

    def service(self):
        st = self.state
        if st in ("XY_TOGETHER", "XY_TRAVEL"):
            self.service_xy_together()
            return
        i, bits = AXES[self.axis][:2]
        sensor_back, coarse_back, fine_move = moves(self.axis, self.settings)
        sw_hw = self.hw() == Hardware.EXTERNAL
        if st == "START":
            if not self.in_system_mode():
                self.enter_mode()
                return
            if sw_hw and self.need_switches():
                return
            self.state = "SENSOR_CHECK" if sw_hw else "COARSE_START"
            self.set_timeout(30, "Homing timed out")
        elif st == "SENSOR_CHECK":
            if self.switch_any() and self.slow_only:
                self.fail("Homing %s: its switch is already pressed, so the machine isn't where it "
                          "was parked. Home from the Machine screen." % self.axis)
            elif self.switch_any():
                self.status = "Homing %s: backing off the switch" % self.axis
                self.move_by(*_vec(i, sensor_back))
                self.state = "SENSOR_BACKOFF"
                self.set_timeout(self.travel_timeout(sensor_back, 0), "Failed to back off %s" % self.axis)
            else:
                self.state = "COARSE_START"
        elif st == "SENSOR_BACKOFF":
            if self.steppers_running:
                return
            self.state = "COARSE_START"
        elif st == "COARSE_START" and self.axis in self.parked:
            self.parked.discard(self.axis)
            self.quick = True
            self.state = "FINE_START"
        elif st == "COARSE_START" and self.slow_only:
            self.fail("Homing %s: not at the parked spot (no switch / stall within the slow pass). "
                      "Home from the Machine screen." % self.axis)
        elif st == "COARSE_START":
            self.quick = False
            self.status = "Homing %s: coarse" % self.axis
            self.stall_threshold("coarse")
            self.m.send(P.home_axis(i))
            travel = self.cfg("axis_max_travel")
            speed = abs(self.cfg("axis_home_coarse")[i])
            if self.axis in "XY":
                dist = -1 * travel[i] - self.param("home.overtravel_xy")
            elif self.axis == "Z":
                dist = -1 * travel[i] + self.param("home.overtravel_z")
            else:
                dist = 360.0
            self.move_by(*_vec(i, dist), speed)
            self.switches = None
            self.state = "COARSE_HOMING"
            self.set_timeout(self.travel_timeout(dist, speed), "Homing %s: no switch / stall found" % self.axis)
        elif st == "COARSE_HOMING":
            if self.steppers_running or self.need_switches():
                return
            if not self.found(sw_hw, "detect"):
                return
            self.move_by(*_vec(i, coarse_back))
            self.switches = None
            self.state = "COARSE_BACKOFF"
            self.set_timeout(self.travel_timeout(coarse_back, 0), "Failed to back off %s" % self.axis)
        elif st == "COARSE_BACKOFF":
            if self.steppers_running or self.need_switches():
                return
            if (sw_hw or self.axis == "A") and self.switch_any():
                which = self.axis
                if self.axis == "Y":
                    which = "Y1" if self.switches[1] else "Y2"
                self.fail("Failed to back off %s home sensor" % which)
                return
            self.state = "FINE_START"
        elif st == "FINE_START":
            if not self.in_system_mode():
                self.enter_mode()
                return
            self.status = "Homing %s: %s" % (self.axis, "slow from parked" if self.quick else "fine")
            self.stall_threshold("fine")
            self.m.send(P.home_axis(i))
            speed = abs(self.cfg("axis_home_fine")[i])
            self.move_by(*_vec(i, fine_move), speed)
            self.switches = None
            self.state = "FINE_HOMING"
            self.set_timeout(self.travel_timeout(fine_move, speed), "Homing %s: fine pass failed" % self.axis)
        elif st == "FINE_HOMING":
            if self.steppers_running or self.need_switches():
                return
            if self.quick:
                self.quick = False
                if not self.hit(sw_hw):
                    # Not where it was parked: home this axis the usual way, at full speed.
                    self.status = "Homing %s: not at the parked spot, full homing" % self.axis
                    self.switches = None
                    self.state = "COARSE_START"
                    return
                self.quick_axes.append(self.axis)
            elif not self.found(sw_hw, "fine"):
                return
            self.done_axes.append(self.axis)
            nxt = NEXT_AXIS.get(self.axis) if self.home_all else None
            if nxt == "A" and not self.rotary():
                nxt = None
            if nxt:
                self.axis = nxt
                self.switches = None
                self.state = "XY_TOGETHER" if nxt == "X" else "START"
            else:
                self.finish(True, "Homing complete")

    def xy_move(self):
        """(dx, dy) for the shared X/Y move, or None to home them the usual way."""
        if self.xy_start is None or self.xy_moved:
            return None
        x, y = self.mpos[:2]
        if abs(x - self.xy_start[0]) > 0.5 or abs(y - self.xy_start[1]) > 0.5:
            return None           # position changed since homing began: don't trust it
        lo_t, hi_t = self.cfg("axis_min_travel"), self.cfg("axis_max_travel")
        d = []
        for i, p in ((0, x), (1, y)):
            target = min(lo_t[i], hi_t[i]) + self.param("home.xy_clearance")
            d.append(target - p if p > target + 1.0 else 0.0)
        return tuple(d) if any(d) else None

    def service_xy_together(self):
        if self.state == "XY_TOGETHER":
            d = self.xy_move()
            if d is None:
                self.state = "START"
                return
            vel = self.cfg("axis_velocity")
            speed = min(abs(vel[0]), abs(vel[1])) * self.param("home.xy_speed_pct") / 100.0 or 1000.0
            self.status = "Homing: X and Y travel home together"
            self.xy_moved = True
            self.move_by(d[0], d[1], 0.0, 0.0, speed)
            self.state = "XY_TRAVEL"
            self.set_timeout(self.travel_timeout(max(abs(d[0]), abs(d[1])) * 1.5, speed),
                             "Homing: X and Y move didn't finish")
        elif self.state == "XY_TRAVEL":
            if self.steppers_running:
                return
            self.state = "START"

    def hit(self, sw_hw):
        """found() without failing: the switch is pressed / the controller saw the stall."""
        if sw_hw or self.axis == "A":
            return self.switch_on()
        return self.homed_flag()

    def found(self, sw_hw, phase):
        """After a homing move: did it hit the switch / stall? Fails the routine if not."""
        if sw_hw or self.axis == "A":
            if self.switch_on():
                return True
            if self.axis == "Y" and sw_hw:
                miss = [n for n, b in (("Y1", 1), ("Y2", 2)) if not self.switches[b]]
                self.fail("Failed to detect %s home %s" % (" and ".join(miss),
                                                          "switches" if len(miss) > 1 else "switch"))
            else:
                self.fail("Failed to detect %s home switch" % self.axis)
            return False
        if self.homed_flag():
            return True
        self.m.send(P.request_homed())
        self.fail("Failed to detect %s stall" % self.axis)
        return False
