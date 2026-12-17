"""What the Machine (home) screen shows and does, without GTK (so it is unit-tested).

Design: docs/ui-research.md, "Decisions so far". The screen the custom UI opens on:
  - a "Before you can cut" checklist while the machine isn't ready (connected, E-stop, motors,
    spindle, homed), each with its fix;
  - the position table (work and machine position, homed state, Zero / Go 0 / Home per axis) and
    a row of Zero XY, Zero all, Go to XY 0, Park, Home all;
  - jogging in two modes: Step (arrows, one step of a distance from Setup per tap) and
    Joystick (XY stick and Z / A sliders, speed proportional to deflection, Slow/Medium/Fast cap).

How things are sent (docs/comm-layer.md): zero, go-to and park are G-code through Machine.mdi()
(G10 L20 P0, G90 G0, G53 G0); jogging and homing are Machine calls (jog_by, jog_continuous,
set_jog_speed, homing_routine), which the selected controller carries out its own way. Nothing here
knows which controller or machine it is: what differs (home ends, limits) comes from the controller
package (ui/controller.py).
Positions: machine position is mm, work = machine - active offset, and an axis that isn't homed
shows "?".

The jog settings (Step / Joystick, step size, top speed) are remembered in the store and shared
by every screen that jogs (Machine, Probe, tool change): this one panel is used everywhere.
The jog speed is sent again at the start of every joystick jog, so the speed shown is the speed
used. Nothing jogs, and no jog speed is sent, while a program or routine runs.

Every action returns None on success or a message for the user. Anything that moves the machine
gets an air-cut test with the spindle unplugged before real use.
"""
from dataclasses import dataclass, field

from comm import state as P
from comm.gcode import GcodeError
from comm.state import MANUAL_OK
from .. import controller, features
from ..jogpath import JogPath
from ..stock_rotation import StockRotation

MM_PER_IN = 25.4
def motor_error_rows(errors, rotary=False):
    """Rows for the motor error popup ("X Axis - Error" / "- Ready", one
    reset button per motor): [(name, driver index for Machine.reset_motor, in error)].
    A appears only with a rotary axis, or when it is the one in error."""
    errs = list(errors or ())
    rows = []
    for i, name in enumerate(P.MOTORS):
        err = bool(errs[i]) if i < len(errs) else False
        if name == "A" and not (rotary or err):
            continue
        rows.append((name, i, err))
    return rows


SPEED_NAMES = ("Slow", "Medium", "Fast")   # joystick top speed -> store jog_speeds[0..2]
STEP_SPEED_INDEX = 1                       # step jogs use jog_speeds[1] ("Medium")
MOVING_SYSMODES = (P.SysMode.JOG_DISTANCE, P.SysMode.JOG_SPEED)

JOG_LOCKED_JOB = "Jogging disabled while a program is running"


def _num(v):
    """G-code number: up to 4 decimals, no trailing zeros, never "-0"."""
    t = ("%.4f" % v).rstrip("0").rstrip(".")
    return "0" if t == "-0" else t


@dataclass
class Check:
    ok: bool
    title: str
    fix: str = ""


@dataclass
class AxisRow:
    axis: str
    work: str
    machine: str
    homed: object            # True / False / None (unknown)


@dataclass
class View:
    state: str               # text for the state pill
    tone: str                # 'ready' | 'busy' | 'warn' | 'bad'
    wcs: str
    units: str
    connection: str
    checks: list = field(default_factory=list)
    ready: bool = False
    blink: bool = False      # the state pill blinks (E-stop pressed)
    rows: list = field(default_factory=list)
    can_move: bool = False   # zero / go-to / park / step jog
    move_reason: str = ""
    can_jog: bool = False
    jog_note: str = ""       # e.g. "Not homed: soft limits don't apply."
    jog_locked: str = ""     # overlay text over the jog area ("" = not locked)
    routine: str = ""        # what a running routine is doing (homing ...)
    distances: list = field(default_factory=list)   # labels for the step buttons
    speed_level: int = 1
    speed_names: tuple = SPEED_NAMES


def _clamp(v, lo, hi):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return lo


