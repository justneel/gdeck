"""What the Machine (home) screen shows and does, without GTK (so it is unit-tested).

Design: docs/ui-research.md, "Decisions so far". The screen the custom UI opens on:
  - a "Before you can cut" checklist while the machine isn't ready (connected, E-stop, motors,
    spindle, homed), each with its fix;
  - the position table (work and machine position, homed state, Zero / Go 0 / Home per axis) and
    a row of Zero XY, Zero all, Go to XY 0, Park, Home all;
  - jogging in two modes: Step (arrows, one step of a distance from Setup per tap) and
    Joystick (XY stick and Z / A sliders, speed proportional to deflection, Slow/Medium/Fast cap).

How things are sent (docs/comm-layer.md): zero, go-to and park are G-code through Machine.mdi()
(G10 L20 P0, G90 G0, G53 G0), jogging goes straight to opcodes like RTS-X: 0x20 for steps, 0x24 jog
speed + 0x21 fractions (-1..1) for the joystick (as RTS-X).
Positions follow RTS-X StatusWidget: machine position is mm, work = machine - active offset, and an
axis that isn't homed shows "?".

Homing is NOT done here yet: RTS-X homes with a Pi-side state machine (sensor
check, coarse and fine passes, stall thresholds) that hasn't been ported. Home buttons say so.

Every action returns None on success or a message for the user. Anything that moves the machine
gets an air-cut test with the spindle unplugged before real use.
"""
from dataclasses import dataclass, field

from redline import protocol as P
from redline.gcode import GcodeError

MM_PER_IN = 25.4
SPEED_NAMES = ("Slow", "Medium", "Fast")   # joystick top speed -> store jog_speeds[0..2]
STEP_SPEED_INDEX = 1                       # step jogs use jog_speeds[1] ("Medium")
UNHOMED_SPEED_INDEX = 0                    # before homing every jog is capped at jog_speeds[0]
MOVING_SYSMODES = (P.SysMode.JOG_DISTANCE, P.SysMode.JOG_SPEED)

HOMING_NOT_BUILT = ("Homing isn't built into this UI yet. RTS-X homes with its own routine "
                    "(sensor check, coarse and fine passes), which still has to be ported. "
                    "Home with Stock RTS-X for now; the controller keeps the homed state.")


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
    rows: list = field(default_factory=list)
    can_move: bool = False   # zero / go-to / park / step jog
    move_reason: str = ""
    can_jog: bool = False
    jog_note: str = ""       # e.g. "Not homed: jogging is capped at Slow"
    distances: list = field(default_factory=list)   # labels for the step buttons
    speed_level: int = 1
    speed_names: tuple = SPEED_NAMES


