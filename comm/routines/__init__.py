"""gDeck-driven machine routines: probing (corners, hole / rod center), tool setter, manual tool change.

gDeck runs these, not the controller: it puts the controller into a "system mode", then moves it
step by step, reading back when moves start and stop, probe / tool setter results and machine
position, with a timeout on each step. Their tunable numbers (distances, speeds, timeouts) are in
comm/params.py (Setup > Parameters).

Use: machine.run_routine(Homing(settings, "all")); Machine.poll() steps it; when it finishes the
machine emits routine_done(name, ok, message). `settings` is anything with get(key) using
ui.settings.store keys (mm, mm/min).

What they send: G-code wherever G-code has the step (machine.routine_gcode(): G53 moves, G91
moves, G38.x probing, G10 L20, G43.1, M3/M4/M5). The selected controller runs it its own way
(as written, or translated: comm/controllers/<name>/). Only what has no G-code goes through other
Machine calls: system mode (routine_mode), which probe input a G38 uses (select_probe), position /
spindle / offset refreshes, spindle reference and tool diameter. Homing is the controller's own
(Machine.homing_routine).

ALL OF THESE MOVE THE MACHINE: air-cut test with the spindle unplugged before real use.
"""
from .. import params as PARAMS
from .. import state as P

STEP_S = 0.1          # routines are stepped every 100 ms


