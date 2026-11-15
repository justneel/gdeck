"""The G-code layer: the one place that knows G-code.

Everything the UI wants done in G-code terms (MDI, programs, zeroing, offsets, spindle, ...) comes
in here as G-code text and leaves as actions: native lines for the controller, or opcode commands
for what the firmware lacks (extensions/). See docs/comm-layer.md.
"""
from dataclasses import dataclass, field

from . import actions, dialect as dialect_mod, extensions
from .block import Block, GcodeError, parse
from .state import ModalState

__all__ = ["GcodeLayer", "GcodeError", "ModalState", "Program", "parse", "actions"]


@dataclass
class Program:
    steps: list = field(default_factory=list)    # [(source line number, [actions])]
    errors: list = field(default_factory=list)   # [GcodeError]
    end_state: ModalState = None

    @property
    def ok(self):
        return not self.errors


class GcodeLayer:
    def __init__(self, dialect=None):
        self.dialect = dialect or dialect_mod.load()
        self.extensions = extensions.for_dialect(self.dialect)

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
            block = line if isinstance(line, Block) else parse(line, line_no)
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

    def _native(self, block, state):
        bad = sorted(set(block.words) - self.dialect.words)
        if bad:
            raise GcodeError(f"word {', '.join(bad)} not supported by firmware {self.dialect.firmware}")
        if len(block.clean) > self.dialect.max_line:
            raise GcodeError(f"line longer than {self.dialect.max_line} characters")
        state.apply(block)
        return [actions.Line(block.clean)]

    def translate_program(self, lines, state):
        """Whole program up front (LinuxCNC-style preflight): collects every error, so a job never
        starts with a line that can't run. `state` is not modified; the result has end_state."""
        st = state.copy()
        prog = Program()
        for n, text in enumerate(lines, 1):
            try:
                acts = self.translate(text.rstrip("\r\n"), st, n)
            except GcodeError as e:
                prog.errors.append(e)
                continue
            if acts:
                prog.steps.append((n, acts))
        prog.end_state = st
        return prog
