"""GrblMachine: the grblHAL counterpart of comm.controllers.rts.machine.Machine (same calls, attributes and events
where the meaning carries over), for any grblHAL board. Board-specific extras go in a subclass in the board's own package.

How it differs from the stock Machine:
  - Text protocol. Every line (G-code, $ commands, jogs) waits for its own "ok" / "error:N" in
    order. Streaming is Grbl's character counting: lines go out while the controller's receive
    buffer has room (size from "[OPT:...]", default 128 bytes).
  - grblHAL runs G-code natively, including G10, G38.x, G43.1, G92 and drill cycles (dialect
    comm/controllers/grblhal/dialects/grblhal.json), so no opcode extensions and no Pi-driven routines:
    homing is $H, probing is G38.x. run_routine() isn't available yet.
  - Real-time controls are single bytes: ? status, ! hold, ~ start/resume, Ctrl-X reset,
    0x85 jog cancel, 0x90.. overrides.
  - Continuous jogging is a train of short $J= moves (0.2 s each, at most 2 queued) cancelled
    with 0x85, so a lost "stop" can't run an axis into its end.

Single-threaded and non-blocking like Machine: call poll() often. Status is requested every 100 ms.
Not run against real grblHAL yet: tested with comm/controllers/grblhal/fake.py only.
"""
import re
import time
from collections import deque
from dataclasses import dataclass, field
from types import SimpleNamespace

from ... import state as P
from ...gcode import GcodeError, ModalState
from ...gcode.actions import Deferred, Line
from . import protocol as G
from .dialect import gcode_layer
from . import settings as GS

POLL_S = 0.1
WELCOME_WAIT_S = 0.5             # on connect, wait this long for a welcome line before sending
NO_ANSWER_S = 3.0                # no grblHAL reply this long after connecting: wrong firmware?
NOT_GRBL = ("The controller isn't answering as grblHAL. Check Setup > Preferences > Controller "
            "firmware and restart gDeck.")
RX_DEFAULT = 128                 # Grbl's serial receive buffer when [OPT:] doesn't say
JOG_SLICE_S = 0.2                # continuous jog: length of each $J= move
JOG_SLICES_AHEAD = 2
DONE_REPORTS = 2                 # Idle reports after the last "ok" that mean a job has finished
MANUAL_OK = (P.MachState.IDLE, None)
_M0 = re.compile(r"M0*0(?![\d.])|M0*1(?![\d.])")
_M6 = re.compile(r"M0*6(?![\d.])")
_T = re.compile(r"T(\d+)")
_P_WORD = re.compile(r"P\s*[-+\d.#\[]")
PROBE_TOOLSETTER = 1             # grblHAL's probe id for the tool setter (G38.x ... P1)


@dataclass
class _Sent:
    text: str
    kind: str                    # job: 'program' | 'mdi'; others: 'cmd' 'jog' 'setup' 'query' 'setting'
    line_no: int = None
    size: int = 0


@dataclass
class _Job:
    kind: str                                    # 'mdi' or 'program'
    queue: deque = field(default_factory=deque)  # (line_no, text or Deferred) not sent yet
    total: int = 0
    messages: dict = field(default_factory=dict)
    line_no: int = None
    acked_all: bool = False                      # every line sent and acknowledged
    m0_acked: deque = field(default_factory=deque)
    tc_wait: bool = False                        # stopped at an M6: the UI's tool change runs
    sync_idle: int = 0                           # Idle reports since a run-time line has waited




class _RoutineIO:
    """What a running routine (comm/routines) needs beyond its G-code lines: the system mode it
    asked for (status then reads SYSTEM_CTRL, as on stock), which probe input the next G38 is for,
    and the events it waits for, rebuilt from grblHAL's replies: "steppers" running=False once its
    moves are acknowledged and grblHAL reports Idle; "probe" / "toolset" and "toolset_result" from
    [PRB:x,y,z:ok]; "mpos" for a position request once motion has stopped."""

    def __init__(self, machine):
        self.m = machine
        self.input = "probe"
        self.reset()

    def reset(self):
        self.mode, self.armed, self.moving, self.mpos_wanted = None, None, False, False

    def on_status(self, name):
        if self.moving and name == "Idle" and not self.m._pending("rmove", "rcmd"):
            self.moving = False
            self.m._emit("steppers", running=False)
        if self.mpos_wanted and not self.moving and name == "Idle":
            self.mpos_wanted = False
            self.m._emit("mpos", mpos=self.m.status["mpos"])

    def on_probe(self, pos, ok):
        kind, self.armed = self.armed, None
        if kind == "toolsetter":
            if ok and pos:
                self.m._emit("toolset_result", z=pos[2])
            self.m._emit("toolset", ok=bool(ok))
        else:
            self.m._emit("probe", ok=bool(ok))


class _Homing:
    """What run_routine() needs to send $H / $H<axis> (grblHAL runs the homing cycle itself).
    time_limit (s): slow-only homing (ui/autohome.py): $25 runs at $24's speed and gDeck stops
    the cycle with a soft reset once it has run this long."""
    NAME = "homing"

    def __init__(self, axis="all", time_limit=None):
        self.home_all = axis == "all"
        self.axis = None if self.home_all else axis
        self.time_limit = time_limit
        self.finished, self.ok, self.message, self.status = False, None, "", "Homing"
        self.m = None
        if time_limit:
            self.status = "Homing: slow speed only"

    def fail(self, message):
        self.finished, self.ok, self.message = True, False, message

    abort = fail


