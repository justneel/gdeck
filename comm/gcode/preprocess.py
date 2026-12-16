"""Rewriting a program on the Pi before it is translated line by line.

expand(lines, ...) -> [Src]: the program as it will really run, one entry per line sent:
  - job G-code (Setup > Preferences, like Buildbotics' "program start / tool change / program end"
    boxes): lines added at the start, before and after every M6, and before the first M2 / M30
    (or after the last line). Modes a block changes (G20/G21, G90/G91, plane, work offset, F) are
    put back after it, so a block written in mm can't turn the rest of an inch file into mm;
  - rewriting extensions (`REWRITE = True` in comm/gcode/extensions/, e.g. drill cycles, G52):
    a line they claim is replaced by the plain G-code they return; `continues(block, track)` lets
    a modal one (canned cycles) take later lines too; `post(block, track)` sees every outgoing line
    and may return a changed one (G52 shifts positions).
  - rotation (G68 in the file, and/or a measured stock rotation passed as `expand(rotation=)`)
    is applied last, after every post (`comm/gcode/rotation.py`): file G68 about its centre,
    then the stock rotation about X0 Y0, counter-clockwise positive.
Every Src keeps the file line it came from (`n`: the N number on the wire, so CURRENT_LINE and
progress follow the file). The same expansion feeds the toolpath (preview, size, travel check), so
the preview shows what really runs.

Track follows the modes and the position (program coordinates, mm) as the lines go out, which the
drill cycles need (start height, current X/Y).
"""
from dataclasses import dataclass, field

from . import ngc
from . import rotation as rotmod
from .block import Block, GcodeError, _code, parse
from .state import WCS_CODES

MOTION = ("G0", "G1", "G2", "G3")
MACRO_KEYS = ("start", "tool_before", "tool_after", "end")
ABORT_KEY = "abort"                       # not spliced into a program: run after an abort (ui/run/logic.py)
JOB_KEYS = MACRO_KEYS + (ABORT_KEY,)
JOB_DEFAULTS = {ABORT_KEY: ["M9"]}        # used until the owner saves (or clears) the block
MACRO_NAMES = {"start": "Start G-code", "tool_before": "Before-tool-change G-code",
               "tool_after": "After-tool-change G-code", "end": "End G-code"}


@dataclass
class Src:
    n: int                     # file line it belongs to (N on the wire)
    text: str
    where: str = None          # None = the file's own line; else e.g. "Start G-code line 2"
    block: Block = None        # parsed `text` (None if it doesn't parse: translate reports it)
    error: str = None          # a rewriting extension refused the line
    deferred: object = None    # ngc.Deferred: #parameters only known while running (stock only)


@dataclass
class Track:
    units: str = "mm"
    distance: str = "abs"
    plane: str = "XY"
    wcs: int = 0
    feed: float = None                     # program units
    motion: str = None                     # modal G0..G3
    pos: list = field(default_factory=lambda: [None, None, None])    # program coordinates, mm
    local: list = field(default_factory=lambda: [0.0, 0.0, 0.0])     # G52 offset, mm
    rot: tuple = None                      # program's G68: (centre X mm, centre Y mm, degrees)
    stock: float = 0.0                     # measured stock rotation, degrees about X0 Y0
    cycle: dict = None                     # active canned cycle (extensions/canned_cycles.py)
    retract: str = "G98"                   # G98 / G99

    @property
    def k(self):
        """mm per program unit."""
        return 25.4 if self.units == "in" else 1.0

    def modes(self):
        return (self.units, self.distance, self.plane, self.wcs, self.feed)

    def update(self, b):
        """After a line goes out (before any post rewrite, so positions stay program coordinates)."""
        codes = b.codes
        for c in codes:
            if c == "G20":
                self.units = "in"
            elif c == "G21":
                self.units = "mm"
            elif c == "G90":
                self.distance = "abs"
            elif c == "G91":
                self.distance = "inc"
            elif c in ("G17", "G18", "G19"):
                self.plane = {"G17": "XY", "G18": "XZ", "G19": "YZ"}[c]
            elif c in WCS_CODES:
                self.wcs = WCS_CODES.index(c)
                self.pos = [None, None, None]      # same machine spot, other coordinates
            elif c in MOTION:
                self.motion = c
                self.cycle = None                  # a motion code ends a canned cycle (LinuxCNC)
            elif c in ("M2", "M30"):
                self.cycle = None
        if "F" in b.words:
            self.feed = b.words["F"]
        axes = [i for i, a in enumerate("XYZ") if a in b.words]
        if "G28" in codes:
            self.pos = [None, None, None]
            return
        if "G53" in codes:
            for i in axes:
                self.pos[i] = None
            return
        if "G10" in codes:
            if b.words.get("L") == 20 and b.words.get("P") in (0, self.wcs + 1):
                for i in axes:
                    self.pos[i] = b.words["XYZ"[i]] * self.k
            else:
                for i in axes:
                    self.pos[i] = None
            return
        if any(c in ("G4", "G92") for c in codes):
            return
        if axes and self.motion in MOTION:
            for i in axes:
                v = b.words["XYZ"[i]] * self.k
                if self.distance == "abs":
                    self.pos[i] = v
                elif self.pos[i] is not None:
                    self.pos[i] += v


