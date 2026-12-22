"""Center from points marked by hand: the circle through them, and the zero set from it.

For a hole or a rod that doesn't conduct: the user turns the bit by hand and
steps it toward the wall until it just stops turning freely, marks that position, and repeats
around the circle (ui/probe/hand.py is the guide). Each mark is the bit's center when its edge
touches, so the marks lie on a circle around the hole's / rod's own center, whatever the bit's
diameter: smaller than a hole by the bit's radius, larger than a rod by it. The tool diameter is
only needed to report the size.

fit_circle() is plain math. SetCenter sets X0 Y0 at the center without moving the machine.
"""
import math

from . import Routine
from .. import state as P

MIN_POINTS = 3            # a circle needs three
MAX_GAP_DEG = 200.0       # marks bunched on one side don't fix the center: refused past this gap


def fit_circle(points):
    """Least-squares circle through [(x, y)] -> (cx, cy, radius, worst), worst = the largest
    distance of a mark from the circle (always ~0 with three marks). ValueError with a message for
    the user when the marks don't give a center."""
    pts = [(float(p[0]), float(p[1])) for p in points]
    n = len(pts)
    if n < MIN_POINTS:
        raise ValueError("Mark at least %d points." % MIN_POINTS)
    mx, my = sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n
    uv = [(x - mx, y - my) for x, y in pts]
    scale = max(math.hypot(u, v) for u, v in uv)
    bad = ValueError("These points don't make a circle: mark them spread around it.")
    if scale < 1e-3:
        raise bad
    # algebraic fit (Kasa) to start from
    suu, svv = sum(u * u for u, _ in uv), sum(v * v for _, v in uv)
    suv = sum(u * v for u, v in uv)
    a = sum(u * (u * u + v * v) for u, v in uv) / 2
    b = sum(v * (u * u + v * v) for u, v in uv) / 2
    det = suu * svv - suv * suv
    if det < 1e-6 * scale ** 4:
        raise bad                                  # in a line
    cu, cv = (a * svv - b * suv) / det, (b * suu - a * suv) / det
    # then the distances themselves (Gauss-Newton)
    for _ in range(20):
        d = [math.hypot(u - cu, v - cv) for u, v in uv]
        if min(d) < 1e-9:
            raise bad
        r = sum(d) / n
        dirs = [((u - cu) / k, (v - cv) / k) for (u, v), k in zip(uv, d)]
        ax, ay = sum(p[0] for p in dirs) / n, sum(p[1] for p in dirs) / n
        rows = [(p[0] - ax, p[1] - ay, k - r) for p, k in zip(dirs, d)]
        sxx, syy = sum(q[0] ** 2 for q in rows), sum(q[1] ** 2 for q in rows)
        sxy = sum(q[0] * q[1] for q in rows)
        gx, gy = sum(q[0] * q[2] for q in rows), sum(q[1] * q[2] for q in rows)
        det = sxx * syy - sxy * sxy
        if det < 1e-9:
            break
        du, dv = (gx * syy - gy * sxy) / det, (gy * sxx - gx * sxy) / det
        cu, cv = cu + du, cv + dv
        if math.hypot(du, dv) < 1e-7:
            break
    d = [math.hypot(u - cu, v - cv) for u, v in uv]
    r = sum(d) / n
    angles = sorted(math.degrees(math.atan2(v - cv, u - cu)) % 360 for u, v in uv)
    gap = max((q - p) % 360 or 360.0 for p, q in zip(angles, angles[1:] + angles[:1]))
    if gap > MAX_GAP_DEG:
        raise ValueError("The points are all on one side. Mark some on the other side too.")
    return cu + mx, cv + my, r, max(abs(k - r) for k in d)


class SetCenter(Routine):
    """X0 Y0 at machine (x, y), worked out from where the bit is now. Nothing moves."""
    NAME = "probing"
    SYSTEM_MODE = P.SystemMode.PROBING

    def __init__(self, settings, center, text=""):
        super().__init__(settings)
        self.center = (float(center[0]), float(center[1]))
        self.text = text
        self.shifts, self.results = {}, {}

    def attach(self, machine):
        super().attach(machine)
        if machine.status["state"] not in (P.MachState.IDLE, P.MachState.SPINDLE_ERROR, None):
            self.fail("Machine not ready")
            return
        self.status = "Setting X0 Y0"
        self.state = "START"
        self.stale_pos()
        self.set_timeout(2, "Failed to read machine position")

    def service(self):
        if not self.in_system_mode():
            self.enter_mode()
            return
        if self.need_pos():
            return
        for i, name in enumerate("XY"):
            value = round(self.mpos[i] - self.center[i], 3)
            self.shifts[name] = round(value - self.work_pos(i), 3)
            self.set_work(i, value)
            self.results[name] = value
        self.finish(True, self.summary())

    def summary(self):
        return self.text
