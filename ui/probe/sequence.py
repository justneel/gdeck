"""What a probe run will do, as 3D waypoints for the confirmation animation (no GTK, unit-tested).

Coordinates are millimetres with the workpiece corner being probed at (0, 0), Z = 0 at the top of
the workpiece, +X right and +Y back (like the machine). The workpiece extends from the corner in
the direction (ix, iy) of comm.routines.probing.CORNERS. Every number is taken from
comm.routines.probing.plan() and the same formulas as Probing.service(), so the picture is the
route the routine drives (ui/tests/test_probe_sequence.py checks it against the routine itself).

Camera (ui/probe/anim.py): always from the front, square to the stock, tilted down.
"""
import math
from dataclasses import dataclass, field

from comm import params as PARAMS
from comm.routines.probing import CORNERS, plan

SPAN = 80.0           # drawn size of the workpiece, mm
THICK = 18.0           # drawn thickness of the workpiece, mm
START_HEIGHT = 16.0    # how far above the touched surface the bit starts (display only)
MOVE_SPEED = 45.0      # mm/s in the animation
PROBE_SPEED = 22.0
MIN_LEG = 0.35         # s
DWELL = 0.55           # s: pause after a touch (the contact flashes)
# The block's lip hooks over the corner, so the block overhangs the workpiece's edges a little
# (owner, 2026-12-16). Display only: the routine measures from the touched faces, not the lip.
OVERHANG = 3.0         # mm the block sticks out past each outside edge
LIP_DEPTH = 8.0        # mm the lip hangs down the workpiece's side
ENGRAVE_R = 6.0        # mm: radius of the circle engraved where the bit touches down on the block


@dataclass
class Box:
    x0: float
    x1: float
    y0: float
    y1: float
    z0: float
    z1: float

    def points(self):
        return [(x, y, z) for x in (self.x0, self.x1) for y in (self.y0, self.y1)
                for z in (self.z0, self.z1)]


@dataclass
class Leg:
    step: str                  # chip it belongs to: "Z", "X", "Y"
    a: tuple                   # bit tip start
    b: tuple                   # bit tip end
    contact: tuple = None      # where it touches (a probe leg), else None
    t0: float = 0.0
    t1: float = 0.0            # end of the move (the dwell follows for a probe leg)

    def length(self):
        return math.dist(self.a, self.b)


@dataclass
class Sequence:
    ix: int
    iy: int
    view: int                  # +1 from outside the corner, -1 from inside
    bit_r: float
    slab: Box
    block: Box = None
    lips: list = field(default_factory=list)       # Boxes: the block's overhang down the outside
    engrave: tuple = None      # (x, y, z, radius): circle engraved on the block's top
    metal: bool = False        # the workpiece conducts (probing on it, or a hole): drawn as metal
    hole: tuple = None         # (cx, cy, radius) in the top face
    rod: tuple = None          # (cx, cy, radius, height below its top): stands on the slab, top at Z 0
    targets: list = field(default_factory=list)    # (x, y, z, radius) rings on a top face
    origin: tuple = None       # where zero ends up (x, y, z), or None
    legs: list = field(default_factory=list)
    steps: list = field(default_factory=list)      # [(letter, short text)]
    total: float = 0.0

    def contacts(self):
        return [lg.contact for lg in self.legs if lg.contact]

    def points(self):
        """What the view should fit: the route, the block and the corner (not the whole slab, which
        runs off the picture)."""
        pts = [(0.0, 0.0, 0.0), (self.ix * 40.0, self.iy * 40.0, -THICK)]   # some stock around it
        if self.hole:
            cx, cy, R = self.hole
            pts += [(cx + R, cy + R, 0.0), (cx - R, cy - R, 0.0)]
        if self.rod:
            cx, cy, R, deep = self.rod
            pts = [(cx + sx * (R + 8), cy + sy * (R + 8), -deep) for sx in (1, -1) for sy in (1, -1)]
            pts += [(cx, cy, 0.0)]
        if self.block:
            pts += self.block.points()
        for lp in self.lips:
            pts += lp.points()
        for lg in self.legs:
            pts += [lg.a, lg.b]
            pts += [(p[0], p[1], p[2] + 30) for p in (lg.a, lg.b)]
        return pts


class _Builder:
    def __init__(self, seq):
        self.seq = seq
        self.pos = None

    def start(self, p):
        self.pos = p

    def go(self, step, p, contact=None):
        self.seq.legs.append(Leg(step, self.pos, p, contact))
        self.pos = p


def _timeline(seq):
    t = 0.0
    for lg in seq.legs:
        speed = PROBE_SPEED if lg.contact else MOVE_SPEED
        lg.t0 = t
        t += max(MIN_LEG, lg.length() / speed)
        lg.t1 = t
        if lg.contact:
            t += DWELL
    seq.total = t


