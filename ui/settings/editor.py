"""What each control on the Settings screen does, without GTK (so it is unit-tested).

Checks a value, converts its units and sends it. Values come in display units (the
controller's G20/G21, like RTS-X) and are stored in mm.

Two kinds of settings:
  - Pi-side (prompts, probe sizes, jog speeds, tool setter position, homing speeds, stall thresholds,
    ATC): only in our settings file. RTS-X uses its own copy; the two UIs don't share these.
  - Controller-held (motor, spindle, inputs, tool change mode, tool setter enable, rotary): sent with
    0x82 on every change, like RTS-X, and read back from the controller's JSON replies. Both UIs talk
    to the same controller, so these are shared. Editing them needs a connected, idle controller.

Each setter returns None on success or a message for the user (error or note).
"""
import math
import os

from comm import params as PARAMS
from comm.controllers.rts import settings as RS
from comm.controllers.rts.settings import Num

MM_PER_IN = 25.4
MICROSTEPS = ["Full", "1/2", "1/4", "1/8", "1/16", "1/32", "1/64"]
CURRENT_MAX_A = 5.0           # raw 255 = 5 A
STALL_MAX = 4095


def fmt_num(v, digits=3):
    return "%.*f" % (digits, v)


class NotSent(Exception):
    pass


class Editor:
    """store: ui.settings.store.Store. machine: comm.controllers.rts.machine.Machine or None (not connected).
    units(): 'mm' or 'in' (controller's G21/G20)."""

    def __init__(self, store, machine=None, units=None):
        self.store = store
        self.machine = machine
        self.units = units or (lambda: "in" if store.get("imperial_units") else "mm")
        self.per_minute = True        # Motor tab "Toggle Time Units": per minute / per second

    # ------------------------------------------------------------ connection

    @property
    def connected(self):
        return self.machine is not None

    @property
    def hardware(self):
        return getattr(self.machine, "hardware", None)

    def stepper_drivers(self):
        """RTS-X shows microstepping, driver currents and stall thresholds only for stepper hardware."""
        return self.hardware == RS.Hardware.STEPPER

    def _send(self, number, axis, value):
        if self.machine is None:
            raise NotSent("Controller not connected: this setting lives in the controller.")
        try:
            self.machine.set_setting(number, axis, value)
        except RuntimeError as e:
            raise NotSent("Not sent: %s." % e)

    def from_controller(self, key, value):
        """A value the controller reported (Machine event "setting"): the controller wins."""
        self.store.set(key, value)

    # ------------------------------------------------------------ units

    def imperial(self):
        return self.units() == "in"

    def len_unit(self):
        return "in" if self.imperial() else "mm"

    def to_mm(self, v):
        return v * MM_PER_IN if self.imperial() else v

    def from_mm(self, v):
        return v / MM_PER_IN if self.imperial() else v

    def fmt_len(self, mm):
        return "%s %s" % (fmt_num(self.from_mm(mm)), self.len_unit())

    def fmt_speed(self, mm_per_min):
        return "%s %s/min" % (fmt_num(self.from_mm(mm_per_min)), self.len_unit())

    # ------------------------------------------------------------ General > Preferences

    def set_flag(self, key, on):
        assert key in ("origin_prompt", "wcs_zero_prompt", "delete_prompt", "start_prompt")
        self.store.set(key, bool(on))

    def set_powerup_imperial(self, on):
        self.store.set("imperial_units", bool(on))

    def set_load_pause_pct(self, value):
        """Setup > Spindle > Load limit (%): pause the job at this spindle load."""
        v = int(round(float(value)))
        if not 10 <= v <= 100:
            return "The load limit must be 10 to 100 %."
        self.store.set("load_pause_pct", v)
        return None

    # ------------------------------------------------------------ Setup > Parameters (comm.params)

    def param_unit(self, key):
        """Display unit of a parameter ('' for a plain count)."""
        u = PARAMS.BY_KEY[key].unit
        if u == "mm":
            return self.len_unit()
        if u == "mm/min":
            return self.len_unit() + "/min"
        return "" if u == "x" else u

    def _param_shown(self, key, v):
        """Stored value -> display units (mm -> in when the machine is in inches)."""
        return self.from_mm(v) if PARAMS.BY_KEY[key].unit in ("mm", "mm/min") else v

    def _param_num(self, key, v):
        p = PARAMS.BY_KEY[key]
        if p.integer:
            return "%d" % v
        digits = 4 if p.unit in ("mm", "mm/min") and self.imperial() else 3
        return ("%.*f" % (digits, self._param_shown(key, v))).rstrip("0").rstrip(".") or "0"

    def param_value(self, key):
        return PARAMS.value(key, self.store)

    def param_text(self, key, v=None):
        """'2 mm', '0.0787 in', '30 s', '20'."""
        v = self.param_value(key) if v is None else v
        return ("%s %s" % (self._param_num(key, v), self.param_unit(key))).strip()

    def param_initial(self, key):
        return self._param_num(key, self.param_value(key))

    def param_default_text(self, key):
        return self.param_text(key, PARAMS.BY_KEY[key].default)

    def param_changed(self, key):
        return key in PARAMS.overrides(self.store)

    def set_param(self, key, value):
        """value in display units. Returns None or why it isn't allowed (nothing saved then)."""
        p = PARAMS.BY_KEY[key]
        v = float(value)
        if p.unit in ("mm", "mm/min"):
            v = self.to_mm(v)
        if p.integer:
            v = int(round(v))
        why = PARAMS.check(key, v, PARAMS.values(self.store))
        if why:
            lo, hi = self.param_text(key, p.lo), self.param_text(key, p.hi)
            return why if "less than" in why else "%s must be %s to %s." % (p.label, lo, hi)
        self.store.set(PARAMS.STORE_KEY, PARAMS.with_value(self.store.get(PARAMS.STORE_KEY), key, v))
        return None

    def reset_params(self, group=None):
        """Back to the defaults: one group, or all of them (group None)."""
        over = dict(self.store.get(PARAMS.STORE_KEY) or {})
        for p in PARAMS.PARAMS:
            if group is None or p.group == group:
                over.pop(p.key, None)
        self.store.set(PARAMS.STORE_KEY, over)

    # ------------------------------------------------------------ G-code added to every job

    def job_gcode(self, key):
        """Lines of one job G-code block (comm.gcode.preprocess.JOB_KEYS); a linked file is
        read now ([] if it can't be)."""
        from comm.gcode.preprocess import JOB_DEFAULTS
        from ..gcode_edit import linked_file, read_gcode_file
        value = {**JOB_DEFAULTS, **(self.store.get("job_gcode") or {})}.get(key)
        path = linked_file(value)
        if path is None:
            return list(value or [])
        return read_gcode_file(path)[0] or []

    def job_gcode_file(self, key):
        """The file a block always reads (None: typed / copied lines)."""
        from ..gcode_edit import linked_file
        return linked_file((self.store.get("job_gcode") or {}).get(key))

    def check_job_gcode(self, key, lines):
        """None, or why these lines can't be job G-code (the selected controller's G-code
        layer)."""
        from comm.gcode import ModalState, _has_m6
        from comm.gcode.preprocess import ABORT_KEY, JOB_KEYS
        from ui.controller import gcode_layer
        assert key in JOB_KEYS
        layer = gcode_layer(self.store, self.machine)
        if key == ABORT_KEY:               # runs as lines of its own, not inside a program
            prog = layer.translate_program(list(lines), ModalState())
        else:
            prog = layer.translate_program(
                ["M6"] if key.startswith("tool") else ["G4 P0"], ModalState(), macros={key: lines})
        if prog.errors:
            return "\n".join(e.msg for e in prog.errors[:4])
        flat = [l.upper().replace(" ", "") for l in lines]
        if any(_has_m6(l) for l in flat):
            return "A tool change (M6) can't be part of job G-code."
        import re
        if any(re.search(r"M0*(2|30)(?![\d.])", l.split("(")[0].split(";")[0]) for l in flat):
            return "M2 / M30 would end the job; leave them out of job G-code."
        return None

    def set_job_gcode(self, key, lines):
        """lines: the block's G-code lines (typed, or copied from a file), [] = none. Returns None
        or what's wrong (nothing saved then)."""
        lines = [" ".join(x.split()) for x in (lines or []) if x.strip()]
        why = self.check_job_gcode(key, lines)
        if why:
            return "Not saved:\n" + why
        vals = dict(self.store.get("job_gcode") or {})
        if lines or key == "abort":        # a cleared abort block stays empty (default is M9)
            vals[key] = lines
        else:
            vals.pop(key, None)
        self.store.set("job_gcode", vals)
        return None

    def set_job_gcode_file(self, key, path):
        """Always use this file for the block: it's read again for every job (edits to it count).
        Checked now; returns None or what's wrong."""
        from ..gcode_edit import read_gcode_file
        lines, err = read_gcode_file(path)
        if err:
            return err
        why = self.check_job_gcode(key, lines)
        if why:
            return "Not saved (%s):\n%s" % (os.path.basename(path), why)
        vals = dict(self.store.get("job_gcode") or {})
        vals[key] = {"file": path}
        self.store.set("job_gcode", vals)
        return None

    # ------------------------------------------------------------ General > Probe

    def set_probe_speed(self, fine, rotary, value):
        if value <= 0:
            return "Speed must be positive"
        key = "probe_%s%s" % ("rotary_" if rotary else "", "fine" if fine else "coarse")
        self.store.set(key, self.to_mm(value))

    def spindle_can_reverse(self):
        return self.store.get("spindle_mode") in RS.REVERSIBLE

    def set_probe_reverse_spin(self, on):
        """Ours: spin the bit in reverse while it moves toward the face in X/Y probing."""
        if on and not self.spindle_can_reverse():
            self.store.set("probe_reverse_spin", False)
            return "Needs a VFD spindle (Spindle Mode: Redline or Huanyang)."
        self.store.set("probe_reverse_spin", bool(on))

    def set_probe_reverse_rpm(self, value):
        rpm = int(round(value))
        if rpm < 1000 or rpm > 24000:
            return "Speed must be 1000 to 24000 rpm."
        self.store.set("probe_reverse_rpm", rpm)

    def set_probe_dimension(self, axis, value, rotary=False):
        if value <= 0:
            return "Dimension must be positive"
        self.store.set_item("probe_rotary_offsets" if rotary else "probe_dimensions", axis,
                            self.to_mm(value))

    # ------------------------------------------------------------ General > Jogging

    def set_jog_speed(self, index, value):
        if value <= 0:
            return "Speed must be positive"
        self.store.set_item("jog_speeds", index, self.to_mm(value))

    def set_jog_distance(self, imperial_list, index, value):
        """Metric list in mm, imperial list in inches, whatever the display units (as RTS-X)."""
        self.store.set_item("jog_dist_imperial" if imperial_list else "jog_dist_metric", index,
                            abs(float(value)))

    # ------------------------------------------------------------ I/O

    def set_input_inverted(self, n, on):
        mask = self.store.get("input_inverted")
        mask = mask | (1 << n) if on else mask & ~(1 << n)
        try:
            self._send(Num.INPUT_INVERTED, 0, int(mask))
        except NotSent as e:
            return str(e)
        self.store.set("input_inverted", mask)

    def set_output_label(self, n, text):
        text = text.strip()
        if not text:
            return "Name can't be empty"
        self.store.set_item("output_labels", n, text)

    # ------------------------------------------------------------ Tool

    def set_toolchange_mode(self, mode):
        mode = RS.ToolChangeMode(mode)
        if mode == RS.ToolChangeMode.RAPID_CHANGE and not self.store.get("toolset_enable"):
            return "Error: Tool setter must be configured and enabled to use this feature."
        try:
            self._send(Num.TOOLCHANGE_MODE, 0, int(mode))
        except NotSent as e:
            return str(e)
        self.store.set("toolchange_mode", int(mode))

    def set_toolset_enable(self, on):
        try:
            self._send(Num.TOOLSET_ENABLE, 0, 1 if on else 0)
        except NotSent as e:
            return str(e)
        self.store.set("toolset_enable", bool(on))
        if not on and self.store.get("toolchange_mode") == RS.ToolChangeMode.RAPID_CHANGE:
            self.set_toolchange_mode(RS.ToolChangeMode.DISABLED)
            return "RapidChange ATC not available without a tool setter. Tool change mode will be disabled."

    def set_toolset_location(self, axis, value):
        self.store.set_item("toolset_location", axis, self.to_mm(value))

    def set_toolset_speed(self, fine, value):
        if value <= 0:
            return "Speed must be positive"
        self.store.set("toolset_fine" if fine else "toolset_coarse", self.to_mm(value))

    def set_manual_location(self, axis, value):
        self.store.set_item("manual_toolchange_location", axis, self.to_mm(value))

    # Manual tool changes (ours, Pi-side; rules in ui/tooling.py)

    TRACK_KEYS = {"number": "tool_track_number", "name": "tool_track_name",
                  "diameter": "tool_track_diameter"}

    def set_track(self, what, on):
        """Track tool number / name / diameter (any combination; ui/tooling.py)."""
        self.store.set(self.TRACK_KEYS[what], bool(on))

    def set_probe_with_diameter(self, on):
        self.store.set("tool_probe_diameter", bool(on))

    def set_atc_value(self, atc, key, value):
        """Easy ATC (RapidChange) parameter: heights in length units, feed per min, RPM/input as is."""
        p = self.store.atc(atc)
        if key in ("reference_height", "engage_height", "load_height", "unload_height", "feed_rate"):
            p[key] = self.to_mm(value)
        elif key in ("load_rpm", "unload_rpm", "sensor_input"):
            p[key] = int(value)
        elif key == "third_strike":
            p[key] = bool(value)
        else:
            raise KeyError(key)
        self.store.set_atc(atc, p)

    def set_atc_slot(self, atc, slot, axis, value):
        p = self.store.atc(atc)
        coords = [list(c) for c in p["coordinates"]]
        coords[slot][axis] = self.to_mm(value)
        p["coordinates"] = coords
        self.store.set_atc(atc, p)

    # ------------------------------------------------------------ Spindle

    def set_spindle_mode(self, mode):
        mode = RS.SpindleMode(mode)
        try:
            self._send(Num.SPINDLE_MODE, 0, int(mode))
        except NotSent as e:
            return str(e)
        self.store.set("spindle_mode", int(mode))

    def set_spindle_delay(self, value):
        if value < 0:
            return "Delay must be a positive number."
        if value > 255:
            return "Maximum delay is 255 seconds."
        return self._send_and_store(Num.SPINDLE_DELAY, 0, int(value), "spindle_delay")

    def set_pwm_frequency(self, value):
        if value < 0:
            return "Frequency must be a positive number."
        if value > 10000:
            return "Maximum frequency is 10kHz."
        return self._send_and_store(Num.PWM_FREQUENCY, 0, int(value), "pwm_frequency")

    def set_pwm_max(self, value):
        if value < 0:
            return "Max must be a positive number."
        if value > 65535:
            return "Maximum value is 65535"
        return self._send_and_store(Num.PWM_MAX, 0, int(value), "pwm_max")

    def _send_and_store(self, number, axis, value, key, index=None):
        try:
            self._send(number, axis, value)
        except NotSent as e:
            return str(e)
        if index is None:
            self.store.set(key, value)
        else:
            self.store.set_item(key, index, value)

    # ------------------------------------------------------------ Motor drivers (axis 0..3)

    def axis_unit(self, axis):
        return "deg" if axis == 3 else self.len_unit()

    def _axis_to_mm(self, axis, v):
        return v if axis == 3 else self.to_mm(v)

    def _axis_from_mm(self, axis, v):
        return v if axis == 3 else self.from_mm(v)

    def fmt_axis_len(self, axis, mm):
        return "%s %s" % (fmt_num(self._axis_from_mm(axis, mm)), self.axis_unit(axis))

    def fmt_resolution(self, axis):
        v = self.store.get("axis_resolution")[axis]
        if axis == 3:
            return "%s steps/deg" % fmt_num(v)
        return "%s steps/%s" % (fmt_num(v * MM_PER_IN if self.imperial() else v), self.len_unit())

    def fmt_velocity(self, axis, mm_per_min=None):
        v = self.store.get("axis_velocity")[axis] if mm_per_min is None else mm_per_min
        v = self._axis_from_mm(axis, v)
        if self.per_minute:
            return "%s %s/min" % (fmt_num(v), self.axis_unit(axis))
        return "%s %s/s" % (fmt_num(v / 60.0), self.axis_unit(axis))

    def fmt_accel(self, axis):
        v = self._axis_from_mm(axis, self.store.get("axis_acceleration")[axis])
        if self.per_minute:
            return "%s %s/min²" % (fmt_num(v), self.axis_unit(axis))
        return "%s %s/s²" % (fmt_num(v / 3600.0), self.axis_unit(axis))

    def fmt_current(self, raw):
        return "%.2f A" % (raw * CURRENT_MAX_A / 255.0)

    def _rate_in(self, axis, value, per=60.0):
        """Display velocity (or acceleration with per=3600) -> stored per-minute value."""
        v = value if self.per_minute else value * per
        return self._axis_to_mm(axis, v)

    def set_reversed(self, axis, on):
        try:
            self._send(Num.AXIS_REVERSED, axis, 1 if on else 0)
        except NotSent as e:
            return str(e)
        self.store.set_item("axis_reversed", axis, bool(on))

    def set_microsteps(self, axis, index):
        if not 0 <= index < len(MICROSTEPS):
            return "Invalid microstepping"
        try:
            self._send(Num.MICROSTEPS, axis, 2 ** index)
        except NotSent as e:
            return str(e)
        self.store.set_item("axis_microsteps", axis, int(index))

    def set_resolution(self, axis, value):
        if value <= 0:
            return "Resolution must be positive"
        steps_per_mm = value if axis == 3 or not self.imperial() else value / MM_PER_IN
        return self._send_and_store(Num.RESOLUTION, axis, float(steps_per_mm), "axis_resolution", axis)

    def set_max_velocity(self, axis, value):
        if value <= 0:
            return "Velocity must be positive"
        return self._send_and_store(Num.MAX_VELOCITY, axis, float(self._rate_in(axis, value)),
                                    "axis_velocity", axis)

    def set_acceleration(self, axis, value):
        if value <= 0:
            return "Acceleration must be positive"
        return self._send_and_store(Num.ACCELERATION, axis,
                                    float(self._rate_in(axis, value, per=3600.0)),
                                    "axis_acceleration", axis)

    def set_min_travel(self, axis, value):
        return self._send_and_store(Num.MIN_TRAVEL, axis, float(self._axis_to_mm(axis, value)),
                                    "axis_min_travel", axis)

    def set_max_travel(self, axis, value):
        return self._send_and_store(Num.MAX_TRAVEL, axis, float(self._axis_to_mm(axis, value)),
                                    "axis_max_travel", axis)

    def set_home_position(self, axis, value):
        return self._send_and_store(Num.HOME_POSITION, axis, float(self._axis_to_mm(axis, value)),
                                    "axis_home_position", axis)

    def set_home_speed(self, axis, fine, value):
        """Pi-side: the homing sequence uses it; the sign gives the homing direction."""
        self.store.set_item("axis_home_fine" if fine else "axis_home_coarse", axis,
                            self._rate_in(axis, value))

    def set_current(self, axis, run, amps):
        if amps < 0 or amps > CURRENT_MAX_A:
            return "Current must be between 0.02 and 5.0A"
        raw = max(0, min(255, int(round(amps / CURRENT_MAX_A * 255))))
        return self._send_and_store(Num.RUN_CURRENT if run else Num.HOLD_CURRENT, axis, raw,
                                    "run_current" if run else "hold_current", axis)

    def set_stall_threshold(self, axis, coarse, value):
        """Pi-side: sent (0x82 #27) right before each homing phase, not here."""
        if value < 0 or value > STALL_MAX:
            return "Threshold must be between 0 and 4095"
        self.store.set_item("stall_threshold_coarse" if coarse else "stall_threshold_fine", axis,
                            int(value))

    def set_rotary_enabled(self, on):
        return self._send_and_store(Num.ROTARY_ENABLE, 0, 1 if on else 0, "rotary_enable")

    def step_rate(self, axis):
        """(text, danger) for the read-only "Max Step Rate" line (RTS-X calculate_step_rate)."""
        micro = 2 ** self.store.get("axis_microsteps")[axis] if self.stepper_drivers() else 1
        freq = self.store.get("axis_velocity")[axis] / 60.0 * self.store.get("axis_resolution")[axis] * micro
        text = ("%.1f kHz" % (freq / 1000)) if freq > 10000 else ("%.0f Hz" % freq)
        return text, freq > 100000

    # ------------------------------------------------------------ Load Defaults

    def apply_preset(self, preset):
        """Load a machine preset (ui.settings.presets.Preset). Returns a list of messages (empty = ok).
        Validates the whole file first; sends nothing if anything is missing."""
        try:
            plan = preset.plan()
        except ValueError as e:
            return [str(e)]
        if self.machine is None:
            return ["Controller not connected: presets change controller settings."]
        stepper = self.stepper_drivers()
        for step in plan:
            kind = step[0]
            if kind == "send":
                _, number, axis, value = step
                if number in (Num.MICROSTEPS, Num.HOLD_CURRENT, Num.RUN_CURRENT) and not stepper:
                    continue               # stepper-driver settings: only sent to stepper hardware
                try:
                    self._send(number, axis, value)
                except NotSent as e:
                    return [str(e) + " Preset only partly loaded."]
            elif kind == "store":
                _, key, index, value = step
                if index is None:
                    self.store.set(key, value)
                else:
                    self.store.set_item(key, index, value)
            elif kind == "jog":
                speeds = self.store.get("jog_speeds")
                for i, v in step[3].items():
                    speeds[i] = v
                self.store.set("jog_speeds", speeds)
        return []


def log2_index(factor):
    return max(0, int(round(math.log2(factor)))) if factor > 0 else 0
