"""gDeck's settings file: ~/.config/gdeck/settings.json. gDeck reads no other program's settings;
an installer may write this file once before gDeck's first start (machine_set_up then true).

Units as stored (always, whatever the display units): lengths mm, speeds mm/min, acceleration
mm/min^2, rotary (A) values in degrees. axis_microsteps is an index (0 = full .. 6 = 1/64), driver
currents are raw 0..255 (= 0..5 A), input_inverted is a bitmask.
"""
import copy
import json
import os

from comm.controllers import CONTROLLERS, DEFAULT as DEFAULT_CONTROLLER

AXES = "XYZA"

# key -> (kind, default). Kinds: bool int float str dict, or a list of them ("floats" = list of float).
SCHEMA = {
    # General > Preferences
    "origin_prompt": ("bool", True),
    "wcs_zero_prompt": ("bool", True),
    "delete_prompt": ("bool", True),
    "start_prompt": ("bool", True),               # "Start job?" popup on the Run screen (ours, 2026-12-01)
    "imperial_units": ("bool", False),            # default power-up units
    "final_pass_enabled": ("bool", True),         # Run screen "Deeper final pass" button (ours, 2026-12-01)
    "rapids_enabled": ("bool", True),             # Files "Restore rapid moves" box (ours, 2026-12-13)
    "jog_path_return": ("bool", True),            # Go to start goes back along the jog path (ui/jogpath.py)
    # Bed holes (ui/bedholes.py, owner 2026-12-17): hole file ~/.config/gdeck/holes.json
    "bedholes_show": ("bool", True),              # draw them in the Run screen's preview
    "bedholes_screwed": ("json", []),             # ids of holes with a screw in (comm/gcode/bedholes.hole_id)
    "bedholes_z0": ("str", "stock"),              # Z0 is on the 'stock' top or on the 'bed'
    "bedholes_stock_thickness": ("float", 0.0),   # mm, used when Z0 is on the bed
    "bedholes_job_units": ("str", ""),            # Drill / bore card: 'mm' / 'in' last picked ('' = screen's)
    # Stock (ui/stock.py, owner 2026-12-26)
    "stock_show": ("bool", True),                 # draw it in the Run screen's preview
    "stock_entries": ("json", []),                # typed in: [[file path, size mm, zero on it mm], ...]
    "stock_units": ("str", ""),                   # Stock card: 'mm' / 'in' last picked ('' = screen's)
    "saved_zeros": ("json", []),                  # ui/saved_zeros.py: [{"name", "pos": {"X" / "Y": machine mm}}]
    # General > Probe
    "probe_speed": ("float", 1000.0),             # pushed to the controller on connect
    "probe_coarse": ("float", 1000.0),
    "probe_fine": ("float", 100.0),
    "probe_dimensions": ("floats", [54.0, 54.0, 15.0]),
    "probe_rotary_coarse": ("float", 1000.0),
    "probe_rotary_fine": ("float", 100.0),
    "probe_rotary_offsets": ("floats", [125.0, 55.0, 35.0]),
    # General > Jogging
    "jog_speeds": ("floats", [500.0, 2000.0, 5000.0, 10000.0]),
    "jog_dist_metric": ("floats", [0.1, 1.0, 10.0, 100.0]),       # mm
    "jog_dist_imperial": ("floats", [0.005, 0.05, 0.5, 5.0]),     # inches
    # I/O
    "input_inverted": ("int", 0),
    "output_labels": ("strs", ["OUT0", "OUT1", "OUT2", "OUT3"]),
    # Tool
    "toolchange_mode": ("int", 0),                # comm.state.ToolChangeMode
    "toolset_enable": ("bool", False),
    "toolset_location": ("floats", [0.0, 0.0, 0.0]),
    "toolset_coarse": ("float", 500.0),
    "toolset_fine": ("float", 100.0),
    "manual_toolchange_location": ("floats", [0.0, 0.0, 0.0]),
    "rapidchange_atc_parameters1": ("dict", {}),
    "rapidchange_atc_parameters2": ("dict", {}),
    "rapidchange_atc_parameters3": ("dict", {}),
    "rapidchange_atc_parameters4": ("dict", {}),
    # Spindle
    "spindle_mode": ("int", 255),                 # comm.state.SpindleMode
    "spindle_delay": ("int", 0),
    "spindle_max_rpm": ("int", 24000),            # grblHAL $30: RPM at the VFD's maximum frequency
    "pwm_frequency": ("int", 1000),
    "pwm_max": ("int", 1000),
    # Motor drivers
    "rotary_enable": ("bool", False),
    "axis_reversed": ("bools", [False, False, False, False]),
    "axis_microsteps": ("ints", [0, 0, 0, 0]),
    "axis_resolution": ("floats", [125.0, 125.0, 125.0, 38.889]),
    "axis_velocity": ("floats", [5000.0, 5000.0, 5000.0, 21600.0]),
    "axis_acceleration": ("floats", [750000.0, 750000.0, 750000.0, 750000.0]),
    "axis_min_travel": ("floats", [0.0, 0.0, 0.0, -720.0]),
    "axis_max_travel": ("floats", [100.0, 100.0, -100.0, 720.0]),
    "axis_home_coarse": ("floats", [-2000.0, -2000.0, 2000.0, -2000.0]),
    "axis_home_fine": ("floats", [-200.0, -200.0, 200.0, -200.0]),
    "axis_home_position": ("floats", [0.0, 0.0, 0.0, 0.0]),
    "hold_current": ("ints", [0, 0, 0, 0]),
    "run_current": ("ints", [0, 0, 0, 0]),
    "stall_threshold_coarse": ("ints", [150, 150, 150, 150]),
    "stall_threshold_fine": ("ints", [100, 100, 100, 100]),
    # Macros: 12 x [name, G-code file path or None]. Never imported by an installer (owner's choice,
    # 2026-11-23).
    "macros": ("json", [["Macro%d" % (i + 1), None] for i in range(12)]),
    # ---- more gDeck settings ----
    "program_end_popup": ("bool", True),          # show "Program complete" when a job ends
    "delete_after_run": ("bool", False),          # Run screen checkbox, remembered
    "rapids_last": ("bool", False),               # Files "Restore rapid moves" box, last choice
    "trash_days": ("int", 7),                     # empty the trash after this many days (0 = never)
    "file_share": ("bool", False),                # job files as a network drive (ui/web/dav.py)
    "output_startup": ("bools", [False, False, False, False]),   # outputs to switch on at start-up
    "jog_mode": ("str", "step"),                  # last movement method: 'step' | 'joystick'
    "jog_speed_level": ("int", 1),                # last joystick top speed (0..2)
    "jog_distance_index": ("int", 1),             # last step size (0..3)
    "probe_mode": ("str", "XYZ"),                 # last probe choices
    "probe_source": ("str", "block"),
    "probe_corner": ("str", "FL"),
    "probe_hole_diameter": ("float", 0.0),        # mm, Hole center: approximate hole diameter
    "probe_rod_diameter": ("float", 0.0),         # mm, Rod center: approximate rod diameter
    "probe_center_by_hand": ("bool", False),      # Hole / Rod center: mark points by hand (no probe)
    "probe_reverse_spin": ("bool", False),        # ours: bit spins in reverse during X/Y searches
    "probe_reverse_rpm": ("int", 6000),           # rpm for that
    "stock_rotation_enabled": ("bool", True),     # Probe > Stock rotation offered (Setup > General > Probe)
    "stock_rotation": ("json", {}),               # ui/stock_rotation.py: the measured rotation, {} = none
    "angle_edge": ("str", "front"),               # last edge measured for the stock rotation
    "spindle_reference": ("float", 0.0),          # mm, spindle nose to tool setter (minus the setter reading)
    "tool_offset": ("float", 0.0),                # mm, last tool length offset the controller had
    "current_tool": ("int", 0),
    "current_tool_unknown": ("bool", False),      # a tool not in the list is in (current_tool is 0)
    "current_unknown_dia": ("float", 0.0),        # mm, its diameter if the owner entered one (0 = not given)
    "current_unknown_unit": ("str", ""),          # "in" / "mm" it was entered in
    "tools": ("json", []),                        # [{"number", "diameter", "name"}] (mm, 0 = not set)
    # tool tracking (ui/tooling.py): any combination, all off = nothing tracked
    "tool_track_number": ("bool", True),
    "tool_track_name": ("bool", True),
    "tool_track_diameter": ("bool", True),
    "tool_probe_diameter": ("bool", True),        # X/Y probing uses the loaded tool's diameter
    # Setup > Debug: never kept across restarts (NOT_PERSISTED), so a real cut can't run with the
    # spindle left off by mistake
    "debug_no_spindle": ("bool", False),          # leave M3 / M4 out of programs
    "debug_no_coolant": ("bool", False),          # leave M8 / M9 out of programs
    "debug_trace": ("bool", False),               # log controller traffic to launcher.log
    "files_sort": ("str", "name"),                # Files screen: 'name' | 'date'
    "spindle_rpm": ("int", 12000),                # Tools screen manual spindle speed
    "pad_config": ("json", {}),                    # ui/gamepad.py overrides of its DEFAULTS
    # G-code added to every job (comm.gcode.preprocess): {"start" | "tool_before" | "tool_after" |
    # "end": [lines]}, like Buildbotics' program start / tool change / program end boxes
    "job_gcode": ("json", {}),
    "home_xy_together": ("bool", True),           # re-homing: X and Y move together near home first
    "load_pause": ("bool", False),                # pause the job when spindle load stays high
    "load_pause_pct": ("int", 90),                # ... at or above this % (spindle load)
    "load_retract": ("bool", True),               # ... and raise the bit while paused
    "park_before_power_off": ("bool", False),     # Exit popup checkbox, remembered: park near home first
    "parked_axes": ("str", ""),                   # axes parked near home at the last Exit (quick homing)
    "auto_home_after_park": ("bool", False),      # power-on after a park: home (slow pass) after a countdown
    "mdi_history": ("json", []),                  # MDI lines sent, newest first (ui/mdi.py)
    "mdi_keyboard": ("str", "gcode"),             # MDI typing: 'gcode' keypad | 'full' keyboard
    "auto_power_off": ("bool", True),             # shut down after a while unused (ui/idle.py)
    "auto_power_off_min": ("int", 30),            # ... this many minutes
    "update_channel": ("str", "stable"),          # Setup > Updates: 'stable' | 'development'
    "show_launcher": ("bool", True),              # launcher at power-on (ui/startup.py; read by it)
    # Which controller package gDeck talks to on the next connect (comm.controllers.CONTROLLERS).
    "controller_firmware": ("str", DEFAULT_CONTROLLER),
    # The machine settings (motors, travel, spindle, ...) are this machine's: set by an installer's
    # import, a preset, or confirmed in Setup. Until then nothing is pushed and motion stays off,
    # because built-in defaults are not any real machine's settings.
    "machine_set_up": ("bool", False),
    # Setup > Parameters (comm/params.py): {key: value} for the ones changed from their default
    "params": ("json", {}),
}

