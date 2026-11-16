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

Each move has a timeout (travel time at the set speed + 10 s), so a missing STEPPERS_STOPPED can't
hang the screen. Back-offs go at speed 0 (the controller's default).

TODO(hw): which IDENT hardware type the owner's Redline reports, and that 0x20 distances are mm.
MOVES THE MACHINE: air-cut test with the spindle unplugged first.
"""
from . import Routine
from .. import protocol as P
from ..settings import Hardware

# axis -> (index, switch bits, sensor backoff, coarse backoff, fine move, sign toward the switch)
AXES = {
    "X": (0, (0,), 10.0, 5.0, -15.0),
    "Y": (1, (1, 2), 10.0, 5.0, -15.0),
    "Z": (2, (3,), -10.0, -5.0, 15.0),
    "A": (3, (4,), -30.0, -5.0, 20.0),
}
NEXT_AXIS = {"Z": "X", "X": "Y", "Y": "A"}


def _vec(index, value):
    v = [0.0] * 4
    v[index] = value
    return v


class Homing(Routine):
    NAME = "homing"
    SYSTEM_MODE = P.SystemMode.HOMING

    def __init__(self, settings, axis="all", rotary=True):
        super().__init__(settings)
        self.allow_rotary = rotary    # False: never home A, whatever rotary_enable says
        self.home_all = axis == "all"
        self.axis = "Z" if self.home_all else axis
        self.switches = None          # latest HOME_SWITCHES (5 bools), None = not fresh
        self.done_axes = []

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
        return abs(distance) / (speed / 60.0) + 10.0

    # ------------------------------------------------------------ state machine

    def service(self):
        st = self.state
        i, bits, sensor_back, coarse_back, fine_move = AXES[self.axis]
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
            if self.switch_any():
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
        elif st == "COARSE_START":
            self.status = "Homing %s: coarse" % self.axis
            self.stall_threshold("coarse")
            self.m.send(P.home_axis(i))
            travel = self.cfg("axis_max_travel")
            speed = abs(self.cfg("axis_home_coarse")[i])
            if self.axis in "XY":
                dist = -1 * travel[i] - 25
            elif self.axis == "Z":
                dist = -1 * travel[i] + 5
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
            self.status = "Homing %s: fine" % self.axis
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
            if not self.found(sw_hw, "fine"):
                return
            self.done_axes.append(self.axis)
            nxt = NEXT_AXIS.get(self.axis) if self.home_all else None
            if nxt == "A" and not self.rotary():
                nxt = None
            if nxt:
                self.axis = nxt
                self.switches = None
                self.state = "START"
            else:
                self.finish(True, "Homing complete")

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
