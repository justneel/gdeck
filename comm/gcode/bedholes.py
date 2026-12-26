"""Bed holes: the threaded holes in a spoilboard / table that hold-down screws go into (owner,
2026-12-17).

A hole file (JSON, shareable: copy it to another machine with the same table) lists them in
MACHINE coordinates (mm), so they stay put whatever the work zero is:

    {
      "name": "50 mm grid",
      "defaults": {"hole_d": 6.0, "thread": "M6", "head_d": 13.0, "head_h": 3.0},
      "grids": [{"origin": [151.17, 180.0], "pitch": 50, "cols": [0, 1, 4, 5, 6, 9, 10],
                 "rows": 10}],
      "holes": [{"x": 412.5, "y": 30.0, "head_d": 16.0}]
    }

  defaults   hole_d (the hole's diameter), head_d / head_h (the screw head's diameter and height),
             thread (a label). Every grid and hole may override any of them.
  grids      origin [x, y] = the hole at column 0, row 0; pitch = one number or [x, y]; cols / rows
             = a count (0 .. n-1) or a list of grid steps (gaps in the grid). Steps go +X / +Y
             from the origin (negative pitch for the other way).
  holes      single holes: x, y (+ overrides).

A hole's id is its machine position rounded to 0.01 mm ("151.17,180"), so marks (which holes have
a screw in) survive edits to the file that don't move the hole.

Screws and the job (clashes): a screw is a column from far below up to the top of its head. The
head sits on the workpiece, so its top is head_h above the stock top (`base_z` = the stock top in
work Z: 0 when Z0 is on the stock, the stock thickness when Z0 is on the bed). A move clashes when
the bit (a cylinder of the tool's radius, tip at the move's Z) gets within head radius + bit radius
+ clearance of the hole's centre while the tip is below head top + z clearance. Rapids count too. Moves from a start the program hasn't set (the
first move, after G28 / G53) are left out: where they start from isn't known here.

Drill / bore (make_hole_job): G-code for one hole at a work position: drill with pecks when the
bit is as wide as the hole, else a helix down and a full circle at the depth (bore). Plain G0 / G1
/ G2 only, so every controller runs it. Numbers (feeds, pecks, rpm) come from the caller
(Setup > Parameters).

stdlib only.
"""
import json
import math

DEFAULTS = {"hole_d": 6.0, "thread": "", "head_d": 0.0, "head_h": 0.0}
KEYS = tuple(DEFAULTS)


class HoleFileError(ValueError):
    pass


class Hole:
    __slots__ = ("x", "y", "hole_d", "thread", "head_d", "head_h", "id")

    def __init__(self, x, y, hole_d, thread, head_d, head_h):
        self.x, self.y = float(x), float(y)
        self.hole_d, self.thread = float(hole_d), str(thread)
        self.head_d, self.head_h = float(head_d), float(head_h)
        self.id = hole_id(self.x, self.y)

    def __repr__(self):
        return "Hole(%s)" % self.id


def hole_id(x, y):
    def f(v):
        t = ("%.2f" % v).rstrip("0").rstrip(".")
        return "0" if t == "-0" else t
    return "%s,%s" % (f(x), f(y))


