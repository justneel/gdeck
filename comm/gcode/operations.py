"""Operation (section) labels in CAM output, for showing which operation a job is in.

They're plain comments; each post processor writes its own. What counts as a label:
  - a comment with an explicit prefix anywhere: "Toolpath:", "Operation:", "Section:", "Op:"
    (VCarve / Aspire / Carbide Create style); the prefix is dropped.
  - a comment-only line after the first line of real G-code (Fusion 360 writes "(2D Adaptive1)"
    before each section, after its G90 / G17 / G21 header). Header comments before any code
    (program name, tool list, notes) don't count, nor tool-list style "T1 D=6.35 ..." lines, nor the
    stock size (comm/gcode/stock.py), which some posts write after the G21.

operations(lines) -> [(line_no, name)], line_no 1-based like CURRENT_LINE.
operation_at(ops, line_no) -> the name in effect at that line, or None.
"""
import bisect
import re

from .block import GcodeError, parse

_PREFIX = re.compile(r"^\s*(toolpath|operation|section|op)\s*[:=-]\s*(.+)$", re.I)
_TOOL_LIST = re.compile(r"^(T\d+\b|STOCK/BLOCK\b)", re.I)
MAX_LEN = 40


def operations(lines):
    ops = []
    seen_code = False
    for n, text in enumerate(lines, 1):
        try:
            b = parse(text.rstrip("\r\n"), n)
        except GcodeError:
            continue
        comment = (b.comment or "").strip()
        if not b.empty and b.clean:
            seen_code = True
            if not comment:
                continue
        if not comment:
            continue
        m = _PREFIX.match(comment)
        if m:
            name = m.group(2).strip()
        elif b.clean or not seen_code or _TOOL_LIST.match(comment):
            continue
        else:
            name = comment
        name = " ".join(name.split())
        if len(name) > MAX_LEN:
            name = name[:MAX_LEN - 1] + "…"
        if name:
            ops.append((n, name))
    return ops


def operation_at(ops, line_no):
    if not ops or not line_no:
        return None
    i = bisect.bisect_right([n for n, _ in ops], line_no)
    return ops[i - 1][1] if i else None
