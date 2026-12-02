"""A deeper final pass made from an existing program (owner, 2026-12-01).

A cutout sometimes doesn't quite go through. Instead of going back to the CAM program for a new
contour, `final_pass(lines, depth_mm)` reads the program and writes a new one that cuts only the
lowest pass again, `depth_mm` deeper, with everything else the program already had for it: lead-in
and lead-out, feed rates, tool, spindle speed, work offset, coolant, cutter compensation, the safe
retract moves. G-code in, G-code out; controller-neutral (no opcodes), so the new file goes through
the same checks as any other.

How it reads the program
  - A *pass* (run) is a stretch of feed moves (G1/G2/G3) between rapids: Fusion 360 writes one per
    stepdown, ramped in and out ("lead-in"), the Z of the ramp ends and the contour at the pass's
    depth; further lines inherit Z (modal).
  - The lowest feed Z of the whole file decides the operation (the last one that reaches it) and
    the pass(es) to repeat: every pass of that operation that reaches that Z (one per contour
    chain when the operation has several).
  - The new program is: the lines before the operation + the operation's own set-up (tool, spindle,
    work offset, coolant, approach rapids) + the rapids that led to each chosen pass, verbatim +
    the chosen pass with every Z lowered by the extra depth + the operation's ending lines
    (retract, M9, M5, M30). Other operations and the earlier passes are dropped.

It refuses (FinalPassError) instead of guessing: incremental moves (G91), a pass that isn't
flat (less than half its XY travel at its lowest Z: 3D / parallel / spiral toolpaths), a pass whose first move
has no Z word (the shifted Z wouldn't be in control), parameters / O-codes, a program with no
cutting moves. After building, the result is re-read and checked: the feed moves of the new
program must be exactly the old chosen passes, each Z lowered by the extra depth.

If the pass rises and comes back down in the middle (tabs), the tabs get lowered too: a warning
says so.
"""
import math
import re
from dataclasses import dataclass, field

from .. import params as PARAMS
from .block import GcodeError, parse
from .operations import operations

MM_PER_IN = 25.4
TOL = 1e-4                 # mm; Z values are printed with 3-4 decimals

_FEED = ("G1", "G2", "G3")
_RAPID = "G0"
_OTHER_MOTION = ("G28", "G30", "G38.2", "G38.3", "G38.4", "G38.5", "G73", "G76", "G80", "G81",
                 "G82", "G83", "G84", "G85", "G86", "G87", "G88", "G89")
_Z_WORD = re.compile(r"(?<![A-Za-z])([Zz])(\s*)([-+]?(?:\d+\.?\d*|\.\d+))")
_COMMENT = re.compile(r"(\([^)]*\)|;.*$)")


class FinalPassError(Exception):
    """The program can't be turned into a safe deeper final pass (the message says why)."""


@dataclass
class FinalPass:
    lines: list
    old_z: float               # lowest feed Z before / after, in mm
    new_z: float
    op: str = ""               # name of the operation the pass came from ("" if unnamed)
    passes: int = 1            # how many passes were repeated
    warnings: list = field(default_factory=list)


@dataclass
class _Line:
    kind: str = None           # "feed" | "rapid" | "other" | None (not a move)
    z: float = None            # Z after the line, program units (None until one was seen)
    x: float = None            # X / Y after the line, program units
    y: float = None
    arc: tuple = None          # (G2 / G3, I, J) for an arc in the XY plane
    has_z: bool = False
    k: float = 1.0             # mm per program unit in force


def _scan(lines):
    """One _Line per line, following the modal state. Raises FinalPassError."""
    units_k, motion, z, x, y = 1.0, None, None, None, None
    out = []
    for n, text in enumerate(lines, 1):
        try:
            b = parse(text.rstrip("\r\n"), n)
        except GcodeError as e:
            raise FinalPassError("line %d: %s" % (n, e.msg)) from None
        g53 = "G53" in b.codes
        for c in b.codes:
            if c == "G20":
                units_k = MM_PER_IN
            elif c == "G21":
                units_k = 1.0
            elif c == "G91":
                raise FinalPassError("line %d: incremental moves (G91) are not supported" % n)
            elif c in ("G0", "G1", "G2", "G3") or c in _OTHER_MOTION:
                motion = c
        info = _Line(k=units_k, z=z)
        if not g53:
            x = b.words.get("X", x)
            y = b.words.get("Y", y)
        info.x, info.y = x, y
        if motion in ("G2", "G3") and ("I" in b.words or "J" in b.words) and "G18" not in b.codes \
                and "G19" not in b.codes:
            info.arc = (motion, b.words.get("I", 0.0), b.words.get("J", 0.0))
        if any(a in b.words for a in "XYZ"):
            if motion in _FEED:
                info.kind = "feed"
            elif motion == _RAPID:
                info.kind = "rapid"
            elif motion is not None:
                info.kind = "other"
            if "Z" in b.words:
                info.has_z = True
                if not g53:
                    z = b.words["Z"]
                    info.z = z
            if g53:
                info.kind = "rapid"
        out.append(info)
    return out


