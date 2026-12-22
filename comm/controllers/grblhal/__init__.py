"""grblHAL on any board: Grbl text protocol, G-code run natively. Nothing here knows a board:
a board's extras (its USB IDs, spindles, outputs, own $ commands) go in its own package that
builds on this one. Not in the registry by itself yet: no generic grblHAL board has been tried."""
NAME = "grblhal"
SLOW_HOME_FROM_PARK = "time"   # homing_routine(slow_only=True): $H at the slow speed, stopped after a time limit
LABEL = "grblHAL"
HINT = "grblHAL firmware. Must match what's on the controller."
SLOW_HOME_NOTE = "stopped after a time limit"
SLOW_HOME_LIMIT_TEXT = ("Slow speed only, stopped after %d s (grblHAL searches until it finds the "
                        "switch, so the time is the limit).")
# Spindle choices in Setup > Spindle: (label, comm.state.SpindleMode value). The mode is kept by
# gDeck, not sent; which spindle grblHAL drives is set in the firmware build.
SPINDLE_MODES = (("None: ignore spindle commands in G-code", 255),
                 ("Manual: you switch it on and off when asked", 0),
                 ("On/off with output 0", 1),
                 ("VFD (RS-485)", 2),
                 ("Huanyang VFD (RS-485)", 4),
                 ("PWM (laser or spindle)", 3))

USB_IDS = ()                       # differs per board: the board's package sets it

from .settings import KEYS as CONNECT_KEYS  # noqa: E402  (store keys connect_plan() reads)


def machine_class():
    from .machine import GrblMachine
    return GrblMachine


def fake_link():
    from .fake import FakeGrbl
    return FakeGrbl()


def slow_home_limit_s(values):
    """Automatic homing after a parked shutdown: how long the slow $H may run (settings.py)."""
    from .settings import slow_home_limit_s
    return slow_home_limit_s(values)


def trace_lines(data, outgoing):
    """Debug traffic log (comm.link.TraceLink)."""
    from .trace import trace_lines
    return trace_lines(data, outgoing)


def find_port(usb_ids=None):
    from ...link import find_port
    return find_port(USB_IDS if usb_ids is None else usb_ids)


def connect_plan(values):
    """$ lines to push on every connect from the store's values (CONNECT_KEYS). -> (lines, note)."""
    from .settings import setup_lines
    lines = setup_lines(values)
    return lines, "grblHAL set-up: %d settings" % len(lines)


def gcode_layer():
    from .dialect import gcode_layer
    return gcode_layer()


def home_ends(values):
    """{axis: (toward, clearance_mm)} for X, Y, Z, from the same values gDeck pushes as $23 (the
    sign of axis_home_coarse) and $27 (the pull-off)."""
    from .settings import home_ends
    return home_ends(values)
