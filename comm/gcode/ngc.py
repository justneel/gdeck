"""#parameters and [expressions] for firmware that can't run them itself (stock RTS: dialect ngc
false). LinuxCNC syntax; gDeck works the values out and sends plain G-code.

    #1 = 5              numbered parameter (1-5000; unset ones read 0)
    #<depth> = 0.5      named parameter (case and spaces ignored; reading an unset one is an error)
    G1 Z[0 - #<depth>] F[#1 * 100]

Operators, highest first: **; * / MOD; + -; EQ NE GT GE LT LE; AND OR XOR. Functions: ABS ACOS
ASIN ATAN[y]/[x] COS EXP FIX FUP LN ROUND SIN SQRT TAN (degrees), EXISTS[#<name>]. As in LinuxCNC,
every value on a line is read before the line's own assignments take effect.

Most values are known before the job starts: the line is worked out then and streams like any
other. A value that depends on the machine (current position, the active work offset) is only
known while the job runs: such a line becomes a run-time step (actions.Deferred). The machine waits
until everything before it has finished, reads the controller, then works the line out and sends
it, so the job pauses briefly there. A line that only reads parameters set by earlier run-time
steps doesn't wait. Values don't carry over from one program to the next (MDI keeps its own).

Read-only values:
  #5220                 coordinate system, 1 = G54 .. 6 = G59 (known up front)
  #<_metric> #<_imperial> #<_absolute> #<_incremental>   1 or 0 (known up front)
  #<_coord_system>      540 = G54 .. 590 = G59 (known up front)
  #5420-#5423, #<_x> #<_y> #<_z> #<_a>   current position, work coordinates incl. the tool offset,
                        program units (run time)
  #<_abs_x> .. #<_abs_a>   current machine position, program units (run time)
  #5221+20*n .. +3      work offset X Y Z A of G54+n: the active one only (run time)
O-codes (subroutines, loops, if) are not supported yet.
"""
import math
import re

from .block import GcodeError

UNKNOWN = type("Unknown", (), {"__repr__": lambda s: "UNKNOWN"})()   # only known while running

USER_MAX = 5000
_AXES = "xyza"
_POS = {5420 + i: ("pos", i) for i in range(4)}
_POS.update({"_" + a: ("pos", i) for i, a in enumerate(_AXES)})
_POS.update({"_abs_" + a: ("abs", i) for i, a in enumerate(_AXES)})
_POS.update({5221 + 20 * w + i: ("off", w, i) for w in range(6) for i in range(4)})
_STATIC = ("_metric", "_imperial", "_absolute", "_incremental", "_coord_system", 5220)

_FUNCS = {"ABS", "ACOS", "ASIN", "ATAN", "COS", "EXISTS", "EXP", "FIX", "FUP", "LN", "ROUND",
          "SIN", "SQRT", "TAN"}
_LEVELS = [("AND", "OR", "XOR"), ("EQ", "NE", "GT", "GE", "LT", "LE"), ("+", "-"),
           ("*", "/", "MOD"), ("**",)]
_O_WORD = re.compile(r"(?<![A-Z])O\s*(?:\d|<)", re.I)


class NgcLineError(GcodeError):
    pass


def split_comments(text):
    """'G1 X#1 (msg) ; x' -> ('G1 X#1 ', ['msg', 'x']); brackets nest as in block.parse."""
    out, comments, depth, cur = [], [], 0, []
    for i, ch in enumerate(text):
        if ch == ";" and not depth:
            comments.append(text[i + 1:].strip())
            break
        if ch == "(":
            if depth:
                cur.append(ch)
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
            if depth:
                cur.append(ch)
            else:
                comments.append("".join(cur).strip())
                cur = []
        elif depth:
            cur.append(ch)
        else:
            out.append(ch)
    if depth:
        raise NgcLineError("unclosed comment")
    return "".join(out), comments


def uses_ngc(text):
    """The line (outside comments) has #parameters, [expressions] or an O-code."""
    if "#" not in text and "[" not in text and "o" not in text.lower():
        return False
    try:
        code, _ = split_comments(text)
    except GcodeError:
        return False
    return "#" in code or "[" in code or bool(_O_WORD.search(code))


# ----------------------------------------------------------------- parsing

