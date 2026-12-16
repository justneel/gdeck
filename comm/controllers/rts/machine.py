"""The UI's one handle on the controller (LinuxCNC analogue: linuxcnc.command + linuxcnc.stat).

Two kinds of input, as in LinuxCNC:
  - G-code: mdi(line) and run(program). Everything expressible in G-code goes this way
    (zero / touch off = G10 L20, offsets = G10 L2, WCS = G54.., spindle = M3/M5, go-to = G53 G0 ...).
    It goes through comm.gcode, which turns it into native lines and opcode commands.
  - Real-time controls that aren't G-code in LinuxCNC either: cycle start / feed hold / abort,
    jog, overrides, outputs, spindle on/off. These map straight to opcodes and never touch the
    G-code layer.

Plus Pi-driven routines (comm.routines: homing, probing, tool setter, manual tool change).
RTS-X runs these on the Pi too: it puts the controller in a "system mode" (0x0A) and moves it
step by step with 0x25 / 0x20, reading status codes back. run_routine() hands one control.

Single-threaded and non-blocking: call poll() often (e.g. a 10 ms GLib timeout). No threads.

Hardware-unverified heuristics are marked TODO(hw): "drained" detection, prebuffer size, MDI
completion. Anything that moves the machine gets air-cut tested with the spindle unplugged first.
"""
import re
import time
from collections import deque
from dataclasses import dataclass, field

from . import protocol as P
from . import settings as S
from ...gcode import GcodeError, ModalState
from ...gcode.actions import Command, Deferred, Line, Sync
from ...state import MANUAL_OK
from . import routine_gcode as routine_gcode_mod
from .dialect import gcode_layer

POLL_S = 0.1          # STATUS_LITE request interval (RTS-X: 100 ms)
SLOW_POLL_S = 0.5     # TODO(hw): RTS-X's rate for offsets / homed queries not yet read
IO_POLL_S = 1.0       # outputs, inputs, spindle connection
# Pre-buffering before Cycle Start: like RTS-X (USB capture 2026-11-16), send lines until the
# controller first answers NACK (buffer full: 68 / 90 lines in two jobs), then Cycle Start. Also
# start when the program has no more plain lines, or after PREBUFFER_MAX lines if no NACK comes.
PREBUFFER_MAX = 200
NACK_RETRY_S = 0.05
DRAINED = (P.MachState.IDLE, P.MachState.STARVED)
FRESH_TIMEOUT_S = 2.0   # a run-time #parameter line waits this long for position + offset replies
DRAINED_REPORTS = 2   # TODO(hw): consecutive idle/starved reports that mean "all motion done"
# Manual motion is allowed in comm.state.MANUAL_OK.
# TODO(hw): that the controller accepts motion commands in SPINDLE_ERROR and STARVED.
# Step jogs (0x20 outside system mode). The controller ignores one that arrives before it reports
# IDLE after the previous step, with no reply (USB capture 2026-11-16: 7 of 33 quick taps lost in
# RTS-X). So steps are sent one at a time: the next goes out after STEPPERS_STOPPED and then an
# IDLE status. A step that never shows motion counts as done after STEP_NO_MOTION_S of IDLE.
STEP_QUEUE_MAX = 20
STEP_NO_MOTION_S = 0.5
STEP_TIMEOUT_S = 60.0
_M0 = re.compile(r"M0+(?![\d.])")          # M0 / M00 on a wire line (not M03, M30)
NOT_STOCK = ("The controller runs grblHAL, not RealTime's firmware. Set Setup > Preferences > "
             "Controller firmware to grblHAL and restart gDeck, or start stock RTS-X once: it puts "
             "RealTime's firmware back.")


@dataclass
class Runtime:
    """What deferred Command frames may read at execution time."""
    mpos_mm: tuple
    wcs: int
    tool_offset_mm: float = 0.0   # the controller's work Z = machine Z - WCS Z - this
    machine_mm: tuple = None      # status MPOS as reported (mm), for #parameters (gcode/ngc.py)
    work_offset_mm: tuple = None  # active work offset, mm (WCS_OFFSETS_LITE)


@dataclass
class _Job:
    kind: str                                   # 'mdi' or 'program'
    queue: deque = field(default_factory=deque)  # (line_no, action)
    waiting: str = None                         # None | 'ack' | 'drain'
    sent_line: bytes = None
    retry_at: float = 0.0
    lines_since_start: int = 0                  # program lines acked since last Cycle Start
    started: bool = False                       # Cycle Start sent for the current batch
    pending_motion: bool = False                # something sent that may still be executing
    line_no: int = None
    total: int = 0                              # program: source line count
    messages: dict = field(default_factory=dict)  # line -> M0 message
    m0_sent: deque = field(default_factory=deque)  # M0 lines sent and not yet resumed past
    fresh: tuple = None                         # Deferred: (offset replies, status replies, since)


