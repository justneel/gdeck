"""The controller gDeck is set up for (Setup > Preferences > Controller firmware), for code that
checks or previews G-code without a connected machine. Everything that checks G-code goes through
the selected controller's G-code layer (comm.controllers), so a file can pass on one controller and
fail on another."""
from comm import controllers

_layers = {}


def name(store):
    return store.get("controller_firmware") or controllers.DEFAULT


def package(store):
    """The selected controller's package (comm.controllers.<name>): its labels, choices, limits."""
    return controllers.get(name(store))


def gcode_layer(store, machine=None):
    """The connected machine's layer if there is one, else the selected controller's."""
    if machine is not None and getattr(machine, "gcode", None) is not None:
        return machine.gcode
    n = name(store)
    if n not in _layers:
        _layers[n] = controllers.gcode_layer(n)
    return _layers[n]


def home_ends(store):
    """{axis: (toward, clearance_mm)} for X, Y, Z from the selected controller (park near home)."""
    return controllers.get(name(store)).home_ends({"axis_home_coarse": store.get("axis_home_coarse"),
                                                   "params": store.get("params")})