def _num(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise HoleFileError("%s must be a number" % what)
    return float(v)


def _props(d, base, what):
    out = dict(base)
    for k in KEYS:
        if k in d:
            out[k] = str(d[k]) if k == "thread" else _num(d[k], "%s: %s" % (what, k))
            if k != "thread" and out[k] < 0:
                raise HoleFileError("%s: %s can't be negative" % (what, k))
    return out


def _steps(v, what):
    if isinstance(v, bool):
        raise HoleFileError("%s must be a count or a list of steps" % what)
    if isinstance(v, int):
        if not 1 <= v <= 1000:
            raise HoleFileError("%s: count 1 to 1000" % what)
        return list(range(v))
    if isinstance(v, list) and v:
        out = []
        for s in v:
            if isinstance(s, bool) or not isinstance(s, int):
                raise HoleFileError("%s: steps must be whole numbers" % what)
            out.append(s)
        return out
    raise HoleFileError("%s must be a count or a list of steps" % what)


class HoleMap:
    """The holes of one file, in machine coordinates (mm)."""

    def __init__(self, name, holes):
        self.name = name
        self.holes = holes
        self.by_id = {h.id: h for h in holes}

    def __len__(self):
        return len(self.holes)

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict):
            raise HoleFileError("The hole file must be a JSON object")
        base = _props(data.get("defaults") or {}, DEFAULTS, "defaults")
        holes = []
        grids = data.get("grids") or []
        if not isinstance(grids, list):
            raise HoleFileError("grids must be a list")
        for gi, g in enumerate(grids, 1):
            what = "grid %d" % gi
            if not isinstance(g, dict):
                raise HoleFileError("%s must be an object" % what)
            props = _props(g, base, what)
            o = g.get("origin")
            if not (isinstance(o, list) and len(o) == 2):
                raise HoleFileError("%s: origin must be [x, y]" % what)
            ox, oy = _num(o[0], what + " origin"), _num(o[1], what + " origin")
            p = g.get("pitch")
            if isinstance(p, list) and len(p) == 2:
                px, py = _num(p[0], what + " pitch"), _num(p[1], what + " pitch")
            else:
                px = py = _num(p, what + " pitch")
            cols = _steps(g.get("cols", 1), what + " cols")
            rows = _steps(g.get("rows", 1), what + " rows")
            for r in rows:
                for c in cols:
                    holes.append(Hole(ox + c * px, oy + r * py, props["hole_d"], props["thread"],
                                      props["head_d"], props["head_h"]))
        single = data.get("holes") or []
        if not isinstance(single, list):
            raise HoleFileError("holes must be a list")
        for hi, h in enumerate(single, 1):
            what = "hole %d" % hi
            if not isinstance(h, dict):
                raise HoleFileError("%s must be an object" % what)
            props = _props(h, base, what)
            holes.append(Hole(_num(h.get("x"), what + " x"), _num(h.get("y"), what + " y"),
                              props["hole_d"], props["thread"], props["head_d"], props["head_h"]))
        seen, out = set(), []
        for h in holes:                       # the same hole twice (overlapping grids): keep one
            if h.id not in seen:
                seen.add(h.id)
                out.append(h)
        if not out:
            raise HoleFileError("The hole file lists no holes")
        return cls(str(data.get("name") or "Bed holes"), out)

    @classmethod
    def load(cls, path):
        try:
            with open(path) as f:
                data = json.load(f)
        except OSError as e:
            raise HoleFileError("Can't read the hole file: %s" % e.strerror)
        except ValueError as e:
            raise HoleFileError("The hole file isn't valid JSON: %s" % e)
        return cls.parse(data)

    def nearest(self, x, y, within):
        """The hole nearest machine (x, y) if its centre is within `within` mm, else None."""
        best, bd = None, within
        for h in self.holes:
            d = math.hypot(h.x - x, h.y - y)
            if d <= bd:
                best, bd = h, d
        return best


# ------------------------------------------------------------------ clashes

class Clash:
    __slots__ = ("hole", "line", "tool", "gap", "seg")

    def __init__(self, hole, line, tool, gap, seg):
        self.hole, self.line, self.tool, self.gap, self.seg = hole, line, tool, gap, seg


