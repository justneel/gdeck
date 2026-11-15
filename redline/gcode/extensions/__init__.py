"""G-code the firmware doesn't do natively, implemented on the Pi. One module per feature.

Contract for an extension module:
    CLAIMS = {"G10", ...}                 G/M codes it implements
    translate(block, state, dialect)      -> list of actions (redline.gcode.actions)
    (docstring: what it implements, how, and how it differs from LinuxCNC)

An extension only runs for codes the dialect does NOT list as native. So when RealTime adds a code
to the firmware: add it to a new dialects/rts-<ver>.json and the extension stops being used for it;
delete the module (and its line in MODULES) once no supported firmware needs it.
"""
import importlib

MODULES = [
    "g10_offsets",
]


def load_all():
    return [importlib.import_module(f"{__name__}.{m}") for m in MODULES]


def for_dialect(dialect):
    """{code: extension module} for every claimed code the firmware lacks."""
    table = {}
    for ext in load_all():
        for code in ext.CLAIMS:
            if dialect.is_native(code):
                continue
            if code in table:
                raise RuntimeError(f"{code} claimed by both {table[code].__name__} and {ext.__name__}")
            table[code] = ext
    return table
