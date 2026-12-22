"""Toolpath of a program, for the preview, the file info (size, run time) and progress.

Work coordinates, mm. Moves are straight segments; G2/G3 arcs (G17 / G18 / G19, I/J/K or R) are
split into short chords; the third axis is spread over the arc (helix). G53 / G28 moves (machine
coordinates) are left out of the drawing. Time is distance / feed for cutting moves and distance / rapid speed for
G0 (no acceleration, so real jobs take somewhat longer: shown as "about").
"""
import math
from array import array

from .block import GcodeError, parse

ARC_CHORD_MM = 0.5
MAX_ARC_SEGMENTS = 128


class Toolpath:
    def __init__(self):
        self.pts = array("f")         # x0 y0 z0 x1 y1 z1 per segment
        self.kind = bytearray()       # 0 rapid, 1 cut
        self.line = array("i")        # source line number per segment
        self.feed = array("f")        # feed mm/min per segment (0 for rapids)
        self.tool = array("i")        # tool in the spindle per segment: the T of the last M6,
                                      # -1 = whatever was in at the start
        self.known = bytearray()      # 1 = the segment starts where the program put the bit (every
                                      # axis set since the start / G28 / G53), 0 = assumed start
        self.lo = [math.inf] * 3      # bounds of cutting moves
        self.hi = [-math.inf] * 3
        self.move_lo = [math.inf] * 3  # bounds of every move (rapids too), per axis only once the
        self.move_hi = [-math.inf] * 3  # program has set it (the start position isn't known)
        self.cut_mm = 0.0
        self.rapid_mm = 0.0
        self.seconds = 0.0
        self.line_seconds = None      # cumulative estimated seconds at the end of each line
        self.tools = []
        self.errors = 0
        self.lines = 0
        self.units_seen = set()
        self.first_cut = None         # (x, y, z) where the first cutting move starts
        self.first_cut_known = False  # every axis of it set by the program (else it's wherever
                                      # the bit happens to be when the job starts)

    def __len__(self):
        return len(self.kind)

    @property
    def has_cuts(self):
        return self.lo[0] != math.inf

    def size(self):
        if not self.has_cuts:
            return (0.0, 0.0, 0.0)
        return tuple(self.hi[i] - self.lo[i] for i in range(3))

    def outside(self, lo, hi, eps=0.01):
        """Where the moves leave the box lo..hi (work coordinates, mm): [(axis index, the
        program's min, its max), ...] for every axis that goes past either end; [] = all inside."""
        out = []
        for i in range(3):
            a, b = self.move_lo[i], self.move_hi[i]
            if a == math.inf:
                continue
            if a < lo[i] - eps or b > hi[i] + eps:
                out.append((i, a, b))
        return out

    def seconds_until(self, line_no):
        """Estimated seconds from the start to the end of `line_no`."""
        if not self.line_seconds or line_no is None or line_no <= 0:
            return 0.0
        i = min(line_no, len(self.line_seconds)) - 1
        return self.line_seconds[i]