class MachinePanel:
    """machine(): the current redline Machine or None. store: ui.settings.store.Store."""

    def __init__(self, machine, store):
        self._machine = machine
        self.store = store
        self.speed_level = 1           # joystick cap: index into SPEED_NAMES
        self.distance_index = 1        # step size: index into the store's distances
        self.mode = "step"             # 'step' | 'joystick'
        self._queue = []               # MDI lines still to send (park)
        self._stick = (0.0, 0.0, 0.0, 0.0)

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
        return "XYZA" if self.store.get("rotary_enable") else "XYZ"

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
        return m is not None and not m.busy and self._state() == P.MachState.IDLE

    def jogging(self):
        m = self.machine
        return m is not None and m.status.get("sysmode") in MOVING_SYSMODES

    # ------------------------------------------------------------ view

    def checks(self):
        m, st = self.machine, self._state()
        connected = m is not None and st is not None
        out = [Check(connected, "Controller connected",
                     "" if connected else "Check the USB cable and that the controller is on.")]
        if not connected:
            return out
        out.append(Check(st != P.MachState.ESTOP, "E-stop released",
                         "Twist the E-stop button to release it."))
        out.append(Check(st != P.MachState.MOTOR_ERROR, "Motors OK",
                         "A motor reported an error. Check for a jam, then release and reset the "
                         "E-stop."))
        out.append(Check(st != P.MachState.SPINDLE_ERROR, "Spindle answering",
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
            elif not ready:
                state, tone = "Not ready", "warn"
            elif st == P.MachState.IDLE and not m.busy:
                state, tone = ("Jogging", "busy") if self.jogging() else ("Ready", "ready")
            else:
                state, tone = st.name.replace("_", " ").capitalize() if hasattr(st, "name") \
                    else str(st), "busy"
            if st in (P.MachState.ESTOP, P.MachState.MOTOR_ERROR, P.MachState.SPINDLE_ERROR):
                tone = "bad"
        v = View(state=state, tone=tone, wcs="G%d" % (54 + (m.modal.wcs if m else 0)),
                 units=units, connection=conn, checks=checks, ready=ready,
                 speed_level=self.speed_level)
        v.rows = [self._row(a, units) for a in self.axes()]
        v.can_move, v.move_reason = self._can_move()
        v.can_jog = m is not None and st is not None and (
            st == P.MachState.IDLE or self.jogging()) and not m.busy
        if v.can_jog and not self.all_homed():
            v.jog_note = "Not homed: jogging is capped at Slow and soft limits don't apply."
        elif not v.can_jog and m is not None and st is not None:
            v.jog_note = "Jogging needs the machine idle."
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
            work = "%.*f" % (digits, (mpos - m.work_offset[i]) / f)
        return AxisRow(axis, work, machine, homed)

    def _can_move(self):
        m = self.machine
        if m is None or self._state() is None:
            return False, "Not connected"
        if not self._idle():
            return False, "Machine not idle"
        if not self.all_homed():
            return False, "Home first"
        return True, ""

    # ------------------------------------------------------------ zero / go-to / park

    def zero(self, axes):
        """G10 L20 P0 <axes>0: the current position becomes work zero."""
        ok, why = self._can_move()
        if not ok:
            return why
        return self._mdi("G10 L20 P0 " + " ".join(a + "0" for a in axes))

    def go_zero(self, axes):
        """G90 G0 to work zero on `axes` (Z alone moves straight to Z0, as asked)."""
        ok, why = self._can_move()
        if not ok:
            return why
        return self._mdi("G90 G0 " + " ".join(a + "0" for a in axes))

    def park(self):
        """Lift Z to machine top, then XY to machine origin (Onefinity: Z home is the top)."""
        ok, why = self._can_move()
        if not ok:
            return why
        self._queue = ["G53 G0 X0 Y0"]
        return self._mdi("G53 G0 Z0")

    def home(self, axis="all"):
        return HOMING_NOT_BUILT

    def confirm_text(self, action, axes=""):
        """Text for a confirm popup if the user's preferences ask for one, else None."""
        if action == "zero" and self.store.get("wcs_zero_prompt"):
            return "Set work zero for %s here?" % "/".join(axes)
        if action == "go_zero" and self.store.get("origin_prompt"):
            return "Move %s to work zero now? Check the bit is clear of clamps." % "/".join(axes)
        if action == "park" and self.store.get("origin_prompt"):
            return "Lift Z to the top, then move to the machine origin?"
        return None

    def _mdi(self, line):
        try:
            self.machine.mdi(line)
        except (GcodeError, RuntimeError) as e:
            self._queue = []
            return str(e)
        return None

    def on_event(self, kind, **info):
        """Forward Machine events here (sends the next line of a park)."""
        if kind == "done" and info.get("job") == "mdi" and self._queue:
            self._mdi(self._queue.pop(0))
        elif kind in ("error", "aborted"):
            self._queue = []

    # ------------------------------------------------------------ jogging

    def _distances(self, units):
        return self.store.get("jog_dist_imperial" if units == "in" else "jog_dist_metric")

    @staticmethod
    def _fmt_dist(d, units):
        return ("%g" % d) + ('"' if units == "in" else "")

    def _speed(self, index):
        """Store jog speed (mm/min) in controller units; capped at Slow until homed.
        TODO(hw): that 0x24 / 0x20 speeds follow G20/G21 like the other jog values."""
        if not self.all_homed():
            index = min(index, UNHOMED_SPEED_INDEX)
        mm = self.store.get("jog_speeds")[index]
        return mm / MM_PER_IN if self.units() == "in" else mm

    def _jog_ready(self):
        m = self.machine
        if m is None or self._state() is None:
            return "Not connected"
        if m.busy or not (self._state() == P.MachState.IDLE or self.jogging()):
            return "Jogging needs the machine idle"
        return None

    def set_distance(self, index):
        """index into the step distances."""
        self.distance_index = index

    def step(self, dx=0, dy=0, dz=0, da=0):
        """An arrow tapped in Step mode (directions -1/0/1; diagonals move both axes)."""
        why = self._jog_ready()
        if why:
            return why
        m = self.machine
        d = self._distances(self.units())[self.distance_index]
        try:
            m.jog_by(dx * d, dy * d, dz * d, da * d, self._speed(STEP_SPEED_INDEX))
        except RuntimeError as e:
            return str(e)
        return None

    def stop(self):
        """Release of the joystick, and the Stop button: jog velocity zero."""
        self._stick = (0.0, 0.0, 0.0, 0.0)
        m = self.machine
        if m is not None:
            m.jog_stop()

    def set_speed_level(self, level):
        self.speed_level = level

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
        m.set_jog_speed(self._speed(self.speed_level))
        m.jog_continuous(*new)
        self._stick = new
        return None

    def stick_speeds(self):
        """Live mm/min (or in/min) per axis for the readout under the joystick."""
        if not any(self._stick):
            return None
        s = self._speed(self.speed_level)
        return tuple(v * s for v in self._stick)