class _Parser:
    def __init__(self, text):
        self.s, self.i = text, 0

    def err(self, msg):
        raise NgcLineError(msg)

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in " \t":
            self.i += 1

    def peek(self):
        self.ws()
        return self.s[self.i] if self.i < len(self.s) else ""

    def take(self, ch):
        if self.peek() != ch:
            self.err("expected '%s'" % ch if self.i < len(self.s) else "'%s' missing" % ch)
        self.i += 1

    def word_at(self):
        """An upper-case operator / function name at the cursor, or ''."""
        self.ws()
        m = re.match(r"[A-Za-z]+", self.s[self.i:])
        return m.group(0).upper() if m else ""

    def number(self):
        self.ws()
        m = re.match(r"(\d+\.?\d*|\.\d+)", self.s[self.i:])
        if not m:
            return None
        self.i += m.end()
        return float(m.group(1))

    def param(self):
        """After '#': ('par', key) with key a name, or ('par', node) for #n / #[..] / ##n."""
        self.ws()
        if self.peek() == "<":
            j = self.s.find(">", self.i)
            if j < 0:
                self.err("'>' missing after #<")
            name = re.sub(r"\s+", "", self.s[self.i + 1:j]).lower()
            if not name or not re.fullmatch(r"[\w.]+", name):
                self.err("bad parameter name #<%s>" % self.s[self.i + 1:j])
            self.i = j + 1
            return ("par", name)
        return ("par", self.value(signed=False))

    def value(self, signed=True):
        """A real value: number, #param, [expression], function, optionally signed."""
        c = self.peek()
        if signed and c in "+-":
            self.i += 1
            v = self.value()
            return ("neg", v) if c == "-" else v
        if c == "#":
            self.i += 1
            return self.param()
        if c == "[":
            self.i += 1
            e = self.expr(0)
            self.take("]")
            return e
        name = self.word_at()
        if name in _FUNCS:
            self.i = self.s.upper().index(name, self.i) + len(name)
            if name == "EXISTS":
                self.take("[")
                self.take("#")
                p = self.param()
                if not isinstance(p[1], str):
                    self.err("EXISTS takes a named parameter, e.g. EXISTS[#<depth>]")
                self.take("]")
                return ("exists", p[1])
            self.take("[")
            a = self.expr(0)
            self.take("]")
            if name == "ATAN":
                self.take("/")
                self.take("[")
                b = self.expr(0)
                self.take("]")
                return ("atan", a, b)
            return ("fn", name, a)
        n = self.number()
        if n is None:
            self.err("expected a number" if self.i < len(self.s) else "value missing at the end")
        return ("num", n)

    def op_at(self, ops):
        self.ws()
        rest = self.s[self.i:]
        for op in sorted(ops, key=len, reverse=True):
            if op.isalpha():
                if rest[:len(op)].upper() == op and not rest[len(op):len(op) + 1].isalpha():
                    return op
            elif rest.startswith(op) and not (op == "*" and rest.startswith("**")):
                return op
        return None

    def expr(self, level):
        if level == len(_LEVELS):
            return self.value()
        left = self.expr(level + 1)
        while True:
            op = self.op_at(_LEVELS[level])
            if op is None:
                return left
            self.i += len(op)
            left = ("bin", op, left, self.expr(level + 1))


class Line:
    """One parsed line: items [('word', letter, node) | ('set', target node, node)]."""

    def __init__(self, items, comments, block_delete):
        self.items, self.comments, self.block_delete = items, comments, block_delete


def parse_line(text):
    code, comments = split_comments(text)
    stripped = code.strip()
    delete = stripped.startswith("/")
    if delete:
        stripped = stripped[1:]
    if _O_WORD.search(stripped):
        raise NgcLineError("O-codes (subroutines, loops, if) are not supported yet")
    p = _Parser(stripped)
    items = []
    while p.peek():
        c = p.peek()
        if c == "#":
            p.i += 1
            target = p.param()
            p.take("=")
            items.append(("set", target, p.value()))
        elif c.isalpha():
            letter = c.upper()
            p.i += 1
            items.append(("word", letter, p.value()))
        else:
            p.err("can't read '%s'" % p.s[p.i:].strip())
    return Line(items, comments, delete)


# ----------------------------------------------------------------- evaluation

