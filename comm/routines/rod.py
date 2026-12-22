"""Rod center: find the center of a round rod (or boss) standing up, from the outside, and set
X0 Y0 there. Needs a conductive rod: probe clip on the bit, ground lead on the rod.

The user puts the bit over the rod, roughly in the middle, and enters its approximate diameter:
  1. Z: touch the top (coarse, back off, fine). Only used to know how high the rod is: Z zero is
     not changed. The search goes at most rod.top_search down.
  2. X pass: up, out past the +X side (half the diameter + tool radius + rod.clearance), down
     beside it to rod.depth below the top, touch it (coarse, back off, fine), out, up, over to the
     -X side, the same. The midpoint is the center line, as in a hole (comm/routines/hole.py).
  3. Y pass the same from that X: exact Y center and the real Y diameter.
  4. X pass again through the center: the real X diameter.
  5. Up to probe.safe_z above the top, over the center, and G10 L20 sets X0 and Y0 there.
Diameter = distance between the bit centers at the two touches - the tool diameter.

Every move down beside the rod is a probing move: if the bit touches anything on the way (the
diameter entered is too small, or the bit started too far off the middle) it stops there and the
run fails, instead of driving the bit into the rod. The search in toward the rod ends at its
center line, so a miss stops too. Positions past the travel limits are refused before moving there.
CHANGES MOTION AND OFFSETS: air-cut test with the spindle unplugged before real use.
"""
from . import Routine                                                  # noqa: F401
from .. import state as P
from .hole import PASSES, HoleCenter


