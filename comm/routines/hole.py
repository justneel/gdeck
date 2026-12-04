"""Hole center: find the center of a round hole by touching its wall, and set X0 Y0 there.
Needs a conductive workpiece (or a hole in a conductive block):
probe clip on the bit, ground lead on the workpiece.

The user jogs the bit into the hole, roughly in the middle, below the top edge. Then, at the
height it was left at:
  1. X pass: touch the +X wall (coarse search, back off, fine re-touch), go back to the start,
     touch the -X wall; move to the midpoint. The midpoint of any chord parallel to X lies on the
     center line, so after this X is exact (wherever Y was).
  2. Y pass, the same, from that X: gives the exact Y center and the real Y diameter.
  3. X pass again from the center: the real X diameter (the first pass only measured a chord).
  4. Move to the center; G10 L20 sets X0 and Y0 there. Z is not touched; the bit stays in the hole.
Diameter = distance between the bit centers at the two touches + the tool diameter. The tool
diameter cancels out of the center, so a wrong one only spoils the reported size.

Each search goes at most `hole_diameter` mm from where the pass starts (and never past the travel
limits): if the wall isn't there the routine stops instead of driving on. Same speeds as the
corner probe (probe_coarse / probe_fine).
reverse_rpm > 0 (ours): the bit spins in reverse (so it can't cut) during each search move only;
the spindle goes off the moment the probe touches, and the routine waits for it to stop at the end.
CHANGES MOTION AND OFFSETS: air-cut test with the spindle unplugged before real use.
"""
from . import Routine
from .. import state as P

PASSES = (0, 1, 0)     # X, Y, X again