class MachinePanel:
    """machine(): the current comm Machine or None. store: ui.settings.store.Store."""

    def __init__(self, machine, store):
        self._machine = machine
        self.store = store
        self.speed_level = _clamp(store.get("jog_speed_level"), 0, len(SPEED_NAMES) - 1)
        self.distance_index = _clamp(store.get("jog_distance_index"), 0, 3)
        self.mode = store.get("jog_mode") if store.get("jog_mode") in ("step", "joystick") else "step"
        self._queue = []               # MDI lines still to send (park)
        self._park_done = None         # park_near_home's callback, until its last move ends
        self._stick = (0.0, 0.0, 0.0, 0.0)
        self.rotation = StockRotation(store)   # Probe > Stock rotation, shared by every screen
        self.jog_path = JogPath(store)         # the way back to the work (Run screen's Go to start)

    # ------------------------------------------------------------ state

    @property
    def machine(self):
        return self._machine()

    def units(self):
        m = self.machine
        if m is not None:
            return m.modal.units
        return "in" if self.store.get("imperial_units") else "mm"

    def axes(self):
        return "XYZA" if features.ROTARY and self.store.get("rotary_enable") else "XYZ"

    def homed(self, axis):
        m = self.machine
        if m is None or m.homed is None:
            return None
        return m.homed[P.AXES.index(axis)]

    def all_homed(self):
        return all(self.homed(a) for a in self.axes())

    def _state(self):
        m = self.machine
        return None if m is None else m.status["state"]

    def _idle(self):
        m = self.machine
        return m is not None and not m.busy and self._state() in MANUAL_OK \
            and self._state() is not None

    def jog_locked(self):
        """Overlay text for the jog area, or "" when jogging isn't locked by a job / routine."""
        m = self.machine
        if m is None:
            return ""
        if m.job is not None and m.job.kind == "program":
            return JOG_LOCKED_JOB
        if m.routine is not None:
            return "Jogging disabled while %s runs" % m.routine.NAME.replace("toolchange", "the tool change")
        return ""

    def jogging(self):
        """A jog is moving or step jogs are waiting: state SYSTEM_CTRL with sysmode JOG_DISTANCE /
        JOG_SPEED. The sysmode alone isn't enough: it can stay a jog mode after the controller is
        back to IDLE."""
        m = self.machine
        return m is not None and (
            (m.status.get("state") == P.MachState.SYSTEM_CTRL
             and m.status.get("sysmode") in MOVING_SYSMODES)
            or getattr(m, "steps_pending", 0) > 0)

    # ------------------------------------------------------------ view

    def checks(self):
        m, st = self.machine, self._state()
        connected = m is not None and st is not None
        out = [Check(connected, "Controller connected",
                     "" if connected else "Check the USB cable and that the controller is on.")]
        if not connected:
            return out
        setup_ok = not getattr(m, "setup_pending", False) and not getattr(m, "motion_block", None)
        out.append(Check(setup_ok, "Controller set up",
                         "" if setup_ok else (getattr(m, "motion_block", None)
                                              or "Sending the machine settings to the controller.")))
        out.append(Check(st != P.MachState.ESTOP, "E-stop released",
                         "Twist the E-stop button to release it."))
        out.append(Check(st != P.MachState.MOTOR_ERROR, "Motors OK",
                         "A motor stalled or its driver faulted. Check the axis is free, then tap "
                         "Home all for the motor reset buttons."))
        vfd_power = bool(getattr(m, "outputs", None)) and any(m.outputs)
        out.append(Check(st != P.MachState.SPINDLE_ERROR, "Spindle answering",
                         "Waiting for the VFD: after its power comes on it can take a minute or "
                         "two to answer. Switching it off and on again restarts the wait."
                         if vfd_power else
                         "The VFD isn't answering. Turn it on, or set Spindle mode to None in "
                         "Setup."))
        homed = self.all_homed()
        out.append(Check(homed, "Machine homed",
                         "" if homed else "Home all axes so positions and limits are known."))
        return out

    def view(self):
        m, st = self.machine, self._state()
        checks = self.checks()
        ready = all(c.ok for c in checks)
        units = self.units()
        if m is None:
            state, tone, conn = "Not connected", "bad", "No controller"
        else:
            conn = "USB"
            if st is None:
                state, tone = "Connecting", "warn"
            elif st == P.MachState.ESTOP:
                # Says what's wrong and blinks, instead of a plain "Not ready" (owner, 2026-12-02).
                state, tone = "E-stop", "bad"
            elif m.routine is not None:
                state, tone = m.routine.NAME.capitalize().replace("Toolchange", "Tool change"), "busy"
            elif not ready:
                # Homing the only thing left: say so; tapping the pill offers Home all (owner,
                # 2026-12-02). Anything else (or more than one) stays "Not ready".
                left = [c.title for c in checks if not c.ok]
                state = "Not homed" if left == ["Machine homed"] else "Not ready"
                tone = "warn"
            elif (st in MANUAL_OK or self.jogging()) and not m.busy:
                # A manual jog keeps "Ready": relabelling on every jog step was jarring (owner).
                state, tone = "Ready", "ready"
            else:
                state, tone = st.name.replace("_", " ").capitalize() if hasattr(st, "name") \
                    else str(st), "busy"
            if st in (P.MachState.ESTOP, P.MachState.MOTOR_ERROR, P.MachState.SPINDLE_ERROR):
                tone = "bad"
        v = View(state=state, tone=tone, blink=state == "E-stop", wcs="G%d" % (54 + (m.modal.wcs if m else 0)),
                 units=units, connection=conn, checks=checks, ready=ready,
                 speed_level=self.speed_level)
        v.rows = [self._row(a, units) for a in self.axes()]
        v.can_move, v.move_reason = self._can_move()
        v.can_jog = m is not None and st is not None and (
            st in MANUAL_OK or self.jogging()) and not m.busy
        v.jog_locked = self.jog_locked()
        if m is not None and m.routine is not None:
            v.routine = m.routine.status
        if v.can_jog and not self.all_homed():
            v.jog_note = "Not homed: soft limits don't apply."
        elif not v.can_jog and m is not None and st is not None and not v.jog_locked:
            v.jog_note = "Jogging needs the machine idle."
        queued = getattr(m, "steps_pending", 0) - 1 if m is not None else 0
        if queued > 0 and not v.jog_note:
            v.jog_note = "%d more step%s queued. Stop cancels them." % (queued, "" if queued == 1 else "s")
        v.distances = [self._fmt_dist(d, units) for d in self._distances(units)]
        return v

    def _row(self, axis, units):
        m = self.machine
        homed = self.homed(axis)
        if m is None or self._state() is None:
            return AxisRow(axis, "-", "-", homed)
        i = P.AXES.index(axis)
        f = MM_PER_IN if units == "in" and axis != "A" else 1.0
        digits = 4 if units == "in" and axis != "A" else 3
        mpos = m.status["mpos"][i]
        machine = "%.*f" % (digits, mpos / f)
        if not homed or m.work_offset is None:
            work = "?"
        else:
            # Controller: work Z = machine Z - WCS Z - tool offset (protocol.md, "Zero axis").
            tlo = (getattr(m, "tool_offset", None) or 0.0) if axis == "Z" else 0.0
            work = "%.*f" % (digits, (mpos - m.work_offset[i] - tlo) / f)
        return AxisRow(axis, work, machine, homed)

    def _can_move(self):
        m = self.machine
        if m is None or self._state() is None:
            return False, "Not connected"
        if not self._idle() and not (self.jogging() and not self.machine.busy):
            # (During a manual jog these stay enabled, so the panel doesn't dim on every step; a
            # tap mid-jog is answered by the action itself.)
            return False, "Machine not idle"
        if not self.all_homed():
            return False, "Home first"
        return True, ""

    # ------------------------------------------------------------ zero / go-to / park

    def zero(self, axes):
        """G10 L20 P0 <axes>0: the current position becomes work zero. A new X or Y zero clears
        the stock rotation (ui/stock_rotation.py); Z alone keeps it."""
        ok, why = self._can_move()
        if not ok:
            return why
        err = self._mdi("G10 L20 P0 " + " ".join(a + "0" for a in axes))
        if err is None and ("X" in axes or "Y" in axes):
            self.rotation.clear()
            self.jog_path.anchor(self.machine)     # the bit is at the work: the way back starts here
        return err

    def go_zero(self, axes):
        """G90 G0 to work zero on `axes` (Z alone moves straight to Z0, as asked)."""
        ok, why = self._can_move()
        if not ok:
            return why
        return self._mdi("G90 G0 " + " ".join(a + "0" for a in axes))

    def park(self):
        """G53 G0 to the home end of every axis (the ends homing seeks: the selected controller's
        home_ends()). Z moves first when that lifts it, last when it lowers it, so X and Y never
        travel with the bit lower than it was."""
        ok, why = self._can_move()
        if not ok:
            return why
        self._queue, first = self._xyz_moves(self.home_end_positions(clearance=False))
        return self._mdi(first)

    def _xyz_moves(self, targets):
        """-> (lines after the first, first line) for G53 G0 moves to machine `targets` (mm), Z
        first if that lifts it, else last."""
        f = MM_PER_IN if self.units() == "in" else 1.0
        x, y, z = (_num(t / f) for t in targets)
        xy, zl = "G53 G0 X%s Y%s" % (x, y), "G53 G0 Z%s" % z
        mz = self.machine.status["mpos"][2] if self.machine is not None else 0.0
        lines = [zl, xy] if targets[2] >= mz else [xy, zl]
        return lines[1:], lines[0]

    def home_end_positions(self, clearance=True):
        """Machine position (mm) of each X/Y/Z home end (the ends homing seeks: the selected
        controller's home_ends()), from the travel settings; with clearance, park_clearance() short
        of it."""
        # TODO(hw): assumes homing sets the home end to the travel limit (axis_home_position 0).
        lo, hi = self.store.get("axis_min_travel"), self.store.get("axis_max_travel")
        out = []
        ends = controller.home_ends(self.store)
        for i, a in enumerate("XYZ"):
            toward, clear = ends[a]
            clear = clear if clearance else 0.0
            end = min(lo[i], hi[i]) if toward < 0 else max(lo[i], hi[i])
            out.append(end + (clear if toward < 0 else -clear))
        return out

    def park_targets(self):
        """Machine position (mm) park_clearance() from each X/Y/Z home end."""
        return self.home_end_positions()

    def park_clearance(self):
        """Distance (mm) from the home end that park_near_home stops at: the controller's back-off
        where the slow (fine) pass of the next homing starts."""
        return controller.home_ends(self.store)["X"][1]

    def park_unavailable(self):
        """Why park_near_home can't run now ("Home first", "Not connected", ...), or ""."""
        return self._can_move()[1]

    def park_near_home(self, on_done):
        """Before a shutdown / reboot: G53 G0 to park_targets(), so the next homing (after
        power-on the controller has forgotten where it is) only needs its slow pass, and doesn't
        start pressed against the end. Once parked, "parked_axes" is saved: the next homing of
        those axes (while not homed) goes straight to the slow pass, and falls back to full
        homing if it travels further than expected. Z moves first when that lifts it, last when it lowers it,
        so XY never travels with the bit lower than it was.
        Returns None and calls on_done(ok, message) once the last move ends, or returns why it
        can't (not connected / not idle / not homed). Moves the machine: air-cut test first."""
        ok, why = self._can_move()
        if not ok:
            return why
        self.store.set("parked_axes", "")
        self._queue, first = self._xyz_moves(self.park_targets())
        self._park_done = on_done
        err = self._mdi(first)
        if err:
            self._park_done = None
        return err

    def cancel_park(self):
        """Stop a park_near_home (abort: the controller drops the queued move)."""
        cb, self._park_done, self._queue = self._park_done, None, []
        m = self.machine
        if m is not None:
            m.abort()
        if cb:
            cb(False, "Parking cancelled")

    def spindle_error(self):
        """True while the controller reports SPINDLE_ERROR (the VFD isn't answering)."""
        return self._state() == P.MachState.SPINDLE_ERROR

    def homed_axes(self, axis):
        """Axes a Home of `axis` ("all" or a letter) homes."""
        return self.axes() if axis == "all" else axis

    def home(self, axis="all", keep_work=True, slow_only=False):
        """Start homing (Machine.homing_routine). slow_only (ui/autohome.py): only the
        slow pass of parked axes; anything else fails instead of a fast seek. Moves the machine."""
        m = self.machine
        if m is None or self._state() is None:
            return "Not connected"
        if self.jogging():
            return "Wait for the jog to finish."
        if not self._idle():
            return "Machine not idle"
        # Parked near home before the last power-off: those axes (only while not homed, i.e. the
        # controller was off) start with the slow pass. Used once, whatever the outcome.
        parked = self.store.get("parked_axes") or ""
        quick = "".join(a for a in self.homed_axes(axis) if a in parked and not self.homed(a))
        try:
            if slow_only:
                m.run_routine(m.homing_routine(self.store, axis, rotary=features.ROTARY,
                                               parked=quick, slow_only=True))
            else:
                m.run_routine(m.homing_routine(self.store, axis, rotary=features.ROTARY,
                                               parked=quick))
            self.store.set("parked_axes", "".join(a for a in parked
                                                   if a not in self.homed_axes(axis)))
            # Unless kept: once homing succeeds, clear the active work zero of the homed axes.
            self._clear_work_after_home = None if keep_work else self.homed_axes(axis)
        except RuntimeError as e:
            return str(e)
        return None

    def confirm_text(self, action, axes=""):
        """Text for a confirm popup if the user's preferences ask for one, else None."""
        note = self.rotation.zero_note() if action == "zero" and ("X" in axes or "Y" in axes) else ""
        if action == "zero" and (self.store.get("wcs_zero_prompt") or note):
            # with a stock rotation set, always asked: zeroing X / Y clears it
            return "Set work zero for %s here?" % "/".join(axes) + ("\n" + note if note else "")
        if action == "go_zero" and self.store.get("origin_prompt"):
            return "Move %s to work zero now? Check the bit is clear of clamps." % "/".join(axes)
        if action == "park" and self.store.get("origin_prompt"):
            return "Move every axis to its home end (Z first when that lifts it)?"
        return None

    def clear_work_zero(self, axes):
        """Work position = machine position for `axes` (active offset 0), via G10 L20 at the
        current machine position. Returns error or None."""
        m = self.machine
        if m is None:
            return "Not connected"
        units = self.units()
        words = []
        for a in axes:
            i = P.AXES.index(a)
            f = MM_PER_IN if units == "in" and a != "A" else 1.0
            words.append("%s%.4f" % (a, m.status["mpos"][i] / f))
        return self._mdi("G10 L20 P0 " + " ".join(words))

    def _mdi(self, line):
        if self.jogging():
            self._queue = []
            return "Wait for the jog to finish."
        try:
            self.machine.mdi(line)
        except (GcodeError, RuntimeError) as e:
            self._queue = []
            return str(e)
        return None

    def on_event(self, kind, **info):
        """Forward Machine events here (sends the next line of a park)."""
        if kind == "routine_done" and info.get("name") == "homing":
            axes, self._clear_work_after_home = getattr(self, "_clear_work_after_home", None), None
            # The controller is still in system mode here; clear once it reports IDLE.
            self._pending_clear = axes if (axes and info.get("ok")) else None
        if getattr(self, "_pending_clear", None) and self._idle():
            axes, self._pending_clear = self._pending_clear, None
            self.clear_work_zero(axes)
            if "X" in axes or "Y" in axes:
                self.rotation.clear()          # its zero is gone (no "cleared" notice: expected)
        if kind == "done" and info.get("job") == "mdi" and self._queue:
            err = self._mdi(self._queue.pop(0))
            if err:
                self._end_park(False, err)
        elif kind == "done" and info.get("job") == "mdi":
            self._end_park(True, "Parked")
        elif kind in ("error", "aborted"):
            self._queue = []
            self._end_park(False, info.get("text") or "The move was stopped")

    def _end_park(self, ok, message):
        cb, self._park_done = self._park_done, None
        if cb and ok:
            self.store.set("parked_axes", "XYZ")
        if cb:
            cb(ok, message)

    # ------------------------------------------------------------ jogging

    def _distances(self, units):
        return self.store.get("jog_dist_imperial" if units == "in" else "jog_dist_metric")

    @staticmethod
    def _fmt_dist(d, units):
        return ("%g" % d) + ('"' if units == "in" else "")

    def _speed(self, index):
        """Store jog speed (mm/min) in controller units.
        TODO(hw): that jog speeds follow G20/G21 like the other jog values."""
        mm = self.store.get("jog_speeds")[index]
        return mm / MM_PER_IN if self.units() == "in" else mm

    def _jog_ready(self):
        m = self.machine
        if m is None or self._state() is None:
            return "Not connected"
        locked = self.jog_locked()
        if locked:
            return locked
        if m.busy or not (self._state() in MANUAL_OK or self.jogging()):
            return "Jogging needs the machine idle"
        return None

    def set_mode(self, mode):
        """'step' | 'joystick': remembered, and used by every jog panel."""
        self.stop()
        self.mode = mode
        self.store.set("jog_mode", mode)

    def set_distance(self, index):
        """index into the step distances (remembered)."""
        self.distance_index = index
        self.store.set("jog_distance_index", index)

    def step(self, dx=0, dy=0, dz=0, da=0, follow_rotation=False):
        """An arrow tapped in Step mode (directions -1/0/1; diagonals move both axes).
        follow_rotation: the Machine screen's jog pad, whose "Account for stock rotation"
        checkbox (rotation.jog_follows) can turn X / Y steps with the stock."""
        why = self._jog_ready()
        if why:
            return why
        m = self.machine
        units = self.units()
        d = self._distances(units)[self.distance_index]
        sx, sy = (self.rotation.turn_step(dx * d, dy * d) if follow_rotation else (dx * d, dy * d))
        step = self._clamp_step([sx, sy, dz * d, da * d], units)
        if not any(step):
            return None                   # already at the end of travel: nothing to do, no message
        try:
            m.jog_by(*step, self._speed(STEP_SPEED_INDEX))
        except RuntimeError as e:
            return str(e)
        return None

    def _clamp_step(self, step, units):
        """For each homed axis, shorten the step so the move ends inside
        [min travel, max travel] (machine coordinates). Pending steps count: the base is where the
        last queued step will end. Returns the step (display units)."""
        m = self.machine
        if m.steps_pending == 0 or getattr(self, "_plan", None) is None:
            self._plan = list(m.status["mpos"])               # mm
        lo_t, hi_t = self.store.get("axis_min_travel"), self.store.get("axis_max_travel")
        out = []
        for i, delta in enumerate(step):
            f = MM_PER_IN if units == "in" and i < 3 else 1.0
            mm = delta * f
            if mm and self.homed(P.AXES[i]):
                lo, hi = sorted((lo_t[i], hi_t[i]))
                if hi > lo:
                    mm = min(max(self._plan[i] + mm, lo), hi) - self._plan[i]
                    if abs(mm) < 1e-6:
                        mm = 0.0
            self._plan[i] += mm
            out.append(mm / f)
        return out

    def stop(self):
        """Release of the joystick, and the Stop button: jog velocity zero."""
        self._stick = (0.0, 0.0, 0.0, 0.0)
        m = self.machine
        if m is not None:
            m.jog_stop()

    def set_speed_level(self, level):
        """Joystick top speed (remembered). Takes effect at once, also mid-jog."""
        self.speed_level = level
        self.store.set("jog_speed_level", level)
        m = self.machine
        if any(self._stick) and m is not None and not self._jog_ready():
            m.set_jog_speed(self._speed(level), force=True)

    def stick(self, x=None, y=None, z=None, a=None):
        """Joystick / slider deflection, each -1..1 (None = unchanged). Sends only on change."""
        cur = list(self._stick)
        for i, v in enumerate((x, y, z, a)):
            if v is not None:
                cur[i] = max(-1.0, min(1.0, float(v)))
        if "A" not in self.axes():
            cur[3] = 0.0
        new = tuple(cur)
        if new == self._stick:
            return None
        if not any(new):
            self.stop()
            return None
        why = self._jog_ready()
        if why:
            return why
        m = self.machine
        try:
            if not any(self._stick):
                # A new jog: always send the speed, the controller may have changed it since.
                m.set_jog_speed(self._speed(self.speed_level), force=True)
            m.jog_continuous(*new)
        except RuntimeError as e:
            return str(e)
        self._stick = new
        return None

    def stick_speeds(self):
        """Live mm/min (or in/min) per axis for the readout under the joystick."""
        if not any(self._stick):
            return None
        s = self._speed(self.speed_level)
        return tuple(v * s for v in self._stick)