# RapidChange ATC parameter defaults.
# Debug switches: off again every time gDeck starts (not read back from settings.json).
NOT_PERSISTED = {"debug_no_spindle", "debug_no_coolant", "debug_trace"}

ATC_DEFAULTS = {
    "coordinates": [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0], [0.0, 0.0]],
    "reference_height": 0.0, "engage_height": 0.0, "load_height": 0.0, "unload_height": 0.0,
    "feed_rate": 1000.0, "load_rpm": 1800, "unload_rpm": 2100, "sensor_input": 0, "third_strike": False,
}

_SCALAR = {"bool": bool, "int": int, "float": float, "str": str}
_LIST = {"bools": bool, "ints": int, "floats": float, "strs": str}


def default_dir():
    return os.path.join(os.path.expanduser("~"), ".config", "gdeck")


def coerce(key, value):
    """Value -> the schema's type for `key`. Raises ValueError/TypeError if it doesn't fit."""
    kind, default = SCHEMA[key]
    if kind in _SCALAR:
        if kind == "bool" and isinstance(value, str):
            if value.lower() not in ("true", "false", "1", "0"):
                raise ValueError("%s: not a bool: %r" % (key, value))
            return value.lower() in ("true", "1")
        if kind == "int" and isinstance(value, str):
            return int(float(value))
        return _SCALAR[kind](value)
    if kind in _LIST:
        if isinstance(value, str) or not hasattr(value, "__iter__"):
            raise TypeError("%s: expected a list, got %r" % (key, value))
        vals = list(value)
        if len(vals) != len(default):
            raise ValueError("%s: expected %d values, got %d" % (key, len(default), len(vals)))
        conv = _LIST[kind]
        out = []
        for v in vals:
            if conv is bool and isinstance(v, str):
                out.append(v.lower() in ("true", "1"))
            elif conv is int and isinstance(v, str):
                out.append(int(float(v)))
            else:
                out.append(conv(v))
        return out
    if kind == "json":
        json.dumps(value)                          # must be plain JSON data
        if not isinstance(value, type(default)):
            raise TypeError("%s: expected %s" % (key, type(default).__name__))
        return copy.deepcopy(value)
    if kind == "dict":
        if not isinstance(value, dict):
            raise TypeError("%s: expected a dict" % key)
        return dict(value)
    raise ValueError(kind)