class Machine:
    def __init__(self, link, gcode=None, clock=time.monotonic, on_event=None):
        self.link, self.clock = link, clock
        self.gcode = gcode or gcode_layer()
        self.reader = P.FrameReader()
        self.modal = ModalState()          # what the controller's modal state should be
        self.status = {"state": None, "sysmode": None, "mpos": (0.0,) * 4, "feed": 0.0,
                       "target_feed": 0.0, "spindle_on": False}
        self.homed = None                  # (x, y, z, a) bools from HOMED_LITE, None until known
        self.work_offset = None            # active offset, mm, from WCS_OFFSETS_LITE
        self.jog_speed = None              # last speed sent with 0x24
        self.ident = None
        self.hardware = None               # comm.controllers.rts.settings.Hardware value from IDENT, if sent
        self.controller_settings = {}      # store key -> value, from the controller's JSON replies
        self.outputs = None                # 4 bools (OUTPUTS_LITE)
        self.inputs = None                 # 8 bools (INPUTS_LITE)
        self.home_switches = None          # 5 bools (X, Y1, Y2, Z, A)
        self.motor_errors = None
        self.probe_input = None            # probe touching (PROBE_LITE)
        self.overrides = (100, 100)        # feed %, spindle %
        self.current_line = None           # executing source line (CURRENT_LINE), program only
        self.next_tool = 0                 # TOOL_SELECT: tool the program asked for (T word)
        self.tool_offset = None            # TOOL_OFFSET, mm
        self.tool_diameter = None
        self.spindle_offset = None         # SPINDLE_OFFSET (spindle reference), mm
        self.spindle = {"connected": None, "rpm": 0, "target": 0, "load": None}   # load: % (torque)
        self.m0_pause = None               # (line, message) while a program is stopped at M0
        self._m0_ran = True                # a non-STARVED status seen since the last M0 resume
        self.job = None
        self.routine = None
        self.held = False
        self.listeners = []
        self._drained = 0
        self._offset_replies = 0           # WCS_OFFSETS_LITE / STATUS_LITE replies seen (Deferred)
        self._status_replies = 0
        self._setup = None                 # frames to send on IDENT (set_up_on_connect)
        self.motion_block = None           # reason motion is refused (e.g. settings not loaded)
        self._probe_input = "probe"
        self._steps = deque()              # queued step jogs (x, y, z, a, speed)
        self._step = None                  # in flight: {"sent": t, "stopped": bool, "moved": bool}
        self._next_poll = 0.0
        self._next_slow_poll = 0.0
        self._next_io_poll = 0.0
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
        """Raw frame: only for what stock alone has and no G-code covers (homing's switch
        handling). Never the bootloader or factory opcodes."""
        self.link.write(frame)

    # ------------------------------------------------------------ routine calls (comm.routines)
    # Routines speak G-code (routine_gcode); the rest has no G-code equivalent.

    def routine_gcode(self, line):
        """One routine line (G53 / G91 moves, G38.x, G10 L20, G43.1, M3/M4/M5) as the frames
        RTS-X sends in system mode (comm/controllers/rts/routine_gcode.py). Raises GcodeError."""
        for f in routine_gcode_mod.frames(line, self.status["mpos"], self.work_offset,
                                          self.tool_offset or 0.0, self._probe_input):
            self.link.write(f)

    def routine_mode(self, mode):
        """System mode on (P.SystemMode) or off (None)."""
        self.link.write(P.exit_system_mode() if mode is None else P.enter_system_mode(mode))

    def select_probe(self, which):
        """Which input the next G38 watches: 'probe' or 'toolsetter'."""
        self._probe_input = which

    def request_position(self):     self.link.write(P.request_mpos())
    def refresh_spindle(self):      self.link.write(P.request_spindle_current())
    def refresh_offsets(self):      self.link.write(P.request_wcs_offsets())
    def refresh_tool_offset(self):  self.link.write(P.request_tool_offset())
    def request_probe_state(self):  self.link.write(P.request_probe_state())

    def set_spindle_reference(self, mm):
        self.link.write(P.set_spindle_offset(float(mm)))

    def set_tool_diameter(self, mm):
        self.link.write(P.set_tool_diameter(float(mm)))

    def homing_routine(self, settings, axis="all", rotary=True, parked="", slow_only=False):
        """Homing is controller-specific: on stock the Pi runs the sequence
        (comm/controllers/rts/homing.py). slow_only: parked axes, slow pass only, no fallback."""
        from .homing import Homing
        return Homing(settings, axis, rotary=rotary, parked=parked, slow_only=slow_only)

    def continue_after_toolchange(self):
        """A program's tool change was skipped (same tool / changes off): carry on (stock: leave
        the system mode the M6 put it in)."""
        self.link.write(P.exit_system_mode())

    # ------------------------------------------------------------ connection

    def start(self):
        self.link.write(P.ident())
        self.link.write(P.async_on())
        self.link.write(P.request_units())
        self.link.write(P.request_current_wcs())
        self.link.write(P.request_offsets())
        self.link.write(P.request_wcs_offsets())
        self.link.write(P.request_homed())
        self.link.write(P.request_outputs())
        if self._setup is None:
            self.link.write(P.request_tool_offset())
            # No 0xDA request: the RTS-2 (fw 1.6.3) rejects it ("unsupported command"). The spindle
            # reference arrives as the echo of our own 0x77 during set-up.
        self.request_settings()

    def set_up_on_connect(self, frames):
        """Frames to send as soon as the controller answers IDENT (before start()): the controller
        settings, tool offset and spindle reference, as RTS-X does on every connect. Until they
        are sent, motion is refused and offset replies are ignored (a freshly powered controller
        reports its defaults, which must not overwrite the saved values)."""
        self._setup = list(frames)

    @property
    def setup_pending(self):
        return self._setup is not None

    def _send_setup(self):
        frames, self._setup = self._setup, None
        for f in frames:
            self.link.write(f)
        self.link.write(P.request_tool_offset())
        self._emit("controller_setup", frames=len(frames))

    # ------------------------------------------------------------ controller settings (not G-code)

    def request_settings(self):
        """Ask for every controller-held setting; replies arrive as on_event("setting", key=, value=).
        TODO(hw): RTS-X never sends 0x80 itself (the values seem to arrive unasked); confirm the reply."""
        self.link.write(P.request_all_settings())

    @property
    def stepper_drivers(self):
        """True if the controller drives stepper motors itself (microsteps, currents apply)."""
        return self.hardware == S.Hardware.STEPPER

    def set_setting(self, key, value, axis=None):
        """Change a controller-held setting: gDeck store key, value in the store's form, axis index
        for per-axis settings. Sent as 0x82 (number from settings.KEY_NUM). Refused while a job
        runs or the machine moves."""
        self._require_idle()
        number = S.KEY_NUM[key]
        self.link.write(P.modify_setting(number, axis or 0, S.to_wire(key, value)))
        self._emit("setting_sent", key=key, axis=axis, value=value)

    # ------------------------------------------------------------ G-code in

    def mdi(self, line):
        """One line of G-code, executed now. Raises GcodeError (nothing sent) or RuntimeError."""
        self._require_idle()
        acts = self.gcode.translate(line, self.modal)
        if acts:
            self.job = _Job("mdi", deque((None, a) for a in acts))
            self._emit("mdi", line=line)

    def check_program(self, lines, macros=None, rotation=0.0):
        """Translate without running: Program (steps, errors, end_state). For the Run screen's
        preflight; run() does the same check again."""
        return self.gcode.translate_program(lines, self.modal, macros=macros, rotation=rotation)

    def run(self, lines, start_line=1, skip=(), macros=None, rotation=0.0):
        """Run a program (list of lines). Translates it all first; raises GcodeError listing every
        problem before anything is sent. start_line > 1 skips earlier lines' actions but keeps
        their modal state (units, WCS, ...). skip: M codes left out (debug: no spindle / coolant).
        macros: job G-code added around the file (comm.gcode.preprocess.MACRO_KEYS)."""
        self._require_idle()
        prog = self.gcode.translate_program(lines, self.modal, skip=skip, macros=macros,
                                             rotation=rotation)
        if not prog.ok:
            raise GcodeError("program has errors:\n" + "\n".join(map(str, prog.errors)))
        q = deque()
        for n, acts in prog.steps:
            if n >= start_line:
                q.extend((n, a) for a in acts)
            # TODO: for start_line > 1, replay modal codes (units, WCS, F, S/M3) before the first line.
        self.job = _Job("program", q, total=len(lines), messages=dict(prog.messages))
        self.held = False
        self.m0_pause = None
        self.current_line = start_line - 1 if start_line > 1 else 0
        self.jog_speed = None
        self.modal = prog.end_state
        self._emit("program_start", lines=len(lines))

    # ------------------------------------------------------------ real-time controls (not G-code)

    def cycle_start(self):          self.link.write(P.cycle_start())

    def feed_hold(self):
        """0x04. While held, streaming never sends Cycle Start (it would resume the job)."""
        self.held = True
        self.link.write(P.feed_hold())
    def feed_override_up(self):     self.link.write(P.feed_override_up())
    def feed_override_down(self):   self.link.write(P.feed_override_down())
    def spindle_override_up(self):  self.link.write(P.spindle_override_up())
    def spindle_override_down(self): self.link.write(P.spindle_override_down())

    def reset_overrides(self):
        self.link.write(P.reset_overrides())
        self.overrides = (100, 100)

    def resume(self):
        """Cycle Start after a feed hold or an M0 pause."""
        self.held = False
        if self.m0_pause is not None:
            line, _msg = self.m0_pause
            self.m0_pause = None
            if self.job and self.job.m0_sent:
                self.job.m0_sent.popleft()
            self._drained = 0
            self._m0_ran = False           # the controller may still say STARVED for a poll
            self._emit("m0_resume", line=line)
        if self.job and self.job.lines_since_start:
            self.job.started = True
        self.link.write(P.cycle_start())

    def abort(self):
        self.held = False
        self.m0_pause = None
        self._steps.clear()
        # Cycle stop first, then abort, as RTS-X does: its capture of a cancel during the spindle
        # spin-up (SPINDLE_SPINWAIT) shows 0x05 + 0x03, and a bare abort didn't stop the job there
        # (owner, 2026-12-01: Abort did nothing while the spindle was spinning up).
        self.link.write(P.cycle_stop())
        self.link.write(P.abort())
        if self.routine is not None:
            r, self.routine = self.routine, None
            r.abort("Aborted")
            self._emit("routine_done", name=r.NAME, ok=False, message=r.message)
        if self.job:
            self.job = None
            self._emit("aborted")

    def _stop_routine(self, why):
        """A routine went wrong on the controller's side: stop all motion now (a queued 0x20 kept
        running as a plain move after a homing error and drove Z into its top stop, 2026-11-23),
        then end the routine with the reason."""
        r = self.routine
        if r is None:
            return
        self.routine = None
        self._steps.clear()
        self.link.write(P.cycle_stop())
        self.link.write(P.abort())
        r.fail("%s stopped: %s. All motion was stopped." % (r.NAME.capitalize(), why))
        self._emit("routine_done", name=r.NAME, ok=False, message=r.message)

    # States the controller leaves for IDLE once the problem is cleared; RTS-X then re-syncs.
    RECOVER_FROM = (P.MachState.ESTOP, P.MachState.MOTOR_ERROR, P.MachState.SPINDLE_ERROR)

    def _recover(self, state, prev):
        """What RTS-X 1.6.3 does around an E-stop (USB capture 2026-11-16):
        on ESTOP: cycle stop + abort (stop streaming, drop the job, end any routine);
        back to IDLE from ESTOP (and from the power-on SPINDLE_ERROR): cycle stop + abort + an MDI
        re-selecting the active work coordinate system ('>G54')."""
        if state == P.MachState.ESTOP:
            self.link.write(P.cycle_stop())
            self.abort()
            self._emit("estop")
        elif state == P.MachState.IDLE and prev in self.RECOVER_FROM:
            self.link.write(P.cycle_stop())
            self.link.write(P.abort())
            self.link.write(P.mdi("G%d" % (54 + int(self.modal.wcs or 0))))
            self._emit("recovered", previous=prev)

    def home(self, axis):
        """0x10: tell the controller which axis is being homed (RTS-X requestHoming). The homing
        itself is comm.controllers.rts.homing; this alone doesn't move anything."""
        self._require_idle()
        self.link.write(P.home_axis(P.AXES.index(axis)))

    def jog_by(self, x, y, z, a, speed):
        """0x20: one step on several axes at once (diagonals), distances in controller units.
        Sent now if no step is moving, else queued and sent when the previous one has finished
        (see STEP_QUEUE_MAX). Raises RuntimeError when manual motion isn't allowed or the queue
        is full."""
        self._require_manual()
        step = (float(x), float(y), float(z), float(a), float(speed))
        if self._step is None:
            self._send_step(step)
        elif len(self._steps) >= STEP_QUEUE_MAX:
            raise RuntimeError("Too many steps queued")
        else:
            self._steps.append(step)

    @property
    def steps_pending(self):
        """Step jogs not finished yet: the one moving plus the queued ones."""
        return len(self._steps) + (self._step is not None)

    def cancel_steps(self):
        """Forget queued steps (the one already moving finishes)."""
        self._steps.clear()

    def _merged_steps(self):
        """All queued taps as one move (vector sum, first tap's speed): the controller can't extend
        a running move and stops between moves, so one follow-up move means one stop, not one per
        tap. Empties the queue."""
        steps = list(self._steps)
        self._steps.clear()
        total = [sum(s[i] for s in steps) for i in range(4)]
        return tuple(total) + (steps[0][4],)

    def _send_step(self, step):
        self._step = {"sent": self.clock(), "stopped": False, "moved": False}
        self.link.write(P.jog_distance(*step))

    def _step_progress(self, st=None, stopped=False):
        """Called on STEPPERS_STOPPED and on every STATUS_LITE while a step is in flight."""
        s = self._step
        if s is None:
            return
        if stopped:
            s["stopped"] = True
            return
        if st["state"] == P.MachState.SYSTEM_CTRL:     # (mode byte alone can be stale: 2026-11-23)
            s["moved"] = True
            return
        age = self.clock() - s["sent"]
        done = st["state"] in MANUAL_OK and (s["stopped"] or (not s["moved"] and age >= STEP_NO_MOTION_S))
        if not done and age < STEP_TIMEOUT_S:
            return
        self._step = None
        if self._steps:
            try:
                self._require_manual()
            except RuntimeError:
                self._steps.clear()           # e.g. a job or routine started, or an alarm
                self._emit("steps_done")
                return
            self._send_step(self._merged_steps())
        else:
            self._emit("steps_done")

    def jog_increment(self, axis, distance, speed):
        d = [0.0] * 4
        d[P.AXES.index(axis)] = distance
        self.jog_by(*d, speed)

    def set_jog_speed(self, speed, force=False):
        """0x24: the speed jog_continuous fractions scale (controller units / min). Refused while a
        program or routine runs, so a jog setting can never change the speed of a job.
        force=True sends it even if it's the last value we sent: the controller may have changed
        it since (RTS-X shows Fast but jogs slow after a run until Fast is tapped again)."""
        self._require_manual()
        if force or speed != self.jog_speed:
            self.link.write(P.set_jog_speed(float(speed)))
            self.jog_speed = speed

    def jog_continuous(self, x=0.0, y=0.0, z=0.0, a=0.0):
        """0x21: each axis -1..1 as a fraction of set_jog_speed(); all zero stops (jog_stop)."""
        if any((x, y, z, a)):
            self._require_manual()
        self.link.write(P.jog_velocity(x, y, z, a))

    def jog_stop(self):
        """Velocity zero (0x21). Not sent while a routine or job drives the machine: a 0x21 switches
        the controller into velocity-jog mode, which knocked a homing run out of homing mode
        (2026-11-23, owner's machine)."""
        self._steps.clear()
        if self.busy:
            return
        self.link.write(P.jog_velocity(0.0, 0.0, 0.0, 0.0))

    def reset_motor(self, driver):
        """0x07: clear a closed-loop motor error (driver = P.MOTORS index). Allowed any time, as in
        RTS-X's motor error dialog; the controller then forgets which axes were homed."""
        self.link.write(P.motor_reset(driver))
        self.link.write(P.request_motor_errors())

    def reset_motors(self, drivers):
        """Reset all: 0x07 for each driver in error."""
        for d in drivers:
            self.link.write(P.motor_reset(d))
        self.link.write(P.request_motor_errors())

    def set_output(self, n, on):
        """0x30: output n (0..3). Allowed any time, as RTS-X's I/O toggles are."""
        self.link.write(P.set_output(n, on))
        self.link.write(P.request_outputs())

    def spindle_on(self, rpm, reverse=False):
        """Manual spindle (as RTS-X: frequency, then forward/reverse)."""
        self._require_manual()
        self.link.write(P.spindle_frequency(float(rpm)))
        self.link.write(P.spindle_reverse() if reverse else P.spindle_forward())

    def spindle_off(self):
        self.link.write(P.spindle_off())

    def spindle_release(self):
        """Program asked the user to switch a manual spindle on/off; the user did: carry on."""
        self.link.write(P.spindle_release())

    def set_tool_offset(self, mm):
        self.link.write(P.set_tool_offset(float(mm)))
        self.link.write(P.request_tool_offset())

    # ------------------------------------------------------------ routines (Pi-driven, system mode)

    def run_routine(self, routine, during_job=False):
        """Start a comm.routines routine. Only one at a time; needs the machine idle unless
        during_job (the tool change a program asks for with M6)."""
        if self.routine is not None:
            raise RuntimeError("%s is still running" % self.routine.NAME)
        if not during_job:
            self._require_idle()
        self.jog_speed = None
        self.routine = routine
        routine.attach(self)
        self._emit("routine_start", name=routine.NAME)
        routine.step(self.clock())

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
        if data and self.ident is None and (b"[VER:" in data or b"GrblHAL" in data or b"Grbl " in data):
            # grblHAL is on the controller, not RealTime's firmware.
            if self.motion_block != NOT_STOCK:
                self.motion_block = NOT_STOCK
                self._emit("wrong_firmware", expected="stock")
        if data:
            for kind, payload in self.reader.feed(data):
                self._on_frame(kind, payload)
        if now >= self._next_poll:
            self._next_poll = now + POLL_S
            self.link.write(P.request_status_lite())
            if self.program_running:
                self.link.write(P.request_current_line())
        if now >= self._next_slow_poll:
            self._next_slow_poll = now + SLOW_POLL_S
            self.link.write(P.request_wcs_offsets())
            self.link.write(P.request_homed())
            # Driver alarms (owner, 2026-12-14): a loose Y plug made the motor jump and its red
            # light come on, but the controller never went to MOTOR_ERROR and sent no 0xBE, so
            # nothing showed. Ask for the mask ourselves; whether it follows the live alarm
            # inputs is unverified on the machine.
            self.link.write(P.request_motor_errors())
            # No 0xB1 here: OVERRIDES_LITE is pushed by the controller after each override change,
            # and the real RTS-2 (fw 1.6.3) answers a 0xB1 request with "unsupported command".
        if now >= self._next_io_poll:
            self._next_io_poll = now + IO_POLL_S
            self.link.write(P.request_outputs())
            self.link.write(P.request_spindle_state())
        if self.job:
            self._advance(now)
        if self.routine is not None:
            r = self.routine
            r.step(now)
            if r.finished and self.routine is r:
                self.routine = None
                self._emit("routine_done", name=r.NAME, ok=r.ok, message=r.message)

    def _require_ready(self):
        if self._setup is not None:
            raise RuntimeError("controller not set up yet")
        if self.motion_block:
            raise RuntimeError(self.motion_block)

    def _require_idle(self):
        self._require_ready()
        if self.job or self.routine is not None:
            raise RuntimeError("machine is busy")
        if self.status["state"] not in MANUAL_OK:
            raise RuntimeError(f"machine not ready ({self.status['state']})")

    def _require_manual(self):
        """Jogging: like _require_idle, but a jog already in progress is fine."""
        self._require_ready()
        if self.job or self.routine is not None:
            raise RuntimeError("jogging is disabled while a program is running")
        st = self.status["state"]
        if st not in MANUAL_OK and self.status.get("sysmode") not in (
                P.SysMode.JOG_DISTANCE, P.SysMode.JOG_SPEED):
            raise RuntimeError(f"machine not ready ({st})")

    def _runtime(self):
        mpos = tuple(self.modal.to_mm(a, v) for a, v in zip(P.AXES, self.status["mpos"]))
        return Runtime(mpos_mm=mpos, wcs=self.modal.wcs, tool_offset_mm=self.tool_offset or 0.0,   # TODO(hw): MPOS units in G20
                       machine_mm=tuple(self.status["mpos"]), work_offset_mm=self.work_offset)

    def _advance(self, now):
        job = self.job
        while job.queue or job.waiting:
            if job.waiting == "ack":
                if now < job.retry_at or job.retry_at == 0.0:
                    return
                self.link.write(job.sent_line)          # resend after NACK
                job.retry_at = 0.0
                return
            if job.waiting == "drain":
                if self._drained < DRAINED_REPORTS or self.m0_pause is not None:
                    return          # stopped at M0 isn't "finished": lines after it are still queued
                job.waiting, job.pending_motion, job.started = None, False, False
                job.lines_since_start = 0
                continue
            line_no, act = job.queue[0]
            job.line_no = line_no
            if isinstance(act, Line):
                if job.kind == "mdi":
                    job.queue.popleft()
                    self.link.write(P.mdi(act.text))
                    self._wait_drain(job)
                    return
                # RTS-X streams preprocessed lines as "N<source line><code>", so the
                # controller's CURRENT_LINE reply is the source line. Confirmed by USB capture
                # (2026-11-16): N = 1-based file line, 0xD7 counted 17 -> 840 through a job.
                job.sent_line = P.program_line("N%d%s" % (line_no, act.text))
                self.link.write(job.sent_line)
                job.waiting, job.retry_at = "ack", 0.0
                return
            if isinstance(act, Sync):
                job.queue.popleft()
                if job.pending_motion:
                    self._kick(job)
                    self._wait_drain(job)
                    return
                continue
            if isinstance(act, Deferred):
                if act.sync and not self._fresh(job, now):
                    return
                job.queue.popleft()
                try:
                    acts = act.resolve(self._runtime())
                except GcodeError as e:
                    self._fail_job("line %s: %s (%s)" % (line_no, e.msg, act.describe), line_no)
                    return
                job.queue.extendleft((line_no, a) for a in reversed(acts))
                self._emit("run_time_line", line=line_no, source=act.describe,
                           sent=[getattr(a, "text", getattr(a, "describe", "")) for a in acts])
                continue
            if isinstance(act, Command):
                job.queue.popleft()
                self.link.write(act.build(self._runtime()))
                self._emit("command", line=line_no, what=act.describe)
                if act.refresh_offsets:
                    self.link.write(P.request_offsets())
                    self.link.write(P.request_wcs_offsets())
                continue
        # queue empty, nothing outstanding
        if job.kind == "program" and job.pending_motion:
            self._kick(job)
            self._wait_drain(job)
            job.pending_motion = False
            return
        self.job = None
        self._emit("done", job=job.kind)

    def _fresh(self, job, now):
        """A run-time line that reads the machine: everything before it has finished and the
        position and work offset were read again since. False = still waiting."""
        if job.pending_motion:
            self._kick(job)
            self._wait_drain(job)
            return False
        if job.fresh is None:
            job.fresh = (self._offset_replies, self._status_replies, now)
            self.link.write(P.request_wcs_offsets())
            self.link.write(P.request_status_lite())
            return False
        offs, stats, since = job.fresh
        if self._offset_replies > offs and self._status_replies > stats:
            job.fresh = None
            return True
        if now - since > FRESH_TIMEOUT_S:
            job.fresh = None
            self._fail_job("the controller didn't report its position in time", job.line_no)
        return False

    def _fail_job(self, text, line):
        """Stop a job gDeck can't carry on with (a run-time line can't be worked out)."""
        self.held = False
        self.m0_pause = None
        self.link.write(P.cycle_stop())
        self.link.write(P.abort())
        self.job = None
        self._emit("error", code=None, text=text, line=line)

    def _kick(self, job):
        if self.held:
            return
        if not job.started and job.lines_since_start:
            self.link.write(P.cycle_start())
            job.started = True

    def _wait_drain(self, job):
        job.waiting = "drain"
        self._drained = 0

    # ------------------------------------------------------------ replies

    def _on_frame(self, kind, data):
        R = P.Reply
        if kind == R.IDENT:
            info = P.decode_ident(data)
            self.ident = info["text"]
            if info["hardware"] is not None:
                self.hardware = info["hardware"]
            self._emit("ident", text=self.ident, hardware=self.hardware)
            if self._setup is not None:
                self._send_setup()
        elif kind == R.JSON:
            msg = P.decode_json(data)
            if msg and msg.get("msgType") == "settings":
                self._on_setting(msg.get("parameter"), msg.get("value"))
        elif kind == R.STATUS_LITE:
            st = P.decode_status_lite(data)
            if st:
                prev = self.status.get("state")
                self.status.update(st)
                self._status_replies += 1
                self._drained = self._drained + 1 if st["state"] in DRAINED else 0
                job = self.job
                if st["state"] != P.MachState.STARVED:
                    self._m0_ran = True
                if (job and job.kind == "program" and job.m0_sent and self._m0_ran
                        and st["state"] == P.MachState.STARVED):
                    # Stopped at an M0 that was sent (PAUSE_STARTED may come after this status):
                    # never treat it as running dry, or the next Cycle Start would skip the pause.
                    self._m0_paused()
                elif (job and job.kind == "program" and job.started and job.waiting != "drain"
                        and st["state"] == P.MachState.STARVED):
                    # Ran dry mid-stream (RTS-X: back to pre-buffering, then Cycle Start again).
                    job.started, job.lines_since_start = False, 0
                if (prev is None and st["state"] == P.MachState.SYSTEM_CTRL and not st.get("feed")
                        and self.routine is None and self.job is None):
                    # Connected to a controller left in system mode with nothing moving (e.g. a
                    # rejected step jog before a restart): leave it, as every RTS-X routine does.
                    self.link.write(P.exit_system_mode())
                if st["state"] != prev:
                    if st["state"] == P.MachState.MOTOR_ERROR:
                        self.link.write(P.request_motor_errors())    # which motor(s)
                        if self.routine is not None:
                            self._stop_routine("a motor reported an error (stall or driver fault)")
                    self._emit("state", state=st["state"], previous=prev)
                    self._recover(st["state"], prev)
                self._step_progress(st)
        elif kind == R.STATUS_CODE and data:
            self._on_status_code(data[0])
        elif kind == R.ERROR_CODE and data:
            code, err_line = P.decode_error(data)
            line = self.job.line_no if self.job else err_line
            text = P.ERRORS.get(code, f"error {code}")
            jog = self._step is not None and self.job is None and self.routine is None
            self._emit("error", code=code, text=text, line=line, jog=jog)
            if jog:
                # A rejected step jog (e.g. travel exceeded): the controller stays in system mode
                # (mode 5) and never reports the step finished (owner's machine, 2026-11-23). Drop
                # it and the queue, and leave system mode so the next jog works.
                self._step = None
                self._steps.clear()
                self.link.write(P.exit_system_mode())
                self._emit("steps_done")
            if self.routine is not None:
                self._stop_routine("the controller reported \"%s\"" % text)
            if self.job:
                self.job = None          # stop sending; the controller decides what it stops
        elif kind == R.WCS_OFFSETS_LITE:
            off = P.decode_wcs_offsets(data)
            if off is not None:
                self._offset_replies += 1
            if off is not None and off != self.work_offset:
                self.work_offset = off
                self._emit("offsets", offset=off)
        elif kind == R.HOMED_LITE:
            homed = P.decode_homed(data)
            if homed is not None and homed != self.homed:
                self.homed = homed
                self._emit("homed", homed=homed)
        elif kind == R.UNITS_LITE:
            units = P.decode_units(data)      # decoding from RTS-X; TODO(hw): confirm on the wire
            if units and not self.job:
                self.modal.units = units
        elif kind == R.CURRENT_WCS:
            wcs = P.decode_current_wcs(data)  # decoding from RTS-X; TODO(hw): confirm on the wire
            if wcs is not None and wcs < 6 and not self.job:
                self.modal.wcs = wcs
        elif kind == R.OUTPUTS_LITE:
            out = P.decode_outputs(data)
            if out is not None and out != self.outputs:
                self.outputs = out
                self._emit("outputs", outputs=out)
        elif kind == R.INPUTS_LITE:
            self.inputs = P.decode_inputs(data)
        elif kind == R.HOME_SWITCHES:
            sw = P.decode_home_switches(data)
            if sw is not None:
                self.home_switches = sw
                self._emit("home_switches", switches=sw)
        elif kind == R.MOTOR_ERRORS_LITE:
            errs = P.decode_motor_errors(data)
            if errs is not None and errs != self.motor_errors:
                self.motor_errors = errs
                self._emit("motor_errors", errors=errs)
        elif kind == R.PROBE_LITE:
            self.probe_input = bool(data[0]) if data else None
        elif kind == R.OVERRIDES_LITE:
            ov = P.decode_overrides(data)
            if ov:
                self.overrides = ov
        elif kind == R.CURRENT_LINE:
            n = P.decode_i32(data)
            if n is not None and n >= 0:
                self.current_line = n
        elif kind == R.MPOS_LITE:
            mpos = P.decode_mpos(data)
            if mpos is not None:
                self.status["mpos"] = mpos
                self._emit("mpos", mpos=mpos)
        elif kind == R.TOOL_SELECT:
            n = P.decode_i32(data)
            if n is not None:
                self.next_tool = n
                self._emit("tool_select", tool=n)
        elif kind == R.TOOL_OFFSET:
            if self._setup is None:
                self.tool_offset = P.decode_f32(data)
                self._emit("tool_offset", mm=self.tool_offset)
        elif kind == R.SPINDLE_OFFSET:
            if self._setup is None:
                self.spindle_offset = P.decode_f32(data)
                self._emit("spindle_offset", mm=self.spindle_offset)
        elif kind == R.TOOLSET_RESULT:
            self._emit("toolset_result", z=P.decode_f32(data))
        elif kind == R.SPINDLE_STATE and data:
            self.spindle["connected"] = bool(data[0])
        elif kind == R.TOOL_DIAMETER:
            self.tool_diameter = P.decode_f32(data)
        elif kind == R.SPINDLE_CURRENT:
            rpm = P.decode_spindle_current(data)
            if rpm is not None:
                self.spindle["rpm"] = rpm
            load = P.decode_spindle_load(data)
            if load is not None:
                self.spindle["load"] = load
        elif kind == R.PAUSE_STARTED:
            self._m0_paused()
        elif kind == R.SPINDLE_TARGET:
            t = P.decode_spindle_target(data)
            if t is not None:
                self.spindle["target"] = t

    def _m0_paused(self):
        """The program stopped at an M0 (RTS-X: PAUSE_STARTED, then Start resumes with Cycle Start).
        Held until resume(): nothing sends Cycle Start meanwhile."""
        job = self.job
        if self.m0_pause is not None or job is None or job.kind != "program":
            return
        line = job.m0_sent[0] if job.m0_sent else (self.current_line or 0)
        self.m0_pause = (line, job.messages.get(line, ""))
        self.held = True
        self._emit("m0_pause", line=line, message=self.m0_pause[1])

    def _on_setting(self, parameter, value):
        spec = S.JSON_PARAMS.get(parameter)
        if not spec:
            return                         # junction, arc, probe, serial_num, ...: not used yet
        key, kind = spec
        try:
            value = S.convert_json(kind, value)
        except (TypeError, ValueError):
            self._emit("bad_setting", parameter=parameter, value=value)
            return
        self.controller_settings[key] = value
        self._emit("setting", key=key, value=value)

    def _on_status_code(self, code):
        job = self.job
        St = P.Status
        if code == St.PLANNER_ACK and job and job.waiting == "ack":
            line_no, act = job.queue.popleft()
            if job.kind == "program" and isinstance(act, Line) and _M0.search(act.text):
                job.m0_sent.append(line_no)          # in the controller's buffer now
            job.waiting = None
            job.pending_motion = True
            job.lines_since_start += 1
            nxt = job.queue[0][1] if job.queue else None
            if not job.started and (job.lines_since_start >= PREBUFFER_MAX or not isinstance(nxt, Line)):
                self._kick(job)
        elif code == St.PLANNER_NACK and job and job.waiting == "ack":
            job.retry_at = self.clock() + NACK_RETRY_S
            if not job.started and job.lines_since_start:
                self._kick(job)                  # buffer full: start, as RTS-X does
        elif code == St.PROGRAM_END:
            self._emit("program_end")
        elif code == St.TOOLCHANGE_REQUEST:
            self._emit("toolchange_request", tool=self.next_tool)
        elif code == St.PROBE_SUCCESS:
            self._emit("probe", ok=True)
        elif code == St.PROBE_FAIL:
            self._emit("probe", ok=False)
        elif code == St.TOOLSET_SUCCESS:
            self._emit("toolset", ok=True)
        elif code == St.TOOLSET_FAIL:
            self._emit("toolset", ok=False)
        elif code == St.STEPPERS_STARTED:
            self._emit("steppers", running=True)
        elif code == St.STEPPERS_STOPPED:
            self._step_progress(stopped=True)
            if self._step is not None and self._steps:
                # Steps are waiting: ask for status now rather than at the next 100 ms poll, so the
                # next one goes out as soon as the controller reports IDLE (smoother double taps).
                self.link.write(P.request_status_lite())
            self._emit("steppers", running=False)
        elif code == St.STEPPERS_ERROR:
            self._emit("steppers", running=False, error=True)