def _runs(info):
    """[(first line index, last line index)] of the feed-move stretches (rapids / other moves
    end one; lines that aren't moves don't)."""
    runs, start, last = [], None, None
    for i, li in enumerate(info):
        if li.kind == "feed":
            if start is None:
                start = i
            last = i
        elif li.kind in ("rapid", "other") and start is not None:
            runs.append((start, last))
            start = None
    if start is not None:
        runs.append((start, last))
    return runs


def _feed_z(info, a, b):
    return [info[i].z for i in range(a, b + 1) if info[i].kind == "feed"]


def _fmt(v):
    s = ("%.4f" % v).rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _shift_line(text, delta):
    """Lower every Z word outside comments by delta (program units)."""
    def sub(m):
        return m.group(1) + m.group(2) + _fmt(float(m.group(3)) - delta)
    parts = _COMMENT.split(text)
    return "".join(p if i % 2 else _Z_WORD.sub(sub, p) for i, p in enumerate(parts))


def _op_starts(lines):
    """0-based line indexes where an operation's label comment starts."""
    return sorted({n - 1 for n, _ in operations(lines)})


# A deeper pass needs at least this share of the cut's XY travel at its lowest Z: Setup >
# Parameters > G-code (gcode.final_pass_min_flat, default 50 %).


def _xy_length(pv, li):
    """XY length of the move from pv's position to li's (arcs in the XY plane measured on the arc)."""
    chord = ((li.x - pv.x) ** 2 + (li.y - pv.y) ** 2) ** 0.5
    if li.arc is None:
        return chord
    g, i, j = li.arc
    cx, cy = pv.x + i, pv.y + j
    r = (i * i + j * j) ** 0.5
    if r < 1e-9:
        return chord
    a0 = math.atan2(pv.y - cy, pv.x - cx)
    a1 = math.atan2(li.y - cy, li.x - cx)
    sweep = (a1 - a0) if g == "G3" else (a0 - a1)
    sweep %= 2 * math.pi
    if sweep < 1e-9 and chord < 1e-6:
        sweep = 2 * math.pi                         # same start and end: a full circle
    return r * sweep


def _flat_share(info, a, b, low_units):
    """Share of the pass's XY travel (chord lengths) made at its lowest Z, 0..1."""
    flat = total = 0.0
    for i in range(max(a, 1), b + 1):
        li, pv = info[i], info[i - 1]
        if li.kind != "feed" or None in (li.x, li.y, pv.x, pv.y):
            continue
        d = _xy_length(pv, li)
        total += d
        if li.z is not None and pv.z is not None and li.z <= low_units + TOL / li.k \
                and pv.z <= low_units + TOL / li.k:
            flat += d
    return flat / total if total else 1.0


def _tabs(zs, low):
    """True if the pass comes back up and down to its lowest Z again (tabs)."""
    seen_low = risen = False
    for z in zs:
        if z <= low + TOL:
            if risen:
                return True
            seen_low = True
        elif seen_low:
            risen = True
    return False


def lowest_z(lines):
    """Lowest feed-move Z in mm, or None when there are no cutting moves with a Z."""
    info = _scan(lines)
    zs = [li.z * li.k for li in info if li.kind == "feed" and li.z is not None]
    return min(zs) if zs else None