class GrblMachine:
    firmware = "grblhal"
    OUTPUT_PORT_BASE = 0                   # OUT0 = aux output P<this> (M64 / M65)

    def __init__(self, link, gcode=None, clock=time.monotonic, on_event=None):
        self.link, self.clock = link, clock
        self.gcode = gcode or gcode_layer()
        self.reader = G.LineReader()
        self.modal = ModalState()
        self.status = {"state": None, "sysmode": None, "mpos": (0.0,) * 4, "feed": 0.0,
                       "target_feed": 0.0, "spindle_on": False}
        self.grbl_state = None             # raw grblHAL state name ("Idle", "Alarm", ...)
        self.alarm = None                  # last ALARM:N while in Alarm
        self.homed = None
        self.work_offset = None            # (x, y, z, a) mm: active work offset (G5x + G92),
                                           # without the tool length, as stock reports it
        self.wco_raw = None                # grblHAL's WCO (includes the G43.1 tool length)
        self.jog_speed = None
        self.ident = None                  # welcome line, then [VER:...]
        self.hardware = None
        self.options = None                # [OPT:...] fields
        self.probes = None                 # [NEWOPT:PROBES=n]: bit 0 probe, 1 tool setter, 2 probe 2
        self.plugins = {}                  # [PLUGIN:name vX.Y.Z] from $I: name -> version
        self.controller_settings = {}      # $N -> value (text)
        self.outputs = [False] * 4         # OUT0..3 as accepted by the controller (grblHAL doesn't report them)
        self._outputs_wanted = {}          # n -> on, sent and not accepted yet (again once unlocked)
        self.inputs = None
        self.home_switches = None          # (X, Y1, Y2, Z, A)
        self.motor_errors = None           # (X, Y1, Y2, Z, A) driver alarms (query_motor_faults)
        self.probe_input = None
        self.overrides = (100, 100)
        self.current_line = None
        self.next_tool = 0
        self.tool_offset = None
        self.tool_diameter = None
        self.spindle_offset = None
        self.spindle = {"connected": True, "rpm": 0, "target": 0, "load": None}
        self.m0_pause = None
        self.job = None
        self.routine = None
        self.held = False
        self.listeners = []
        self.motion_block = None
        self.rx_size = RX_DEFAULT
        self._inflight = deque()           # _Sent, waiting for ok / error, in order
        self._out = deque()                # _Sent not written yet (non-job lines)
        self._setup = None                 # $ lines to send on connect before motion is allowed
        self._setup_lines = []             # kept to re-push after a controller restart
        self._setup_left = 0
        self._send_after = None            # nothing is written before this time (connect)
        self._idle_reports = 0
        self._cjog = None                  # continuous jog: (fractions, speed)
        self._reset_when_stopped = False
        self._expect_welcome = None
        self._next_poll = 0.0
        self._values = None                # gDeck machine values behind the $ push (settings)
        self._retract = None               # load retract via parking: 'parking' | 'parked' | 'restoring'
        self._estop_reset = False
        self._heard = False                # any grblHAL reply since connecting
        self._started = None
        self._pushed = {}                  # $N -> text last sent
        self._seek_restore = None          # "$25=..." to put back after a slow-only $H, until ok
        self._home_deadline = None         # slow-only $H: soft reset after this (clock)
        self._unlock_after_reset = False   # we reset a homing cycle: $X once it has restarted
        self._unknown_alarm_tried = False  # an Alarm with no ALARM:N heard: reset + $X tried once
        self._unlocked_at = None           # clock() when a $X was last answered ok
        self._sds_next = 0.0               # motor error with no axis known: next $SDS (clock)
        self._sds_empty = 0                # ... and how many were asked
        self._setup_retry = False          # the push was cut short (reset, refused in an alarm):
                                           # sent again once the controller is out of the alarm
        self.rt = _RoutineIO(self)
        self.on_event = on_event or (lambda kind, **info: None)

    # ------------------------------------------------------------ events

    def add_listener(self, fn):
        if fn not in self.listeners:
            self.listeners.append(fn)

    def remove_listener(self, fn):
        if fn in self.listeners:
            self.listeners.remove(fn)

    def _emit(self, kind, **info):
        self.on_event(kind, **info)
        for fn in list(self.listeners):
            fn(kind, **info)

    def send(self, frame):
        """Stock-only frames (homing's switch handling) mean nothing to grblHAL: ignored."""
        self._emit("ignored_frame", frame=bytes(frame))

    # ------------------------------------------------------------ routine calls (comm.routines)

    def routine_gcode(self, line):
        """A routine's G-code line, sent as written (grblHAL runs G53, G91, G38.x, G10 L20,
        G43.1, M3/M4/M5 itself). Moves report "steppers" when done; G38 reports probe / toolset."""
        text = line.strip()
        upper = text.upper()
        motion = "G38" in upper or any(re.search(r"G0*%d(?![\d.])" % g, upper) for g in (0, 1))
        if "G38" in upper:
            self.rt.armed = self.rt.input
            text = self._probe_select(text, upper)
        if motion:
            self.rt.moving = True
            self._emit("steppers", running=True)
        m = re.search(r"G43\.1\s*Z\s*(-?[\d.]+)", upper)
        if m:
            self.tool_offset = float(m.group(1))
            self._emit("tool_offset", mm=self.tool_offset)
        if self.rt.armed is None and not motion and upper.startswith(("M3", "M4")):
            m2 = re.search(r"S\s*([\d.]+)", upper)
            if m2:
                self.spindle["target"] = float(m2.group(1))
        self._queue(text, "rmove" if motion else "rcmd")

    def routine_mode(self, mode):
        """No system mode on grblHAL; remembered so status reads like stock while a routine runs.
        Leaving it after an M6 carries on with the job."""
        self.rt.mode = mode
        if mode is None:
            self.rt.armed = None
        self._refresh_state()
        if mode is None:
            self._toolchange_released()

    def select_probe(self, which):
        """'probe' | 'toolsetter': which event (probe / toolset) the next G38's result is, and on
        a board with a separate tool-setter probe (_probe_select) which input it uses."""
        self.rt.input = which

    def _probe_select(self, text, upper):
        """A tool-setter G38 gets P1 when the board has a separate tool-setter probe ($I said
        PROBES= with bit 1): without it grblHAL probes with the default (plate) input and the tool
        setter's touch would never stop the move. Boards without probe selection (no PROBES=)
        get the line unchanged."""
        if self.rt.input != "toolsetter" or not (self.probes or 0) & 2 or _P_WORD.search(upper):
            return text
        return "%s P%d" % (text, PROBE_TOOLSETTER)

    def request_position(self):
        self.rt.mpos_wanted = True

    def refresh_spindle(self):      pass    # every status report carries the spindle speed
    def refresh_offsets(self):      pass    # WCO comes with the status reports
    def request_probe_state(self):  pass    # Pn: in every status report

    def refresh_tool_offset(self):
        if self.tool_offset is not None:
            self._emit("tool_offset", mm=self.tool_offset)

    def set_spindle_reference(self, mm):
        """gDeck-side on grblHAL (stock keeps it in the controller)."""
        self.spindle_offset = float(mm)
        self._emit("spindle_offset", mm=self.spindle_offset)

    def set_tool_diameter(self, mm):
        self.tool_diameter = float(mm)

    def homing_routine(self, settings, axis="all", rotary=True, parked="", slow_only=False):
        """grblHAL homes itself: run_routine() sends $H (all) or $H<axis>.
        slow_only (automatic homing after a parked shutdown): every move at the slow speed ($25
        set to $24 for this $H, put back after), and a soft reset stops it after
        settings.slow_home_limit_s(): grblHAL ignores a feed hold while homing and searches up
        to 1.5 x the travel, so the time limit is what bounds the distance."""
        if not slow_only:
            return _Homing(axis)
        if axis != "all":
            raise RuntimeError("Slow-only homing homes all axes.")
        v = {k: settings.get(k) for k in GS.KEYS}
        return _Homing(axis, time_limit=GS.slow_home_limit_s(v))

    def continue_after_toolchange(self):
        self._toolchange_released()

    # ------------------------------------------------------------ connection

    def start(self):
        """Lines are held until the controller's welcome line arrives (or WELCOME_WAIT_S passes):
        a welcome read after lines were sent would mean they were lost in a restart."""
        self.link.write(b"\n")                      # end any half line left from before
        self._send_after = self.clock() + WELCOME_WAIT_S
        self._started = self.clock()
        self._queue_connect()

    def _setting_accepted(self, text):
        """A $N=value line was answered ok (boards hook this)."""

    def _queue_connect(self):
        for q in ("$I", "$G", "$#"):
            self._queue(q, "query")
        if self._setup is not None:
            self._send_setup()

    def set_up_on_connect(self, lines):
        """$N=value lines pushed on every connect (machine settings from gDeck's store, like the
        39 settings stock gets). Motion is refused until all are acknowledged. `lines` may carry
        .values (the store values they came from, comm.controllers.grblhal.settings.KEYS) so that set_setting()
        can turn a stock setting change into the right $ lines."""
        self._setup = list(lines)
        self._setup_lines = list(lines)
        values = getattr(lines, "values", None)
        if values is not None:
            self._values = {k: list(v) if isinstance(v, (list, tuple)) else v
                            for k, v in values.items()}
        for ln in lines:
            n, _, v = ln[1:].partition("=")
            if n.isdigit():
                self._pushed[int(n)] = v

    @property
    def setup_pending(self):
        return self._setup is not None or self._setup_left > 0 or self._setup_retry

    def _send_setup(self):
        lines, self._setup = self._setup, None
        self._setup_left = len(lines)
        for ln in lines:
            self._queue(ln, "setup")
        if not lines:
            self._emit("controller_setup", frames=0)

    # ------------------------------------------------------------ settings

    def request_settings(self):
        self._queue("$$", "query")

    def set_grbl_setting(self, number, value):
        """$N=value. Refused while busy."""
        self._require_idle()
        self._queue("$%d=%s" % (int(number), value), "setting")
        self._emit("setting_sent", number=int(number), axis=None, value=value)

    # Store keys grblHAL holds ($ settings); the rest (spindle mode, tool change mode, inputs,
    # probe sizes, ...) live in gDeck on grblHAL and need nothing sent.
    _HELD_KEYS = ("axis_reversed", "axis_velocity", "axis_acceleration", "axis_min_travel",
                  "axis_max_travel", "axis_resolution")

    stepper_drivers = False

    def set_setting(self, key, value, axis=None):
        """Change a setting from the Settings screen (gDeck store key, store-form value, axis index
        for per-axis settings). Machine values (steps/mm, speed, acceleration, travel, direction)
        become the $ lines that change. Refused while busy."""
        self._require_idle()
        if key in self._HELD_KEYS and self._values is not None and axis is not None \
                and axis < GS.N_AXES:
            self._values[key][axis] = value
            for n, text in GS.setup_settings(self._values):
                if self._pushed.get(n) != text:
                    self._pushed[n] = text
                    self._queue("$%d=%s" % (n, text), "setting")
        self._emit("setting_sent", key=key, axis=axis, value=value)

    # ------------------------------------------------------------ G-code in

    def mdi(self, line):
        self._require_idle()
        acts = self.gcode.translate(line, self.modal)
        lines = self._lines(acts)
        if lines:
            self.job = _Job("mdi", deque((None, t) for t in lines))
            self._idle_reports = 0
            self._emit("mdi", line=line)

    def check_program(self, lines, macros=None, rotation=0.0):
        return self.gcode.translate_program(lines, self.modal, macros=macros, rotation=rotation)

    def run(self, lines, start_line=1, skip=(), macros=None, rotation=0.0):
        self._require_idle()
        prog = self.gcode.translate_program(lines, self.modal, skip=skip, macros=macros,
                                             rotation=rotation)
        if not prog.ok:
            raise GcodeError("program has errors:\n" + "\n".join(map(str, prog.errors)))
        q = deque()
        for n, acts in prog.steps:
            if n >= start_line:
                # N<source line>: grblHAL reports it back as Ln: in status.
                q.extend((n, t if isinstance(t, Deferred) else "N%d%s" % (n, t))
                         for t in self._lines(acts))
        self.job = _Job("program", q, total=len(lines), messages=dict(prog.messages))
        self.held = False
        self.m0_pause = None
        self.current_line = start_line - 1 if start_line > 1 else 0
        self.jog_speed = None
        self.modal = prog.end_state
        self._idle_reports = 0
        self._emit("program_start", lines=len(lines))

    @staticmethod
    def _lines(acts):
        """Actions -> line texts, and Deferred (#parameter lines worked out while running, on a
        dialect without ngc) kept as they are for _pump."""
        out = []
        for a in acts:
            if isinstance(a, Deferred):
                out.append(a)
            elif isinstance(a, Line):
                out.append(a.text)
            else:
                raise GcodeError("needs a controller command grblHAL doesn't have (%s)" % (a,))
        return out

    def _runtime(self):
        """What a Deferred line reads (comm.gcode.ngc.machine_reader): grblHAL reports mm ($13=0)."""
        mpos = tuple(self.status["mpos"])
        return SimpleNamespace(mpos_mm=mpos, machine_mm=mpos, wcs=self.modal.wcs,
                               tool_offset_mm=self.tool_offset or 0.0,
                               work_offset_mm=self.work_offset)

    def _resolve_deferred(self):
        """The job's next item is a Deferred: work it out now and put its lines in its place.
        False (and the job stopped) when it can't be worked out."""
        job = self.job
        n, act = job.queue.popleft()
        try:
            texts = self._lines(act.resolve(self._runtime()))
        except GcodeError as e:
            self.job = None
            if job.kind == "program":
                self.link.write(G.HOLD)
                self.held = True
            self._emit("error", code=None, text="line %s: %s (%s)" % (n, e.msg, act.describe),
                       line=n, jog=False, sent=act.describe)
            return False
        job.queue.extendleft(reversed([(n, t if isinstance(t, Deferred) or n is None
                                         else "N%d%s" % (n, t)) for t in texts]))
        self._emit("run_time_line", line=n, source=act.describe,
                   sent=[t if isinstance(t, str) else t.describe for t in texts])
        return True

    # ------------------------------------------------------------ real-time controls

    def cycle_start(self):
        self.link.write(G.START)

    def feed_hold(self):
        self.held = True
        self.link.write(G.HOLD)

    def feed_override_up(self):     self.link.write(G.FEED_UP_10)
    def feed_override_down(self):   self.link.write(G.FEED_DOWN_10)
    def spindle_override_up(self):  self.link.write(G.SPINDLE_UP_10)
    def spindle_override_down(self): self.link.write(G.SPINDLE_DOWN_10)

    def reset_overrides(self):
        self.link.write(G.FEED_100 + G.SPINDLE_100)
        self.overrides = (100, 100)

    def resume(self):
        self.held = False
        if self.m0_pause is not None:
            line, _msg = self.m0_pause
            self.m0_pause = None
            if self.job and self.job.m0_acked:
                self.job.m0_acked.popleft()
            self._emit("m0_resume", line=line)
        self.link.write(G.START)

    def abort(self):
        """Stop everything. Grbl loses position if reset while moving, so a moving machine is
        held first and reset once it has stopped (Hold:0); jogs are cancelled with 0x85."""
        self.held = False
        self.m0_pause = None
        self._cjog = None
        self._retract = None
        homing = self.routine is not None and self.routine.NAME == "homing"
        if self.routine is not None:
            r, self.routine = self.routine, None
            if not r.finished:
                r.abort("Aborted")
            self._emit("routine_done", name=r.NAME, ok=False, message=r.message or "Aborted")
        self.rt.reset()
        st = self.grbl_state
        if st == "Home" or (homing and st != "Alarm"):
            # grblHAL's homing cycle ignores a feed hold (machine_limits.c watches only reset,
            # door and cycle complete): reset at once. ALARM:6 follows; nothing was homed. $X
            # once it has restarted, so Home all works again (gDeck has no alarm button).
            self._reset()
            self._unlock_after_reset = True
            if homing:
                self._homing_ended()
        elif st == "Jog":
            self.link.write(G.JOG_CANCEL)
        elif st in ("Run", "Home") or (st == "Hold" and self.status.get("substate") == 1):
            self.link.write(G.HOLD)
            self._reset_when_stopped = True
        elif st == "Alarm":
            self._drop_queued()                # nothing moves in an alarm; keep the alarm visible
        else:
            self._reset()
        self._drop_queued()
        if homing and st == "Alarm":
            self._homing_ended()
        if self.job:
            self.job = None
            self._emit("aborted")

    def _unknown_alarm(self, pins):
        """Alarm, but no ALARM:N heard: it was raised before gDeck connected (power-up E-stop on
        RTS-CE, 2026-12-14) or it is grblHAL's lock after a reset. With E in Pn: it's the E-stop.
        Otherwise do once what stock's connect amounts to: soft reset (clears a critical alarm,
        whose $X answers error 79), then $X. Not homed either way; a cause still there raises its
        ALARM:N again after the reset."""
        if "E" in pins:
            self.alarm = G.ALARM_ESTOP
            return
        if self._unknown_alarm_tried or self.job is not None or self.routine is not None:
            return
        if self._unlock_coming():
            return                         # our own reset: the $X is on its way
        self._unknown_alarm_tried = True
        self._unlock_after_reset = True
        self.homed = (False,) * 4
        self._emit("homed", homed=self.homed)
        self._emit("alarm", code=None, text="alarm from before gDeck connected: reset and unlocked")
        self._reset()

    def _reset(self):
        self._reset_when_stopped = False
        if self._setup_left > 0 or self._setup is not None:
            self._setup_retry = True           # lines in flight are dropped below
            self._setup, self._setup_left = None, 0
        self._expect_welcome = True
        self.link.write(G.RESET)
        self._inflight.clear()
        self._out.clear()

    def _drop_queued(self):
        self._out = deque(s for s in self._out if s.kind in ("setup", "query", "setting",
                                                             "seek_restore"))

    def _pending(self, *kinds):
        return any(s.kind in kinds for s in self._out) or any(s.kind in kinds for s in self._inflight)

    def _refresh_state(self):
        """Re-map the last grblHAL state (a routine's system mode changes what it means)."""
        if self.grbl_state is not None:
            self._set_state(self.grbl_state, self.status.get("substate"))

    def _set_state(self, name, sub):
        state, sysmode = G.map_state(name, sub, self.alarm)
        if self.rt.mode is not None and name in ("Idle", "Run", "Jog"):
            state, sysmode = P.MachState.SYSTEM_CTRL, self.rt.mode
        prev = self.status.get("state")
        if name == "Alarm" and self.alarm is None and prev is not None and self._unlock_coming():
            state, sysmode = prev, self.status.get("sysmode")   # locked after our reset: $X is coming
        self.status["state"], self.status["sysmode"] = state, sysmode
        return prev, state

    def _unlock_coming(self):
        """A $X is on its way, or was answered under a second ago (a status report written
        before the controller ran it can still say Alarm)."""
        return self._unlock_after_reset or any(
            x.text == "$X" for x in list(self._inflight) + list(self._out)) or (
            self._unlocked_at is not None and self.clock() - self._unlocked_at < 1.0)

    def _toolchange_released(self):
        """The tool change after an M6 finished (or was skipped): carry on with the job."""
        job = self.job
        if job is not None and job.tc_wait:
            job.tc_wait = False
            self._emit("toolchange_done")
            self._pump()

    def home(self, axis=None):
        """$H (all) or $H<axis>. Unlike the stock Machine this moves the machine."""
        self._require_idle()
        self._queue("$H" + (axis or ""), "cmd")
        self._emit("homing", axis=axis)

    def unlock(self):
        """$X: leave an alarm without homing."""
        self._queue("$X", "cmd")

    def jog_by(self, x, y, z, a, speed):
        self._require_manual()
        self._queue(G.jog_line(x, y, z, a, speed), "jog")

    @property
    def steps_pending(self):
        return sum(1 for s in list(self._out) + list(self._inflight) if s.kind == "jog")

    def cancel_steps(self):
        self._out = deque(s for s in self._out if s.kind != "jog")

    def jog_increment(self, axis, distance, speed):
        d = [0.0] * 4
        d[G.AXES.index(axis)] = distance
        self.jog_by(*d, speed)

    def set_jog_speed(self, speed, force=False):
        self._require_manual()
        self.jog_speed = speed

    def jog_continuous(self, x=0.0, y=0.0, z=0.0, a=0.0):
        if not any((x, y, z, a)):
            self.jog_stop()
            return
        self._require_manual()
        if not self.jog_speed:
            raise RuntimeError("no jog speed set")
        self._cjog = ((x, y, z, a), float(self.jog_speed))
        self._feed_jog()

    def jog_stop(self):
        self._cjog = None
        self.cancel_steps()
        if self.busy:
            return
        self.link.write(G.JOG_CANCEL)

    def _feed_jog(self):
        fr, speed = self._cjog
        ahead = sum(1 for s in list(self._out) + list(self._inflight) if s.kind == "jog")
        if ahead >= JOG_SLICES_AHEAD:
            return
        # Each slice lasts JOG_SLICE_S at the fastest axis' speed.
        scale = max(abs(f) for f in fr)
        feed = speed * scale
        dist = feed / 60.0 * JOG_SLICE_S
        d = [f / scale * dist for f in fr]
        self._queue(G.jog_line(*d, feed), "jog")

    def reset_motor(self, driver=None):
        """Clear a motor driver alarm with a soft reset, which clears grblHAL's motor-fault alarm
        (whether the drivers themselves are reset is up to the board). The position can't be
        trusted after a fault, so the machine counts as not homed."""
        self._unlock_after_reset = True    # grblHAL comes back locked after the fault: $X
        self._reset()
        self.homed = (False,) * 4
        self._emit("homed", homed=self.homed)
        self.query_motor_faults()

    def reset_motors(self, drivers):
        """Reset all: one soft reset clears every faulted driver on grblHAL."""
        if drivers:
            self.reset_motor()

    def query_motor_faults(self):
        """Ask which motors are faulted: grblHAL's $SDS answers [MOTORFAULT:<axes>[,<2nd motors>]]
        (boards without driver status answer an error, and motor_errors stays as it was)."""
        self._queue("$SDS", "query")

    def _motor_fault_message(self, text):
        """RTS-CE-gDeck says "Motor fault: driver X Y2" when a driver alarm raises alarm 17. A
        stalled servo's alarm line can drop again before $SDS is asked (X into wood, 2026-12-14:
        $SDS empty, no dialog), so the message names the drivers too. Kept until the alarm is
        cleared (back to Idle)."""
        m = re.search(r"Motor fault: driver((?: (?:X|Y1|Y2|Z|A))+)", text or "")
        if not m:
            return
        names = m.group(1).split()
        old = self.motor_errors or (False,) * 5
        self._set_motor_errors(tuple(old[i] or n in names
                                     for i, n in enumerate(("X", "Y1", "Y2", "Z", "A"))))

    def _set_motor_errors(self, errs):
        """errs: (X, Y1, Y2, Z, A)."""
        errs = tuple(bool(e) for e in errs)
        if errs != self.motor_errors:
            self.motor_errors = errs
            self._emit("motor_errors", errors=errs)

    def set_output(self, n, on):
        """OUT0..3 are grblHAL aux outputs P<OUTPUT_PORT_BASE>.. (M64 / M65)."""
        self._outputs_wanted[n] = bool(on)
        self._send_output(n)

    def _send_output(self, n):
        """M64/M65, shown as on/off once the controller accepts it: a locked grblHAL (alarm)
        refuses it with error 9, and then it is sent again when the alarm ends (2026-12-14: the
        VFD-power output at start-up was refused but showed as on)."""
        on = self._outputs_wanted[n]
        self._queue("M%d P%d" % (64 if on else 65, n + self.OUTPUT_PORT_BASE), "output", line_no=n)

    def _resend_outputs(self):
        waiting = {x.line_no for x in list(self._inflight) + list(self._out) if x.kind == "output"}
        for n in list(self._outputs_wanted):
            if n not in waiting:
                self._send_output(n)

    def spindle_on(self, rpm, reverse=False):
        self._require_manual()
        self._queue("M%d S%d" % (4 if reverse else 3, int(rpm)), "cmd")

    def spindle_off(self):
        self._queue("M5", "cmd")

    def spindle_release(self):
        pass

    def set_tool_offset(self, mm):
        self._queue("G43.1 Z%s" % G._num(mm), "cmd")
        self.tool_offset = float(mm)
        self._emit("tool_offset", mm=self.tool_offset)

    def run_routine(self, routine, during_job=False):
        """Stock's Pi-driven routines become grblHAL commands where grblHAL does the job itself.
        Homing: $H (all) or $H<axis>; grblHAL answers "ok" when the cycle has finished.
        Probing, tool setting and the manual tool change aren't available yet."""
        if self.routine is not None:
            raise RuntimeError("%s is still running" % self.routine.NAME)
        if not during_job:
            self._require_idle()
        self.jog_speed = None
        self.routine = routine
        if routine.NAME == "retract":
            # Stock's load retract moves the machine during a feed hold, which Grbl can't do.
            # grblHAL's parking does the same thing itself: the safety-door command (0x84) raises
            # Z to $58 and stops the spindle; Cycle Start restores the spindle, lowers the bit
            # ($56 / $57) and carries on. Parking settings come with the $ push.
            routine.waiting = None
            routine.status = "Raising the bit"
            self._retract = "parking"
            self._emit("routine_start", name=routine.NAME)
            self.link.write(G.SAFETY_DOOR)
            return
        if routine.NAME == "homing":
            axis = None if getattr(routine, "home_all", True) else routine.axis
            if getattr(routine, "time_limit", None):
                seek, fine = self._pushed.get(25), self._pushed.get(24)
                if seek is None or fine is None:
                    self.routine = None
                    raise RuntimeError("The homing speeds haven't been sent to the controller yet.")
                if seek != fine:
                    self._seek_restore = "$25=" + seek
                    self._queue("$25=" + fine, "setting")
                self._home_deadline = self.clock() + routine.time_limit
            self._emit("routine_start", name=routine.NAME)
            self._queue("$H" + (axis or ""), "home")
            return
        routine.attach(self)
        self._emit("routine_start", name=routine.NAME)
        routine.step(self.clock())

    def _homing_ended(self):
        """After any $H: drop the time limit, put $25 back if a slow-only $H changed it. Kept
        until its "ok" (re-sent after a controller restart); the next connect pushes it anyway."""
        self._home_deadline = None
        if self._seek_restore is not None and not self._pending("seek_restore"):
            self._queue(self._seek_restore, "seek_restore")

    def _stop_routine(self, message):
        """A routine's move failed or the controller alarmed: end it with the reason."""
        r = self.routine
        if r is None:
            return
        if r.NAME == "homing":
            self._homing_ended()
        self.routine = None
        if not r.finished:
            r.fail(message)
        self.rt.reset()
        self._emit("routine_done", name=r.NAME, ok=False, message=message)

    def _routine_done(self, ok, message=""):
        if not ok:
            self._stop_routine(message)
            return
        r, self.routine = self.routine, None
        if r is not None:
            if r.NAME == "homing":
                self._homing_ended()
            self._emit("routine_done", name=r.NAME, ok=ok, message=message)

    # ------------------------------------------------------------ driving

    @property
    def busy(self):
        return self.job is not None or self.routine is not None

    @property
    def program_running(self):
        return self.job is not None and self.job.kind == "program"

    def poll(self):
        now = self.clock()
        data = self.link.read()
        if data:
            for line in self.reader.feed(data):
                self._on_line(line)
        if now >= self._next_poll:
            self._next_poll = now + POLL_S
            self.link.write(G.STATUS)
        if not self._heard and self._started is not None and now - self._started > NO_ANSWER_S \
                and self.motion_block != NOT_GRBL:
            self.motion_block = NOT_GRBL
            self._emit("wrong_firmware", expected="grblhal")
        if self._cjog is not None:
            self._feed_jog()
        if self._home_deadline is not None and now >= self._home_deadline:
            self._homing_timed_out()
        self._pump()
        r = self.routine
        if r is not None and getattr(r, "m", None) is self:
            r.step(now)
            if r.finished and self.routine is r:
                self.routine = None
                self.rt.reset()
                self._emit("routine_done", name=r.NAME, ok=r.ok, message=r.message)

    def _homing_timed_out(self):
        """Slow-only $H ran past its time limit: an axis wasn't where it was parked. Soft reset
        (the only thing that stops grblHAL's homing cycle); ALARM:6 follows."""
        r = self.routine
        limit = getattr(r, "time_limit", None) or 0
        self._home_deadline = None
        self._reset()
        self._unlock_after_reset = True        # $X after the restart: Home all works again
        if r is not None and r.NAME == "homing":
            self._stop_routine(
                "Homing stopped after %d s: an axis wasn't found where it was parked (slow "
                "speed only). Use Home all on the Machine screen." % limit)
        else:
            self._homing_ended()

    def _queue(self, text, kind, line_no=None):
        self._out.append(_Sent(text, kind, line_no))
        self._pump()

    def _room(self):
        return self.rx_size - sum(s.size for s in self._inflight)

    def _write_line(self, s):
        data = (s.text + "\n").encode("ascii")
        s.size = len(data)
        self.link.write(data)
        self._inflight.append(s)

    def _pump(self):
        """Write queued lines while the controller's receive buffer has room. Non-job lines go
        first; job lines are pulled from the job queue only after them."""
        if self._send_after is not None:
            if self.clock() < self._send_after:
                return
            self._send_after = None
        while self._out:
            s = self._out[0]
            if len(s.text) + 1 > self._room() and self._inflight:
                return
            self._out.popleft()
            self._write_line(s)
        job = self.job
        if job is None or self.m0_pause is not None or job.tc_wait:
            return
        while job.queue:
            n, text = job.queue[0]
            if isinstance(text, Deferred):
                if text.sync:
                    return          # reads the machine: _job_progress once everything has run
                if not self._resolve_deferred():
                    return
                continue
            if job.kind == "program" and _M6.search(text):
                return              # held back: _job_progress starts the tool change when drained
            if len(text) + 1 > self._room() and self._inflight:
                return
            job.queue.popleft()
            job.line_no = n
            self._write_line(_Sent(text, job.kind, n))

    def _require_ready(self):
        if self.setup_pending:
            raise RuntimeError("controller not set up yet")
        if self.motion_block:
            raise RuntimeError(self.motion_block)

    def _require_idle(self):
        self._require_ready()
        if self.job or self.routine is not None:
            raise RuntimeError("machine is busy")
        if self.status["state"] not in MANUAL_OK:
            raise RuntimeError("machine not ready (%s)" % (self.grbl_state,))

    def _require_manual(self):
        self._require_ready()
        if self.job or self.routine is not None:
            raise RuntimeError("jogging is disabled while a program is running")
        if self.grbl_state not in ("Idle", "Jog", None):
            raise RuntimeError("machine not ready (%s)" % (self.grbl_state,))

    # ------------------------------------------------------------ replies

    def _on_line(self, text):
        kind, data = G.parse_line(text)
        if kind in ("ok", "error", "alarm", "status", "welcome", "bracket", "setting"):
            if not self._heard:
                self._heard = True
                if self.motion_block == NOT_GRBL:
                    self.motion_block = None
        if kind == "ok":
            self._on_ok()
        elif kind == "error":
            self._on_error(data)
        elif kind == "alarm":
            self.alarm = data
            self._emit("alarm", code=data, text=G.ALARMS.get(data, "alarm %s" % data))
            if self.job:
                self.job = None
                self._emit("error", code=data, text=G.ALARMS.get(data, "alarm"), line=None,
                           jog=False)
            self._cjog = None
            if self.routine is not None:
                self._stop_routine("%s stopped: %s" % (
                    self.routine.NAME.capitalize(), G.ALARMS.get(data, "alarm %s" % data)))
        elif kind == "status" and data:
            self._on_status(data)
        elif kind == "msg":
            self._motor_fault_message(data)
            self._emit("message", text=data)
        elif kind == "setting":
            n, v = data
            self.controller_settings[n] = v
            self._emit("setting", key=n, value=v)
        elif kind == "bracket":
            self._on_bracket(*data)
        elif kind == "welcome":
            self.ident = text
            if self._send_after is not None:
                self._send_after = None          # connected: the controller is listening now
            elif self._inflight or self._expect_welcome is False:
                # Restarted under us (not our reset): whatever was in flight is gone, and so is
                # the setting push if it hadn't finished. Start over.
                self._inflight.clear()
                self._drop_queued()
                if self.job:
                    self.job = None
                    self._emit("aborted")
                if self._setup_left > 0 and self._setup_lines:
                    self._setup = list(self._setup_lines)
                    self._setup_left = 0
                    self._queue_connect()
            self._expect_welcome = None
            # A reset ends the alarm we knew of; one still there is announced again (ALARM:N).
            self.alarm = None
            if self._unlock_after_reset:
                self._unlock_after_reset = False
                self._queue("$X", "cmd")
            if self._seek_restore is not None and self.routine is None:
                # A line written around a reset may be lost: send the $25 restore again.
                self._inflight = deque(s for s in self._inflight if s.kind != "seek_restore")
                self._out = deque(s for s in self._out if s.kind != "seek_restore")
                self._queue(self._seek_restore, "seek_restore")
            self._emit("ident", text=text, hardware=None)

    def _on_ok(self):
        if not self._inflight:
            return
        s = self._inflight.popleft()
        if s.kind in ("setup", "setting"):
            self._setting_accepted(s.text)
        if s.text == "$X":
            self._unlocked_at = self.clock()
        if s.kind == "setup":
            self._setup_left -= 1
            if self._setup_left == 0:
                self._emit("controller_setup", frames=0)
        elif s.kind == "seek_restore":
            self._seek_restore = None
        elif s.kind == "output":
            on = s.text.startswith("M64")
            if self._outputs_wanted.get(s.line_no) == on:
                del self._outputs_wanted[s.line_no]
            self.outputs[s.line_no] = on
            self._emit("outputs", outputs=tuple(self.outputs))
        elif s.kind == "query" and s.text == "$I":
            self._ident_done()
        elif s.kind in ("cmd", "home") and s.text.startswith("$H"):
            axes = s.text[2:].upper()
            if axes:                               # $HZ, $HXY: only those (2026-12-14)
                old = self.homed or (False,) * 4
                self.homed = tuple(old[i] or ax in axes for i, ax in enumerate(G.AXES))
            else:
                self.homed = (True,) * 4
            self._emit("homed", homed=self.homed)
            if s.kind == "home":
                self._routine_done(True)
        job = self.job
        if job and s.kind == job.kind:
            t = _T.search(s.text)
            if t:
                self.next_tool = int(t.group(1))
                self._emit("tool_select", tool=self.next_tool)
            if job.kind == "program" and _M0.search(s.text):
                job.m0_acked.append(s.line_no)
            if not job.queue and not any(x.kind == job.kind for x in self._inflight):
                job.acked_all = True
                self._idle_reports = 0
        self._pump()

    def _ident_done(self):
        """$I has been answered ([VER] [OPT] [NEWOPT] [PLUGIN] read). Board packages check here
        that the controller runs the firmware they are for."""

    def _wrong_firmware(self, text, expected):
        """Refuse motion with `text` (a grblHAL controller, but not the build this package is
        for)."""
        if self.motion_block != text:
            self.motion_block = text
            self._emit("wrong_firmware", expected=expected)

    def _on_error(self, code):
        s = self._inflight.popleft() if self._inflight else None
        text = G.ERRORS.get(code, "error %s" % code)
        jog = s is not None and s.kind == "jog"
        self._emit("error", code=code, text=text, line=s.line_no if s else None, jog=jog,
                   sent=s.text if s else None)
        if s and s.kind == "seek_restore":
            self._seek_restore = None          # refused: the next connect's push sets $25 again
        if s and s.kind == "output" and code != G.ERROR_LOCKED:
            self._outputs_wanted.pop(s.line_no, None)   # refused for good: stays as it was
        if s and s.kind == "setup":
            if code in (G.ERROR_LOCKED, 79):
                self._setup_retry = True       # refused in an alarm (2026-12-14: $122, error 9)
            self._setup_left -= 1
            if self._setup_left == 0 and not self._setup_retry:
                self._emit("controller_setup", frames=0)
        if jog:
            self._cjog = None
            self.cancel_steps()
        if s and s.kind == "home":
            self._routine_done(False, "Homing failed: %s" % text)
        elif s and s.kind in ("rmove", "rcmd") and self.routine is not None:
            self.link.write(G.HOLD)
            self._stop_routine("%s stopped: the controller reported \"%s\". All motion was "
                               "stopped." % (self.routine.NAME.capitalize(), text))
        if self.job and s and s.kind == self.job.kind:
            # Stop sending. Lines already in the controller's buffer would still run, so hold.
            if self.job.kind == "program":
                self.link.write(G.HOLD)
                self.held = True
            self.job = None
        self._pump()

    def _on_bracket(self, tag, body):
        if tag == "VER":
            self.ident = body
        elif tag == "OPT":
            parts = body.split(",")
            self.options = parts
            if len(parts) >= 3:
                try:
                    self.rx_size = max(64, int(parts[2]) - 1)
                except ValueError:
                    pass
        elif tag == "NEWOPT":
            for part in body.split(","):
                if part.startswith("PROBES="):
                    try:
                        self.probes = int(part[7:])
                    except ValueError:
                        pass
        elif tag == "PLUGIN":
            name, _, ver = body.rpartition(" v")
            if name:
                self.plugins[name] = ver
            else:
                self.plugins[body] = ""
        elif tag == "GC":
            self._emit("modal", text=body)
        elif tag == "PRB":
            coords, _, ok = body.rpartition(":")
            pos = G.floats(coords)
            if self.rt.armed:
                self.rt.on_probe(pos, ok == "1")
            else:
                self._emit("probe", ok=ok == "1", position=pos)
        elif tag == "MOTORFAULT":
            # $SDS: faulted axes, then after a comma the faulted second motors of ganged axes.
            first, _, second = body.partition(",")
            self._set_motor_errors(("X" in first, "Y" in first, "Y" in second, "Z" in first,
                                    "A" in first))
        elif tag == "TLO":
            v = G.floats(body)
            if v:
                self.tool_offset = v[-1]
                self._emit("tool_offset", mm=self.tool_offset)

    def _on_status(self, st):
        prev_state = self.status.get("state")
        name = st["grbl_state"]
        self.grbl_state = name
        if name != "Alarm":
            self.alarm = None
            self._unknown_alarm_tried = False
            if self._setup_retry and self._setup_lines and self._setup is None and \
                    self._setup_left == 0 and name in ("Idle", "Check"):
                self._setup_retry = False
                self._setup = list(self._setup_lines)
                self._send_setup()
            if self._outputs_wanted:
                self._resend_outputs()
        elif self.alarm is None and st.get("substate") and not self._unlock_coming():
            # "Alarm:N" ($10 bit 10): an alarm raised before we connected, now with its code.
            self.alarm = st["substate"]
            self._emit("alarm", code=self.alarm,
                       text=G.ALARMS.get(self.alarm, "alarm %s" % self.alarm))
        elif self.alarm is None and not self._expect_welcome:
            self._unknown_alarm(st.get("pins", ""))
        self.status["substate"] = st.get("substate")
        _prev, state = self._set_state(name, st.get("substate"))
        if "WCO" in st:
            self.wco_raw = _pad(st["WCO"])
        if self.wco_raw is not None:
            tlo = self.tool_offset or 0.0
            off = (self.wco_raw[0], self.wco_raw[1], round(self.wco_raw[2] - tlo, 6), self.wco_raw[3])
            if off != self.work_offset:
                self.work_offset = off
                self._emit("offsets", offset=off)
        if "MPos" in st:
            self.status["mpos"] = _pad(st["MPos"])
        elif "WPos" in st and self.wco_raw is not None:
            self.status["mpos"] = tuple(w + o for w, o in zip(_pad(st["WPos"]), self.wco_raw))
        if "feed" in st:
            self.status["feed"] = st["feed"]
        if "rpm" in st:
            self.spindle["rpm"] = st["rpm"]
        if "overrides" in st:
            self.overrides = st["overrides"]
        if "line" in st and self.program_running:
            self.current_line = st["line"]
        if "accessories" in st or name:
            acc = st.get("accessories", "")
            self.status["spindle_on"] = "S" in acc or "C" in acc
        pins = st.get("pins", "")
        self.probe_input = "P" in pins
        sw = ("X" in pins, "Y" in pins, "Y" in pins, "Z" in pins, "A" in pins)
        if sw != self.home_switches:
            self.home_switches = sw
            self._emit("home_switches", switches=sw)
        if "homed_mask" in st:
            # H:<all homed>,<axis mask>: H:0,4 after $HZ is "Z homed", not "nothing" (2026-12-14)
            homed = tuple(bool(st["homed_mask"] >> i & 1) for i in range(4))
            if st.get("homed_flag"):
                homed = (True,) * 4
            if homed != self.homed:
                self.homed = homed
                self._emit("homed", homed=homed)
        elif "homed_flag" in st:
            homed = (bool(st["homed_flag"]),) * 4
            if homed != self.homed:
                self.homed = homed
                self._emit("homed", homed=homed)
        if state == P.MachState.MOTOR_ERROR and state == prev_state and \
                not any(self.motor_errors or ()) and self.clock() >= self._sds_next:
            # $SDS answered with no axis: it can race the alarm (RTS-CE, 2026-12-14). Ask again.
            self._sds_next = self.clock() + 1.0
            if not any(x.text == "$SDS" for x in list(self._inflight) + list(self._out)):
                self.query_motor_faults()
            self._sds_empty += 1
            if self._sds_empty == 3:
                # No driver says it's in fault any more (a stalled servo's alarm can clear by
                # itself) and the message naming it was missed: the UI offers Reset all anyway.
                self._emit("motor_errors", errors=self.motor_errors or (False,) * 5, unknown=True)
        if state != prev_state:
            self._emit("state", state=state, previous=prev_state)
            if state == P.MachState.ESTOP:
                self.abort()
                self.homed = (False,) * 4          # motor power was cut
                self._emit("homed", homed=self.homed)
                self._emit("estop")
            elif state == P.MachState.MOTOR_ERROR:
                self.query_motor_faults()          # which driver(s)
                self._sds_next = self.clock() + 1.0
                self._sds_empty = 0
                if self.routine is not None:
                    self._stop_routine("%s stopped: a servo driver reported an alarm." %
                                       self.routine.NAME.capitalize())
            elif prev_state in (P.MachState.ESTOP, P.MachState.MOTOR_ERROR) and \
                    state == P.MachState.IDLE:
                if self.motor_errors and any(self.motor_errors):
                    self._set_motor_errors((False,) * 5)
                self._emit("recovered", previous=prev_state)
        if self.alarm == G.ALARM_ESTOP and "E" not in pins and not self._estop_reset:
            # E-stop released (motor power back): grblHAL keeps the alarm until a reset. Stock
            # goes back to IDLE by itself, so reset once for the same behaviour.
            self._estop_reset = True
            # After a critical alarm grblHAL comes back locked ('$H'|'$X' to unlock; RTS-CE on
            # the RTS-2, 2026-12-14): unlock, as stock is IDLE (not homed) after an E-stop.
            self._unlock_after_reset = True
            self._reset()
        if self.alarm != G.ALARM_ESTOP:
            self._estop_reset = False
        if self._reset_when_stopped and name == "Hold" and st.get("substate") == 0:
            self._reset()
        self.rt.on_status(name)
        self._retract_progress(name, st.get("substate"))
        self._job_progress(name)

    def _retract_progress(self, name, sub):
        """Load retract through grblHAL parking (see run_routine)."""
        r = self.routine
        if self._retract is None or r is None:
            return
        if self._retract == "parking" and name == "Door" and sub == 0:
            self._retract = "parked"
            r.waiting = "resume"
            r.status = "Paused: the bit is raised and the spindle is off"
        elif self._retract == "parked" and r.waiting is None:
            self._retract = "restoring"           # the user tapped Resume (r.confirm())
            r.status = "Putting the bit back"
            self.link.write(G.START)
        elif self._retract == "restoring" and name in ("Run", "Idle"):
            self._retract = None
            self.routine = None
            r.finished, r.ok, r.message = True, True, "Back in the cut"
            self._emit("routine_done", name=r.NAME, ok=True, message=r.message)

    def _job_progress(self, name):
        job = self.job
        if job is None:
            return
        if job.kind == "program" and name == "Hold" and not self.held and job.m0_acked \
                and self.m0_pause is None:
            line = job.m0_acked[0]
            self.m0_pause = (line, job.messages.get(line, ""))
            self.held = True
            self._emit("m0_pause", line=line, message=self.m0_pause[1])
            return
        if job.queue and isinstance(job.queue[0][1], Deferred):
            # A line that reads the machine: once everything before it has been acknowledged and
            # DONE_REPORTS Idle reports in a row say it has run, read the position and offsets.
            if name == "Idle" and not self._pending(job.kind) and self.m0_pause is None \
                    and not job.tc_wait:
                job.sync_idle += 1
                if job.sync_idle >= DONE_REPORTS:
                    job.sync_idle = 0
                    if self._resolve_deferred():
                        self._pump()
            else:
                job.sync_idle = 0
            return
        if (job.kind == "program" and not job.tc_wait and job.queue and name == "Idle"
                and isinstance(job.queue[0][1], str)
                and _M6.search(job.queue[0][1]) and not self._pending(job.kind)):
            # Every line before the M6 has run: drop the M6 (grblHAL needn't see it) and let the
            # UI change the tool, as stock's TOOLCHANGE_REQUEST does. Leaving system mode (0x0B)
            # carries on (routine_mode(None) -> _toolchange_released).
            job.queue.popleft()
            job.tc_wait = True
            self._emit("toolchange_request", tool=self.next_tool)
            return
        if job.acked_all and name == "Idle":
            self._idle_reports += 1
            if self._idle_reports >= DONE_REPORTS:
                self.job = None
                if job.kind == "program":
                    self._emit("program_end")
                self._emit("done", job=job.kind)
        else:
            self._idle_reports = 0


def _pad(v):
    v = tuple(v)[:4]
    return v + (0.0,) * (4 - len(v))
