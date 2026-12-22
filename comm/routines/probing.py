"""Probing: Z only, or X/Y/Z from any corner, with the probe block or directly on a conductive
workpiece.

Z: coarse search down at probe_coarse to the Z travel limit, back up 2 mm, fine search 2.5 mm at
probe_fine, then G10 L20 sets Z to the block thickness (workpiece: 0).
X / Y (XYZ only): up 5, out 20 mm + tool radius, down `lower`, coarse search toward the block /
workpiece face (to the travel limit), back 2, fine 2.5, G10 L20 sets the axis so X0 / Y0 is the
chosen corner of the workpiece; then the same for Y. Every run ends by raising Z to probe.safe_z (10 mm)
above the top of what was touched: Z zero on a workpiece, the block's top on a block (owner,
2026-12-14: a 15 mm block put Z zero + 10 below the bit, so nothing lifted). Never lowering it, and
not past the travel limit. X, Y and Z then moves at that height over the corner of the faces it
touched: X0 Y0 on a workpiece, the block's inner corner (its tip) on a block.
plan() holds the geometry.
The distances above are the defaults of Setup > Parameters > Probing (comm.params, "probe.*").

reverse_rpm > 0 spins the bit in reverse (so it can't cut) during each X / Y search move
only, coarse and fine; the spindle goes off the moment the probe touches, and the routine waits
for it to stop before returning to the start height. Never during the Z touch.

Mode "X" or "Y" probes one axis only (the bit is put beside the face, at the height to touch
it): no Z touch, no raise / out moves, just the coarse + fine search toward the face,
the axis set, a 5 mm back-off, then the same raise to probe.safe_z. The side comes from the corner (its X or Y half).
If Z isn't set (Z work offset 0 or unknown) it lifts probe.unset_z_raise (10 mm) from where it is instead.
With lower_first (stock-rotation touches, comm/routines/angle.py) and Z set, a bit still above
the top of what it touches first goes straight down to `lower` below that top (a plain move,
as X, Y and Z does: the bit is assumed to be beside the edge, outside the workpiece / block).

No rotary (A-axis) probing.
CHANGES MOTION AND OFFSETS: air-cut test with the spindle unplugged before real use.
"""
from . import Routine
from .. import params as PARAMS
from .. import state as P

# Z only needs no tool diameter (the touch is straight down). The controller still gets one, as
# RTS-X sends 6.35 mm for a Z probe with none set (docs/protocol.md, 0x51).
Z_ONLY_DIAMETER = 6.35

# Corner -> (ix, iy, name): direction from that corner into the workpiece (+X right, +Y back).
CORNERS = {
    "BL": (+1, -1, "Back left"),
    "BR": (-1, -1, "Back right"),
    "FL": (+1, +1, "Front left"),
    "FR": (-1, +1, "Front right"),
}


def plan(source, corner, probe_dims, settings=None):
    """Geometry for one run.
    dx, dy: direction of the X / Y probing moves; x_dim / y_dim: from the workpiece edge to the
    touched face; z_set: Z at the touched top; lower: depth below the top for the X / Y touches."""
    ix, iy, _ = CORNERS[corner]
    if source == "workpiece":
        return dict(dx=ix, dy=iy, x_dim=0.0, y_dim=0.0, z_set=0.0,
                    lower=PARAMS.value("probe.workpiece_depth", settings))
    swap = corner in ("FR", "BL")
    x_dim, y_dim = (probe_dims[1], probe_dims[0]) if swap else (probe_dims[0], probe_dims[1])
    return dict(dx=-ix, dy=-iy, x_dim=float(x_dim), y_dim=float(y_dim),
                z_set=float(probe_dims[2]), lower=PARAMS.value("probe.block_depth", settings))


def z_zero_of(machine):
    """Machine Z of work Z0 for `machine`, or None when Z isn't set (Z work offset 0 / unknown)."""
    off = getattr(machine, "work_offset", None)
    if off is None or abs(float(off[2])) < 1e-6:
        return None
    return float(off[2]) + float(getattr(machine, "tool_offset", 0.0) or 0.0)


