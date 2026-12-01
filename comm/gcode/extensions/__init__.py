"""G-code the firmware doesn't do natively, implemented on the Pi. One module per feature.

The ones here rewrite G-code into other G-code and work for any controller. Extensions that need a
controller's own commands (stock's G10 -> opcodes) live with that controller and are passed in
by it (GcodeLayer(dialect, extensions=[...])).

Contract for an extension module:
    CLAIMS = {"G10", ...}                 G/M codes it implements
    translate(block, state, dialect)      -> list of actions (comm.gcode.actions)
    (docstring: what it implements, how, and how it differs from LinuxCNC)

A rewriting extension (REWRITE = True) instead turns program lines into other G-code before
translation (comm/gcode/preprocess.py): rewrite(block, track, dialect) -> [text lines], optional
continues(block, track) (modal: takes later lines too) and post(block, track) (sees every outgoing
line). Its translate() is only called for MDI, where it may refuse.

An extension only runs for codes the dialect does NOT list as native. So when RealTime adds a code
to the firmware: add it to a new dialects/rts-<ver>.json and the extension stops being used for it;
delete the module (and its line in MODULES) once no supported firmware needs it.
"""
import importlib

MODULES = [
    "canned_cycles",
    "g52_local_offset",
]


def load_all():
    return [importlib.import_module(f"{__name__}.{m}") for m in MODULES]


def for_dialect(dialect, extra=()):
    """{code: extension module} for every claimed code the firmware lacks. extra: the
    controller's own extension modules."""
    table = {}
    for ext in list(extra) + load_all():
        for code in ext.CLAIMS:
            if dialect.is_native(code):
                continue
            if code in table:
                raise RuntimeError(f"{code} claimed by both {table[code].__name__} and {ext.__name__}")
            table[code] = ext
    return table