def _num(n, lookup):
    kind = n[0]
    if kind == "num":
        return n[1]
    if kind == "par":
        key = _key(n, lookup)
        return UNKNOWN if key is UNKNOWN else lookup(key)
    if kind == "exists":
        return lookup(("exists", n[1]))
    if kind == "neg":
        v = _num(n[1], lookup)
        return UNKNOWN if v is UNKNOWN else -v
    if kind == "fn":
        v = _num(n[2], lookup)
        return UNKNOWN if v is UNKNOWN else _fn(n[1], v)
    if kind == "atan":
        a, b = _num(n[1], lookup), _num(n[2], lookup)
        return UNKNOWN if UNKNOWN in (a, b) else math.degrees(math.atan2(a, b))
    a, b = _num(n[2], lookup), _num(n[3], lookup)
    if a is UNKNOWN or b is UNKNOWN:
        return UNKNOWN
    return _bin(n[1], a, b)


def _key(n, lookup):
    """Parameter key: a name (str) or a number (int)."""
    if isinstance(n[1], str):
        return n[1]
    v = _num(n[1], lookup)
    if v is UNKNOWN:
        return UNKNOWN
    if abs(v - round(v)) > 1e-4 or round(v) < 1:
        raise NgcLineError("#%s isn't a parameter number" % _fmt(v))
    return int(round(v))


def _fn(name, v):
    try:
        if name == "ABS":
            return abs(v)
        if name == "ACOS":
            return math.degrees(math.acos(v))
        if name == "ASIN":
            return math.degrees(math.asin(v))
        if name == "COS":
            return math.cos(math.radians(v))
        if name == "SIN":
            return math.sin(math.radians(v))
        if name == "TAN":
            return math.tan(math.radians(v))
        if name == "EXP":
            return math.exp(v)
        if name == "FIX":
            return float(math.floor(v))
        if name == "FUP":
            return float(math.ceil(v))
        if name == "ROUND":                  # half away from zero, as LinuxCNC
            return float(math.floor(abs(v) + 0.5)) * (1 if v >= 0 else -1)
        if name == "LN":
            return math.log(v)
        if name == "SQRT":
            return math.sqrt(v)
    except (ValueError, OverflowError):
        pass
    raise NgcLineError("%s[%s] can't be worked out" % (name, _fmt(v)))


def _bin(op, a, b):
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":
        if b == 0:
            raise NgcLineError("division by zero")
        return a / b
    if op == "MOD":
        if b == 0:
            raise NgcLineError("MOD by zero")
        r = math.fmod(a, b)
        return r + abs(b) if r < 0 else r     # LinuxCNC: never negative
    if op == "**":
        try:
            return float(a ** b)
        except (ZeroDivisionError, OverflowError):
            raise NgcLineError("%s ** %s can't be worked out" % (_fmt(a), _fmt(b))) from None
    t = {"EQ": a == b, "NE": a != b, "GT": a > b, "GE": a >= b, "LT": a < b, "LE": a <= b,
         "AND": bool(a) and bool(b), "OR": bool(a) or bool(b), "XOR": bool(a) != bool(b)}[op]
    return 1.0 if t else 0.0


def _writable(key):
    if isinstance(key, int):
        if key > USER_MAX:
            raise NgcLineError("#%d is read-only (use G10 to change offsets)" % key
                               if key in _POS else "#%d is read-only" % key)
    elif key in _POS or key in _STATIC:
        raise NgcLineError("#<%s> is read-only" % key)


def evaluate(line, lookup):
    """-> (words [(letter, value)], sets [(key, value)]); values may be UNKNOWN. A target whose
    number isn't known yet is UNKNOWN too."""
    words, sets = [], []
    for item in line.items:
        if item[0] == "word":
            words.append((item[1], _num(item[2], lookup)))
        else:
            key = _key(item[1], lookup)
            if key is not UNKNOWN:
                _writable(key)
            sets.append((key, _num(item[2], lookup)))
    return words, sets


def _fmt(v, places=4):
    s = f"{v:.{places}f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def render(line, words):
    """Plain G-code for evaluated words (comments kept, so M0 messages still show)."""
    text = "".join(letter + _fmt(v, 4 if letter not in "GM" else 1) for letter, v in words)
    if line.block_delete:
        text = "/" + text
    for c in line.comments:
        text += "(%s)" % c.replace("(", "[").replace(")", "]")
    return text


# ----------------------------------------------------------------- program evaluation

