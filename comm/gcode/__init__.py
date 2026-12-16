"""The G-code layer: the one place that knows G-code.

Everything the UI wants done in G-code terms (MDI, programs, zeroing, offsets, spindle, ...) comes
in here as G-code text and leaves as actions: native lines for the controller, or opcode commands
for what the firmware lacks (extensions/). See docs/comm-layer.md.
"""
from dataclasses import dataclass, field

import re

from . import actions, dialect as dialect_mod, extensions, ngc, preprocess
from .block import Block, GcodeError, NgcError, _code as block_code, parse
from .state import ModalState

__all__ = ["GcodeLayer", "GcodeError", "ModalState", "Program", "parse", "actions", "m0_message"]


@dataclass
class Program:
    steps: list = field(default_factory=list)    # [(source line number, [actions])]
    errors: list = field(default_factory=list)   # [GcodeError]
    end_state: ModalState = None
    messages: dict = field(default_factory=dict)  # line number -> M0 message ("" = none)
    source: list = None                           # preprocess.Src lines that were translated
    run_time: list = field(default_factory=list)  # file lines worked out while running (ngc)

    @property
    def ok(self):
        return not self.errors


def m0_message(comment):
    """Text to show for an M0's comment: LinuxCNC's "(MSG, text)" form loses its "MSG,"."""
    c = (comment or "").strip()
    m = re.match(r"MSG\s*,\s*", c, re.I)
    return c[m.end():].strip() if m else c


def _has_m6(text):
    return re.search(r"M0*6(?![\d.])", text) is not None


def _fmt(v):
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return s or "0"


def strip_codes(text, codes):
    """Remove the M codes in `codes` (e.g. {"M3", "M4"}) from one line, keeping everything else
    ("M3 S12000 G1 X10" -> "S12000 G1X10"). Returns the cleaned line, "" if nothing is left, or
    the line unchanged if it has none of them (or doesn't parse: translate reports that)."""
    try:
        b = parse(text)
    except GcodeError:
        return text
    hit = [c for c in b.codes if c in codes]
    if not hit:
        return text
    out = b.clean
    for c in hit:
        out = re.sub(r"%s0*%s(?![\d.])" % (c[0], c[1:]), "", out)
    return out


def tools_used(lines):
    """T numbers that come with an M6, in order (for the Run screen and file info)."""
    out = []
    for text in lines:
        try:
            b = parse(text)
        except GcodeError:
            continue
        if "T" in b.words and int(b.words["T"]) not in out:
            out.append(int(b.words["T"]))
    return out


