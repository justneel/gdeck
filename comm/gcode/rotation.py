"""XY rotation of a program's moves, worked out on the Pi (no firmware we support has G68).

Two rotations can be active, both turning the program in the XY plane:
  - G68 in the program (extensions/g68_rotation.py): about the point it names, until G69;
  - the stock rotation gDeck measured (ui/stock_rotation.py, Probe > Stock rotation): about the
    work zero (X0 Y0), for the whole job, applied after the program's own G68.
Positive angles turn counter-clockwise seen from above (+Z), as in LinuxCNC / Fanuc.

rotate_line(block, track) gives the line to send instead of a motion line (or None when nothing
changes). Called by comm/gcode/preprocess.py for every outgoing line, after the other rewrites
(G52, drill cycles), so their positions are turned too:
  - G90 G0 / G1 / G2 / G3 with X or Y: the program position (track.pos + G52 offset) is turned and
    both X and Y are sent (a line giving only X still moves Y once turned);
  - G91: the step (X, Y; a missing one is 0) is turned as a vector;
  - G2 / G3: I and J are turned as a vector; R (a radius) doesn't change. Arcs in G18 / G19 can't
    stay arcs once turned about Z, so they are refused while a rotation is active;
  - G53 / G28 / G30 (machine positions), G4, G10 and G92 are left alone or refused (G10 / G92).
Unverified on hardware: plain G0 / G1 / G2 / G3 with changed numbers; air-cut test first.
"""
import math

from .block import GcodeError

MOTION = ("G0", "G1", "G2", "G3")
ARCS = ("G2", "G3")


def turn(x, y, deg, cx=0.0, cy=0.0):
    """(x, y) turned by `deg` (counter-clockwise) about (cx, cy)."""
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    dx, dy = x - cx, y - cy
    return cx + dx * c - dy * s, cy + dx * s + dy * c


def active(tr):
    return bool(tr.stock) or tr.rot is not None


def total_deg(tr):
    return (tr.rot[2] if tr.rot is not None else 0.0) + (tr.stock or 0.0)


def point(tr, x, y):
    """A program position (mm) as it is sent: the program's G68, then the stock rotation."""
    if tr.rot is not None:
        x, y = turn(x, y, tr.rot[2], tr.rot[0], tr.rot[1])
    if tr.stock:
        x, y = turn(x, y, tr.stock)
    return x, y


def rotate_line(b, tr):
    """The line with its XY positions turned, or None if nothing changes. b: the outgoing line
    (after the other rewrites); tr: preprocess.Track, already updated with this line."""
    if not active(tr):
        return None
    codes = b.codes
    if "G10" in codes:
        raise GcodeError("G10 while the stock is rotated (G68 or a measured stock rotation) isn't "
                         "supported")
    if "G92" in codes:
        raise GcodeError("G92 while the stock is rotated (G68 or a measured stock rotation) isn't "
                         "supported")
    if any(c in ("G53", "G28", "G30", "G4") for c in codes):
        return None
    if tr.motion not in MOTION:
        return None
    arc = tr.motion in ARCS
    has_xy = "X" in b.words or "Y" in b.words
    has_ij = arc and ("I" in b.words or "J" in b.words)
    if arc and tr.plane != "XY" and (has_xy or "Z" in b.words or has_ij or "K" in b.words):
        raise GcodeError("arcs in G18 / G19 can't be turned (G68 or a measured stock rotation "
                         "is active): use G17 arcs, or clear the rotation")
    if not has_xy and not has_ij:
        return None
    words = dict(b.words)
    deg = total_deg(tr)
    if has_xy:
        if tr.distance == "abs":
            if tr.pos[0] is None or tr.pos[1] is None:
                raise GcodeError("while the stock is rotated (G68 or a measured stock rotation) a "
                                 "move needs both X and Y known: give X and Y in the first move")
            x, y = point(tr, tr.pos[0] + tr.local[0], tr.pos[1] + tr.local[1])
            x, y = x / tr.k, y / tr.k
        else:
            x, y = turn(words.get("X", 0.0), words.get("Y", 0.0), deg)
        words["X"], words["Y"] = x, y
    if has_ij:
        i, j = turn(words.get("I", 0.0), words.get("J", 0.0), deg)
        words["I"], words["J"] = i, j
    from .preprocess import fmt
    first = [k for k in "XYZIJK" if k in words]
    order = first + [k for k in words if k not in first]
    return "".join(codes) + "".join(k + fmt(words[k]) for k in order)