def build(mode, source, corner, tool_dia, dims, hole_dia=0.0, settings=None, lower_first=False):
    """mode: XYZ / X / Y / Z / HOLE / ROD (hole_dia: the hole's or the rod's). dims: the probe block [x, y, thickness] (mm). settings:
    the store, for the Setup > Parameters values the routine uses (comm.params). lower_first
    (X / Y only): the bit starts above the top and goes down `lower` below it first."""
    def P(key):
        return PARAMS.value(key, settings)
    SAFE_Z, side, clear = P("probe.safe_z"), P("probe.side_backoff"), P("probe.xy_clearance")
    ix, iy, _ = CORNERS[corner]
    r = float(tool_dia or 0.0) / 2.0
    block = source == "block" and mode not in ("HOLE", "ROD")
    p = plan(source, corner, dims, settings)
    dx, dy, lower = p["dx"], p["dy"], p["lower"]
    xd, yd, top = p["x_dim"], p["y_dim"], p["z_set"]

    def span(i, a, b):
        lo, hi = sorted((i * a, i * b))
        return lo, hi

    if mode == "ROD":
        R = (hole_dia or 25.0) / 2.0
        deep = P("rod.depth") + 12.0                 # drawn height of the rod above the slab
        half = R + 2 * r + P("rod.clearance") + 15.0
        slab = Box(-half, half, -half, half, -deep - 10.0, -deep)
    elif mode == "HOLE":
        slab = Box(-SPAN / 2, SPAN / 2, -SPAN / 2, SPAN / 2, -THICK, 0.0)
    else:
        x0, x1 = span(ix, 0, SPAN)
        y0, y1 = span(iy, 0, SPAN)
        slab = Box(x0, x1, y0, y1, -THICK, 0.0)
    seq = Sequence(ix, iy, -1 if block and mode in ("XYZ", "X", "Y") else 1, r, slab,
                   metal=not block)
    b = _Builder(seq)

    if mode == "ROD":
        seq.rod = (0.0, 0.0, R, deep)
        up, low, out = P("rod.raise"), -P("rod.depth"), R + r + P("rod.clearance")
        off = min(P("probe.backoff"), P("rod.clearance") / 2)
        cx, cy = -0.25 * R, 0.2 * R                  # over the rod, a little off its middle
        b.start((cx, cy, START_HEIGHT))
        b.go("Z", (cx, cy, 0.0), (cx, cy, 0.0))
        b.go("X", (cx, cy, up))
        for ax, other in (("X", cy), ("Y", 0.0)):    # (the last X pass repeats the first)
            wall = math.sqrt(max((R + r) ** 2 - other ** 2, 0.0))
            c0 = cx if ax == "X" else cy             # each pass starts around the bit's own spot

            def pt(v, z):
                return (v, other, z) if ax == "X" else (0.0, v, z)
            for d in (1, -1):
                b.go(ax, pt(c0 + d * out, up))
                b.go(ax, pt(c0 + d * out, low))
                k = R / (R + r)                      # on the line from the rod's center to the bit's
                t = pt(d * wall, low)
                b.go(ax, t, (t[0] * k, t[1] * k, low))
                b.go(ax, pt(d * (wall + off), low))
                b.go(ax, pt(d * (wall + off), up))
        ze = max(up, P("probe.safe_z"))
        b.go("Y", (b.pos[0], b.pos[1], ze))
        b.go("Y", (0.0, 0.0, ze))
        seq.origin = (0.0, 0.0, 0.0)
        seq.targets.append((cx, cy, 0.0, r))
        seq.steps = [("Z", "top"), ("X", "sides"), ("Y", "sides")]
        _timeline(seq)
        return seq

    if mode == "HOLE":
        R = (hole_dia or 25.0) / 2.0
        seq.hole = (0.0, 0.0, R)
        room = max(R - r, 1.0)
        z = -6.0
        sx, sy = -0.3 * room, 0.25 * room
        b.start((sx, sy, z))
        # X pass: +X wall, back to the start, -X wall, to the midpoint
        wall = math.sqrt(max(room * room - sy * sy, 0.0))
        b.go("X", (wall, sy, z), (wall + r, sy, z))
        b.go("X", (sx, sy, z))
        b.go("X", (-wall, sy, z), (-wall - r, sy, z))
        b.go("X", (0.0, sy, z))
        wall = math.sqrt(max(room * room, 0.0))
        b.go("Y", (0.0, wall, z), (0.0, wall + r, z))
        b.go("Y", (0.0, sy, z))
        b.go("Y", (0.0, -wall, z), (0.0, -wall - r, z))
        b.go("Y", (0.0, 0.0, z))
        seq.origin = (0.0, 0.0, 0.0)
        seq.steps = [("X", "walls"), ("Y", "walls")]
        _timeline(seq)
        return seq

    if block:
        if mode == "Z":
            # the block sits anywhere on the workpiece; draw it away from the edges
            cx, cy = ix * 45.0, iy * 45.0
            seq.block = Box(cx - dims[0] / 2, cx + dims[0] / 2, cy - dims[1] / 2,
                            cy + dims[1] / 2, 0.0, top)
        else:
            bx0, bx1 = span(ix, 0, xd)
            by0, by1 = span(iy, 0, yd)
            seq.block = Box(bx0, bx1, by0, by1, 0.0, top)
            # the lip: along the outside X edge and the outside Y edge, past the corner
            ox0, ox1 = span(ix, -OVERHANG, 0.0)
            oy0, oy1 = span(iy, -OVERHANG, 0.0)
            ex0, ex1 = span(ix, -OVERHANG, xd)
            ey0, ey1 = span(iy, -OVERHANG, yd)
            seq.lips = [Box(ox0, ox1, ey0, ey1, -LIP_DEPTH, top),
                        Box(ex0, ex1, oy0, oy1, -LIP_DEPTH, top)]

    face_x, face_y = -dx * xd, -dy * yd
    ctr_x, ctr_y = face_x - dx * r, face_y - dy * r          # bit center when it touches

    if mode == "Z":
        sx, sy = (seq.block.x0 + seq.block.x1) / 2 if block else ix * 30.0, \
            (seq.block.y0 + seq.block.y1) / 2 if block else iy * 30.0
        b.start((sx, sy, top + START_HEIGHT))
        b.go("Z", (sx, sy, top), (sx, sy, top))
        b.go("Z", (sx, sy, max(top, top + SAFE_Z)))
        seq.targets.append((sx, sy, top, r))
        if block:
            seq.engrave = (sx, sy, top, max(ENGRAVE_R, r + 2.0))
        seq.steps = [("Z", "top")]
        seq.origin = None
    elif mode == "XYZ":
        sx, sy = -dx * xd + dx * 10, -dy * yd + dy * 10
        seq.targets.append((sx, sy, top, r))
        if block:
            seq.engrave = (sx, sy, top, max(ENGRAVE_R, r + 2.0))
        z0 = top + START_HEIGHT
        b.start((sx, sy, z0))
        b.go("Z", (sx, sy, top), (sx, sy, top))
        zu = top + P("probe.xy_raise")
        b.go("Z", (sx, sy, zu))
        b.go("X", (sx - dx * (clear + r), sy, zu))
        zl = zu - lower
        b.go("X", (sx - dx * (clear + r), sy, zl))
        b.go("X", (ctr_x, sy, zl), (face_x, sy, zl))
        bx = ctr_x - dx * side
        b.go("X", (bx, sy, zl))
        b.go("Y", (bx, sy, zl + lower))
        px, py = bx + dx * (P("probe.y_inset") + 2 * r), sy - dy * (clear + r)
        b.go("Y", (px, py, zl + lower))
        b.go("Y", (px, py, zl))
        b.go("Y", (px, ctr_y, zl), (px, face_y, zl))
        b.go("Y", (px, ctr_y - dy * side, zl))
        ze = max(zl, top + SAFE_Z)
        b.go("Z", (px, ctr_y - dy * side, ze))
        b.go("Z", (face_x, face_y, ze))            # then over the block's tip / X0 Y0
        seq.steps = [("Z", "top"), ("X", "face"), ("Y", "face")]
        seq.origin = (0.0, 0.0, top)
    else:
        zl = top - lower if lower_first else max(top - 6.0, -THICK + 4.0)

        def begin(x, y):
            if lower_first:
                b.start((x, y, top + START_HEIGHT))
                b.go("Z", (x, y, zl))
            else:
                b.start((x, y, zl))
        if mode == "X":
            ypos = iy * (yd / 2.0 if block else 25.0)
            begin(ctr_x - dx * 16, ypos)
            b.go("X", (ctr_x, ypos, zl), (face_x, ypos, zl))
            b.go("X", (ctr_x - dx * side, ypos, zl))
            b.go("X", (ctr_x - dx * side, ypos, max(zl, top + SAFE_Z)))
        else:
            xpos = ix * (xd / 2.0 if block else 25.0)
            begin(xpos, ctr_y - dy * 16)
            b.go("Y", (xpos, ctr_y, zl), (xpos, face_y, zl))
            b.go("Y", (xpos, ctr_y - dy * side, zl))
            b.go("Y", (xpos, ctr_y - dy * side, max(zl, top + SAFE_Z)))
        seq.steps = ([("Z", "down")] if lower_first else []) + [(mode, "face")]
        seq.origin = None
    _timeline(seq)
    return seq


def at(seq, t):
    """State at time t: (tip position, index of the current leg, set of contact indexes reached,
    flash 0..1 (just touched)). t is clamped to the run."""
    t = min(max(t, 0.0), seq.total)
    reached = []
    flash = 0.0
    pos = seq.legs[0].a
    cur = 0
    for i, lg in enumerate(seq.legs):
        if t < lg.t0:
            break
        cur = i
        if t >= lg.t1:
            pos = lg.b
            if lg.contact:
                reached.append(i)
                dt = t - lg.t1
                if dt < DWELL:
                    flash = 1.0 - dt / DWELL
        else:
            f = (t - lg.t0) / max(lg.t1 - lg.t0, 1e-9)
            pos = tuple(a + (b - a) * f for a, b in zip(lg.a, lg.b))
    return pos, cur, reached, flash
