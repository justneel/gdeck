"""The way back to the work after a tool change (owner, 2026-12-16), without GTK (unit-tested).

Between files the owner jogs the bit clear of the clamps, changes the tool (Tools screen, or the
tool changer), loads the next file and taps Go to start. Without this, Go to start goes straight
there and can cross a clamp. With it, Go to start first goes back the way the owner jogged out.

Recording: a path starts at an **anchor**, a moment the bit was at the work:
  - a job ended (finished, aborted or stopped by an error);
  - a probe finished (X / Y / Z, hole, stock-rotation touches: routine "probing");
  - a new X or Y zero was set with the Machine screen's Zero (not homing's work-zero clear, which
    happens at the home corner).
Then every move the owner makes is recorded: step and joystick jogs, gamepad, MDI and macros,
sampled from the machine position on every screen refresh and thinned (SIMPLIFY_MM) to its
corners. Moves gDeck makes itself are not recorded: tool change, tool setter, load retract and
Go to start (no recording while any routine runs, probing included). A new anchor starts a new path (the old one is gone).

Dropped (no path, Go to start goes straight as before): homing (finished or not), a job started,
an axis not homed any more, the feature turned off (Setup > Preferences > "Go to start: back
along the jog path", on by default), and once Go to start has followed it to the end.

Going back (return_moves): from where the bit is now, through the recorded points newest to
oldest, to the anchor; the Run screen then goes to the job's start as before. The first leg goes
up to the top of Z's travel before it moves X / Y when the bit isn't at the last recorded point
(the reverse of how a tool change leaves it there). Every leg moves Z first when that lifts the bit
and last when it lowers it, so X / Y travel at the higher of the leg's two ends, never below
the line the bit was jogged along.

Tool length: points are stored as the tip's height (machine Z minus the tool offset at the time).
Going back adds the tool offset now, so a longer new bit's tip passes the clamps at the same
height as the old one's did. A height past the top of Z's travel is held at the top.
Machine positions, mm. In memory only: a restart needs homing, which drops it anyway.
"""
import math

MIN_STEP_MM = 0.5        # a sample closer than this to the last one isn't kept
SIMPLIFY_MM = 0.5        # recorded points within this of the line through their neighbours go
MAX_SAMPLES = 300        # thinned when longer (keeps every refresh cheap on the Pi)
AT_POINT_MM = 0.05       # the bit counts as at a point when this close
ANCHOR_ROUTINES = ("probing",)


def simplify(pts, tol=SIMPLIFY_MM):
    """Ramer-Douglas-Peucker in 3D: the corners of a jogged path, first and last kept."""
    if len(pts) < 3:
        return list(pts)
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        best, idx = -1.0, None
        for i in range(a + 1, b):
            d = _dist_to_segment(pts[i], pts[a], pts[b])
            if d > best:
                best, idx = d, i
        if idx is not None and best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(pts, keep) if k]


def _dist_to_segment(p, a, b):
    ab = [b[i] - a[i] for i in range(3)]
    ap = [p[i] - a[i] for i in range(3)]
    n = sum(v * v for v in ab)
    t = 0.0 if n == 0 else max(0.0, min(1.0, sum(ab[i] * ap[i] for i in range(3)) / n))
    return math.dist(p, [a[i] + t * ab[i] for i in range(3)])


class JogPath:
    def __init__(self, store):
        self.store = store
        self.points = []          # [x, y, tip z] machine mm; [0] is the anchor
        self.paused = False       # the Run screen's Go to start is moving: don't record it
        self._simple = None       # simplify(points), until points change

    # ------------------------------------------------------------ state

    def enabled(self):
        return bool(self.store.get("jog_path_return"))

    def usable(self):
        """There is a way back that differs from going straight."""
        return self.enabled() and len(self.points) >= 1

    def clear(self):
        self.points = []
        self._simple = None

    # ------------------------------------------------------------ recording

    def anchor(self, machine):
        """The bit is at the work now: a new path starts here."""
        self.clear()
        p = _tip(machine)
        if p is not None and _homed(machine):
            self.points = [p]

    def on_event(self, machine, kind, info):
        """Machine events: a job start drops the path, homing drops it, a probe anchors it. A job's
        end anchors it too, but the Run screen says when (job_ended), since only it knows that an
        abort or error ended a job."""
        if kind == "program_start":
            self.clear()
        elif kind == "routine_done":
            name = info.get("name")
            if name == "homing":
                self.clear()
            elif name in ANCHOR_ROUTINES and info.get("ok"):
                self.anchor(machine)

    def job_ended(self, machine):
        self.anchor(machine)

    def sample(self, machine):
        """Every screen refresh: record where the bit is (when the owner moved it)."""
        if not self.enabled() or machine is None:
            return
        if not _homed(machine):
            self.clear()
            return
        if not self.points or self.paused:
            return
        routine = getattr(machine, "routine", None)
        if routine is not None:
            if getattr(routine, "NAME", "") == "homing":
                self.clear()
            return                                # gDeck's own moves (and probing) aren't jogs
        if getattr(machine, "program_running", False):
            return
        p = _tip(machine)
        if p is None or math.dist(p, self.points[-1]) < MIN_STEP_MM:
            return
        self.points.append(p)
        self._simple = None
        if len(self.points) > MAX_SAMPLES:
            self.points = simplify(self.points)

    # ------------------------------------------------------------ going back

    def return_moves(self, machine, z_top):
        """[(x, y, z), ...] machine mm to visit in order, newest point first, ending at the anchor;
        each is reached with Z first when that lifts the bit, last when it lowers it (see
        legs()). Empty when there's nothing to go back along."""
        if not self.usable() or machine is None:
            return []
        off = float(getattr(machine, "tool_offset", None) or 0.0)
        if self._simple is None:
            self._simple = simplify(self.points)
        pts = [(x, y, min(z + off, z_top)) for x, y, z in reversed(self._simple)]
        here = _mpos(machine)
        out = []
        if here is not None and math.dist(here[:2], pts[0][:2]) > AT_POINT_MM:
            out.append((here[0], here[1], z_top))        # up first, as a tool change came here
        for p in pts:
            prev = out[-1] if out else here
            if prev is None or math.dist(prev, p) > AT_POINT_MM:
                out.append(p)
        return out

    @staticmethod
    def legs(start, moves):
        """Split each move into Z and X / Y steps: [('z', z) | ('xy', x, y), ...]."""
        steps = []
        cur = list(start)
        for x, y, z in moves:
            moved_xy = math.dist(cur[:2], (x, y)) > AT_POINT_MM
            moved_z = abs(cur[2] - z) > AT_POINT_MM
            if moved_z and z >= cur[2]:
                steps.append(("z", z))
            if moved_xy:
                steps.append(("xy", x, y))
            if moved_z and z < cur[2]:
                steps.append(("z", z))
            cur = [x, y, z]
        return steps


def machine_mm(machine):
    """[x, y, z] machine position in mm (the status is in the controller's G20 / G21 units)."""
    mp = (getattr(machine, "status", None) or {}).get("mpos")
    if mp is None:
        return None
    modal = getattr(machine, "modal", None)
    if modal is not None:
        return [float(modal.to_mm(a, v)) for a, v in zip("XYZ", mp[:3])]
    return [float(v) for v in mp[:3]]


_mpos = machine_mm


def _tip(machine):
    mp = _mpos(machine)
    if mp is None:
        return None
    mp[2] -= float(getattr(machine, "tool_offset", None) or 0.0)
    return mp



def _homed(machine):
    h = getattr(machine, "homed", None)
    return bool(h) and all(h[:3])
