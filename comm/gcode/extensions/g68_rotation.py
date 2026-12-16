"""G68 X.. Y.. R..: turn the moves that follow by R degrees (counter-clockwise seen from above)
about the point X, Y (Fanuc / Mach / UCCNC style, XY plane only); G69 ends it. No firmware we
support has it.

How: a rewriting extension (comm/gcode/preprocess.py) that only stores the rotation on the Pi;
comm/gcode/rotation.py turns every later move's X / Y (and arc I / J) before the line is sent.
X and Y are the centre in program coordinates (default X0 Y0), in the program's units at the
G68 line. A measured stock rotation (Probe > Stock rotation) is applied on top, about X0 Y0.

Differences from Fanuc: XY plane only (G68 in G18 / G19 is refused, and so are G18 / G19 arcs
while it's active); the rotation lasts until G69 or the end of the program; a second G68 replaces
the first (it doesn't add). Programs and macros only (MDI refuses it). The work position on the
screen doesn't include it.
Unverified on hardware: plain G0 / G1 / G2 / G3 with changed numbers; air-cut test first.
"""
from ..block import GcodeError

CLAIMS = {"G68", "G69"}
REWRITE = True


def translate(block, state, dialect):
    raise GcodeError("G68 / G69 run in programs and macros, not as a single MDI line")


def rewrite(b, tr, dialect):
    if b.codes == ["G69"]:
        if b.words:
            raise GcodeError("G69 takes no values")
        tr.rot = None
        return []
    if b.codes != ["G68"]:
        raise GcodeError("put G68 / G69 on a line of its own")
    bad = set(b.words) - set("XYR")
    if bad:
        raise GcodeError("G68 takes X, Y and R only (not %s)" % "".join(sorted(bad)))
    if "R" not in b.words:
        raise GcodeError("G68 needs R, the angle in degrees")
    if tr.plane != "XY":
        raise GcodeError("G68 works in the XY plane only (G17)")
    tr.rot = (b.words.get("X", 0.0) * tr.k, b.words.get("Y", 0.0) * tr.k, b.words["R"])
    return []