def fmt(v):
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _restore(before, after):
    """G-code putting the modes in `before` back, or ''."""
    units, dist, plane, wcs, feed = before
    out = ""
    if after[0] != units:
        out += "G20" if units == "in" else "G21"
    if after[1] != dist:
        out += "G90" if dist == "abs" else "G91"
    if after[2] != plane:
        out += {"XY": "G17", "XZ": "G18", "YZ": "G19"}[plane]
    if after[3] != wcs:
        out += WCS_CODES[wcs]
    if after[4] != feed and feed is not None:
        out += "F" + fmt(feed)
    return out


def _parse(text, n):
    try:
        return parse(text, n)
    except GcodeError:
        return None


def _codes_of(text):
    """G/M codes of a #parameter line written as plain numbers (for job G-code around M6 / M30)."""
    try:
        line = ngc.parse_line(text)
    except GcodeError:
        return ()
    return [_code(it[1], it[2][1]) for it in line.items
            if it[0] == "word" and it[1] in "GM" and it[2][0] == "num"]


def expand(lines, rewriters=None, dialect=None, macros=None, start=None, rotation=0.0):
    """lines: the program's text lines. rewriters: {code: extension module with REWRITE}.
    macros: {"start" | "tool_before" | "tool_after" | "end": [lines]} (job G-code). -> [Src]
    start: the modal state the program starts in (ModalState), default mm / G90 / G54.
    rotation: measured stock rotation in degrees (counter-clockwise, about X0 Y0) applied to every
    move (comm/gcode/rotation.py); 0 = none.
    For firmware without NGC (dialect.ngc false) #parameters / [expressions] are worked out here
    (comm/gcode/ngc.py); a line only known while running becomes a Src with `deferred`."""
    rewriters = rewriters or {}
    mods = list({id(m): m for m in rewriters.values()}.values())
    posts = [m for m in mods if hasattr(m, "post")]
    modal = [m for m in mods if hasattr(m, "continues")]
    macros = {k: [t for t in (macros or {}).get(k) or [] if t.strip()] for k in MACRO_KEYS}
    tr = Track()
    tr.stock = float(rotation or 0.0)
    if start is not None:
        tr.units, tr.distance, tr.plane = start.units, start.distance, start.plane
        tr.wcs, tr.feed = start.wcs, start.feed
    ev = ngc.Evaluator() if dialect is not None and not dialect.ngc else None
    out = []

    def run_time(n, text, where, d):
        """A line worked out while running: no rewriting; the tracked position forgets the
        axes whose value isn't known yet."""
        codes = [_code(letter, v) for letter, v in d.words if letter in "GM"]
        known = {letter: v for letter, v in d.words
                 if letter not in "GMN" and v is not ngc.UNKNOWN}
        later = [letter for letter, v in d.words if v is ngc.UNKNOWN]
        claimed = [c for c in codes if c in rewriters]
        err = None
        if claimed:
            err = "%s can't use values only known while the job runs" % " ".join(claimed)
        elif tr.cycle is not None and any(a in later for a in "XYZR"):
            err = "a drill cycle can't use values only known while the job runs"
        elif any(tr.local) and any(a in later or a in known for a in "XYZ"):
            err = "values only known while the job runs can't be used while a G52 offset is set"
        elif rotmod.active(tr) and any(a in later or a in known for a in "XYIJ"):
            err = "values only known while the job runs can't be used while the stock is rotated"
        shape = Block(source=text, codes=codes, words=known)
        if err:
            out.append(Src(n, text, where, shape, error=err))
            return
        tr.update(shape)
        for i, a in enumerate("XYZ"):
            if a in later:
                tr.pos[i] = None
        out.append(Src(n, text, where, None, deferred=d))

    def evaluate(n, text, where):
        """-> the plain line, or None once handled here (error / run-time line)."""
        if ev is None or not ngc.uses_ngc(text):
            return text
        try:
            plain, d = ev.line(text, tr, n)
        except GcodeError as e:
            out.append(Src(n, text, where, error=e.msg))
            return None
        if d is not None:
            run_time(n, text, where, d)
            return None
        return plain

    def emit(n, text, where, b=None):
        b = b if b is not None else _parse(text, n)
        if b is None:
            out.append(Src(n, text, where))
            return
        tr.update(b)
        for m in posts:
            try:
                new = m.post(b, tr)
            except GcodeError as e:
                out.append(Src(n, text, where, b, error=e.msg))
                return
            if new is not None and new != text:
                text, b = new, _parse(new, n)
        try:
            new = rotmod.rotate_line(b, tr)
        except GcodeError as e:
            out.append(Src(n, text, where, b, error=e.msg))
            return
        if new is not None and new != text:
            text, b = new, _parse(new, n)
        out.append(Src(n, text, where, b))

    def feed(n, text, where):
        b = _parse(text, n)
        if b is None or b.empty:
            out.append(Src(n, text, where, b))
            return
        claimed = {id(rewriters[c]): rewriters[c] for c in b.codes if c in rewriters}
        if not claimed:
            for m in modal:
                if m.continues(b, tr):
                    claimed = {id(m): m}
                    break
        if not claimed:
            emit(n, text, where, b)
            return
        if len(claimed) > 1:
            codes = [c for c in b.codes if c in rewriters]
            out.append(Src(n, text, where, b, error="put %s on separate lines" % " and ".join(codes)))
            return
        mod = next(iter(claimed.values()))
        try:
            texts = mod.rewrite(b, tr, dialect)
        except GcodeError as e:
            out.append(Src(n, text, where, b, error=e.msg))
            return
        cycle = tr.cycle                   # its own G0 / G1 lines must not end a canned cycle
        for t in texts:
            emit(n, t, where)
        tr.cycle = cycle

    def block_of(key, n):
        if not macros[key]:
            return
        before = tr.modes()
        for k, t in enumerate(macros[key], 1):
            where = "%s line %d" % (MACRO_NAMES[key], k)
            t = evaluate(n, t, where)
            if t is not None:
                feed(n, t, where)
        back = _restore(before, tr.modes())
        if back:
            emit(n, back, "%s (modes put back)" % MACRO_NAMES[key])

    if lines:
        block_of("start", 1)
    ended = False
    for n, text in enumerate(lines, 1):
        text = text.rstrip("\r\n")
        b = _parse(text, n)
        codes = b.codes if b is not None else \
            (_codes_of(text) if ev is not None and ngc.uses_ngc(text) else ())
        if not ended and any(c in ("M2", "M30") for c in codes):
            block_of("end", n)
            ended = True
        m6 = "M6" in codes
        if m6:
            block_of("tool_before", n)
        text = evaluate(n, text, None)
        if text is not None:
            feed(n, text, None)
        if m6:
            block_of("tool_after", n)
    if lines and not ended:
        block_of("end", len(lines))
    return out