def build(lines, rapid_mm_min=5000.0, start=(0.0, 0.0, 0.0), total=None):
    """lines: program text lines, or GcodeLayer.expand() output (Src: several lines may belong to
    one file line, e.g. a drill cycle's moves); then `total` = the file's line count. Returns a
    Toolpath (never raises on bad lines; counts them)."""
    tp = Toolpath()
    items = [(s.n, s.block or s.text) if hasattr(s, "n") else (i, s) for i, s in enumerate(lines, 1)]
    tp.lines = total if total is not None else len(lines)
    ends = {}                     # file line -> estimated seconds at its end
    pos = list(start)
    known = [False] * 3           # axis set by the program (absolute) since the start / G28 / G53
    units, absolute, motion, feed, plane = 1.0, True, 0, 1000.0, "XY"
    secs = 0.0
    rapid = max(float(rapid_mm_min), 1.0)
    tool, next_tool = -1, -1
    start_known = False

    def mark(p):
        for i in range(3):
            if known[i]:
                if p[i] < tp.move_lo[i]:
                    tp.move_lo[i] = p[i]
                if p[i] > tp.move_hi[i]:
                    tp.move_hi[i] = p[i]

    def seg(a, b, cut, n):
        nonlocal secs
        d = math.dist(a, b)
        if d <= 0:
            return
        tp.pts.extend((a[0], a[1], a[2], b[0], b[1], b[2]))
        tp.kind.append(1 if cut else 0)
        tp.line.append(n)
        tp.feed.append(feed if cut else 0.0)
        tp.tool.append(tool)
        tp.known.append(1 if start_known else 0)
        mark(b)
        if cut:
            tp.cut_mm += d
            secs += d / max(feed, 1e-6) * 60.0
            for i in range(3):
                for v in (a[i], b[i]):
                    if v < tp.lo[i]:
                        tp.lo[i] = v
                    if v > tp.hi[i]:
                        tp.hi[i] = v
        else:
            tp.rapid_mm += d
            secs += d / rapid * 60.0

    for n, text in items:
        try:
            b = text if not isinstance(text, str) else parse(text.rstrip("\r\n"), n)
        except GcodeError:
            tp.errors += 1
            ends[n] = secs
            continue
        if b.empty:
            ends[n] = secs
            continue
        codes = b.codes
        if "G20" in codes:
            units = 25.4
            tp.units_seen.add("in")
        if "G21" in codes:
            units = 1.0
            tp.units_seen.add("mm")
        if "G90" in codes:
            absolute = True
        if "G91" in codes:
            absolute = False
        for c, p in (("G17", "XY"), ("G18", "XZ"), ("G19", "YZ")):
            if c in codes:
                plane = p
        if "F" in b.words:
            feed = b.words["F"] * units
        if "T" in b.words and int(b.words["T"]) not in tp.tools:
            tp.tools.append(int(b.words["T"]))
        if "T" in b.words:
            next_tool = int(b.words["T"])
        if "M6" in codes:
            tool = next_tool
        for c in codes:
            if c in ("G0", "G1", "G2", "G3"):
                motion = int(c[1:])
        if "G53" in codes or "G28" in codes:
            # machine coordinates (the controller keeps these inside travel): where the tool ends
            # up in work coordinates isn't known here, so those axes aren't checked until set again
            axes = [i for i, k in enumerate("XYZ") if k in b.words]
            for i in (axes if axes or "G53" in codes else range(3)):
                known[i] = False
            ends[n] = secs
            continue
        if not any(k in b.words for k in "XYZ"):
            ends[n] = secs
            continue
        start_known = all(known)
        before = len(tp.kind)
        new = list(pos)
        for i, k in enumerate("XYZ"):
            if k in b.words:
                v = b.words[k] * units
                new[i] = v if absolute else pos[i] + v
                if absolute:
                    known[i] = True
        if motion in (2, 3):
            _arc(pos, new, b.words, units, motion == 2, lambda a, c: seg(a, c, True, n), plane)
        else:
            seg(pos, new, motion != 0, n)
        if tp.first_cut is None and 1 in tp.kind[before:]:
            j = before + tp.kind[before:].index(1)
            tp.first_cut = tuple(tp.pts[6 * j:6 * j + 3])
            tp.first_cut_known = start_known
        mark(new)
        pos = new
        ends[n] = secs
    tp.seconds = secs
    tp.line_seconds = array("f")
    last = 0.0
    for k in range(1, tp.lines + 1):
        last = ends.get(k, last)
        tp.line_seconds.append(last)
    return tp


SPEED_RAPID, SPEED_SLOW, SPEED_MEDIUM, SPEED_MAIN = 0, 1, 2, 3