class HoleCenter(Routine):
    NAME = "probing"
    SYSTEM_MODE = P.SystemMode.PROBING

    def __init__(self, settings, hole_diameter, tool_diameter=0.0, reverse_rpm=0):
        super().__init__(settings)
        self.reverse_rpm = int(reverse_rpm or 0)
        self.hole_diameter = float(hole_diameter or 0.0)
        self.tool_diameter = float(tool_diameter or 0.0)
        gap = self.hole_diameter - self.tool_diameter
        if self.hole_diameter <= 0:
            raise ValueError("Enter the approximate hole diameter.")
        if self.tool_diameter <= 0:
            raise ValueError("Enter the tool diameter.")
        min_gap = self.param("hole.min_gap")       # room to back off (Setup > Parameters)
        if gap < min_gap:
            raise ValueError("The hole must be at least %g mm wider than the bit." % min_gap)
        self.backoff = (self.param("hole.backoff") if gap >= self.param("hole.small_gap")
                        else self.param("hole.small_backoff"))
        self.search = self.hole_diameter
        self.probe_result = None
        self.coarse_start = 0.0               # where the current coarse search began (axis position)
        self.back = self.backoff              # the back-off actually used (never more than the search moved)
        self.shifts = {}                      # axis -> new work position minus the old, mm
        self.results = {}                # axis letter -> value set (G10 L20)
        self.diameters = {}              # axis letter -> measured diameter, mm
        self.center = None               # machine (x, y) of the center
        self.pass_i = 0
        self.direction = +1
        self.origin = None               # machine (x, y, z, a) the current pass starts from
        self.touch = {}                  # direction -> bit center at contact (machine, pass axis)

    def on_event(self, kind, **info):
        if kind == "probe":
            self.probe_result = info["ok"]
            self.spin_stop()

    def attach(self, machine):
        super().attach(machine)
        if machine.status["state"] not in (P.MachState.IDLE, P.MachState.SPINDLE_ERROR, None):
            self.fail("Machine not ready")
            return
        self.state = "START"
        self.status = "Finding the hole center"
        self.stale_pos()
        self.set_timeout(2, "Failed to read machine position")

    # ------------------------------------------------------------ helpers

    @property
    def axis(self):
        return PASSES[min(self.pass_i, len(PASSES) - 1)]

    def arm(self):
        self.probe_result = None
        self.enter_mode()         # probe_to / probe_by then send the G38.3 line

    def set_axis(self, axis, value):
        value = round(float(value), 3)
        self.shifts["XYZ"[axis]] = round(value - self.work_pos(axis), 3)    # how far zero moved
        self.set_work(axis, value)
        self.results["XYZ"[axis]] = value

    def at(self, base, axis, value):
        p = list(base)
        p[axis] = round(value, 3)
        return p

    def search_target(self, axis, start, d):
        t = start + d * self.search
        lo, hi = self.cfg("axis_min_travel")[axis], self.cfg("axis_max_travel")[axis]
        lo, hi = min(lo, hi), max(lo, hi)
        return max(lo, min(hi, t))

    def summary(self):
        d = self.diameters
        return "Hole center set as X0 Y0. Diameter %s." % ", ".join(
            "%s %.3f mm" % (a, d[a]) for a in "XY" if a in d)

    # ------------------------------------------------------------ state machine

    def service(self):
        st, mp = self.state, self.mpos
        ax, d = self.axis, self.direction
        coarse, fine = abs(self.cfg("probe_coarse")) or 1.0, abs(self.cfg("probe_fine")) or 1.0
        name = "XY"[ax]

        if st == "START":
            if not self.in_system_mode():
                self.enter_mode()
                return
            if self.need_pos():
                return
            # The controller forgets its tool diameter at power-off and refuses to probe without one
            # ("invalid diameter"), so it is always sent (it is never guessed: the UI asks).
            self.m.set_tool_diameter(self.tool_diameter)
            self.origin = list(mp)
            self.state = "COARSE"
        elif st == "COARSE":
            if self.steppers_running or self.need_pos() or not self.spin_ready():
                return
            self.status = "Probing %s%s wall" % ("+" if d > 0 else "-", name)
            target = self.search_target(ax, mp[ax], d)
            if (target - mp[ax]) * d <= 0:
                self.fail("At the %s travel limit: can't search for the wall" % name)
                return
            self.coarse_start = mp[ax]
            self.arm()
            self.probe_to(*self.at(mp, ax, target)[:3], coarse)
            self.set_timeout(abs(target - mp[ax]) / (coarse / 60.0) + 2,
                             "No %s wall found within %g mm" % (name, self.search))
            self.state = "WAIT_COARSE"
        elif st == "WAIT_COARSE":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("No %s wall found within %g mm: is the bit in the hole, below its top "
                          "edge, and the hole diameter right?" % (name, self.search))
                return
            self.stale_pos()
            self.state = "BACK"
        elif st == "BACK":
            if self.need_pos():
                return
            self.back = self.backoff_for(self.backoff, mp[ax] - self.coarse_start)
            self.backoff_move(*self.at(mp, ax, mp[ax] - d * self.back))
            self.stale_pos()
            self.state = "FINE"
            self.set_timeout(self.backoff_timeout(self.back, self.param("probe.move_timeout")),
                             "Failed to back off the %s wall" % name)
        elif st == "FINE":
            if self.steppers_running or self.need_pos() or not self.spin_ready():
                return
            dist = self.back + self.param("hole.fine_extra")
            self.arm()
            self.probe_to(*self.at(mp, ax, mp[ax] + d * dist)[:3], fine)
            self.set_timeout(dist / (fine / 60.0) + 2, "Failed to touch the %s wall" % name)
            self.state = "WAIT_FINE"
        elif st == "WAIT_FINE":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("Lost the %s wall on the slow touch" % name)
                return
            self.stale_pos()
            self.state = "RECORD"
            self.set_timeout(2, "Failed to read machine position")
        elif st == "RECORD":
            if self.need_pos():
                return
            self.touch[d] = mp[ax]
            if d > 0:                       # back to the pass's start, then the other wall
                self.direction = -1
                self.backoff_move(*self.at(self.origin, 2, mp[2]), key="probe.return_speed")
                self.stale_pos()
                self.state = "COARSE"
                self.set_timeout(self.backoff_timeout(mp[ax] - self.origin[ax],
                                                      self.param("hole.move_timeout"),
                                                      "probe.return_speed"),
                                 "Failed to return to the start point")
                return
            span = self.touch[+1] - self.touch[-1]
            if span <= 0:
                self.fail("The %s touches don't make sense (span %.3f mm)" % (name, span))
                return
            mid = (self.touch[+1] + self.touch[-1]) / 2
            self.diameters[name] = round(span + self.tool_diameter, 3)
            self.origin = self.at(self.origin, ax, mid)
            self.backoff_move(*self.at(self.origin, 2, mp[2]), key="probe.return_speed")
            self.stale_pos()
            self.set_timeout(self.backoff_timeout(mp[ax] - mid, self.param("hole.move_timeout"),
                                                  "probe.return_speed"),
                             "Failed to move to the %s center" % name)
            self.pass_i += 1
            self.direction = +1
            self.touch = {}
            self.state = "COARSE" if self.pass_i < len(PASSES) else "SET"
        elif st == "SET":
            if self.steppers_running or self.need_pos() or not self.spun_down():
                return
            self.center = (mp[0], mp[1])
            self.set_axis(0, 0.0)
            self.set_axis(1, 0.0)
            self.finish(True, self.summary())
