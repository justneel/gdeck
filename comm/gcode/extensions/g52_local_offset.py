"""G52 X.. Y.. Z..: a local offset added to every position that follows (LinuxCNC semantics), which
RTS firmware 1.6.3 lacks. Used to repeat a part at several places in one file. G52 X0 Y0 Z0 ends it.

How: a rewriting extension (comm/gcode/preprocess.py). The offset is kept on the Pi; every later
G0 / G1 / G2 / G3 position in G90 gets it added before the line is sent (arc centres I/J/K are
relative and R is a radius, so they don't change; G91 steps don't change). G53 / G28 moves are in
machine coordinates and are left alone. Axes not given keep their offset. Values are in the
program's units at the G52 line.

Differences from LinuxCNC: the offset lasts until the end of the program (LinuxCNC keeps it until
reset), the work position on the screen doesn't include it, and G10 L20 while it is set is refused.
Programs and macros only (MDI refuses it).
Unverified on hardware: plain G0 / G1 / G2 / G3 with changed numbers; air-cut test first.
"""
from ..block import GcodeError
from ..preprocess import MOTION, fmt

CLAIMS = {"G52"}
REWRITE = True


def translate(block, state, dialect):
    raise GcodeError("G52 runs in programs and macros, not as a single MDI line")


def rewrite(b, tr, dialect):
    if b.codes != ["G52"]:
        raise GcodeError("put G52 on a line of its own")
    bad = set(b.words) - set("XYZ")
    if bad:
        raise GcodeError("G52 takes X, Y and Z only (not %s)" % "".join(sorted(bad)))
    for i, a in enumerate("XYZ"):
        if a in b.words:
            tr.local[i] = b.words[a] * tr.k
    return []


def post(b, tr):
    """The line with the offset added to its positions, or None if nothing changes."""
    if not any(tr.local):
        return None
    if "G10" in b.codes:
        raise GcodeError("G10 while a G52 offset is set isn't supported: cancel it first (G52 X0 Y0 Z0)")
    if tr.distance != "abs" or "G53" in b.codes or "G28" in b.codes or "G4" in b.codes:
        return None
    if tr.motion not in MOTION or not any(a in b.words for a in "XYZ"):
        return None
    words = dict(b.words)
    for i, a in enumerate("XYZ"):
        if a in words and tr.local[i]:
            words[a] = words[a] + tr.local[i] / tr.k
    return "".join(b.codes) + "".join(k + fmt(v) for k, v in words.items())