class RodCenter(HoleCenter):
    NAME = "probing"
    SYSTEM_MODE = P.SystemMode.PROBING

    def __init__(self, settings, rod_diameter, tool_diameter=0.0, reverse_rpm=0):
        Routine.__init__(self, settings)
        self.reverse_rpm = int(reverse_rpm or 0)
        self.rod_diameter = float(rod_diameter or 0.0)
        self.tool_diameter = float(tool_diameter or 0.0)
        if self.rod_diameter <= 0:
            raise ValueError("Enter the approximate rod diameter.")
        if self.tool_diameter <= 0:
            raise ValueError("Enter the tool diameter.")
        self.backoff = min(self.param("probe.backoff"), self.param("rod.clearance") / 2)
        self.out = self.rod_diameter / 2 + self.tool_diameter / 2 + self.param("rod.clearance")
        self.probe_result = None
        self.coarse_start = 0.0
        self.back = self.backoff
        self.shifts, self.results, self.diameters = {}, {}, {}
        self.center = None               # machine [x, y]: the best known center
        self.top = None                  # machine Z of the rod's top
        self.pass_i, self.direction = 0, +1
        self.touch = {}

    def attach(self, machine):
        super().attach(machine)
        if not self.finished:
            self.status = "Finding the rod center"

    def summary(self):
        d = self.diameters
        return "Rod center set as X0 Y0. Diameter %s." % ", ".join(
            "%s %.3f mm" % (a, d[a]) for a in "XY" if a in d)

    def height(self, above):
        """Machine Z `above` the rod's top, not past Z's travel."""
        return min(self.top + above, self.z_top())

    def move(self, target, seconds, message, key=None):
        """A plain move (rapid, or at the parameter `key`), with its time limit."""
        dist = max(abs(a - b) for a, b in zip(target, self.mpos))
        if key:
            self.backoff_move(*target, key=key)
            seconds = self.backoff_timeout(dist, seconds, key)
        else:
            self.move_to(*target)
        self.stale_pos()
        self.set_timeout(seconds, message)

    def search_to(self, axis, target, feed, message):
        """A probing move of one axis to `target`."""
        self.arm()
        self.probe_to(*self.at(self.mpos, axis, target)[:3], feed)
        self.set_timeout(abs(target - self.mpos[axis]) / (feed / 60.0) + 2, message)

    def service(self):
        st, mp = self.state, self.mpos
        ax, d = self.axis, self.direction
        name = "XY"[ax]
        side = "%s%s side" % ("+" if d > 0 else "-", name)
        coarse, fine = abs(self.cfg("probe_coarse")) or 1.0, abs(self.cfg("probe_fine")) or 1.0
        limit = self.param("hole.move_timeout")

        if st == "START":
            if not self.in_system_mode():
                self.enter_mode()
                return
            if self.need_pos():
                return
            self.m.set_tool_diameter(self.tool_diameter)
            self.center = [mp[0], mp[1]]
            for i in (0, 1):
                lo, hi = self.travel(i)
                if self.center[i] - self.out < lo or self.center[i] + self.out > hi:
                    self.fail("The rod is too close to the end of %s travel to go around it "
                              "(needs %.0f mm each side of its center)" % ("XY"[i], self.out))
                    return
            self.status = "Touching the top of the rod"
            self.state = "TOP"
        elif st == "TOP":
            if self.need_pos():
                return
            self.coarse_start = mp[2]
            target = max(mp[2] - self.param("rod.top_search"), self.z_bottom())
            if target >= mp[2]:
                self.fail("At the Z travel limit: can't search for the top of the rod")
                return
            self.search_to(2, target, coarse, "The top of the rod wasn't found")
            self.state = "WAIT_TOP"
        elif st == "WAIT_TOP":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("The top of the rod wasn't found within %g mm: is the bit over it?"
                          % self.param("rod.top_search"))
                return
            self.stale_pos()
            self.state = "TOP_BACK"
            self.set_timeout(2, "Failed to read machine position")
        elif st == "TOP_BACK":
            if self.need_pos():
                return
            self.back = self.backoff_for(self.param("probe.backoff"), self.coarse_start - mp[2])
            self.move(self.at(mp, 2, min(mp[2] + self.back, self.z_top())),
                      self.param("probe.move_timeout"), "Failed to back off the top of the rod",
                      key="probe.backoff_speed")
            self.state = "TOP_FINE"
        elif st == "TOP_FINE":
            if self.steppers_running or self.need_pos():
                return
            self.search_to(2, max(mp[2] - self.back - self.param("hole.fine_extra"),
                                  self.z_bottom()), fine, "Lost the top of the rod on the slow touch")
            self.state = "WAIT_TOP_FINE"
        elif st == "WAIT_TOP_FINE":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("Lost the top of the rod on the slow touch")
                return
            self.stale_pos()
            self.state = "TOP_KNOWN"
            self.set_timeout(2, "Failed to read machine position")
        elif st == "TOP_KNOWN":
            if self.need_pos():
                return
            self.top = mp[2]
            if self.top - self.param("rod.depth") < self.z_bottom():
                self.fail("Z can't go %g mm below the top of the rod: the bit is too short or the "
                          "rod too low" % self.param("rod.depth"))
                return
            if self.height(self.param("rod.raise")) - self.top < 0.5:
                self.fail("No room above the rod: Z is at the top of its travel")
                return
            self.state = "LIFT"
        elif st == "LIFT":                    # straight up beside / on the rod, then over
            if self.need_pos():
                return
            self.move(self.at(mp, 2, self.height(self.param("rod.raise"))), limit,
                      "Failed to lift above the rod")
            self.state = "OVER"
        elif st == "OVER":
            if self.steppers_running or self.need_pos():
                return
            if self.pass_i >= len(PASSES):
                self.state = "FINISH"
                return
            p = [self.center[0], self.center[1], mp[2], mp[3]]
            p[ax] = round(p[ax] + d * self.out, 3)
            lo, hi = self.travel(ax)
            if not lo <= p[ax] <= hi:
                self.fail("The %s of the rod is past the end of %s travel" % (side, name))
                return
            self.status = "Moving to the %s" % side
            self.move(p, limit, "Failed to move to the %s" % side)
            self.state = "DOWN"
        elif st == "DOWN":
            if self.steppers_running or self.need_pos():
                return
            self.search_to(2, self.top - self.param("rod.depth"), coarse,
                           "Failed to go down beside the rod")
            self.state = "WAIT_DOWN"
        elif st == "WAIT_DOWN":
            if self.probe_result is None:
                return
            if self.probe_result:
                self.fail("The bit touched something going down at the %s, so it stopped. Is the "
                          "rod diameter right, and did the bit start over its middle?" % side)
                return
            self.stale_pos()
            self.state = "COARSE"
            self.set_timeout(2, "Failed to read machine position")
        elif st == "COARSE":
            if self.steppers_running or self.need_pos():
                return
            if not self.spin_ready():
                return
            self.status = "Probing the %s" % side
            self.coarse_start = mp[ax]
            self.search_to(ax, self.center[ax], coarse, "The %s wasn't found" % side)
            self.state = "WAIT_COARSE"
        elif st == "WAIT_COARSE":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("The %s wasn't found: is the rod taller than %g mm, and did the bit "
                          "start over its middle?" % (side, self.param("rod.depth")))
                return
            self.stale_pos()
            self.state = "BACK"
            self.set_timeout(2, "Failed to read machine position")
        elif st == "BACK":
            if self.need_pos():
                return
            self.back = self.backoff_for(self.backoff, mp[ax] - self.coarse_start)
            self.move(self.at(mp, ax, mp[ax] + d * self.back), self.param("probe.move_timeout"),
                      "Failed to back off the %s" % side, key="probe.backoff_speed")
            self.state = "FINE"
        elif st == "FINE":
            if self.steppers_running or self.need_pos() or not self.spin_ready():
                return
            self.search_to(ax, mp[ax] - d * (self.back + self.param("hole.fine_extra")), fine,
                           "Failed to touch the %s" % side)
            self.state = "WAIT_FINE"
        elif st == "WAIT_FINE":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("Lost the %s on the slow touch" % side)
                return
            self.stale_pos()
            self.state = "RECORD"
            self.set_timeout(2, "Failed to read machine position")
        elif st == "RECORD":
            if self.need_pos():
                return
            self.touch[d] = mp[ax]
            away = self.at(mp, ax, mp[ax] + d * self.backoff)       # off the side before lifting
            if d < 0:
                span = self.touch[+1] - self.touch[-1]
                if span <= self.tool_diameter:
                    self.fail("The %s touches don't make sense (%.3f mm apart)" % (name, span))
                    return
                self.center[ax] = (self.touch[+1] + self.touch[-1]) / 2
                self.diameters[name] = round(span - self.tool_diameter, 3)
                self.pass_i += 1
                self.touch = {}
            self.direction = -d
            self.move(away, limit, "Failed to back off the %s" % side, key="probe.return_speed")
            self.state = "CLEAR"
        elif st == "CLEAR":
            if self.steppers_running or self.need_pos():
                return
            self.state = "LIFT"
        elif st == "FINISH":
            if not self.spun_down():
                return
            self.status = "Moving over the center"
            self.move(self.at(mp, 2, max(mp[2], self.height(self.param("probe.safe_z")))), limit,
                      "Failed to lift above the rod")
            self.state = "CENTER"
        elif st == "CENTER":
            if self.steppers_running or self.need_pos():
                return
            self.move([round(self.center[0], 3), round(self.center[1], 3), mp[2], mp[3]], limit,
                      "Failed to move over the center")
            self.state = "SET"
        elif st == "SET":
            if self.steppers_running or self.need_pos():
                return
            self.set_axis(0, 0.0)
            self.set_axis(1, 0.0)
            self.finish(True, self.summary())
