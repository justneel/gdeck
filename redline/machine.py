"""The UI's one handle on the controller (LinuxCNC analogue: linuxcnc.command + linuxcnc.stat).

Two kinds of input, as in LinuxCNC:
  - G-code: mdi(line) and run(program). Everything expressible in G-code goes this way
    (zero / touch off = G10 L20, offsets = G10 L2, WCS = G54.., spindle = M3/M5, go-to = G53 G0 ...).
    It goes through redline.gcode, which turns it into native lines and opcode commands.
  - Real-time controls that aren't G-code in LinuxCNC either: cycle start / feed hold / abort,
    jog, home, overrides. These map straight to opcodes and never touch the G-code layer.

Single-threaded and non-blocking: call poll() often (e.g. a 10 ms GLib timeout). No threads.

Hardware-unverified heuristics are marked TODO(hw): "drained" detection, prebuffer size, MDI
completion. Anything that moves the machine gets air-cut tested with the spindle unplugged first.
"""
import time
from collections import deque
from dataclasses import dataclass, field

from . import protocol as P
from . import settings as S
from .gcode import GcodeError, GcodeLayer, ModalState
from .gcode.actions import Command, Line, Sync

POLL_S = 0.1          # STATUS_LITE request interval (RTS-X: 100 ms)
SLOW_POLL_S = 0.5     # TODO(hw): RTS-X's rate for offsets / homed queries not yet read
PREBUFFER = 8         # TODO(hw): lines acked before Cycle Start; RTS-X's value not yet read
NACK_RETRY_S = 0.05
DRAINED = (P.MachState.IDLE, P.MachState.STARVED)
DRAINED_REPORTS = 2   # TODO(hw): consecutive idle/starved reports that mean "all motion done"


@dataclass
class Runtime:
    """What deferred Command frames may read at execution time."""
    mpos_mm: tuple
    wcs: int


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


