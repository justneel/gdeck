"""Stock RealTime CNC firmware (RTS-1 / RTS-2 controllers): binary opcode protocol
(docs/protocol.md). Routines run in the controller's "system mode"; their G-code is turned into
its opcodes by routine_gcode.py."""
NAME = "stock"
SLOW_HOME_FROM_PARK = "distance"  # homing_routine(slow_only=True): the Pi runs homing: slow pass only, 15 mm
LABEL = "Stock (RealTime)"


def machine_class():
    from .machine import Machine
    return Machine


def fake_link():
    from .fake import FakeController
    return FakeController()


def gcode_layer():
    from .dialect import gcode_layer
    return gcode_layer()


def home_ends(values):
    """{axis: (toward, clearance_mm)} for X, Y, Z: which way homing seeks (-1 low end, +1 high end)
    and the coarse back-off where its slow pass starts. Fixed (the table in
    homing.py), whatever the signs of the homing-speed settings in `values`."""
    from .homing import moves
    out = {}
    for a in "XYZ":
        _s, coarse, fine = moves(a, values)
        out[a] = (-1 if fine < 0 else 1, abs(coarse))
    return out
