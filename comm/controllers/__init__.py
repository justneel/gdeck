"""The controllers gDeck can talk to. One package per controller, each with the same face:

    NAME, LABEL, HINT     setting value ("controller_firmware" in ui/settings/store.py), label,
                          and a line for Setup
    USB_IDS, find_port()  the USB (vendor, product) IDs it shows up with; its serial port or None
    trace_lines(data, outgoing)  its traffic as log lines, status polls left out (debug log)
    CONNECT_KEYS          store keys connect_plan() reads
    connect_plan(values)  -> (what to send on every connect, note for the log)
    SPINDLE_MODES         ((label, comm.state.SpindleMode value), ...) offered in Setup > Spindle
    machine_class()       the Machine the UI drives (same calls, attributes and events for all;
                          see comm/controllers/rts/machine.py for the reference set)
    fake_link()           a fake controller to use as a link (tests, desktop runs)
    home_ends(values)     {axis: (toward, clearance_mm)} for X Y Z: which end homing seeks and the
                          back-off where its slow pass starts (park near home uses it)
    SLOW_HOME_FROM_PARK   how machine.homing_routine(..., slow_only=True) limits the automatic
                          homing after a parked shutdown: "distance" (only the slow pass of each
                          parked axis), "time" (every move at the slow speed, stopped after a
                          time limit), or False (not available); SLOW_HOME_NOTE says which in
                          words; slow_home_limit_s(values) is the limit for "time"
    gcode_layer()         the G-code layer for this controller's firmware: its dialect plus its
                          own extensions. Everything that checks or translates G-code (file
                          checks, previews, macros, job G-code, MDI, jobs) must use this, so a
                          file can pass on one controller and fail on another

Everything controller-neutral lives outside: comm/gcode (parsing, modal state, rewrites, toolpath),
comm/routines (G-code only), comm/state (states and names). To add a controller: a new package
here plus one line in CONTROLLERS.
"""
import importlib

CONTROLLERS = ("stock", "rtsce")
_PACKAGES = {"stock": "rts", "rtsce": "rtsce"}
# comm/controllers/grblhal/ is generic grblHAL, the base for rtsce (RealTime's RTS-CE);
# add it here to offer it by itself.
RENAMED = {}      # old setting value -> new one
DEFAULT = "stock"


def get(name):
    """The controller package for a setting value (unknown values -> stock)."""
    return importlib.import_module("%s.%s" % (__name__, _PACKAGES.get(name, _PACKAGES[DEFAULT])))


def gcode_layer(name):
    return get(name).gcode_layer()
