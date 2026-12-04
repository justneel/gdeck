"""Settings > Load Defaults: machine presets.

A preset is a JSON file in gDeck's preset folder, ~/.config/gdeck/presets/<folder>/<file>
(GDECK_PRESETS_DIR overrides the folder, for desktop runs). MACHINES lists the buttons; add a machine
by adding rows and putting its files there. Format: {"motor_settings": [{"axis": "X", ...FIELDS},
...], "jog_settings": {...}} (same as the vendor's own files where they come from one; an
installer may copy those in, e.g. the Redline installer copies Onefinity's).

The whole file is checked before anything is sent. axis_microsteps in a file is the microstep
factor; the store keeps log2 of it.
"""
import json
import os

from .editor import CURRENT_MAX_A, log2_index

# (folder, group, button label, file)
MACHINES = [
    ("onefinity", "Onefinity Apprentice Series", "Apprentice", "apprentice.json"),
    ("onefinity", "Onefinity ELITE Gen1 Series", 'Woodworker X35 32"x32"', "elite_woodworker_X35.json"),
    ("onefinity", "Onefinity ELITE Gen1 Series", 'Woodworker X50 32"x32"', "elite_woodworker_X50.json"),
    ("onefinity", "Onefinity ELITE Gen1 Series", 'Journeyman 48"x32"', "elite_journeyman.json"),
    ("onefinity", "Onefinity ELITE Gen1 Series", 'Foreman 48"x48"', "elite_foreman.json"),
    ("onefinity", "Onefinity ELITE Gen2 Series", 'Woodworker 33"x33"', "elite_woodworker_gen2.json"),
    ("onefinity", "Onefinity ELITE Gen2 Series", 'Journeyman 49"x33"', "elite_journeyman_gen2.json"),
    ("onefinity", "Onefinity ELITE Gen2 Series", 'Foreman 49"x49"', "elite_foreman_gen2.json"),
    ("onefinity", "Rotary", "Onefinity Revolution Elite", "elite_rotary.json"),
]

AXIS_INDEX = {"X": 0, "Y": 1, "Z": 2, "A": 3}

# preset key -> (sent to the controller (True) or gDeck-side (False), store key, type)
FIELDS = [
    ("axis_reversed", True, "axis_reversed", "bool"),
    ("axis_microsteps", True, "axis_microsteps", "microsteps"),
    ("axis_resolution", True, "axis_resolution", "float"),
    ("axis_velocity", True, "axis_velocity", "float"),
    ("axis_acceleration", True, "axis_acceleration", "float"),
    ("axis_min_travel", True, "axis_min_travel", "float"),
    ("axis_max_travel", True, "axis_max_travel", "float"),
    ("axis_home_coarse", False, "axis_home_coarse", "float"),
    ("axis_home_fine", False, "axis_home_fine", "float"),
    ("axis_home_position", True, "axis_home_position", "float"),
]
OPTIONAL = [
    ("stall_threshold_coarse", False, "stall_threshold_coarse", "int"),
    ("stall_threshold_fine", False, "stall_threshold_fine", "int"),
    ("hold_current", True, "hold_current", "amps"),
    ("run_current", True, "run_current", "amps"),
]
JOG_KEYS = ["slow_jog", "med_jog", "fast_jog", "ultra_jog"]


def presets_dir():
    return os.environ.get("GDECK_PRESETS_DIR") or \
        os.path.join(os.path.expanduser("~"), ".config", "gdeck", "presets")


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
        """-> steps: ("send", store key, axis or None, value) for the controller,
        ("store", key, index or None, value), ("jog", "jog_speeds", None, {index: speed}); values in
        the store's form. Raises ValueError if the file is incomplete."""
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
                out.append(("send", "rotary_enable", None, bool(m["rotary_enable"])))
                out.append(("store", "rotary_enable", None, bool(m["rotary_enable"])))
            for name, sent, key, kind in FIELDS + OPTIONAL:
                if name not in m:
                    if (name, sent, key, kind) in OPTIONAL:
                        continue
                    raise ValueError("Missing %s parameter in defaults" % name)
                try:
                    stored = _convert(kind, m[name])
                except (TypeError, ValueError):
                    raise ValueError("Bad %s value in defaults: %r" % (name, m[name]))
                if sent:
                    out.append(("send", key, axis, stored))
                out.append(("store", key, axis, stored))
        jog = data.get("jog_settings")
        if isinstance(jog, dict):
            speeds = {i: float(jog[k]) for i, k in enumerate(JOG_KEYS) if k in jog}
            if speeds:
                out.append(("jog", "jog_speeds", None, speeds))
        return out


def _convert(kind, v):
    """File value -> the store's form."""
    if kind == "bool":
        return bool(v)
    if kind == "float":
        return float(v)
    if kind == "int":
        return int(v)
    if kind == "microsteps":
        return log2_index(int(v))
    if kind == "amps":
        return max(0, min(255, int(round(float(v) / CURRENT_MAX_A * 255))))
    raise ValueError(kind)


def available_presets(show_rotary=True):
    d = presets_dir()
    out = []
    for folder, group, label, fn in MACHINES:
        if group == "Rotary" and not show_rotary:
            continue
        out.append(Preset(group, label, os.path.join(d, folder, fn)))
    return out
