"""Stock RealTime CNC firmware (RTS-1 / RTS-2 controllers): binary opcode protocol
(docs/protocol.md). Routines run in the controller's "system mode"; their G-code is turned into
its opcodes by routine_gcode.py."""
NAME = "stock"
SLOW_HOME_FROM_PARK = "distance"  # homing_routine(slow_only=True): the Pi runs homing: slow pass only, 15 mm
LABEL = "Stock"
HINT = ("RealTime's own firmware. Stock RTS-X puts it back by itself if another firmware is on the "
        "controller.")
SLOW_HOME_NOTE = "only the slow pass"
# Spindle choices in Setup > Spindle: (label, comm.state.SpindleMode value)
SPINDLE_MODES = (("None: ignore spindle commands in G-code", 255),
                 ("Manual: you switch it on and off when asked", 0),
                 ("On/off with output 0", 1),
                 ("Redline VFD (RS-485)", 2),
                 ("Huanyang VFD (RS-485)", 4),
                 ("PWM (laser or spindle)", 3))

USB_IDS = (("0483", "5740"),)      # shared with RealTime's pendant adapter and factory jig (IDENT tells)

# Store keys connect_plan() reads.
CONNECT_KEYS = ("probe_speed", "probe_dimensions", "toolchange_mode", "spindle_mode", "spindle_delay",
                "pwm_frequency", "pwm_max", "axis_reversed", "axis_resolution", "axis_velocity",
                "axis_acceleration", "axis_min_travel", "axis_max_travel", "axis_home_position",
                "rotary_enable", "input_inverted", "tool_offset", "spindle_reference")


def machine_class():
    from .machine import Machine
    return Machine


def fake_link():
    from .fake import FakeController
    return FakeController()


def slow_home_limit_s(values):
    """Not used: SLOW_HOME_FROM_PARK is "distance" (the slow pass limits itself)."""
    return None


def trace_lines(data, outgoing):
    """Debug traffic log (comm.link.TraceLink)."""
    from .trace import trace_lines
    return trace_lines(data, outgoing)


def find_port():
    from ...link import find_port
    return find_port(USB_IDS)


def connect_plan(values):
    """What to send on every connect: the controller forgets its settings at power-off, so all of
    them, then the tool length offset (0x52) and spindle reference (0x77), then the loaded tool's
    diameter (0x51) if values["tool_diameter"] (mm, not a CONNECT_KEY) is given. `values` maps
    CONNECT_KEYS to the store's values. -> (frames, note for the log)."""
    from . import protocol as P
    from . import settings as S
    frames = [P.modify_setting(n, a, v) for n, a, v in S.connect_settings(values)]
    tool, ref = float(values["tool_offset"]), float(values["spindle_reference"])
    frames += [P.set_tool_offset(tool), P.set_spindle_offset(ref)]
    note = "controller set-up: %d settings, tool offset %.3f mm, spindle reference %.3f mm" % (
        len(frames) - 2, tool, ref)
    dia = float(values.get("tool_diameter") or 0.0)      # optional extra: the loaded tool's diameter
    if dia > 0:                                          # (0x51 with 0 is refused: "invalid diameter")
        frames.append(P.set_tool_diameter(dia))
        note += ", tool diameter %.3f mm" % dia
    return frames, note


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
