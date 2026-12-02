"""Canned drill cycles G73 G81 G82 G83 G85 G89, G80 (cancel) and G98 / G99 (retract mode), which
RTS firmware 1.6.3 lacks (Fusion and VCarve drill operations use them; Buildbotics ran them).

How: a rewriting extension (comm/gcode/preprocess.py). Each hole becomes plain G0 / G1 / G4 lines
before anything is sent, so the controller, the preview and the travel check all see the same
moves. LinuxCNC semantics, XY plane (G17) only:

    G81 X Y Z R F [L]      drill: rapid to X Y, rapid to R, feed to Z, rapid out
    G82 ... P              same, dwell P seconds at the bottom
    G83 ... Q              peck: feed Q deeper each time, rapid back to R between pecks, rapid back
                           down to 0.254 mm above the last depth before the next one
    G73 ... Q              chip break: like G83 but backs off only 0.254 mm between pecks
    G85                    bore: feed in, feed out to R
    G89 ... P              bore with dwell
    G98 / G99              retract to the start height (default) / to R after each hole
    G80, G0..G3, M2, M30   end the cycle

The cycle is modal: later lines with only X / Y (and Z / R / Q / P to change them) drill more
holes. Before the first hole Z goes up to R if it is below. "Start height" is Z where the cycle
began, so a move setting Z must come before the cycle (CAM posts always write one). G91: X / Y are
steps from hole to hole (L repeats them), R is from the start height and Z from R, as in LinuxCNC.
Lines are written in absolute (G90 then back to G91 if that was the mode) in the program's units.

Differences from LinuxCNC: G73 / G83's back-off is Setup > Parameters > G-code > peck clearance
(gcode.peck_clearance, default 0.254 mm), not a controller setting. Only in programs and
macros (MDI refuses a cycle; G80 / G98 / G99 alone are accepted and do nothing).
Unverified on hardware: it's plain G0 / G1 / G4, but air-cut test a drill file first.
"""
from ... import params as PARAMS
from ..block import GcodeError, parse
from ..preprocess import fmt

CLAIMS = {"G73", "G80", "G81", "G82", "G83", "G85", "G89", "G98", "G99"}
REWRITE = True
CYCLES = ("G73", "G81", "G82", "G83", "G85", "G89")
WORDS = set("XYZRQPLF")
MODAL_OK = {"G17", "G20", "G21", "G90", "G91", "G94", "G54", "G55", "G56", "G57", "G58", "G59"}
EPS = 1e-6


def translate(block, state, dialect):
    """MDI: only the mode codes alone (nothing to do)."""
    if set(block.codes) <= {"G80", "G98", "G99"} and not block.words:
        return []
    raise GcodeError("drill cycles run in programs and macros, not as a single MDI line")


def continues(b, tr):
    """A later line of an active cycle: axis words and no code of its own (except modes)."""
    return (tr.cycle is not None and any(a in b.words for a in "XYZ")
            and set(b.codes) <= MODAL_OK)


