"""What the controller firmware accepts natively, per firmware version.

One JSON file per firmware version in dialects/. When RealTime adds a G-code, add it to "native"
in a new dialect file: any extension that claims it switches off by itself (see extensions/).
"""
import json
import os
from dataclasses import dataclass

DIR = os.path.join(os.path.dirname(__file__), "dialects")


@dataclass(frozen=True)
class Dialect:
    firmware: str
    native: frozenset          # G/M codes the firmware executes itself, e.g. 'G1', 'M3'
    words: frozenset           # word letters it accepts
    max_line: int
    work_offsets: int          # G54.. count
    note: str = ""
    ngc: bool = False          # firmware runs #parameters / expressions / O-codes itself

    def is_native(self, code):
        return code in self.native


def load(firmware="1.6.3", family="rts"):
    """family "rts" = RealTime's firmware by version; family "grblhal" = grblHAL."""
    with open(os.path.join(DIR, f"{family}-{firmware}.json")) as f:
        d = json.load(f)
    return Dialect(firmware=d["firmware"], native=frozenset(d["native"]),
                   words=frozenset(d["words"]), max_line=d["max_line"],
                   work_offsets=d["work_offsets"], note=d.get("note", ""), ngc=d.get("ngc", False))


def versions():
    return sorted(n[4:-5] for n in os.listdir(DIR) if n.startswith("rts-") and n.endswith(".json"))
