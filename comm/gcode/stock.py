"""The stock (the piece of material) a program is made for: its size and where the work zero is on it.

G-code has no standard word for it. The comment that several CAM posts write, and gDeck reads, comes
from the CutViewer simulator:

    (STOCK/BLOCK, length, width, height, originX, originY, originZ)

Lengths are in the program's units (G20 / G21). The origin is the work zero measured from the stock's
lower front left corner, so any zero fits: a corner, the middle, a hole's centre, a point beside the
stock. (STOCK/BLOCK, 100, 70, 30, 50, 35, 30) = zero in the middle of the top.

A comment without all six numbers isn't used: where the stock sits would be a guess.
stdlib only.
"""
import math
import re
from dataclasses import dataclass

from .rotation import turn

MM_PER_IN = 25.4
OVERCUT_EPS = 0.01                 # mm: rounding in the file isn't "deeper"

_STOCK = re.compile(r"[(;]\s*STOCK/BLOCK\s*,([^);]*)", re.I)
_COMMENT = re.compile(r"\([^)]*\)|;.*$")
_UNITS = re.compile(r"G\s*0*(20|21)(?![\d.])", re.I)


@dataclass(frozen=True)
class Stock:
    size: tuple                    # (x, y, z) mm
    origin: tuple                  # work zero from the lower front left corner, mm

    @property
    def lo(self):
        """Lower front left corner in work coordinates (before any stock rotation)."""
        return tuple(-o for o in self.origin)

    @property
    def hi(self):
        return tuple(s - o for s, o in zip(self.size, self.origin))

    def corners(self, rotation=0.0):
        """The four (x, y) corners in work coordinates, counter-clockwise from the front left,
        turned about the work zero by the stock rotation (degrees), as the job is."""
        (x0, y0, _), (x1, y1, _) = self.lo, self.hi
        return [turn(x, y, rotation) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]

    def comment(self):
        """The comment for a program in mm."""
        return "(STOCK/BLOCK, %s)" % ", ".join(_num(v) for v in self.size + self.origin)


def make(size, origin):
    """Stock, or None if the numbers don't describe one."""
    try:
        size, origin = tuple(float(v) for v in size), tuple(float(v) for v in origin)
    except (TypeError, ValueError):
        return None
    if len(size) != 3 or len(origin) != 3 or not all(math.isfinite(v) for v in size + origin):
        return None
    return Stock(size, origin) if min(size) > 0 else None


def from_lines(lines):
    """Stock of the first usable STOCK/BLOCK comment, or None."""
    for n, text in enumerate(lines):
        m = _STOCK.search(text)
        if m is None:
            continue
        parts = [p.strip() for p in m.group(1).split(",")]
        try:
            v = [float(p) for p in parts[:6]]
        except ValueError:
            continue
        k = _units_at(lines, n)
        stock = make([a * k for a in v[:3]], [a * k for a in v[3:]])
        if stock is not None:
            return stock
    return None


def _units_at(lines, n):
    """mm per unit at line index n: the last G20 / G21 up to there, else the first after it (posts
    write the comment before or after it), else mm, as the toolpath assumes."""
    for text in reversed(lines[:n + 1]):
        found = _UNITS.findall(_COMMENT.sub("", text))
        if found:
            return MM_PER_IN if found[-1] == "20" else 1.0
    for text in lines[n + 1:]:
        found = _UNITS.findall(_COMMENT.sub("", text))
        if found:
            return MM_PER_IN if found[0] == "20" else 1.0
    return 1.0


def overcut(tp, stock, limit=0.0):
    """(mm below the stock's bottom, file line, Toolpath.tool) of the deepest cut in toolpath `tp`,
    or None if no cut goes more than `limit` below it."""
    if tp is None or stock is None or not tp.has_cuts:
        return None
    bottom = stock.lo[2]
    if bottom - tp.lo[2] <= limit + OVERCUT_EPS:
        return None
    pts, kind = tp.pts, tp.kind
    best = min((i for i in range(len(tp)) if kind[i]),
               key=lambda i: min(pts[6 * i + 2], pts[6 * i + 5]))
    return bottom - tp.lo[2], tp.line[best], tp.tool[best]


def _num(v):
    t = ("%.4f" % v).rstrip("0").rstrip(".")
    return "0" if t in ("-0", "") else t
