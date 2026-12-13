"""Restore rapid moves in a program whose rapids were written as feed moves (owner, 2026-12-13).

Fusion 360 for Personal Use writes every rapid as a G1 at the cutting feed (sometimes F0), so a
job spends most of its time crawling between cuts. `restore_rapids(lines)` reads the program and
gives back the same lines with the moves that can't be cutting turned back into G0. It is not
part of the G-code translation layer: the Files screen runs it once, when a file is loaded with
"Restore rapid moves" ticked, and the Run screen shows, previews and runs the result. The file
on disk is never changed. G-code in, G-code out, controller-neutral.

Line for line: line N of the result is line N of the file (only its text may differ), so the
controller's line numbers, start-from-line and the spindle-load history still match.

Which moves become G0 (everything in program coordinates, compared in mm):
  1. A Z-only move up (no X / Y). The tool goes back along its own axis through space it was
     already in, so it can't hit material.
  2. Everything else only above the *safe height* = the highest Z the program cuts at, plus
     `gcode.rapid_margin` (Setup > Parameters, 1 mm). "Cuts at" counts:
       - both ends of every feed move with X / Y that isn't a link (below), arcs included;
       - the start of every Z-only move down that goes straight into a cut (the plunge's
         starting height, i.e. Fusion's feed height): a pass that rose over a tab and dropped
         back counts at the tab height, so a single full-depth pass with tabs keeps its feed.
     Above that height:
       - a Z-only move down whose end is still at or above it (clearance -> retract height);
       - the first Z move of the program / after G28 or G30 (Z unknown before it), same rule;
       - a *link*: a run of straight X / Y moves at one Z, right after a Z-only move up and
         right before the next Z-only move. Fusion's retract-move-plunge. Any other X / Y move
         at a known Z counts as a cut (so a program that moves across before its first retract
         gets a higher safe height, never a lower one).
  Never: arcs, moves that change X / Y and Z together, moves at an unknown Z (the first X / Y
  of a program), G53 / G28 / G30 / probing / canned cycles, anything in G91.

Each part of the program between work-offset changes (G54-G59.3, G92, G10, G52) gets its own
safe height, since Z means something else in each. A program with #parameters, [expressions] or
O-codes is left as it is (RapidsError).

Why this and not the Batch Post add-in's rules: that one takes the first Z-only move as the feed
height and converts any move at or above it, per operation; a pass whose first Z move is low
(or a full-depth pass that rises over tabs) can then rapid through material. Here the safe
height comes from the whole program's highest cut and plunge start, and links must be shaped
like Fusion's (up, across, down).

Modal state is kept right: a converted line is written "G0 ..." (its F word, if any, moves to
the next feed move), and the next feed move that relied on the G1 still in force gets "G1".
"""
import math
import re
from dataclasses import dataclass, field

from .. import params as PARAMS
from .block import GcodeError, NgcError, parse

MM_PER_IN = 25.4
TOL = 1e-6

_FRAME = ("G54", "G55", "G56", "G57", "G58", "G59", "G59.1", "G59.2", "G59.3", "G92", "G92.1",
          "G92.2", "G92.3", "G10", "G52")
_CANNED = ("G73", "G76", "G81", "G82", "G83", "G84", "G85", "G86", "G87", "G88", "G89")
_HOME = ("G28", "G30")
_PROBE = ("G38.2", "G38.3", "G38.4", "G38.5")
_MOTION = ("G0", "G1", "G2", "G3", "G80") + _CANNED + _PROBE + ("G33", "G33.1")
# codes a converted line may carry besides its G1 (modal, harmless on a G0 line)
_KEEP_OK = ("G1", "G0", "G17", "G18", "G19", "G90", "G94", "G20", "G21")
_N_PREFIX = re.compile(r"^(\s*/?\s*(?:[Nn]\s*\d+\s*)?)")
_TOKEN = re.compile(r"([A-Z])([-+]?(?:\d+\.?\d*|\.\d+))")


class RapidsError(Exception):
    """The program can't be read for rapid restoring (the message says why)."""


@dataclass
class Rapids:
    lines: list                       # same length as the input
    changed: list = field(default_factory=list)   # 1-based line numbers turned into G0
    safe_z_mm: list = field(default_factory=list)  # safe height of each part (None: no cuts)
    seconds_saved: float = 0.0        # 0 unless rapid_mm_min was given
    had_rapids: int = 0               # G0 lines already in the file

    @property
    def count(self):
        return len(self.changed)


