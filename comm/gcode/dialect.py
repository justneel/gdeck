"""What a controller's firmware accepts natively: one JSON file per firmware (version), kept by
the controller (comm/controllers/<name>/dialects/). When a firmware adds a G-code, add it to
"native" in a new dialect file: any extension that claims it switches off by itself.
"""
import json
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Dialect:
    firmware: str
    native: frozenset          # G/M codes the firmware executes itself, e.g. 'G1', 'M3'
    words: frozenset           # word letters it accepts
    max_line: int
    work_offsets: int          # G54.. count
    note: str = ""
    ngc: bool = False          # firmware runs #parameters / expressions / O-codes itself
    split_t_m6: bool = False   # "T3 M6" must be sent as "T3", then "M6"
    feed_after_m6: bool = False  # the firmware forgets F over a tool change: send it again after M6

    def is_native(self, code):
        return code in self.native


def load(path):
    """A dialect file. Each controller keeps its own (comm/controllers/<name>/dialects/)."""
    with open(path) as f:
        d = json.load(f)
    return Dialect(firmware=d["firmware"], native=frozenset(d["native"]),
                   words=frozenset(d["words"]), max_line=d["max_line"],
                   work_offsets=d["work_offsets"], note=d.get("note", ""), ngc=d.get("ngc", False),
                   split_t_m6=d.get("split_t_m6", False), feed_after_m6=d.get("feed_after_m6", False))