class Machine:
    def __init__(self, link, gcode=None, clock=time.monotonic, on_event=None):
        self.link, self.clock = link, clock
        self.gcode = gcode or GcodeLayer()
        self.reader = P.FrameReader()
        self.modal = ModalState()          # what the controller's modal state should be
        self.status = {"state": None, "sysmode": None, "mpos": (0.0,) * 4}
        self.homed = None                  # (x, y, z, a) bools from HOMED_LITE, None until known
        self.work_offset = None            # active offset, mm, from WCS_OFFSETS_LITE
        self.jog_speed = None              # last speed sent with 0x24
        self.ident = None
        self.hardware = None               # redline.settings.Hardware value from IDENT, if sent
        self.controller_settings = {}      # store key -> value, from the controller's JSON replies
        self.job = None
        self._drained = 0
        self._next_poll = 0.0
        self._next_slow_poll = 0.0
        self.on_event = on_event or (lambda kind, **info: None)

    # ------------------------------------------------------------ connection

    def start(self):
        self.link.write(P.ident())
        self.link.write(P.async_on())
        self.link.write(P.request_units())
        self.link.write(P.request_current_wcs())
        self.link.write(P.request_offsets())
        self.link.write(P.request_wcs_offsets())
        self.link.write(P.request_homed())
        self.request_settings()

    # ------------------------------------------------------------ controller settings (not G-code)

    def request_settings(self):
        """Ask for every controller-held setting; replies arrive as on_event("setting", key=, value=).
        TODO(hw): RTS-X never sends 0x80 itself (the values seem to arrive unasked); confirm the reply."""
        self.link.write(P.request_all_settings())

    def set_setting(self, number, axis, value):
        """0x82, as RTS-X sends it from its Settings screen. Refused while a job runs or the machine
        moves. Changes motion behaviour: air-cut test after changing motor settings."""
        self._require_idle()
        self.link.write(P.modify_setting(number, axis, value))
        self.on_event("setting_sent", number=int(number), axis=axis, value=value)

    # ------------------------------------------------------------ G-code in

    def mdi(self, line):
        """One line of G-code, executed now. Raises GcodeError (nothing sent) or RuntimeError."""
        self._require_idle()
        acts = self.gcode.translate(line, self.modal)
        if acts:
            self.job = _Job("mdi", deque((None, a) for a in acts))
            self.on_event("mdi", line=line)

    def run(self, lines, start_line=1):
        """Run a program (list of lines). Translates it all first; raises GcodeError listing every
        problem before anything is sent. start_line > 1 skips earlier lines' actions but keeps
        their modal state (units, WCS, ...)."""
        self._require_idle()
        prog = self.gcode.translate_program(lines, self.modal)
        if not prog.ok:
            raise GcodeError("program has errors:\n" + "\n".join(map(str, prog.errors)))
        q = deque()
        for n, acts in prog.steps:
            if n >= start_line:
                q.extend((n, a) for a in acts)
            # TODO: for start_line > 1, replay modal codes (units, WCS, F, S/M3) before the first line.
        self.job = _Job("program", q)
        self.modal = prog.end_state
        self.on_event("program_start", lines=len(lines))

    # ------------------------------------------------------------ real-time controls (not G-code)

    def cycle_start(self):          self.link.write(P.cycle_start())
    def feed_hold(self):            self.link.write(P.feed_hold())
    def feed_override_up(self):     self.link.write(P.feed_override_up())
    def feed_override_down(self):   self.link.write(P.feed_override_down())
    def spindle_override_up(self):  self.link.write(P.spindle_override_up())
    def spindle_override_down(self): self.link.write(P.spindle_override_down())
    def reset_overrides(self):      self.link.write(P.reset_overrides())

    def abort(self):
        self.link.write(P.abort())
        if self.job:
            self.job = None
            self.on_event("aborted")

    def home(self, axis):
        self._require_idle()
        self.link.write(P.home_axis(P.AXES.index(axis)))

    def jog_by(self, x, y, z, a, speed):
        """0x20: one step on several axes at once (diagonals), distances in controller units."""
        self._require_idle()
        self.link.write(P.jog_distance(float(x), float(y), float(z), float(a), float(speed)))

    def jog_increment(self, axis, distance, speed):
        self._require_idle()
        d = [0.0] * 4
        d[P.AXES.index(axis)] = distance
        self.link.write(P.jog_distance(*d, speed))

    def set_jog_speed(self, speed):
        """0x24: the speed jog_continuous fractions scale (controller units / min)."""
        if speed != self.jog_speed:
            self.link.write(P.set_jog_speed(float(speed)))
            self.jog_speed = speed

    def jog_continuous(self, x=0.0, y=0.0, z=0.0, a=0.0):
        """0x21: each axis -1..1 as a fraction of set_jog_speed(); all zero stops (jog_stop)."""
        self.link.write(P.jog_velocity(x, y, z, a))

    def jog_stop(self):
        self.link.write(P.jog_velocity(0.0, 0.0, 0.0, 0.0))

    # ------------------------------------------------------------ driving

    @property
    def busy(self):
        return self.job is not None

    def poll(self):
        now = self.clock()
        data = self.link.read()
        if data:
            for kind, payload in self.reader.feed(data):
                self._on_frame(kind, payload)
        if now >= self._next_poll:
            self._next_poll = now + POLL_S
            self.link.write(P.request_status_lite())
        if now >= self._next_slow_poll:
            self._next_slow_poll = now + SLOW_POLL_S
            self.link.write(P.request_wcs_offsets())
            self.link.write(P.request_homed())
        if self.job:
            self._advance(now)

    def _require_idle(self):
        if self.job:
            raise RuntimeError("machine is busy")
        if self.status["state"] not in (P.MachState.IDLE, None):
            raise RuntimeError(f"machine not ready ({self.status['state']})")

    def _runtime(self):
        mpos = tuple(self.modal.to_mm(a, v) for a, v in zip(P.AXES, self.status["mpos"]))
        return Runtime(mpos_mm=mpos, wcs=self.modal.wcs)   # TODO(hw): MPOS units in G20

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
                if self._drained < DRAINED_REPORTS:
                    return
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
                job.sent_line = P.program_line(act.text)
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
            if isinstance(act, Command):
                job.queue.popleft()
                self.link.write(act.build(self._runtime()))
                self.on_event("command", line=line_no, what=act.describe)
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
        self.on_event("done", job=job.kind)

    def _kick(self, job):
        if not job.started and job.lines_since_start:
            self.link.write(P.cycle_start())
            job.started = True

    def _wait_drain(self, job):
        job.waiting = "drain"
        self._drained = 0

    # ------------------------------------------------------------ replies

    def _on_frame(self, kind, data):
        if kind == P.Reply.IDENT:
            info = P.decode_ident(data)
            self.ident = info["text"]
            if info["hardware"] is not None:
                self.hardware = info["hardware"]
            self.on_event("ident", text=self.ident, hardware=self.hardware)
        elif kind == P.Reply.JSON:
            msg = P.decode_json(data)
            if msg and msg.get("msgType") == "settings":
                self._on_setting(msg.get("parameter"), msg.get("value"))
        elif kind == P.Reply.STATUS_LITE:
            st = P.decode_status_lite(data)
            if st:
                self.status.update(st)
                self._drained = self._drained + 1 if st["state"] in DRAINED else 0
                job = self.job
                if (job and job.kind == "program" and job.started and job.waiting != "drain"
                        and st["state"] == P.MachState.STARVED):
                    # Ran dry mid-stream (RTS-X: back to pre-buffering, then Cycle Start again).
                    job.started, job.lines_since_start = False, 0
        elif kind == P.Reply.STATUS_CODE and data:
            self._on_status_code(data[0])
        elif kind == P.Reply.ERROR_CODE and data:
            code = data[0]
            line = self.job.line_no if self.job else None
            self.on_event("error", code=code, text=P.ERRORS.get(code, f"error {code}"), line=line)
            if self.job:
                self.job = None          # stop sending; the controller decides what it stops
        elif kind == P.Reply.WCS_OFFSETS_LITE:
            off = P.decode_wcs_offsets(data)
            if off is not None and off != self.work_offset:
                self.work_offset = off
                self.on_event("offsets", offset=off)
        elif kind == P.Reply.HOMED_LITE:
            homed = P.decode_homed(data)
            if homed is not None and homed != self.homed:
                self.homed = homed
                self.on_event("homed", homed=homed)
        elif kind == P.Reply.UNITS_LITE:
            units = P.decode_units(data)      # decoding from RTS-X; TODO(hw): confirm on the wire
            if units and not self.job:
                self.modal.units = units
        elif kind == P.Reply.CURRENT_WCS:
            wcs = P.decode_current_wcs(data)  # decoding from RTS-X; TODO(hw): confirm on the wire
            if wcs is not None and wcs < 6 and not self.job:
                self.modal.wcs = wcs

    def _on_setting(self, parameter, value):
        spec = S.JSON_PARAMS.get(parameter)
        if not spec:
            return                         # junction, arc, probe, serial_num, ...: not used yet
        key, kind = spec
        try:
            value = S.convert_json(kind, value)
        except (TypeError, ValueError):
            self.on_event("bad_setting", parameter=parameter, value=value)
            return
        self.controller_settings[key] = value
        self.on_event("setting", key=key, value=value)

    def _on_status_code(self, code):
        job = self.job
        if code == P.Status.PLANNER_ACK and job and job.waiting == "ack":
            job.queue.popleft()
            job.waiting = None
            job.pending_motion = True
            job.lines_since_start += 1
            nxt = job.queue[0][1] if job.queue else None
            if not job.started and (job.lines_since_start >= PREBUFFER or not isinstance(nxt, Line)):
                self._kick(job)
        elif code == P.Status.PLANNER_NACK and job and job.waiting == "ack":
            job.retry_at = self.clock() + NACK_RETRY_S
        elif code == P.Status.PROGRAM_END:
            self.on_event("program_end")