class GcodeLayer:
    def __init__(self, dialect=None, extra_extensions=()):
        if dialect is None:
            raise TypeError("GcodeLayer needs the controller's dialect (comm.controllers)")
        self.dialect = dialect
        self.extensions = extensions.for_dialect(self.dialect, extra_extensions)
        self.rewriters = {c: m for c, m in self.extensions.items() if getattr(m, "REWRITE", False)}
        self.mdi_params = ngc.Evaluator()    # MDI's #parameters, kept between MDI lines

    def describe(self):
        """Which extensions are active for this firmware, for logs / an About screen."""
        by_mod = {}
        for code, ext in self.extensions.items():
            by_mod.setdefault(ext.__name__.rsplit(".", 1)[-1], []).append(code)
        return {"firmware": self.dialect.firmware,
                "extensions": {k: sorted(v) for k, v in sorted(by_mod.items())}}

    def translate(self, line, state, line_no=None):
        """One line -> list of actions. Updates `state`. Raises GcodeError."""
        try:
            try:
                block = line if isinstance(line, Block) else parse(line, line_no)
            except NgcError:
                if not self.dialect.ngc:
                    return self._mdi_ngc(line, state, line_no)
                return self._ngc(line)
            if block.empty:
                return []
            foreign = [c for c in block.codes if not self.dialect.is_native(c)]
            if not foreign:
                return self._native(block, state)
            mods = {self.extensions.get(c) for c in foreign}
            if None in mods:
                missing = [c for c in foreign if c not in self.extensions]
                raise GcodeError(f"{', '.join(missing)} not supported "
                                 f"(firmware {self.dialect.firmware}, no extension)")
            if len(mods) > 1:
                raise GcodeError(f"put {' and '.join(foreign)} on separate lines")
            out = mods.pop().translate(block, state, self.dialect)
            state.apply(block)
            return out
        except GcodeError as e:
            if e.line_no is None and line_no is not None:
                raise GcodeError(str(e), line_no, line if isinstance(line, str) else line.source) from None
            raise

    def _mdi_ngc(self, line, state, line_no):
        """An MDI line with #parameters on firmware without NGC: worked out now, or when it runs
        if it reads the machine. Values stay for the next MDI lines."""
        ev = self.mdi_params
        for k, v in list(ev.values.items()):
            if v is ngc.UNKNOWN and k in ev.table:
                ev.values[k] = ev.table[k]          # set when an earlier MDI line ran
        plain, d = ev.line(line, state, line_no)
        if d is None:
            return self.translate(plain, state, line_no) if plain else []
        self._check_deferred(d, state, line_no)
        acts = [self._deferred(d, state.copy(), line_no, line)]
        self._apply_shape(d, state)
        return acts

    def _deferred(self, d, snap, line_no, source, skip=()):
        """actions.Deferred for a line worked out while running. `snap`: modal state before it."""
        def resolve(runtime):
            text = d.text(ngc.machine_reader(runtime, snap.units, snap.wcs))
            if skip and text:
                text = strip_codes(text, skip)
            if not text:
                return []
            st = snap.copy()
            acts = self.translate(text, st, line_no)
            if self.dialect.feed_after_m6 and st.feed is not None and \
                    any(isinstance(a, actions.Line) and _has_m6(a.text) for a in acts):
                acts = acts + [actions.Line("F" + _fmt(st.feed))]
            return acts
        return actions.Deferred(source.strip(), resolve, sync=d.reads_machine)

    def _apply_shape(self, d, state):
        """Modes a run-time line sets (its G codes are known; F only if worked out)."""
        codes = [c for c in (block_code(l, v) for l, v in d.words if l in "GM")]
        words = {l: v for l, v in d.words if l in "FT" and v is not ngc.UNKNOWN}
        state.apply(Block(source="", codes=codes, words=words))
        if any(l == "F" and v is ngc.UNKNOWN for l, v in d.words):
            state.feed = None

    def _check_deferred(self, d, state, line_no):
        """Preflight a run-time line with 0 for what isn't known yet: unsupported codes or words
        are reported before the job starts."""
        words = [(l, 0.0 if v is ngc.UNKNOWN else v) for l, v in d.words]
        if words:
            self.translate(ngc.render(d.line, words), state.copy(), line_no)

    def _ngc(self, line):
        """A #parameter / expression / O-code line for firmware that runs NGC itself: sent as
        written (comments and spaces kept; the firmware parses them). Modal state isn't tracked through
        it, so the preview may not show its moves."""
        text = line.strip()
        if len(text) > self.dialect.max_line:
            raise GcodeError(f"line longer than {self.dialect.max_line} characters")
        return [actions.Line(text)]

    def _native(self, block, state):
        bad = sorted(set(block.words) - self.dialect.words)
        if bad:
            raise GcodeError(f"word {', '.join(bad)} not supported by firmware {self.dialect.firmware}")
        if len(block.clean) > self.dialect.max_line:
            raise GcodeError(f"line longer than {self.dialect.max_line} characters")
        state.apply(block)
        if self.dialect.split_t_m6 and "M6" in block.codes and "T" in block.words and \
                len(block.words) == 1 and len(block.codes) == 1:
            return [actions.Line("T%d" % int(block.words["T"])), actions.Line("M6")]
        return [actions.Line(block.clean)]

    def expand(self, lines, macros=None, rotation=0.0):
        """The program as it will run: job G-code added, drill cycles / G52 / G68 rewritten,
        turned by `rotation` degrees about X0 Y0 (measured stock rotation). [Src]"""
        return preprocess.expand(lines, self.rewriters, self.dialect, macros, rotation=rotation)

    def translate_program(self, lines, state, skip=(), macros=None, rotation=0.0):
        """Whole program up front (LinuxCNC-style preflight): collects every error, so a job never
        starts with a line that can't run. `state` is not modified; the result has end_state.
        skip: M codes left out of every line (Setup > Debug: no spindle, no coolant / M8 M9).
        macros: job G-code (preprocess.MACRO_KEYS -> lines), added around the file's lines.
        rotation: measured stock rotation, degrees counter-clockwise about X0 Y0 (comm/gcode/rotation.py)."""
        st = state.copy()
        prog = Program()
        skip = set(skip)
        last_comment = ""                  # a comment-only line just before an M0 is its message
        prog.source = preprocess.expand(lines, self.rewriters, self.dialect, macros, start=st,
                                        rotation=rotation)
        for src in prog.source:
            n, text, b = src.n, src.text, src.block
            label = (src.where + ": ") if src.where else ""
            if src.error:
                prog.errors.append(GcodeError(label + src.error, n, text))
                continue
            if src.deferred is not None:
                try:
                    self._check_deferred(src.deferred, st, n)
                except GcodeError as e:
                    prog.errors.append(GcodeError(label + e.msg, n, text))
                    continue
                prog.steps.append((n, [self._deferred(src.deferred, st.copy(), n, text, skip)]))
                self._apply_shape(src.deferred, st)
                if n not in prog.run_time:
                    prog.run_time.append(n)
                last_comment = ""
                continue
            if b is not None and "M0" in b.codes:
                prog.messages[n] = m0_message(b.comment) or last_comment
            if b is not None:
                last_comment = m0_message(b.comment) if b.empty else ""
            if skip:
                text, b = strip_codes(text, skip), None
            try:
                acts = self.translate(b if b is not None else text, st, n)
            except GcodeError as e:
                prog.errors.append(GcodeError(label + e.msg, n, text) if label else e)
                continue
            if acts:
                if self.dialect.feed_after_m6 and st.feed is not None and \
                        any(isinstance(a, actions.Line) and _has_m6(a.text) for a in acts):
                    acts = acts + [actions.Line("F" + _fmt(st.feed))]
                prog.steps.append((n, acts))
        prog.end_state = st
        return prog
