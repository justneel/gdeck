"""Parse one G-code line into a Block of words (RS-274 / LinuxCNC syntax subset)."""
import re
from dataclasses import dataclass, field


class GcodeError(Exception):
    def __init__(self, msg, line_no=None, source=None):
        self.msg, self.line_no, self.source = msg, line_no, source
        where = f"line {line_no}: " if line_no is not None else ""
        super().__init__(where + msg)


class NgcError(GcodeError):
    """A line using #parameters, [expressions] or O-codes (LinuxCNC NGC). Firmware that runs them
    itself (grblHAL) gets the line as written; see GcodeLayer.translate."""


_WORD = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")


def _code(letter, value):
    """'G', 38.2 -> 'G38.2'; 'G', 1.0 -> 'G1'."""
    return letter + (f"{value:g}" if value != int(value) else str(int(value)))


@dataclass
class Block:
    source: str                      # the line as given
    codes: list = field(default_factory=list)   # G/M codes in order, e.g. ['G10', 'G90']
    words: dict = field(default_factory=dict)   # other words: {'X': 1.0, 'L': 20.0}
    line_number: float = None        # N word, if any
    comment: str = ""
    clean: str = ""                  # source minus comments, spaces and N word, uppercased
    block_delete: bool = False       # leading '/'

    @property
    def empty(self):
        return not self.codes and not self.words

    def has(self, code):
        return code in self.codes

    def format(self):
        """Wire text in the controller's style: uppercase, no spaces, no N, no comments."""
        parts = list(self.codes)
        for k, v in self.words.items():
            parts.append(k + _num(v))
        return "".join(parts)


def _num(v):
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def parse(line, line_no=None):
    b = Block(source=line)
    text = line.strip()
    if text == "%":                  # program start/end marker
        return b
    if text.startswith("/"):
        b.block_delete, text = True, text[1:]
    if ";" in text:
        text, c = text.split(";", 1)
        b.comment = c.strip()
    out, depth, comment = [], 0, []
    for ch in text:
        # Brackets inside a comment nest: Fusion writes "(ROUGHING OUT RECESS (3))" and stock RTS-X
        # runs it (owner's file, 2026-11-24). LinuxCNC rejects it; we follow RTS-X.
        if ch == "(":
            if depth:
                comment.append(ch)
            depth += 1
        elif ch == ")":
            if not depth:
                raise GcodeError("')' without '('", line_no, line)
            depth -= 1
            if depth:
                comment.append(ch)
                continue
            b.comment = (b.comment + " " + "".join(comment)).strip()
            comment = []
        elif depth:
            comment.append(ch)
        else:
            out.append(ch)
    if depth:
        raise GcodeError("unclosed comment", line_no, line)
    text = "".join(out).upper().strip()
    if any(c in text for c in "#[]") or re.search(r"\bO\s*\d", text):
        raise NgcError("parameters, expressions and O-codes are not supported yet", line_no, line)
    pos = 0
    for m in _WORD.finditer(text):
        if text[pos:m.start()].strip():
            raise GcodeError(f"can't read '{text[pos:m.start()].strip()}'", line_no, line)
        pos = m.end()
        letter, value = m.group(1), float(m.group(2))
        if letter in "GM":
            b.codes.append(_code(letter, value))
        elif letter == "N":
            b.line_number = value
        elif letter in b.words:
            raise GcodeError(f"word {letter} repeated", line_no, line)
        else:
            b.words[letter] = value
    if text[pos:].strip():
        raise GcodeError(f"can't read '{text[pos:].strip()}'", line_no, line)
    b.clean = re.sub(r"N[-+]?[\d.]+", "", re.sub(r"\s+", "", text))
    return b