def single_lower_to(machine, p, z_now):
    """One-axis touches that lower first (lower_first): the machine Z to go down to before the
    search, `p["lower"]` below the top of what is touched (the workpiece, or the block's top), as
    the X, Y and Z run does; None when Z isn't set or the bit isn't above that top already."""
    zero = z_zero_of(machine)
    if zero is None:
        return None
    top = zero + p["z_set"]
    if z_now <= top + 0.05:
        return None
    return top - p["lower"]


class Probing(Routine):
    NAME = "probing"
    SYSTEM_MODE = P.SystemMode.PROBING

    def __init__(self, settings, mode="Z", source="block", corner="FL", tool_diameter=0.0,
                 reverse_rpm=0):
        super().__init__(settings)
        self.reverse_rpm = int(reverse_rpm or 0)
        if float(tool_diameter or 0.0) <= 0:
            if mode != "Z":
                raise ValueError("Enter the tool diameter.")  # X / Y touches are offset by it
            tool_diameter = Z_ONLY_DIAMETER                   # Z doesn't use it (owner, 2026-12-14)
        self.mode = mode                      # 'Z' | 'XYZ' | 'X' | 'Y' (one axis only)
        self.source, self.corner = source, corner
        self.tool_diameter = float(tool_diameter or 0.0)
        self.p = plan(source, corner, settings.get("probe_dimensions"), settings)
        self.probe_result = None
        self.start_height = None
        self.coarse_start = 0.0               # where the current coarse search began (axis position)
        self.z_zero = None                    # machine Z of work Z zero, once this run sets it
        self.shifts = {}                      # axis -> new work position minus the old, mm
        self.results = {}                     # axis -> value set (G10 L20)
        self.touches = {}                     # axis -> machine (x, y, z) where the bit touched
        # one axis only: when the bit starts above the top of what it touches, go down first to
        # the touch height (a plain move), like X, Y and Z
        self.lower_first = False

    def on_event(self, kind, **info):
        if kind == "probe":
            self.probe_result = info["ok"]
            self.spin_stop()

    def attach(self, machine):
        super().attach(machine)
        if machine.status["state"] not in (P.MachState.IDLE, P.MachState.SPINDLE_ERROR, None):
            self.fail("Machine not ready")
            return
        if self.mode in ("X", "Y"):
            self.state = "START_SINGLE"
            self.status = "Probe search on %s axis" % self.mode
        else:
            self.state = "START_COARSE_Z"
            self.status = "Probe search on Z axis"
        self.stale_pos()
        self.set_timeout(2, "Failed to read machine position")

    # ------------------------------------------------------------ helpers

    def td(self):
        return self.tool_diameter

    def limit(self, axis, d):
        return self.travel(axis)[1 if d > 0 else 0]

    def arm(self):
        self.probe_result = None
        self.enter_mode()         # probe_to / probe_by then send the G38.3 line

    def machine_z_zero(self):
        """Machine Z of work Z0 (the workpiece's top), or None when Z isn't set (Z offset 0 /
        unknown). This run's own Z touch first."""
        if self.z_zero is not None:
            return self.z_zero
        return z_zero_of(self.m)

    def set_axis(self, axis, value):
        self.touches["XYZ"[axis]] = tuple(float(v) for v in self.mpos[:3])
        value = round(float(value), 3)
        self.shifts["XYZ"[axis]] = round(value - self.work_pos(axis), 3)    # how far zero moved
        self.set_work(axis, value)
        self.results["XYZ"[axis]] = value

    @staticmethod
    def fine_timeout(start, search, fine):
        # abs((start + search) / speed) + 2 (from the position, not the distance), and never less
        # than the real slow-touch travel time + 2 s.
        return max(abs((start + search) / (fine / 60.0)), abs(search / (fine / 60.0))) + 2

    # ------------------------------------------------------------ state machine

    def service(self):
        st, mp = self.state, self.mpos
        p = self.p
        dx, dy, lower = p["dx"], p["dy"], p["lower"]
        coarse, fine = abs(self.cfg("probe_coarse")) or 1.0, abs(self.cfg("probe_fine")) or 1.0
        back, search = self.param("probe.backoff"), self.param("probe.fine_distance")
        move_s, side_back = self.param("probe.move_timeout"), self.param("probe.side_backoff")

        # ---------------------------------------------------------------- one axis only
        if st == "START_SINGLE":
            if not self.in_system_mode():
                self.enter_mode()
                return
            if self.need_pos():
                return
            self.m.set_tool_diameter(self.td())
            target = single_lower_to(self.m, p, mp[2]) if self.lower_first else None
            if target is not None:
                # the bit is beside the edge (outside the workpiece / the block): just go down
                # to the touch height, as X, Y and Z does (owner, 2026-12-17: no Z probing)
                self.status = "Lowering beside the edge"
                self.move_to(mp[0], mp[1], target, mp[3])
                self.stale_pos()
                self.set_timeout(move_s, "Failed to lower Z")
                self.state = "WAIT_LOWER_SINGLE"
                return
            self.state = "START_COARSE_X" if self.mode == "X" else "START_COARSE_Y"
        elif st == "WAIT_LOWER_SINGLE":
            if self.steppers_running or self.need_pos():
                return
            self.state = "START_COARSE_X" if self.mode == "X" else "START_COARSE_Y"

        # ---------------------------------------------------------------- Z
        elif st == "START_COARSE_Z":
            if not self.in_system_mode():
                self.enter_mode()
                return
            if self.need_pos():
                return
            self.start_height = mp[2]
            self.coarse_start = mp[2]
            target = self.z_bottom()
            self.m.set_tool_diameter(self.td())
            self.arm()
            self.probe_to(mp[0], mp[1], target, coarse)
            self.set_timeout(abs((target - mp[2]) / (coarse / 60.0)) + 2, "Failed to detect probe block")
            self.state = "WAIT_COARSE_Z"
        elif st == "WAIT_COARSE_Z":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("Failed to detect probe block")
                return
            self.status = "Probe block detected"
            self.stale_pos()
            self.state = "RAISE_FINE_Z"
        elif st == "RAISE_FINE_Z":
            if self.need_pos():
                return
            back = self.backoff_for(back, mp[2] - self.coarse_start)
            self.backoff_move(mp[0], mp[1], mp[2] + back, mp[3])
            self.stale_pos()
            self.state = "WAIT_RAISE_FINE_Z"
            self.set_timeout(self.backoff_timeout(back, move_s), "Failed to back off Z probe")
        elif st == "WAIT_RAISE_FINE_Z":
            if self.steppers_running or self.need_pos():
                return
            self.arm()
            self.probe_by(0, 0, -search, fine)
            self.set_timeout(self.fine_timeout(mp[2], -search, fine), "Failed to detect probe block")
            self.state = "WAIT_FINE_Z"
        elif st == "WAIT_FINE_Z":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("Failed to detect probe block")
                return
            self.stale_pos()
            self.state = "SET_POS_Z"
            self.set_timeout(2, "Failed to set Z position")
        elif st == "SET_POS_Z":
            if self.need_pos():
                return
            self.set_axis(2, p["z_set"])
            self.z_zero = mp[2] - p["z_set"]            # machine Z of work zero (top of the workpiece)
            if self.mode == "Z":
                self.state = "START_COMPLETE"
            else:
                self.state = "RAISE_X"
                self.set_timeout(2, "Failed to raise Z axis")

        # ---------------------------------------------------------------- X
        elif st == "RAISE_X":
            if self.need_pos():
                return
            self.status = "Probing X axis"
            self.move_to(mp[0], mp[1], mp[2] + self.param("probe.xy_raise"), mp[3])
            self.stale_pos()
            self.state = "POSITION_COARSE_X"
            self.set_timeout(move_s, "Failed to raise Z axis")
        elif st == "POSITION_COARSE_X":
            if self.steppers_running or self.need_pos():
                return
            self.move_to(round(mp[0] - dx * (self.param("probe.xy_clearance") + self.td() / 2), 3), mp[1], mp[2], mp[3])
            self.stale_pos()
            self.state = "LOWER_X"
            self.set_timeout(move_s, "Failed to position X axis")
        elif st == "LOWER_X":
            if self.steppers_running or self.need_pos():
                return
            self.move_to(mp[0], mp[1], mp[2] - lower, mp[3])
            self.stale_pos()
            self.state = "START_COARSE_X"
            self.set_timeout(move_s, "Failed to probe X axis")
        elif st == "START_COARSE_X":
            if self.steppers_running or self.need_pos() or not self.spin_ready():
                return
            target = self.limit(0, dx)
            self.coarse_start = mp[0]
            self.arm()
            self.probe_to(target, mp[1], mp[2], coarse)
            self.set_timeout(abs((target - mp[0]) / (coarse / 60.0)) + 2, "Failed to detect probe block")
            self.state = "WAIT_COARSE_X"
        elif st == "WAIT_COARSE_X":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("Failed to detect probe block (X)")
                return
            self.stale_pos()
            self.state = "POSITION_FINE_X"
        elif st == "POSITION_FINE_X":
            if self.need_pos():
                return
            back = self.backoff_for(back, mp[0] - self.coarse_start)
            self.backoff_move(mp[0] - dx * back, mp[1], mp[2], mp[3])
            self.stale_pos()
            self.state = "WAIT_POSITION_FINE_X"
            self.set_timeout(self.backoff_timeout(back, move_s), "Failed to back off X probe")
        elif st == "WAIT_POSITION_FINE_X":
            if self.steppers_running or self.need_pos() or not self.spin_ready():
                return
            self.arm()
            self.probe_by(dx * search, 0, 0, fine)
            self.set_timeout(self.fine_timeout(mp[0], dx * search, fine), "Failed to detect probe block")
            self.state = "WAIT_FINE_X"
        elif st == "WAIT_FINE_X":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("Failed to detect probe block (X)")
                return
            self.stale_pos()
            self.state = "SET_POS_X"
            self.set_timeout(2, "Failed to set X position")
        elif st == "SET_POS_X":
            if self.need_pos():
                return
            self.set_axis(0, -dx * (p["x_dim"] + self.td() / 2))
            self.backoff_move(mp[0] - dx * side_back, mp[1], mp[2], mp[3], key="probe.return_speed")
            self.state = "START_COMPLETE" if self.mode == "X" else "RAISE_Y"
            self.set_timeout(self.backoff_timeout(side_back, 2, "probe.return_speed"), "Failed to back off X axis")

        # ---------------------------------------------------------------- Y
        elif st == "RAISE_Y":
            if self.steppers_running or self.need_pos():
                return
            self.status = "Probing Y axis"
            self.move_to(mp[0], mp[1], mp[2] + lower, mp[3])
            self.stale_pos()
            self.state = "POSITION_COARSE_Y"
            self.set_timeout(move_s, "Failed to raise Z axis")
        elif st == "POSITION_COARSE_Y":
            if self.steppers_running or self.need_pos():
                return
            self.move_to(round(mp[0] + dx * (self.param("probe.y_inset") + self.td()), 3),
                         round(mp[1] - dy * (self.param("probe.xy_clearance") + self.td() / 2), 3), mp[2], mp[3])
            self.stale_pos()
            self.state = "LOWER_Y"
            self.set_timeout(move_s, "Failed to position for Y axis probe")
        elif st == "LOWER_Y":
            if self.steppers_running or self.need_pos():
                return
            self.move_to(mp[0], mp[1], mp[2] - lower, mp[3])
            self.stale_pos()
            self.state = "START_COARSE_Y"
            self.set_timeout(move_s, "Failed to probe Y axis")
        elif st == "START_COARSE_Y":
            if self.steppers_running or self.need_pos() or not self.spin_ready():
                return
            target = self.limit(1, dy)
            self.coarse_start = mp[1]
            self.arm()
            self.probe_to(mp[0], target, mp[2], coarse)
            self.set_timeout(abs((target - mp[1]) / (coarse / 60.0)) + 2, "Failed to detect probe block")
            self.state = "WAIT_COARSE_Y"
        elif st == "WAIT_COARSE_Y":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("Failed to detect probe block (Y)")
                return
            self.stale_pos()
            self.state = "POSITION_FINE_Y"
        elif st == "POSITION_FINE_Y":
            if self.need_pos():
                return
            back = self.backoff_for(back, mp[1] - self.coarse_start)
            self.backoff_move(mp[0], mp[1] - dy * back, mp[2], mp[3])
            self.stale_pos()
            self.state = "WAIT_POSITION_FINE_Y"
            self.set_timeout(self.backoff_timeout(back, move_s), "Failed to back off Y probe")
        elif st == "WAIT_POSITION_FINE_Y":
            if self.steppers_running or self.need_pos() or not self.spin_ready():
                return
            self.arm()
            self.probe_by(0, dy * search, 0, fine)
            self.set_timeout(self.fine_timeout(mp[1], dy * search, fine), "Failed to detect probe block")
            self.state = "WAIT_FINE_Y"
        elif st == "WAIT_FINE_Y":
            if self.probe_result is None:
                return
            if not self.probe_result:
                self.fail("Failed to detect probe block (Y)")
                return
            self.stale_pos()
            self.state = "SET_POS_Y"
            self.set_timeout(2, "Failed to set Y position")
        elif st == "SET_POS_Y":
            if self.need_pos():
                return
            self.set_axis(1, -dy * (p["y_dim"] + self.td() / 2))
            self.backoff_move(mp[0], mp[1] - dy * side_back, mp[2], mp[3], key="probe.return_speed")
            self.state = "START_COMPLETE"
            self.set_timeout(self.backoff_timeout(side_back, 2, "probe.return_speed"), "Failed to back off Y axis")

        # ---------------------------------------------------------------- finish
        elif st == "START_COMPLETE":
            if self.steppers_running or self.need_pos() or not self.spun_down():
                return
            zero = self.z_zero
            if zero is None:                               # one axis: Z zero was set earlier, or never
                off = self.m.work_offset
                if off is None or abs(float(off[2])) < 1e-6:     # Z offset 0 / unknown: Z isn't set
                    zero = None
                else:
                    zero = float(off[2]) + float(self.m.tool_offset or 0.0)
            if zero is None:                               # no Z zero: just lift from here
                z = mp[2] + self.param("probe.unset_z_raise")
            else:
                # safe_z above the top of what was touched: the workpiece (z_set 0) or the block's
                # top (z_set = its thickness). Never lower the bit.
                z = max(mp[2], zero + p["z_set"] + self.param("probe.safe_z"))
            z = min(z, self.z_top())
            self.end_z = max(z, mp[2])
            if z - mp[2] < 0.01:
                self.state = "GO_ZERO"
                return
            self.status = "Raising Z"
            self.move_to(mp[0], mp[1], z, mp[3])
            self.state = "WAIT_COMPLETE"
            self.set_timeout(move_s, "Failed to raise Z")
        elif st == "WAIT_COMPLETE":
            if self.steppers_running:
                return
            self.state = "GO_ZERO"
        elif st == "GO_ZERO":
            # X, Y and Z: at the raised height over the corner of the touched faces: X0 Y0 on a
            # workpiece, the block's tip (work x_dim, y_dim into the workpiece) on a block (owner,
            # 2026-12-20). Machine X / Y of work zero from where each touch set it, so no wait
            # for the new offsets.
            if self.mode != "XYZ" or "X" not in self.touches or "Y" not in self.touches:
                self.finish(True, "Probing complete")
                return
            self.status = "Moving over the block" if self.source == "block" else "Moving to X0 Y0"
            self.move_to(round(self.touches["X"][0] - self.results["X"] - p["dx"] * p["x_dim"], 3),
                         round(self.touches["Y"][1] - self.results["Y"] - p["dy"] * p["y_dim"], 3),
                         self.end_z, mp[3])
            self.state = "WAIT_ZERO"
            self.set_timeout(move_s, "Failed to move over the corner")
        elif st == "WAIT_ZERO":
            if self.steppers_running:
                return
            self.finish(True, "Probing complete")
