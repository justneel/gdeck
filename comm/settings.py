"""Controller-held settings: the numbers used by opcode 0x82 (change setting) and the parameter names
in the controller's JSON settings replies (0xA0, msgType "settings").

No G-code here; nothing in this module sends anything.

The controller does NOT keep these settings: USB capture on the owner's machine (2026-11-16) shows
its JSON echoes holding firmware defaults (steps Y 20 / Z 50, max travel Y 400 / Z -190, ...) until
RTS-X pushed its own values. The RTS-X build that runs on the Pi (1.6.3, Python 3.11) pushes them on
every connect (39 x 0x82), then the tool offset (0x52) and spindle reference
(0x77) from its RTS-StateTracker.conf. connect_settings() reproduces that list.
Work offsets were kept by the controller; RTS-X doesn't push them.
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


# Spindle modes that can run in reverse (a VFD the controller drives). MANUAL / OUTPUT switch a
# router on and off; they can't reverse. Ours, for "spin the bit in reverse for X/Y probing".
REVERSIBLE = (SpindleMode.REDLINE, SpindleMode.HUANYANG)


class ToolChangeMode(enum.IntEnum):
    DISABLED = 0
    MANUAL = 1
    RAPID_CHANGE = 2


class Hardware(enum.IntEnum):
    """Hardware type = byte 0 of the binary IDENT reply + 1
    (protocol.decode_ident). RTS-X hides microstepping, driver currents and
    stall thresholds unless it is STEPPER and only syncs those to STEPPER hardware. The owner's
    Redline (RTS-2, fw 1.6.3) sends byte 0 = 1, i.e. EXTERNAL: homing switches (2026-11-23)."""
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


# Store keys connect_settings() reads (all imported from RTS-X.conf by ui.settings.store).
CONNECT_KEYS = ("probe_speed", "probe_dimensions", "toolchange_mode", "spindle_mode", "spindle_delay",
                "pwm_frequency", "pwm_max", "axis_reversed", "axis_resolution", "axis_velocity",
                "axis_acceleration", "axis_min_travel", "axis_max_travel", "axis_home_position",
                "rotary_enable", "input_inverted")


def connect_settings(v):
    """What RTS-X sends with 0x82 on every connect, in its order: [(number, axis, value)].

    `v` maps CONNECT_KEYS to values (mm units, as stored). Matches the capture of RTS-X 1.6.3
    connecting to the owner's machine frame for frame (39 frames). Stepper-driver settings
    (microsteps, currents) are left out, as RTS-X left them out for this machine."""
    out = [(Num.PROBE_SPEED, 0, float(v["probe_speed"]))]
    dims = v["probe_dimensions"]
    out += [(Num.PROBE_X, 0, float(dims[0])), (Num.PROBE_Y, 0, float(dims[1])),
            (Num.PROBE_Z, 0, float(dims[2]))]
    out += [(Num.TOOLCHANGE_MODE, 0, int(v["toolchange_mode"])),
            (Num.SPINDLE_MODE, 0, int(v["spindle_mode"])),
            (Num.SPINDLE_DELAY, 0, int(v["spindle_delay"])),
            (Num.PWM_FREQUENCY, 0, int(v["pwm_frequency"])),
            (Num.PWM_MAX, 0, int(v["pwm_max"]))]
    out += [(Num.AXIS_REVERSED, a, int(bool(v["axis_reversed"][a]))) for a in range(4)]
    for num, key in ((Num.RESOLUTION, "axis_resolution"), (Num.MAX_VELOCITY, "axis_velocity"),
                     (Num.ACCELERATION, "axis_acceleration"), (Num.MIN_TRAVEL, "axis_min_travel"),
                     (Num.MAX_TRAVEL, "axis_max_travel"), (Num.HOME_POSITION, "axis_home_position")):
        out += [(num, a, float(v[key][a])) for a in range(4)]
    out += [(Num.ROTARY_ENABLE, 0, int(bool(v["rotary_enable"]))),
            (Num.INPUT_INVERTED, 0, int(v["input_inverted"]))]
    return out