def final_pass(lines, depth_mm, name=""):
    """The program `lines` rewritten as one extra pass `depth_mm` (> 0) below its lowest cut.
    Returns FinalPass; raises FinalPassError."""
    if not depth_mm or depth_mm <= 0:
        raise FinalPassError("The extra depth must be more than zero.")
    lines = [t.rstrip("\r\n") for t in lines]
    info = _scan(lines)
    runs = _runs(info)
    runs = [(a, b) for a, b in runs if any(z is not None for z in _feed_z(info, a, b))]
    if not runs:
        raise FinalPassError("No cutting moves found in this program.")
    mins = [min(z for z in _feed_z(info, a, b) if z is not None) * info[a].k for a, b in runs]
    low = min(mins)
    chosen_all = [r for r, m in zip(runs, mins) if m <= low + TOL]
    # the operation of the last chosen pass
    starts = _op_starts(lines)
    a_last = chosen_all[-1][0]
    oi = max([i for i, s in enumerate(starts) if s <= a_last], default=None)
    if oi is None:
        S, E, op = 0, len(lines), ""
        header_end = 0
    else:
        # label comments that follow each other with no move between ("(2D CONTOUR1)", "(T1)")
        # are one operation: start at the first of them
        while oi > 0 and not any(info[j].kind for j in range(starts[oi - 1], starts[oi])):
            oi -= 1
        S = starts[oi]
        later = [s for s in starts if s > a_last]
        E = later[0] if later else len(lines)
        header_end = starts[0]
    op_runs = [r for r in runs if S <= r[0] < E]
    chosen = [r for r in op_runs if r in chosen_all]
    first_a = op_runs[0][0]
    if oi is not None:     # the last label before the first move that isn't a bare "T1"
        names = [nm for n, nm in operations(lines) if S <= n - 1 < first_a
                 and not re.match(r"T\d+$", nm)]
        op = names[-1] if names else ""
    if first_a < S:
        raise FinalPassError("Can't tell where the operation starts.")

    for a, b in chosen:
        low_u = min(z for z in _feed_z(info, a, b) if z is not None)
        if _flat_share(info, a, b, low_u) < PARAMS.value("gcode.final_pass_min_flat") / 100.0:
            raise FinalPassError(
                "The lowest pass isn't a flat cut: Z keeps changing along most of it (a 3D, "
                "parallel, spiral or helical toolpath). A deeper final pass only makes sense for "
                "a contour at one depth, so nothing was made.")

    out = list(lines[:header_end])
    out += lines[S:first_a]                                   # set-up and first approach
    for a, b in chosen:
        if info[a].kind != "feed" or not info[a].has_z:
            raise FinalPassError("Line %d: the pass starts without a Z word, so it can't be "
                                 "lowered safely." % (a + 1))
        if (a, b) != op_runs[0]:
            prev_end = max(r[1] for r in op_runs if r[1] < a)
            out += lines[prev_end + 1:a]                      # the rapids that led to this pass
        k = info[a].k
        delta = depth_mm / k
        for i in range(a, b + 1):
            out.append(_shift_line(lines[i], delta) if info[i].kind == "feed" and info[i].has_z
                       else lines[i])
    out += lines[op_runs[-1][1] + 1:E]                        # the operation's ending lines
    if E < len(lines):                                        # not the last operation: the
        last_feed = max(r[1] for r in runs)                   # program's own ending too
        out += lines[last_feed + 1:]
    label = (name or "THE PROGRAM").upper().replace("(", "").replace(")", "")
    note = "(FINAL PASS %s MM DEEPER, MADE FROM %s)" % (_fmt(depth_mm), label)
    out.insert(1 if out and out[0].strip() == "%" else 0, note)

    # check: the new program's feed moves are exactly the chosen passes, each Z lowered
    new_info = _scan(out)
    want = []
    for a, b in chosen:
        want += [z - depth_mm / info[a].k for z in _feed_z(info, a, b)]
    got = [li.z for li in new_info if li.kind == "feed"]
    if len(want) != len(got) or any(w is None or g is None or abs(w - g) > TOL / 2
                                    for w, g in zip(want, got)):
        raise FinalPassError("Internal check failed: the new program doesn't match the pass it "
                             "was made from. Nothing was written.")
    warnings = []
    for a, b in chosen:
        zs = [z * info[a].k for z in _feed_z(info, a, b) if z is not None]
        if _tabs(zs, min(zs)):
            warnings.append("The pass lifts over tabs; they are cut %s mm deeper too."
                            % _fmt(depth_mm))
            break
    return FinalPass(out, low, low - depth_mm, op, len(chosen), warnings)