class Deferred:
    """A line whose values are only known while running. resolve_text(read) -> (text, sets)."""

    def __init__(self, line, frozen, table, reads_machine, n):
        self.line, self.frozen, self.table = line, frozen, table
        self.reads_machine, self.n = reads_machine, n

    def text(self, read):
        """read(kind tuple) -> float for machine values ('pos', i) / ('abs', i) / ('off', w, i).
        Applies the line's assignments to the run-time table. -> plain line ('' = nothing to send)."""
        def lookup(key):
            if isinstance(key, tuple) and key[0] == "exists":
                return 1.0 if key[1] in self.frozen or key[1] in self.table else 0.0
            if key in _POS:
                return read(_POS[key])
            if key in self.frozen:
                return self.frozen[key]
            if key in self.table:
                return self.table[key]
            if isinstance(key, int):
                return 0.0
            raise NgcLineError("#<%s> is not set" % key)
        words, sets = evaluate(self.line, lookup)
        for key, v in sets:
            if key is UNKNOWN or v is UNKNOWN:      # can't happen once every value is read
                raise NgcLineError("value not known")
            self.table[key] = v
        return render(self.line, words) if words else ""


class Evaluator:
    """Works a program's lines out in order. One per program run (values don't carry over)."""

    def __init__(self, table=None):
        self.values = {}                 # key -> float or UNKNOWN (set by a run-time step)
        self.table = {} if table is None else table    # filled while running
        self.reads = False

    def line(self, text, track, n=None):
        """-> (plain text, None) when known now, or (None, Deferred). Raises GcodeError."""
        line = parse_line(text)
        self.reads = False

        def lookup(key):
            if isinstance(key, tuple):                   # EXISTS
                return 1.0 if key[1] in self.values else 0.0
            if key in _POS:
                self.reads = True
                return UNKNOWN
            if key in _STATIC:
                return _static(key, track)
            if key in self.values:
                return self.values[key]
            if isinstance(key, int):
                if key > USER_MAX:
                    raise NgcLineError("#%d isn't available on this controller" % key)
                return 0.0
            raise NgcLineError("#<%s> is not set" % key)

        words, sets = evaluate(line, lookup)
        unknown = any(v is UNKNOWN for _, v in words) or \
            any(k is UNKNOWN or v is UNKNOWN for k, v in sets)
        if any(k is UNKNOWN for k, _ in sets):
            raise NgcLineError("the parameter number to set must be known before the job starts")
        if not unknown:
            for k, v in sets:
                self.values[k] = v
            return render(line, words) if words else "", None
        for (letter, v) in words:
            if letter in "GMN" and v is UNKNOWN:
                raise NgcLineError("%s numbers must be known before the job starts" % letter)
        frozen = {k: v for k, v in self.values.items() if v is not UNKNOWN}
        code = split_comments(text)[0]
        reads = self.reads or "##" in code or re.search(r"#\s*\[", code) is not None
        d = Deferred(line, frozen, self.table, reads, n)
        d.words = words                              # known values, UNKNOWN where not
        for k, v in sets:
            self.values[k] = v                       # UNKNOWN unless worked out now
        return None, d


def _static(key, track):
    units = getattr(track, "units", "mm")
    dist = getattr(track, "distance", "abs")
    wcs = getattr(track, "wcs", 0)
    if key == "_metric":
        return 1.0 if units == "mm" else 0.0
    if key == "_imperial":
        return 1.0 if units == "in" else 0.0
    if key == "_absolute":
        return 1.0 if dist == "abs" else 0.0
    if key == "_incremental":
        return 1.0 if dist == "inc" else 0.0
    if key == "_coord_system":
        return 540.0 + 10 * wcs
    return float(wcs + 1)                            # 5220


def machine_reader(runtime, units, wcs):
    """read() for Deferred.text from an actions Runtime: mm -> program units."""
    k = 25.4 if units == "in" else 1.0

    def read(kind):
        mpos, off = runtime.machine_mm, runtime.work_offset_mm
        i = kind[-1]
        f = k if i < 3 else 1.0
        if mpos is None:
            raise NgcLineError("machine position not known")
        if kind[0] == "abs":
            return mpos[i] / f
        if off is None:
            raise NgcLineError("work offset not known yet")
        if kind[0] == "off":
            if kind[1] != wcs:
                raise NgcLineError("only the active work offset (G%d) can be read on this "
                                   "controller" % (54 + wcs))
            return off[i] / f
        tlo = runtime.tool_offset_mm if i == 2 else 0.0
        return (mpos[i] - off[i] - tlo) / f
    return read