@dataclass
class _Move:
    i: int                  # line index
    kind: str               # "line" (straight G0/G1), "arc", "other"
    rapid: bool             # written as G0 already
    z0: float               # Z before / after, mm (None: unknown)
    z1: float
    xy: bool                # X or Y changes
    zonly: bool             # only Z changes
    convertible: bool       # line could be rewritten as G0 (plain G1, nothing odd on it)
    length: float = 0.0     # mm, if known
    feed: float = 0.0       # mm/min in force


def _scan(lines):
    """Moves per frame: [[_Move, ...], ...]."""
    frames, moves = [], []
    k = 1.0                                   # mm per program unit
    absolute = True
    motion = None
    x = y = z = None                          # mm, program coordinates
    feed = 0.0
    for i, text in enumerate(lines):
        try:
            b = parse(text.rstrip("\r\n"), i + 1)
        except NgcError:
            raise RapidsError("line %d uses #parameters, [expressions] or O-codes; rapids are "
                              "not restored in such programs" % (i + 1)) from None
        except GcodeError as e:
            raise RapidsError("line %d: %s" % (i + 1, e.msg)) from None
        codes = b.codes
        for c in codes:
            if c == "G20":
                k = MM_PER_IN
            elif c == "G21":
                k = 1.0
            elif c == "G90":
                absolute = True
            elif c == "G91":
                absolute = False
            elif c in _MOTION:
                motion = c
        if "F" in b.words:
            feed = b.words["F"] * k
        if any(c in _FRAME for c in codes):
            frames.append(moves)
            moves = []
            x = y = z = None                  # positions in the new frame are unknown
            if not any(a in b.words for a in "XYZ") or "G10" in codes or "G92" in codes:
                continue
        axes = [a for a in "XYZ" if a in b.words]
        if not axes and not any(c in _HOME for c in codes):
            continue
        if any(c in _HOME for c in codes) or "G53" in codes or not absolute:
            moves.append(_Move(i, "other", False, z, None, True, False, False))
            x = y = z = None
            continue
        nx = b.words["X"] * k if "X" in b.words else x
        ny = b.words["Y"] * k if "Y" in b.words else y
        nz = b.words["Z"] * k if "Z" in b.words else z
        xy = ("X" in b.words and (x is None or abs(nx - x) > TOL)) or \
             ("Y" in b.words and (y is None or abs(ny - y) > TOL))
        zchg = "Z" in b.words and (z is None or abs(nz - z) > TOL)
        if motion in ("G0", "G1"):
            kind = "line"
        elif motion in ("G2", "G3"):
            kind = "arc"
        else:
            kind = "other"
        rapid = motion == "G0"
        convertible = (motion == "G1" and all(c in _KEEP_OK for c in codes)
                       and set(b.words) <= set("XYZF"))
        length = 0.0
        if None not in (x, y, z, nx, ny, nz) and kind == "line":
            length = math.dist((x, y, z), (nx, ny, nz))
        moves.append(_Move(i, kind, rapid, z, nz if kind != "other" else None,
                           xy, (not xy) and zchg, convertible, length, feed))
        if kind == "other":
            z = None if motion in _CANNED or motion in _PROBE else nz
            if motion in _CANNED:
                # a cycle ends at R or the start height; we don't follow it
                x, y = nx, ny
                continue
        x, y, z = nx, ny, nz
    frames.append(moves)
    return frames


def _count_g0(lines):
    n = 0
    for text in lines:
        try:
            b = parse(text.rstrip("\r\n"))
        except GcodeError:
            continue
        if "G0" in b.codes:
            n += 1
    return n