def rewrite(b, tr, dialect):
    out = []
    others = [c for c in b.codes if c not in CLAIMS]
    for c in others:
        if c not in MODAL_OK:
            raise GcodeError("put %s on its own line, not with a drill cycle" % c)
    if others:
        pre = "".join(others)
        out.append(pre)
        tr.update(parse(pre))           # modes on the same line apply to this hole already
    if "G98" in b.codes:
        tr.retract = "G98"
    if "G99" in b.codes:
        tr.retract = "G99"
    if "G80" in b.codes:
        tr.cycle = None
    cyc = [c for c in b.codes if c in CYCLES]
    if len(cyc) > 1:
        raise GcodeError("only one drill cycle per line")
    if cyc:
        if "G80" in b.codes:
            raise GcodeError("G80 and a drill cycle on one line")
        if tr.plane != "XY":
            raise GcodeError("drill cycles work in the XY plane (G17) only")
        if tr.pos[2] is None:
            raise GcodeError("%s: the start height isn't known. Move Z (e.g. G0 Z5) before the "
                             "drill cycle" % cyc[0])
        tr.cycle = {"code": cyc[0], "start_z": tr.pos[2]}
    elif tr.cycle is None or not any(a in b.words for a in "XYZ"):
        if set(b.words) - {"F"}:
            raise GcodeError("no drill cycle active for these words")
        if "F" in b.words:
            out.append("F" + fmt(b.words["F"]))
        return out
    bad = set(b.words) - WORDS
    if bad:
        raise GcodeError("%s doesn't take %s" % (tr.cycle["code"], "".join(sorted(bad))))
    cyc = tr.cycle
    for w in "RZQP":                          # sticky while the cycle runs (LinuxCNC)
        if w in b.words:
            cyc[w] = b.words[w]
    if "F" in b.words:
        tr.feed = b.words["F"]
    code = cyc["code"]
    for w in "RZ":
        if w not in cyc:
            raise GcodeError("%s needs %s" % (code, w))
    if code in ("G73", "G83") and not cyc.get("Q", 0) > 0:
        raise GcodeError("%s needs a peck depth Q above 0" % code)
    if tr.feed is None:
        raise GcodeError("%s needs a feed rate (F)" % code)
    reps = b.words.get("L", 1)
    if reps != int(reps) or reps < 1:
        raise GcodeError("L must be a whole number of holes, 1 or more")
    k = tr.k
    inc = tr.distance == "inc"
    if inc:
        r = cyc["start_z"] + cyc["R"] * k
        bottom = r + cyc["Z"] * k
    else:
        r, bottom = cyc["R"] * k, cyc["Z"] * k
    if bottom > r - EPS:
        raise GcodeError("%s: Z (the bottom) must be below R" % code)
    clear = max(cyc["start_z"], r) if tr.retract == "G98" else r
    x, y, z = tr.pos
    holes = []
    for i in range(int(reps)):
        if inc:
            if (x is None and "X" in b.words) or (y is None and "Y" in b.words):
                raise GcodeError("%s in G91: the current X / Y isn't known" % code)
            x = x + b.words.get("X", 0.0) * k if x is not None else None
            y = y + b.words.get("Y", 0.0) * k if y is not None else None
        else:
            x = b.words["X"] * k if "X" in b.words else x
            y = b.words["Y"] * k if "Y" in b.words else y
        if x is None or y is None:
            raise GcodeError("%s: the hole's X and Y aren't known" % code)
        holes.append((x, y))
    u = lambda mm: fmt(mm / k)        # noqa: E731  back to program units
    f = "F" + fmt(tr.feed)
    lines = ["G90"] if inc else []
    for x, y in holes:
        if z is not None and z < r - EPS:
            lines.append("G0Z" + u(r))
            z = r
        lines.append("G0X%sY%s" % (u(x), u(y)))
        lines.append("G0Z" + u(r))
        if code in ("G81", "G82", "G85", "G89"):
            lines.append("G1Z%s%s" % (u(bottom), f))
            if code in ("G82", "G89") and cyc.get("P", 0) > 0:
                lines.append("G4P" + fmt(cyc["P"]))
            if code in ("G85", "G89"):
                lines.append("G1Z%s%s" % (u(r), f))
        else:
            q = cyc["Q"] * k
            clear_mm = PARAMS.value("gcode.peck_clearance")
            depth = r
            while depth > bottom + EPS:
                nxt = max(depth - q, bottom)
                if code == "G83" and depth < r - EPS:      # rapid back down, just above the hole's bottom so far
                    lines.append("G0Z" + u(depth + clear_mm))
                lines.append("G1Z%s%s" % (u(nxt), f))
                if nxt > bottom + EPS:
                    lines.append("G0Z" + u(r if code == "G83" else nxt + clear_mm))
                depth = nxt
        if clear > r + EPS or code not in ("G85", "G89"):
            lines.append("G0Z" + u(clear))
        z = clear
    if inc:
        lines.append("G91")
    return out + lines