class Routine:
    NAME = "routine"
    SYSTEM_MODE = P.SystemMode.GENERAL

    def __init__(self, settings):
        self.settings = settings
        self.m = None
        self.state = "IDLE"
        self.finished = False
        self.ok = None
        self.message = ""
        self.status = ""              # one line for the UI ("Probing X axis", ...)
        self.steppers_running = False
        self.mpos_ready = False
        self._deadline = None
        self._deadline_msg = ""
        self._next = 0.0
        self.now = 0.0
        self.reverse_rpm = 0          # >0: spin the bit in reverse during X/Y searches (ours)
        self.spinning = False         # reverse spin commanded and not yet switched off
        self._spun = False            # switched on at some point, not yet seen stopped
        self._spin_wait = None        # 'up' | 'down' while waiting on the spindle

    # ------------------------------------------------------------ plumbing

    def attach(self, machine):
        self.m = machine
        self.now = machine.clock()
        machine.add_listener(self._event)

    @property
    def mpos(self):
        """Machine position, mm (STATUS_LITE every 100 ms, MPOS_LITE when asked)."""
        return self.m.status["mpos"]

    def step(self, now):
        if self.finished or now < self._next:
            return
        self._next = now + STEP_S
        self.now = now
        if self._deadline is not None and now > self._deadline:
            self.fail(self._deadline_msg + self.state_note())
            return
        self.service()

    def service(self):
        raise NotImplementedError

    def _event(self, kind, **info):
        if kind == "steppers":
            self.steppers_running = info["running"]
        elif kind == "mpos":
            self.mpos_ready = True
        self.on_event(kind, **info)

    def on_event(self, kind, **info):
        pass

    def finish(self, ok, message=""):
        if self.finished:
            return
        self.finished, self.ok, self.message = True, ok, message
        self.status = message
        if self.m is not None:
            self.m.remove_listener(self._event)
            self.leave()

    def leave(self):
        """What to send at the end: leave system mode; the spindle goes off first if a reverse
        spin is still on (failure, abort)."""
        self.spin_stop()
        self.m.routine_mode(None)

    def fail(self, message):
        self.finish(False, message)

    def abort(self, message="Aborted"):
        self.finish(False, message)

    # ------------------------------------------------------------ helpers

    def set_timeout(self, seconds, message):
        self._deadline = self.now + seconds
        self._deadline_msg = message

    def sys_state(self):
        return self.m.status["state"]

    def in_system_mode(self):
        return self.sys_state() == P.MachState.SYSTEM_CTRL

    def state_note(self):
        """Why the controller may not have done what was asked, for failure messages."""
        st = self.sys_state()
        if st == P.MachState.SPINDLE_ERROR:
            return (". The controller is in spindle error: the VFD isn't answering. Turn the VFD on, "
                    "or set Spindle mode to None in Setup.")
        if st == P.MachState.MOTOR_ERROR:
            return ". A motor reported an error."
        if st == P.MachState.ESTOP:
            return ". The E-stop is pressed."
        if st not in (P.MachState.IDLE, P.MachState.SYSTEM_CTRL, None):
            return " (controller state: %s)." % getattr(st, "name", st)
        return ""

    def enter_mode(self, mode=None):
        self.m.routine_mode(self.SYSTEM_MODE if mode is None else mode)

    def need_pos(self):
        """True (and asks for the machine position) until a fresh one has arrived."""
        if not self.mpos_ready:
            self.m.request_position()
            return True
        return False

    def stale_pos(self):
        self.mpos_ready = False

    def gcode(self, line):
        self.m.routine_gcode(line)

    def move_to(self, x, y, z, a=None, feed=0.0):
        """G53 G0 (feed 0 = rapid) / G53 G1: to a machine position, mm. A only if it moves."""
        self.steppers_running = True
        self.gcode("G53 G%d %s%s" % (1 if feed else 0, _xyza(x, y, z, a, self.mpos[3]),
                                     " F%s" % _num(feed) if feed else ""))

    def move_by(self, x, y, z, a=0.0, speed=0.0):
        """G91 G0 / G1: relative move, mm (speed 0 = the controller's default)."""
        self.steppers_running = True
        self.gcode("G91 G%d %s%s" % (1 if speed else 0, _rel(x, y, z, a),
                                     " F%s" % _num(speed) if speed else ""))
        self.gcode("G90")

    def probe_to(self, x, y, z, feed, a=None, input="probe"):
        """G38.3 toward a machine position (converted to work coordinates, as G38 wants); stops on
        contact; the probe / toolset event says whether it touched. input: 'probe' | 'toolsetter'."""
        self.steppers_running = True
        self.m.select_probe(input)
        off = list(self.m.work_offset or (0.0,) * 4)
        off[2] += float(self.m.tool_offset or 0.0)
        cur = self.mpos
        words = "".join("%s%s" % (n, _num(v - off[i]))
                        for i, (n, v) in enumerate(zip("XYZ", (x, y, z))) if abs(v - cur[i]) > 1e-9)
        self.gcode("G38.3 %s F%s" % (words, _num(feed)))

    def probe_by(self, x, y, z, feed, input="probe"):
        """G91 G38.3: relative probing move, mm."""
        self.steppers_running = True
        self.m.select_probe(input)
        self.gcode("G91 G38.3 %s F%s" % (_rel(x, y, z, 0.0), _num(feed)))
        self.gcode("G90")

    def work_pos(self, axis):
        """The current work coordinate of `axis` (0..2), from the last machine position."""
        off = list(self.m.work_offset or (0.0,) * 4)
        off[2] += float(self.m.tool_offset or 0.0)
        return self.mpos[axis] - off[axis]

    def set_work(self, axis, value):
        """G10 L20 P0: the active work offset makes `axis` (0..2) read `value` here."""
        self.gcode("G10 L20 P0 %s%s" % ("XYZ"[axis], _num(value)))
        self.m.refresh_offsets()

    def spindle(self, rpm=None, reverse=False):
        """M3 / M4 S<rpm>; rpm None = M5."""
        if rpm is None:
            self.gcode("M5")
        else:
            self.gcode("M%d S%s" % (4 if reverse else 3, _num(rpm)))

    # ------------------------------------------------------------ reverse spin
    # "Spin the bit in reverse for X/Y probing": the bit turns backwards (so it can't cut) only
    # while it moves toward the face; the spindle-off goes out the moment the probe touches.
    # The speed check uses the spindle speed the controller reports.

    def spin_ready(self):
        """Call before an X/Y search move: True once the bit turns in reverse at speed (or no
        reverse spin is wanted). Starts the spindle on the first call."""
        if not self.reverse_rpm:
            return True
        target = self.reverse_rpm * self.m.overrides[1] / 100.0
        if not self.spinning:
            self.spinning = self._spun = True
            self._spin_wait = "up"
            self._status_before = self.status
            self.status = "Spinning the bit in reverse"
            self.spindle(self.reverse_rpm, reverse=True)
            self.set_timeout(self.param("spindle.timeout"), "Spindle didn't reach %d rpm in reverse" % target)
            return False
        self.m.refresh_spindle()
        # >= rather than ~=: a VFD may clamp a low speed up to its minimum
        if abs(self.m.spindle.get("rpm") or 0) >= self.param("spindle.ready_pct") / 100.0 * target:
            self._spin_wait = None
            self.status = getattr(self, "_status_before", self.status)
            return True
        return False

    def spin_stop(self):
        """Spindle off now (on contact, failure or abort). Doesn't wait."""
        if self.spinning:
            self.spinning = False
            self.spindle(None)

    def spun_down(self):
        """Call before finishing: True once the spindle reports it has stopped."""
        if not self._spun:
            return True
        self.spin_stop()
        if self._spin_wait != "down":
            self._spin_wait = "down"
            self.status = "Waiting for the spindle to stop"
            self.set_timeout(self.param("spindle.timeout"), "Spindle didn't stop")
        self.m.refresh_spindle()
        if self.m.spindle.get("rpm"):
            return False
        self._spun, self._spin_wait = False, None
        return True

    def cfg(self, key):
        return self.settings.get(key)

    def travel(self, axis):
        """(low end, high end) of `axis`'s travel in machine coordinates, whatever order the
        min / max travel settings hold them in."""
        a, b = self.cfg("axis_min_travel")[axis], self.cfg("axis_max_travel")[axis]
        return min(a, b), max(a, b)

    def z_top(self):
        """Machine Z of the top of Z's travel (+Z is up, as in G-code)."""
        return self.travel(2)[1]

    def z_bottom(self):
        return self.travel(2)[0]

    def backoff_for(self, want, moved):
        """How far to back off after a touch: `want` (the setting), but no more than the bit
        travelled to get there (`moved`: it can't be sure there is more room behind than that),
        and never less than probe.min_backoff."""
        return max(min(float(want), abs(float(moved))), self.param("probe.min_backoff"))

    def backoff_move(self, x, y, z, a=None, key="probe.backoff_speed"):
        """A move away from the surface after a touch, as a feed move at the parameter `key`
        (0 = rapid): probe.backoff_speed for the short back-off before the slow touch,
        probe.return_speed for the longer moves after it."""
        self.move_to(x, y, z, a, feed=self.param(key))

    def backoff_timeout(self, dist, base, key="probe.backoff_speed"):
        """Time limit for such a move: `base`, or longer when the speed is slow."""
        feed = self.param(key)
        return max(base, abs(dist) / (feed / 60.0) + 2) if feed else base

    def param(self, key):
        """A Setup > Parameters value (comm.params), stored units."""
        return PARAMS.value(key, self.settings)


def _num(v):
    """Routine numbers: up to 6 decimals (as precise as a float32), never "-0"."""
    s = ("%.6f" % float(v)).rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def _xyza(x, y, z, a, cur_a):
    s = "X%s Y%s Z%s" % (_num(x), _num(y), _num(z))
    if a is not None and float(a) != float(cur_a):
        s += " A%s" % _num(a)
    return s


def _rel(x, y, z, a):
    words = "".join(" %s%s" % (n, _num(v)) for n, v in zip("XYZA", (x, y, z, a)) if v)
    return words.strip() or "X0"


from .probing import Probing        # noqa: E402,F401
from .hole import HoleCenter        # noqa: E402,F401
from .rod import RodCenter          # noqa: E402,F401
from .center import SetCenter       # noqa: E402,F401
from .angle import EdgeTouch        # noqa: E402,F401
from .toolset import ToolSetter     # noqa: E402,F401
from .toolchange import ManualToolChange   # noqa: E402,F401
from .retract import LoadRetract    # noqa: E402,F401