def _plan(moves, margin):
    """Indexes (into lines) to turn into G0, and the frame's safe height (mm or None)."""
    n = len(moves)
    # links: up (or first Z) -> straight XY run at one Z -> Z-only move
    link = [False] * n
    j = 0
    while j < n:
        m = moves[j]
        if m.kind == "line" and m.zonly and m.z0 is not None and m.z1 > m.z0:
            a = j + 1
            b = a
            while b < n and moves[b].kind == "line" and moves[b].xy and moves[b].z0 is not None \
                    and abs(moves[b].z0 - m.z1) < TOL and abs(moves[b].z1 - m.z1) < TOL:
                b += 1
            if b > a and b < n and moves[b].kind == "line" and moves[b].zonly:
                for t in range(a, b):
                    link[t] = True
            j = max(b, j + 1)
            continue
        j += 1

    top = -math.inf
    for t, m in enumerate(moves):
        if m.rapid and m.kind == "line":
            continue
        if m.kind == "arc" or (m.kind in ("line", "other") and m.xy and not link[t]):
            for v in (m.z0, m.z1):
                if v is not None:
                    top = max(top, v)
        elif m.kind == "other":
            # cycles, probing, homing: count whatever Z we know
            for v in (m.z0, m.z1):
                if v is not None:
                    top = max(top, v)
    # plunge starts: a Z-only move down straight into a cut
    for t in range(n - 1):
        m, nxt = moves[t], moves[t + 1]
        if m.kind == "line" and m.zonly and m.z0 is not None and m.z1 < m.z0 and \
                (nxt.kind == "arc" or (nxt.xy and not link[t + 1] and not nxt.rapid)):
            top = max(top, m.z0)
    if top == -math.inf:
        safe = None
    else:
        safe = top + margin

    out = []
    for t, m in enumerate(moves):
        if not m.convertible or m.kind != "line":
            continue
        if m.zonly and m.z0 is not None and m.z1 > m.z0:
            out.append(t)                                   # straight up
        elif safe is None:
            continue
        elif m.zonly and m.z1 >= safe - TOL:
            out.append(t)                                   # down (or first Z), stays above
        elif link[t] and m.z1 >= safe - TOL:
            out.append(t)                                   # retract-height link
    return out, safe


def _insert_after_prefix(text, words):
    m = _N_PREFIX.match(text)
    p = m.end() if m else 0
    return text[:p] + words + text[p:]


def _as_rapid(text):
    """'N20 G1 X5 Y6 F300 (c)' -> ('N20 G0X5Y6 (c)', 'F300' or None)."""
    b = parse(text.rstrip("\r\n"))
    tokens = _TOKEN.findall(b.clean)
    keep, feed = [], None
    for letter, value in tokens:
        if letter == "G" and float(value) in (0.0, 1.0):
            continue
        if letter == "F":
            feed = "F" + value
            continue
        keep.append(letter + value)
    prefix = ""
    m = _N_PREFIX.match(text)
    if m:
        prefix = m.group(1).rstrip()
        prefix = prefix + " " if prefix else ""
    new = prefix + "G0" + "".join(keep)
    if b.comment:
        new += " (" + b.comment.replace("(", "[").replace(")", "]") + ")"
    return new, feed


def restore_rapids(lines, rapid_mm_min=None, margin_mm=None):
    """See the module docstring. Raises RapidsError if the program can't be read."""
    margin = PARAMS.value("gcode.rapid_margin") if margin_mm is None else float(margin_mm)
    frames = _scan(lines)
    targets, safes = set(), []
    by_line = {}
    for moves in frames:
        idx, safe = _plan(moves, margin)
        safes.append(safe)
        for t in idx:
            targets.add(moves[t].i)
            by_line[moves[t].i] = moves[t]
    out = list(lines)
    pending_f = None
    after_convert = False          # the G1 in force was replaced by our G0
    saved = 0.0
    rapid = float(rapid_mm_min) if rapid_mm_min else None
    for i, text in enumerate(lines):
        if i in targets:
            new, f = _as_rapid(text)
            out[i] = new
            if f:
                pending_f = f
            after_convert = True
            m = by_line[i]
            if rapid and m.feed > 0 and m.length > 0:
                saved += m.length / m.feed * 60.0 - m.length / rapid * 60.0
            continue
        if not after_convert and pending_f is None:
            continue
        try:
            b = parse(text.rstrip("\r\n"))
        except GcodeError:
            continue
        has_motion = any(c in _MOTION or c in _HOME or c == "G53" for c in b.codes)
        moves = any(a in b.words for a in "XYZ")
        if has_motion:
            after_convert = False
            if pending_f and "F" not in b.words and any(c in ("G1", "G2", "G3") for c in b.codes):
                out[i] = _insert_after_prefix(text, pending_f)
                pending_f = None
            elif "F" in b.words:
                pending_f = None
            continue
        if "F" in b.words:
            pending_f = None                   # a new feed replaces the carried one
        if moves and after_convert:
            out[i] = _insert_after_prefix(text, "G1" + (pending_f or ""))
            pending_f = None
            after_convert = False
    return Rapids(out, sorted(t + 1 for t in targets), safes, max(saved, 0.0), _count_g0(lines))
