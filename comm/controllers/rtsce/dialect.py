"""RTS-CE's G-code (dialects/rtsce-1.0.0.json): grblHAL's, without NGC, M7, M67 and M68.
A build with NGC expressions (EXPR in $I's [NEWOPT:], e.g. the owner's 1.0.0-gdeck1) gets the same
dialect with ngc on: #parameters, expressions and O-codes go to the controller as written.
grblHAL runs O-code if/else from a stream, but loops and subroutines only from a file on the
controller (ngc_flowctrl.c: Status_FlowControlNotExecutingMacro), so those come back as errors."""
import dataclasses
import os

from ...gcode import GcodeLayer
from ...gcode import dialect as dialect_mod

PATH = os.path.join(os.path.dirname(__file__), "dialects", "rtsce-1.0.0.json")


def load(ngc=False):
    d = dialect_mod.load(PATH)
    if ngc:
        d = dataclasses.replace(d, ngc=True, firmware=d.firmware + " + NGC expressions",
                                note=d.note + " This build reports EXPR: ngc is on, so "
                                "#parameters, expressions and O-code if/else run on the controller "
                                "(loops and subroutines only from a file on it, not from gDeck's "
                                "stream).")
    return d


def gcode_layer(ngc=False):
    return GcodeLayer(load(ngc))