def speed_groups(tp):
    """Segment indices grouped by speed, for the preview's colours (owner, 2026-11-24):
    {SPEED_SLOW, SPEED_MEDIUM, SPEED_MAIN, SPEED_RAPID: [index, ...]}.

    The main feed is the one with the most cutting distance (most of the job's cuts). Cuts below
    half of it are slow (plunges, ramps), up to 0.9x medium, up to 2x main; anything faster, and
    every G0, counts as rapid (travel, usually off the workpiece: some CAM posts write fast G1s
    instead of G0)."""
    pts, kind, feed = tp.pts, tp.kind, tp.feed
    n = len(kind)
    dist = {}
    for i in range(n):
        if kind[i]:
            j = 6 * i
            d = math.dist(pts[j:j + 3], pts[j + 3:j + 6])
            f = round(feed[i])
            dist[f] = dist.get(f, 0.0) + d
    groups = {SPEED_RAPID: [], SPEED_SLOW: [], SPEED_MEDIUM: [], SPEED_MAIN: []}
    main = max(dist, key=dist.get) if dist else 0.0
    for i in range(n):
        f = feed[i]
        if not kind[i] or f > 2.0 * main:
            g = SPEED_RAPID
        elif f < 0.5 * main:
            g = SPEED_SLOW
        elif f < 0.9 * main:
            g = SPEED_MEDIUM
        else:
            g = SPEED_MAIN
        groups[g].append(i)
    return groups


# plane -> (first axis, second axis, linear axis, first offset word, second offset word); the
# first/second pair is ordered so that G2 is clockwise looking down the plane's normal (+Z, +Y, +X)
PLANES = {"XY": (0, 1, 2, "I", "J"), "XZ": (2, 0, 1, "K", "I"), "YZ": (1, 2, 0, "J", "K")}


def _arc(p0, p1, words, units, cw, emit, plane="XY"):
    """G2/G3 in the G17 / G18 / G19 plane: centre offsets (incremental I/J/K) or R. The third
    axis moves linearly over the arc (helix)."""
    ia, ib, il, wa, wb = PLANES[plane]
    a0_, b0_ = p0[ia], p0[ib]
    a1_, b1_ = p1[ia], p1[ib]
    if wa in words or wb in words:
        ca = a0_ + words.get(wa, 0.0) * units
        cb = b0_ + words.get(wb, 0.0) * units
    elif "R" in words:
        r = words["R"] * units
        da, db = a1_ - a0_, b1_ - b0_
        d = math.hypot(da, db)
        if d == 0 or abs(r) < d / 2:
            emit(p0, p1)
            return
        h = math.sqrt(max(r * r - d * d / 4, 0.0))
        ma, mb = a0_ + da / 2, b0_ + db / 2
        # centre on the left of the chord for (G3, r>0) / (G2, r<0)
        s = (1 if cw else -1) * (1 if r > 0 else -1)
        ca, cb = ma + s * h * db / d, mb - s * h * da / d
    else:
        emit(p0, p1)
        return
    r = math.hypot(a0_ - ca, b0_ - cb)
    t0 = math.atan2(b0_ - cb, a0_ - ca)
    t1 = math.atan2(b1_ - cb, a1_ - ca)
    sweep = t1 - t0
    if cw:
        if sweep >= 0:
            sweep -= 2 * math.pi
    elif sweep <= 0:
        sweep += 2 * math.pi
    if abs(a1_ - a0_) < 1e-9 and abs(b1_ - b0_) < 1e-9:      # full circle
        sweep = -2 * math.pi if cw else 2 * math.pi
    n = int(min(MAX_ARC_SEGMENTS, max(2, math.ceil(abs(sweep) * r / ARC_CHORD_MM))))
    l0, l1 = p0[il], p1[il]
    prev = p0
    for k in range(1, n + 1):
        t = k / n
        ang = t0 + sweep * t
        pt = [0.0, 0.0, 0.0]
        pt[ia], pt[ib], pt[il] = ca + r * math.cos(ang), cb + r * math.sin(ang), l0 + (l1 - l0) * t
        pt = tuple(p1) if k == n else tuple(pt)
        emit(prev, pt)
        prev = pt


def fmt_duration(seconds):
    s = int(round(seconds))
    if s < 60:
        return "%d s" % s
    h, m = divmod(s // 60, 60)
    return "%d h %02d min" % (h, m) if h else "%d min" % m
