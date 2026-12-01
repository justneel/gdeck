"""Settings > Load Defaults: RealTime's machine presets.

The preset files are RealTime's (RTS1/_internal/defaults/onefinity/*.json), so they are read from the
installed stock RTS-X at run time, never copied into this repo. On the Pi that is
/home/rtcnc/rtcnc/RTS1, next to gdeck/; GDECK_RTS1_DIR overrides it (desktop runs).

How they are loaded:
  - the whole file is checked before anything is sent (RTS-X sends axis by axis and can stop halfway);
  - a preset's axis_microsteps is the factor RTS-X sends to the controller, so we store log2 of it
    (RTS-X stores the factor as its combo index, so its display can disagree with the controller).
"""
import json
import os

from comm.controllers.rts.settings import Num

from .editor import CURRENT_MAX_A, log2_index

HERE = os.path.dirname(os.path.abspath(__file__))

# (group, button label, file) in RTS-X's order.
BUTTONS = [
    ("Apprentice Series", "Apprentice", "apprentice.json"),
    ("ELITE Gen1 Series", 'Woodworker X35 32"x32"', "elite_woodworker_X35.json"),
    ("ELITE Gen1 Series", 'Woodworker X50 32"x32"', "elite_woodworker_X50.json"),
    ("ELITE Gen1 Series", 'Journeyman 48"x32"', "elite_journeyman.json"),
    ("ELITE Gen1 Series", 'Foreman 48"x48"', "elite_foreman.json"),
    ("ELITE Gen2 Series", 'Woodworker 33"x33"', "elite_woodworker_gen2.json"),
    ("ELITE Gen2 Series", 'Journeyman 49"x33"', "elite_journeyman_gen2.json"),
    ("ELITE Gen2 Series", 'Foreman 49"x49"', "elite_foreman_gen2.json"),
    ("Rotary", "Revolution Elite", "elite_rotary.json"),
]

AXIS_INDEX = {"X": 0, "Y": 1, "Z": 2, "A": 3}

# preset key -> (0x82 number or None for Pi-side, store key, type). Order = RTS-X's.
FIELDS = [
    ("axis_reversed", Num.AXIS_REVERSED, "axis_reversed", "bool"),
    ("axis_microsteps", Num.MICROSTEPS, "axis_microsteps", "microsteps"),
    ("axis_resolution", Num.RESOLUTION, "axis_resolution", "float"),
    ("axis_velocity", Num.MAX_VELOCITY, "axis_velocity", "float"),
    ("axis_acceleration", Num.ACCELERATION, "axis_acceleration", "float"),
    ("axis_min_travel", Num.MIN_TRAVEL, "axis_min_travel", "float"),
    ("axis_max_travel", Num.MAX_TRAVEL, "axis_max_travel", "float"),
    ("axis_home_coarse", None, "axis_home_coarse", "float"),
    ("axis_home_fine", None, "axis_home_fine", "float"),
    ("axis_home_position", Num.HOME_POSITION, "axis_home_position", "float"),
]
OPTIONAL = [
    ("stall_threshold_coarse", None, "stall_threshold_coarse", "int"),
    ("stall_threshold_fine", None, "stall_threshold_fine", "int"),
    ("hold_current", Num.HOLD_CURRENT, "hold_current", "amps"),
    ("run_current", Num.RUN_CURRENT, "run_current", "amps"),
]
JOG_KEYS = ["slow_jog", "med_jog", "fast_jog", "ultra_jog"]


def rts1_dir():
    env = os.environ.get("GDECK_RTS1_DIR")
    if env:
        return env
    # installed: /home/rtcnc/rtcnc/gdeck/ui/settings/presets.py -> /home/rtcnc/rtcnc/RTS1
    return os.path.normpath(os.path.join(HERE, "..", "..", "..", "RTS1"))


def presets_dir():
    return os.path.join(rts1_dir(), "_internal", "defaults", "onefinity")


class Preset:
    def __init__(self, group, label, path):
        self.group, self.label, self.path = group, label, path

    @property
    def available(self):
        return os.path.isfile(self.path)

    def load(self):
        with open(self.path) as f:
            return json.load(f)

    def plan(self):
        """-> steps, in RTS-X's order: ("send", 0x82 number, axis, value) or
        ("store", key, index or None, value); ("jog", "jog_speeds", None, {index: speed}).
        Raises ValueError (with RTS-X's message) if the file is incomplete."""
        try:
            data = self.load()
        except (OSError, ValueError) as e:
            raise ValueError("Can't read %s: %s" % (os.path.basename(self.path), e))
        motors = data.get("motor_settings")
        if not isinstance(motors, list):
            raise ValueError("Invalid motor settings entry in defaults.")
        out = []
        for m in motors:
            axis = AXIS_INDEX.get(m.get("axis")) if isinstance(m, dict) else None
            if axis is None:
                raise ValueError("Bad axis name in defaults file.")
            if axis == 3:
                if "rotary_enable" not in m:
                    raise ValueError("Missing rotary enable parameter in defaults")
                out.append(("send", Num.ROTARY_ENABLE, 0, 1 if m["rotary_enable"] else 0))
                out.append(("store", "rotary_enable", None, bool(m["rotary_enable"])))
            for name, number, key, kind in FIELDS + OPTIONAL:
                if name not in m:
                    if (name, number, key, kind) in OPTIONAL:
                        continue
                    raise ValueError("Missing %s parameter in defaults" % name)
                try:
                    wire, stored = _convert(kind, m[name])
                except (TypeError, ValueError):
                    raise ValueError("Bad %s value in defaults: %r" % (name, m[name]))
                if number is not None:
                    out.append(("send", number, axis, wire))
                out.append(("store", key, axis, stored))
        jog = data.get("jog_settings")
        if isinstance(jog, dict):
            speeds = {i: float(jog[k]) for i, k in enumerate(JOG_KEYS) if k in jog}
            if speeds:
                out.append(("jog", "jog_speeds", None, speeds))
        return out


def _convert(kind, v):
    """-> (value sent to the controller, value stored)."""
    if kind == "bool":
        return (1 if v else 0), bool(v)
    if kind == "float":
        return float(v), float(v)
    if kind == "int":
        return int(v), int(v)
    if kind == "microsteps":
        return int(v), log2_index(int(v))
    if kind == "amps":
        raw = max(0, min(255, int(round(float(v) / CURRENT_MAX_A * 255))))
        return raw, raw
    raise ValueError(kind)


def available_presets(show_rotary=True):
    d = presets_dir()
    out = []
    for group, label, fn in BUTTONS:
        if group == "Rotary" and not show_rotary:
            continue
        out.append(Preset(group, label, os.path.join(d, fn)))
    return out