class Store:
    """All settings in memory + the JSON file. Writes the file on every change (atomic rename)."""

    def __init__(self, directory=None):
        self.dir = directory or default_dir()
        self.path = os.path.join(self.dir, "settings.json")
        self.values = {k: copy.deepcopy(d) for k, (_kind, d) in SCHEMA.items()}
        self.problems = []                  # what couldn't be read (shown once, logged)
        self._listeners = []
        self.frozen = False                 # True once an update has settings.json (host/update/)
        if os.path.exists(self.path):
            self._load()
        else:
            self.save()

    # ------------------------------------------------------------ access

    def get(self, key):
        return copy.deepcopy(self.values[key])

    def set(self, key, value, save=True):
        value = coerce(key, value)
        if self.values[key] == value:
            return False
        self.values[key] = value
        if save:
            self.save()
        for fn in list(self._listeners):
            fn(key, value)
        return True

    def set_item(self, key, index, value):
        vals = self.get(key)
        vals[index] = value
        return self.set(key, vals)

    def listen(self, fn):
        """fn(key, value) after every change."""
        self._listeners.append(fn)

    def atc(self, n):
        """RapidChange ATC n (1..4) parameters with defaults filled in."""
        p = copy.deepcopy(ATC_DEFAULTS)
        p.update(self.values["rapidchange_atc_parameters%d" % n])
        return p

    def set_atc(self, n, params):
        return self.set("rapidchange_atc_parameters%d" % n, params)

    # ------------------------------------------------------------ persistence

    def _load(self):
        try:
            with open(self.path) as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            self.problems.append("could not read %s: %s (using defaults)" % (self.path, e))
            return
        # Files from before 2026-12-03 mark an import with _imported_from instead.
        if data.pop("_imported_from", None) and "machine_set_up" not in data:
            data["machine_set_up"] = True
        data.pop("_imported_mtime", None)
        if data.get("controller_firmware", DEFAULT_CONTROLLER) not in CONTROLLERS:
            data["controller_firmware"] = DEFAULT_CONTROLLER      # a controller gDeck no longer has
        for k, v in data.items():
            if k not in SCHEMA or k in NOT_PERSISTED:
                continue
            try:
                self.values[k] = coerce(k, v)
            except (TypeError, ValueError) as e:
                self.problems.append(str(e))

    def save(self):
        if self.frozen:
            return
        os.makedirs(self.dir, exist_ok=True)
        data = dict(self.values)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, self.path)
