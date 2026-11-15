"""Controller-held settings: the numbers used by opcode 0x82 (change setting) and the parameter names
in the controller's JSON settings replies (0xA0, msgType "settings").

No G-code here; nothing in this module sends anything.

TODO(hw): whether the controller keeps 0x82 changes across a power cycle on its own. RTS-X 1.6.3 never
sends 0x83 (save to flash). Check on the machine before relying on either.
"""
import enum


class Num(enum.IntEnum):
    """0x82 setting numbers. "axis" = sent once per axis (0 X .. 3 A); others use axis 0."""
    MICROSTEPS = 2          # axis, int: microstep factor 1..64 (stepper hardware only)
    AXIS_REVERSED = 3       # axis, int 0/1
    MAX_VELOCITY = 4        # axis, float mm/min (deg/min for A)
    ACCELERATION = 5        # axis, float mm/min^2
    PROBE_X = 6             # float mm (not sent by RTS-X)
    PROBE_Y = 7
    PROBE_Z = 8
    MIN_TRAVEL = 9          # axis, float mm
    MAX_TRAVEL = 10         # axis, float mm
    RESOLUTION = 11         # axis, float steps/mm (steps/deg for A)
    HOME_POSITION = 13      # axis, float mm
    SPINDLE_MODE = 14       # int, SpindleMode
    SPINDLE_DELAY = 15      # int seconds 0..255
    TOOLCHANGE_MODE = 16    # int, ToolChangeMode
    TOOLSET_ENABLE = 19     # int 0/1
    PWM_FREQUENCY = 20      # int Hz 0..10000
    PWM_MAX = 21            # int S value 0..65535
    ROTARY_ENABLE = 22      # int 0/1
    PROBE_SPEED = 23        # (not sent by RTS-X)
    HOLD_CURRENT = 25       # axis, int 0..255 (= 0..5 A), stepper hardware only
    RUN_CURRENT = 26        # axis, int 0..255
    STALL_THRESHOLD = 27    # axis, int 0..4095; RTS-X sends it right before each homing phase
    INPUT_INVERTED = 28     # int bitmask, bit n = input n


class SpindleMode(enum.IntEnum):
    IGNORE = 255
    MANUAL = 0
    OUTPUT = 1
    REDLINE = 2
    LASER_PWM = 3
    HUANYANG = 4


class ToolChangeMode(enum.IntEnum):
    DISABLED = 0
    MANUAL = 1
    RAPID_CHANGE = 2


class Hardware(enum.IntEnum):
    """Byte 0 of the binary IDENT reply.
    RTS-X hides microstepping, driver currents and stall thresholds unless it is STEPPER and only
    syncs those to STEPPER hardware. TODO(hw): what the owner's Onefinity Elite reports."""
    STEPPER = 1
    EXTERNAL = 2


# JSON reply parameter -> (store key, how to convert the value). Per-axis values are lists of 4.
# TODO(hw): value shapes are not confirmed.
JSON_PARAMS = {
    "steps": ("axis_resolution", "floats"),
    "max_v": ("axis_velocity", "floats"),
    "accel": ("axis_acceleration", "floats"),
    "min_travel": ("axis_min_travel", "floats"),
    "max_travel": ("axis_max_travel", "floats"),
    "home_pos": ("axis_home_position", "floats"),
    "inverted": ("axis_reversed", "bools"),
    "hold": ("hold_current", "ints"),
    "run": ("run_current", "ints"),
    "microsteps": ("axis_microsteps", "log2s"),
    "spindle_mode": ("spindle_mode", "int"),
    "spindle_delay": ("spindle_delay", "int"),
    "pwm_freq": ("pwm_frequency", "int"),
    "pwm_max": ("pwm_max", "int"),
}


def convert_json(kind, value):
    """Convert one JSON settings value into the store's form. Raises ValueError/TypeError if odd."""
    if kind == "int":
        return int(value)
    vals = list(value)
    if len(vals) != 4:
        raise ValueError("expected 4 axis values, got %r" % (value,))
    if kind == "floats":
        return [float(v) for v in vals]
    if kind == "ints":
        return [int(v) for v in vals]
    if kind == "bools":
        return [bool(v) for v in vals]
    if kind == "log2s":
        return [max(0, int(v).bit_length() - 1) for v in vals]
    raise ValueError(kind)