def _seg_dist_xy(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L <= 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
    return math.hypot(ax + t * dx - px, ay + t * dy - py)


def clashes(tp, screws, offset, tool_radius, base_z=0.0, clearance=2.0, z_clearance=2.0):
    """Moves of toolpath `tp` (work coordinates) that hit a screw.

    screws: Holes with a screw in (machine coordinates). offset: (x, y) work offset, work =
    machine - offset. tool_radius(tool) -> radius mm (tool: Toolpath.tool value, -1 = the tool in
    the spindle at the start). base_z: work Z of the surface the heads sit on.
    Returns one Clash per screw: the first move (file order) that hits it."""
    if not screws or tp is None or not len(tp):
        return []
    pts, line = tp.pts, tp.line
    tools = getattr(tp, "tool", None)
    known = getattr(tp, "known", None)
    cols = []
    for h in screws:
        hx, hy = h.x - offset[0], h.y - offset[1]
        cols.append((h, hx, hy, h.head_d / 2.0, base_z + h.head_h + z_clearance))
    top_all = max(c[4] for c in cols)
    radii = {}
    found = {}
    for i in range(len(tp)):
        j = 6 * i
        x0, y0, z0, x1, y1, z1 = pts[j:j + 6]
        if z0 >= top_all and z1 >= top_all:
            continue
        if known is not None and i < len(known) and not known[i]:
            continue                      # from wherever the bit was: not the program's move
        t = tools[i] if tools is not None and i < len(tools) else -1
        r = radii.get(t)
        if r is None:
            r = radii[t] = max(0.0, float(tool_radius(t) or 0.0))
        for h, hx, hy, hr, top in cols:
            if h.id in found:
                continue
            if z0 >= top and z1 >= top:
                continue
            # the part of the move below the head's top
            ax, ay, bx, by = x0, y0, x1, y1
            if z0 >= top or z1 >= top:
                f = (top - z0) / (z1 - z0)
                mx, my = x0 + f * (x1 - x0), y0 + f * (y1 - y0)
                if z0 >= top:
                    ax, ay = mx, my
                else:
                    bx, by = mx, my
            reach = hr + r + clearance
            if min(ax, bx) > hx + reach or max(ax, bx) < hx - reach or \
                    min(ay, by) > hy + reach or max(ay, by) < hy - reach:
                continue
            d = _seg_dist_xy(hx, hy, ax, ay, bx, by)
            if d < reach:
                found[h.id] = Clash(h, line[i], t, d - hr - r, i)
        if len(found) == len(cols):
            break
    return sorted(found.values(), key=lambda c: (c.line, c.hole.id))


class _Part:
    """Some of a toolpath's segments, as clashes() reads them."""

    def __init__(self, tp, idx):
        self.pts, self.line = [], [tp.line[i] for i in idx]
        for i in idx:
            self.pts.extend(tp.pts[6 * i:6 * i + 6])
        tools, known = getattr(tp, "tool", None), getattr(tp, "known", None)
        self.tool = [tools[i] if i < len(tools) else -1 for i in idx] if tools is not None else None
        self.known = [known[i] if i < len(known) else 1 for i in idx] if known is not None else None

    def __len__(self):
        return len(self.line)


class NearHoles:
    """A toolpath's moves that go below work Z `top`, sorted into squares, so a hole is checked
    against the moves near it only. Built once per toolpath; the work offset can then change
    (Move job slides the job over the holes)."""

    CELL = 10.0                               # mm

    def __init__(self, tp, top):
        self.tp = tp
        self.cells = {}
        self.tools = set()
        pts, tools = tp.pts, getattr(tp, "tool", None)
        c, cells = self.CELL, self.cells
        for i in range(len(tp)):
            j = 6 * i
            x0, y0, z0, x1, y1, z1 = pts[j:j + 6]
            if z0 >= top and z1 >= top:
                continue
            self.tools.add(tools[i] if tools is not None and i < len(tools) else -1)
            n = int(max(abs(x1 - x0), abs(y1 - y0)) / (c / 2)) + 1
            last = None
            for k in range(n + 1):            # a point at least every half square
                t = k / n
                cell = (int((x0 + t * (x1 - x0)) // c), int((y0 + t * (y1 - y0)) // c))
                if cell != last:
                    last = cell
                    at = cells.get(cell)
                    if at is None:
                        cells[cell] = [i]
                    elif at[-1] != i:
                        at.append(i)

    def clashes(self, screws, offset, tool_radius, base_z=0.0, clearance=2.0, z_clearance=2.0):
        """As clashes() (Clash.seg isn't the toolpath's index). tool_radius is also asked for tools
        that don't come near a hole, to know how far to look."""
        if not self.cells:
            return []
        c = self.CELL
        widest = max(max(0.0, float(tool_radius(t) or 0.0)) for t in self.tools)
        out = []
        for h in screws:
            x, y = h.x - offset[0], h.y - offset[1]
            r = h.head_d / 2.0 + widest + clearance + c / 2
            idx = set()
            for cx in range(int((x - r) // c), int((x + r) // c) + 1):
                for cy in range(int((y - r) // c), int((y + r) // c) + 1):
                    idx.update(self.cells.get((cx, cy), ()))
            if idx:
                out.extend(clashes(_Part(self.tp, sorted(idx)), [h], offset, tool_radius, base_z,
                                   clearance, z_clearance))
        return sorted(out, key=lambda k: (k.line, k.hole.id))


# ------------------------------------------------------------------ drill / bore

class HoleJobError(ValueError):
    pass


def _f(v):
    t = ("%.4f" % v).rstrip("0").rstrip(".")
    return "0" if t in ("-0", "") else t


def make_hole_job(x, y, hole_d, depth, bit_d, feed, plunge, rpm, safe_z=5.0, peck=2.0,
                  helix_pitch=1.0, title="", spindle=True):
    """G-code lines (mm, G90, work coordinates) to make a hole of diameter `hole_d` centred on
    (x, y), from Z0 down to -depth. Returns (lines, kind) with kind "drill" or "bore".
    The bit must be no wider than the hole (+0.01 mm)."""
    for name, v in (("hole diameter", hole_d), ("depth", depth), ("bit diameter", bit_d),
                    ("feed", feed), ("plunge feed", plunge), ("safe height", safe_z),
                    ("peck", peck), ("helix pitch", helix_pitch)):
        if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
            raise HoleJobError("The %s must be more than 0." % name)
    if bit_d > hole_d + 0.01:
        raise HoleJobError("The bit (⌀%s mm) is wider than the hole (⌀%s mm)."
                           % (_f(bit_d), _f(hole_d)))
    title = (title or "Hole at X%s Y%s" % (_f(x), _f(y))).replace("(", "").replace(")", "")
    out = ["(%s)" % title.replace(";", ","),
           "(made by gDeck: hole %s mm wide, %s mm deep, bit %s mm, Z0 = top of the material)"
           % (_f(hole_d), _f(depth), _f(bit_d)),
           "G21 G90 G17 G94"]
    if spindle and rpm:
        out.append("M3 S%d" % round(rpm))
    out.append("G0 Z%s" % _f(safe_z))
    r = (hole_d - bit_d) / 2.0
    if r < 0.05:
        kind = "drill"
        out.append("G0 X%s Y%s" % (_f(x), _f(y)))
        out.append("G0 Z%s" % _f(min(1.0, safe_z)))
        z = 0.0
        while z > -depth + 1e-9:
            z = max(z - peck, -depth)
            out.append("G1 Z%s F%s" % (_f(z), _f(plunge)))
            out.append("G0 Z%s" % _f(min(1.0, safe_z)))
            if z > -depth + 1e-9:
                out.append("G0 Z%s" % _f(z + 0.5))      # back down near the last depth
        out.append("G0 Z%s" % _f(safe_z))
    else:
        kind = "bore"
        sx = x + r
        out.append("G0 X%s Y%s" % (_f(sx), _f(y)))
        out.append("G0 Z%s" % _f(min(1.0, safe_z)))
        out.append("G1 Z0 F%s" % _f(plunge))
        z = 0.0
        while z > -depth + 1e-9:
            z = max(z - helix_pitch, -depth)
            out.append("G3 X%s Y%s Z%s I%s J0 F%s" % (_f(sx), _f(y), _f(z), _f(-r), _f(feed)))
        out.append("G3 X%s Y%s I%s J0 F%s" % (_f(sx), _f(y), _f(-r), _f(feed)))  # flat bottom
        out.append("G1 X%s Y%s F%s" % (_f(x), _f(y), _f(feed)))     # off the wall
        out.append("G0 Z%s" % _f(safe_z))
    if spindle and rpm:
        out.append("M5")
    out.append("M2")
    return out, kind
