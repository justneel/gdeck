"""A fake controller for tests and for running the UI on a desktop. Speaks the wire protocol
(comm.controllers.rts.protocol) well enough to exercise the Machine executor and the Pi-side routines; it
does not interpret G-code beyond the bits below.

What it models (all instant or per status poll, none of it is the real firmware's behaviour):
  - streaming (0x41 ACK/NACK, Cycle Start, STARVED), MDI absolute G0 moves, feed hold / resume,
    CURRENT_LINE from the N number of the executing line, T words (TOOL_SELECT), M6 (stops with
    TOOLCHANGE_REQUEST until system mode is left), M0 (STARVED + PAUSE_STARTED until Cycle Start),
    M2/M30 (PROGRAM_END);
  - system mode (0x0A / 0x0B), 0x25 / 0x20 moves with STEPPERS_STARTED / STOPPED;
  - manual step jogs (0x20 outside system mode) as captured on the real controller (2026-11-16):
    SYSTEM_CTRL / JOG_DISTANCE while moving (12.7 mm per poll, the 7620 mm/min rapid), then
    STEPPERS_STOPPED (no STARTED), then IDLE one poll later. A 0x20 that arrives before that IDLE
    is ignored without a reply, as the real one does;
  - homing: after 0x10 the next move toward the switch "hits" it (homed, home switch on);
  - probe / tool setter: when armed (0x60 / 0x61), a move along one axis stops at the contact
    from `contacts` (machine coordinate per axis and direction, or a function of the start
    position), or `probe_travel` mm in;
  - outputs (0x30 / 0xBA), overrides, spindle state.
"""
import json
import re
import struct

from . import protocol as P
from . import settings as S

# What the fake reports for 0x80 (values from a factory 1.6.3 Onefinity Journeyman config).
FAKE_SETTINGS = {
    "steps": [125.0, 125.0, 200.0, 38.889],
    "max_v": [15240.0, 15240.0, 7620.0, 21600.0],
    "accel": [1800000.0, 1800000.0, 1800000.0, 750000.0],
    "min_travel": [0.0, 0.0, 0.0, -720.0],
    "max_travel": [1227.0, 1228.0, -160.0, 720.0],
    "home_pos": [0.0, 0.0, 0.0, 0.0],
    "inverted": [1, 1, 1, 0],
    "spindle_mode": 255,
    "spindle_delay": 0,
    "pwm_freq": 1000,
    "pwm_max": 1000,
}
_PER_AXIS = {S.Num.AXIS_REVERSED: "inverted", S.Num.MAX_VELOCITY: "max_v", S.Num.ACCELERATION: "accel",
             S.Num.MIN_TRAVEL: "min_travel", S.Num.MAX_TRAVEL: "max_travel", S.Num.RESOLUTION: "steps",
             S.Num.HOME_POSITION: "home_pos"}
_SINGLE = {S.Num.SPINDLE_MODE: "spindle_mode", S.Num.SPINDLE_DELAY: "spindle_delay",
           S.Num.PWM_FREQUENCY: "pwm_freq", S.Num.PWM_MAX: "pwm_max"}
# Home switch bits per axis (RTS-X: 0 X, 1 Y1, 2 Y2, 3 Z, 4 A).
_SWITCH_BITS = {0: (0,), 1: (1, 2), 2: (3,), 3: (4,)}


class FakeController:
    """Use as a link: Machine(FakeController()). Records every frame it receives in `rx`."""

    def __init__(self, nack_every=0, lines_per_poll=4):
        self.rx = []                 # (opcode, payload) in arrival order
        self.out = bytearray()
        self.state = P.MachState.IDLE
        self.sysmode = P.SysMode.IDLE
        self.mpos = [0.0, 0.0, 0.0, 0.0]
        self.buffer = []             # program lines accepted, not yet "executed"
        self.executed = []           # executed program / MDI lines, without the N number
        self.mdi_busy = 0
        self.nack_every, self._n = nack_every, 0
        self.lines_per_poll = lines_per_poll
        self.capacity = 80           # planner lines before NACK (captures: 68 and 90)
        self.settings = json.loads(json.dumps(FAKE_SETTINGS))
        self.hardware = None         # Hardware 1/2: answer IDENT in the binary form (sent as type - 1)
        self.homed = [False] * 4
        self.offset = [0.0] * 4      # active work offset, mm (work = mpos - offset)
        self.jog_speed = 0.0         # 0x24, mm/min
        self.jog_vel = [0.0] * 4     # 0x21 fractions
        self.units = 0               # UNITS_LITE byte (0 = mm)
        self.outputs = [False] * 4
        self.inputs = 0
        self.overrides = [100, 100]
        self.current_line = 0
        self.spindle_connected = True
        self.spindle_rpm = 0
        self.spindle_target = 0.0       # 0x74
        self.spindle_dir = 0            # +1 forward (0x71), -1 reverse (0x72), 0 off
        self.tool_offset = 0.0
        self.spindle_offset = 0.0
        self.homing_axis = None
        self.switches = [False] * 5
        self.motor_errors = 0          # MOTOR_ERRORS_LITE bits (P.MOTORS order)
        self.armed = None            # None | 'probe' | 'toolset'
        self.step = None             # manual step jog in progress: [target mpos, polls left]
        self.contacts = {}           # (axis index, direction) -> machine coordinate of contact
        self.probe_travel = 10.0     # contact this far into an armed move when no contact is set
        self.waiting_toolchange = False
        self.m0_wait = False             # stopped at M0 until Cycle Start
        self.spindle_load = 0.0          # % reported with SPINDLE_CURRENT (0xD3)
        self._acc = bytearray()

    # link interface
    def read(self):
        data, self.out = bytes(self.out), bytearray()
        return data

    def write(self, data):
        self._acc += data
        while len(self._acc) >= 4:
            n = int.from_bytes(self._acc[1:3], "little")
            if len(self._acc) < n:
                break
            fr, self._acc = bytes(self._acc[:n]), self._acc[n:]
            assert fr[0] == P.START and fr[-1] == P.END, fr
            self._handle(fr[3], fr[4:-1])

    # helpers
    def crash(self, motor):
        """A closed-loop motor stalls (P.MOTORS index): what the real one pushes (2026-11-23)."""
        self.motor_errors |= 1 << motor
        self._reply(P.Reply.MOTOR_ERRORS_LITE, bytes([self.motor_errors]))
        self.state = P.MachState.MOTOR_ERROR

    def opcodes(self):
        return [op for op, _ in self.rx]

    def sent(self, opcode):
        return [p for op, p in self.rx if op == opcode]

    def _reply(self, kind, data=b""):
        self.out += bytes([P.START, len(data) + 4, kind]) + data + bytes([P.END])

    def _status(self, code):
        self._reply(P.Reply.STATUS_CODE, bytes([code]))

    def _handle(self, op, payload):
        self.rx.append((op, payload))
        if op == 0x01:
            if self.hardware is None:
                self._reply(P.Reply.IDENT, b"!I:Real Time Stepper 1.6.3")
            else:
                self._reply(P.Reply.IDENT, bytes([self.hardware - 1, 1, 6, 3]))   # wire byte = type - 1
        elif op == 0x80:
            for name, value in self.settings.items():
                msg = {"msgType": "settings", "parameter": name, "value": value}
                self._reply(P.Reply.JSON, json.dumps(msg, separators=(",", ":")).encode())
        elif op == 0x82:
            num, axis = payload[0], payload[1]
            raw = payload[2:6]
            if num in _PER_AXIS:
                val = struct.unpack("<i" if num == S.Num.AXIS_REVERSED else "<f", raw)[0]
                self.settings[_PER_AXIS[num]][axis] = val
            elif num in _SINGLE:
                self.settings[_SINGLE[num]] = struct.unpack("<i", raw)[0]
        elif op == 0x41:
            self._n += 1
            if (self.nack_every and self._n % self.nack_every == 0) or len(self.buffer) >= self.capacity:
                self._status(P.Status.PLANNER_NACK)    # full (the real one: 68-90 lines)
            else:
                self.buffer.append(payload.decode())
                self._status(P.Status.PLANNER_ACK)
        elif op == 0x06:
            if self.m0_wait:
                self.m0_wait = False
                self.state = P.MachState.CYCLE
            elif self.state == P.MachState.HOLD:
                self.state = P.MachState.CYCLE
            elif self.buffer and not self.waiting_toolchange:
                self.state = P.MachState.CYCLE
        elif op == 0x04:
            if self.state in (P.MachState.CYCLE, P.MachState.STARVED):
                self.state = P.MachState.HOLD
        elif op == 0x0A:
            # The real RTS-2 stays in SPINDLE_ERROR (VFD not answering) and only sets the mode byte.
            if self.state != P.MachState.SPINDLE_ERROR:
                self.state = P.MachState.SYSTEM_CTRL
            self.sysmode = P.SysMode(payload[0]) if payload[0] in P.SysMode._value2member_map_ \
                else P.SysMode.IDLE
        elif op == 0x07:                         # motor driver reset (seen 2026-11-23)
            self.motor_errors &= ~(1 << payload[0])
            self._reply(P.Reply.MOTOR_ERRORS_LITE, bytes([self.motor_errors]))
            if not self.motor_errors and self.state == P.MachState.MOTOR_ERROR:
                self.state = P.MachState.IDLE
                self.homed = [False] * 4
        elif op == 0x0B:
            self.sysmode = P.SysMode.IDLE
            self.armed = None
            if self.waiting_toolchange:
                self.waiting_toolchange = False
                self.state = P.MachState.CYCLE if self.buffer else P.MachState.STARVED
            else:
                self.state = P.MachState.IDLE
        elif op == 0x10:
            if self.state == P.MachState.SPINDLE_ERROR:   # the real one refuses (2026-11-23)
                self._reply(P.Reply.ERROR_CODE, bytes([249, 0, 0, 0, 0]))
            else:
                self.homing_axis = payload[0]
        elif op == 0x13:
            axis, = payload[:1]
            self.offset[axis] = self.mpos[axis] - struct.unpack("<f", payload[1:5])[0]
        elif op in (0x14, 0x15, 0x16, 0x1A, 0x1B):
            if op == 0x14:
                self.overrides[0] = min(200, self.overrides[0] + 10)
            elif op == 0x15:
                self.overrides[0] = max(10, self.overrides[0] - 10)
            elif op == 0x16:
                self.overrides = [100, 100]
            elif op == 0x1A:
                self.overrides[1] = min(200, self.overrides[1] + 10)
            else:
                self.overrides[1] = max(10, self.overrides[1] - 10)
            if op != 0x16:   # the real controller pushes 0xB1 after each change (USB capture 2026-11-16)
                self._reply(P.Reply.OVERRIDES_LITE, bytes(self.overrides))
        elif op == 0x18:
            index, axis = payload[0], payload[1]
            if index == 0:
                self.offset[axis] = struct.unpack("<f", payload[2:6])[0]
        elif op == 0x20:
            d = struct.unpack("<5f", payload)
            target = [self.mpos[i] + d[i] for i in range(4)]
            if self.sysmode != P.SysMode.IDLE or self.state == P.MachState.SYSTEM_CTRL:
                if self.step is None:             # a routine's move in system mode
                    self._move(target)
            elif self.state == P.MachState.IDLE:  # manual step jog
                dist = max(abs(x) for x in d[:4])
                self.step = [target, 1 + int(dist // 12.7)]
                self.state, self.sysmode = P.MachState.SYSTEM_CTRL, P.SysMode.JOG_DISTANCE
        elif op == 0x25:
            t = struct.unpack("<5f", payload)
            self._move(list(t[:4]))
        elif op == 0x21:
            self.jog_vel = list(struct.unpack("<4f", payload))
        elif op == 0x24:
            self.jog_speed = struct.unpack("<f", payload)[0]
        elif op == 0x30:
            self.outputs[payload[0]] = bool(payload[1])
        elif op == 0x52:
            self.tool_offset = struct.unpack("<f", payload)[0]
        elif op == 0x77:                         # the real one echoes SPINDLE_OFFSET unasked
            self.spindle_offset = struct.unpack("<f", payload)[0]
            self._reply(P.Reply.SPINDLE_OFFSET, struct.pack("<f", self.spindle_offset))
        elif op == 0xDA:
            # Like the real RTS-2 (fw 1.6.3): SPINDLE_OFFSET only comes as the echo of 0x77.
            self._reply(P.Reply.ERROR_CODE, bytes([253, 0, 0, 0, 0]))
        elif op == 0x60:
            self.armed = "probe"
        elif op == 0x61:
            self.armed = "toolset"
        elif op == 0x74:
            self.spindle_target = struct.unpack("<f", payload[:4])[0]
        elif op in (0x71, 0x72):
            self.spindle_rpm = int(self.spindle_target or 18000)
            self.spindle_dir = 1 if op == 0x71 else -1
        elif op == 0x73:
            self.spindle_rpm = 0
            self.spindle_dir = 0
        elif op == 0xD3:                         # big-endian speed, then torque
            self._reply(P.Reply.SPINDLE_CURRENT, struct.pack(">Hh", self.spindle_rpm,
                                                             int(self.spindle_load * 10)))
        elif op == 0x70:
            if self.state in (P.MachState.SPINDLE_USER_ON, P.MachState.SPINDLE_USER_OFF):
                self.state = P.MachState.CYCLE
        elif op == 0xB1:
            # Like the real RTS-2 (fw 1.6.3): 0xB1 is a reply only; as a request it's rejected.
            self._reply(P.Reply.ERROR_CODE, bytes([253, 0, 0, 0, 0]))
        elif op == 0xB2:
            self._reply(P.Reply.WCS_OFFSETS_LITE, struct.pack("<4f", *self.offset))
        elif op == 0xB4:
            self._reply(P.Reply.PROBE_LITE, b"\x00")
        elif op == 0xB8:
            self._reply(P.Reply.INPUTS_LITE, bytes([self.inputs]))
        elif op == 0xBA:
            self._reply(P.Reply.OUTPUTS_LITE, bytes([sum(1 << i for i, o in enumerate(self.outputs) if o)]))
        elif op == 0xBC:
            self._reply(P.Reply.HOMED_LITE, bytes(int(h) for h in self.homed))
        elif op == 0xBB:
            self._reply(P.Reply.UNITS_LITE, bytes([self.units]))
        elif op == 0xBE:
            self._reply(P.Reply.MOTOR_ERRORS_LITE, bytes([self.motor_errors]))
        elif op == 0xBF:
            self._reply(P.Reply.HOME_SWITCHES, bytes([sum(1 << i for i, s in enumerate(self.switches) if s)]))
        elif op == 0xD1:
            self._reply(P.Reply.TOOL_OFFSET, struct.pack("<f", self.tool_offset))
        elif op == 0xD2:
            self._reply(P.Reply.SPINDLE_STATE, bytes([int(self.spindle_connected)]))
        elif op == 0xD7:
            self._reply(P.Reply.CURRENT_LINE, struct.pack("<i", self.current_line))
        elif op == 0xD8:
            self._reply(P.Reply.MPOS_LITE, struct.pack("<4f", *self.mpos))
        elif op == 0x40:
            text = payload.decode()
            self._fake_move(text)
            self.executed.append(text)
            self.mdi_busy = 2
            self.state = P.MachState.MDI_EXECUTING
        elif op == 0x03:
            self.buffer.clear()
            self.waiting_toolchange = False
            self.armed = None
            self.sysmode = P.SysMode.IDLE
            # Abort doesn't clear an E-stop or a fault (capture: state stayed ESTOP after RTS-X's
            # abort until the button was released).
            if self.state not in (P.MachState.ESTOP, P.MachState.MOTOR_ERROR, P.MachState.SPINDLE_ERROR):
                self.state = P.MachState.IDLE
        elif op == 0xB0:
            self._tick()
            data = bytes([self.state, self.sysmode]) + struct.pack("<4f", *self.mpos) \
                + struct.pack("<2f", 0, 0) + bytes([1 if self.spindle_rpm else 0])
            self._reply(P.Reply.STATUS_LITE, data)
            if self.spindle_rpm:                 # the real one pushes 0xD3 (speed, torque) unasked
                self._reply(P.Reply.SPINDLE_CURRENT, struct.pack(">Hh", self.spindle_rpm,
                                                                 int(self.spindle_load * 10)))

    # ------------------------------------------------------------ motion

    def _move(self, target):
        """A point-to-point move (0x20 / 0x25). Homing and armed probes stop early."""
        start = list(self.mpos)
        moving = [i for i in range(4) if abs(target[i] - start[i]) > 1e-4]   # float32 on the wire
        if self.sysmode != P.SysMode.IDLE or self.state == P.MachState.SYSTEM_CTRL:
            self._status(P.Status.STEPPERS_STARTED)
        stop = list(target)
        hit = None
        home = self.homing_axis is not None and self.homing_axis in moving and \
            float(self.settings["home_pos"][self.homing_axis]) - 1e-3 <= \
            max(start[self.homing_axis], target[self.homing_axis]) and \
            float(self.settings["home_pos"][self.homing_axis]) + 1e-3 >= \
            min(start[self.homing_axis], target[self.homing_axis])   # the move reaches home
        if home:
            hit = ax = self.homing_axis
            stop[ax] = float(self.settings["home_pos"][ax])
            self.homed[ax] = True
            self.homing_axis = None
        elif self.armed and len(moving) == 1:
            ax = moving[0]
            d = 1 if target[ax] > start[ax] else -1
            contact = self.contacts.get((ax, d), start[ax] + d * self.probe_travel)
            if callable(contact):            # contact(start mpos) -> coordinate, e.g. a round hole
                contact = contact(start)
            kind, self.armed = self.armed, None
            if (contact - start[ax]) * d >= 0 and (target[ax] - contact) * d >= 0:
                stop[ax] = contact
                if kind == "probe":
                    self._status(P.Status.PROBE_SUCCESS)
                else:
                    self._reply(P.Reply.TOOLSET_RESULT, struct.pack("<f", contact))
                    self._status(P.Status.TOOLSET_SUCCESS)
            else:
                self._status(P.Status.PROBE_FAIL if kind == "probe" else P.Status.TOOLSET_FAIL)
        for i in moving:
            for b in _SWITCH_BITS[i]:
                self.switches[b] = i == hit
        self.mpos = stop
        if self.sysmode != P.SysMode.IDLE or self.state == P.MachState.SYSTEM_CTRL:
            self._status(P.Status.STEPPERS_STOPPED)

    def _fake_move(self, line):
        """MDI: only absolute G0 moves are acted on (G53 = machine coordinates), enough for the UI."""
        text = line.lstrip(">").upper()
        if not re.search(r"G0(?!\d)", text):
            return
        machine = "G53" in text
        for letter, value in re.findall(r"([XYZA])(-?[\d.]+)", text):
            i = "XYZA".index(letter)
            self.mpos[i] = float(value) + (0.0 if machine else self.offset[i])

    def _execute(self, raw):
        m = re.match(r"N(\d+)", raw)
        text = raw[m.end():] if m else raw
        if m:
            self.current_line = int(m.group(1))
        self.executed.append(text)
        t = re.search(r"T(\d+)", text)
        if t:
            self._reply(P.Reply.TOOL_SELECT, struct.pack("<i", int(t.group(1))))
        if re.search(r"M0?6(?!\d)", text):
            self.waiting_toolchange = True
            self.state = P.MachState.TOOLCHANGE_START
            self._status(P.Status.TOOLCHANGE_REQUEST)
            return False
        if re.search(r"M0+(?![\d.])", text):     # M0: stop, PAUSE_STARTED, Cycle Start resumes
            self.state = P.MachState.STARVED
            self.m0_wait = True
            self._reply(P.Reply.PAUSE_STARTED)
            return False
        if re.search(r"M(0?2|30)(?!\d)", text):
            self._status(P.Status.PROGRAM_END)
            self.program_ended = True
        return True

    def _tick(self):
        """One status poll = some time passes (0.1 s)."""
        if self.step is not None:
            self.step[1] -= 1
            if self.step[1] == 0:                 # arrived: STOPPED now, IDLE on the next poll
                self.mpos = list(self.step[0])
                self.sysmode = P.SysMode.IDLE
                self._status(P.Status.STEPPERS_STOPPED)
            elif self.step[1] < 0:
                self.step = None
                self.state = P.MachState.IDLE
        if any(self.jog_vel):
            for i in range(4):
                self.mpos[i] += self.jog_vel[i] * self.jog_speed / 600.0
        if self.state == P.MachState.CYCLE:
            for _ in range(min(self.lines_per_poll, len(self.buffer))):
                if not self._execute(self.buffer.pop(0)):
                    return
            if not self.buffer:
                self.state = P.MachState.IDLE if getattr(self, "program_ended", False) \
                    else P.MachState.STARVED
                self.program_ended = False
        elif self.state == P.MachState.MDI_EXECUTING:
            self.mdi_busy -= 1
            if self.mdi_busy <= 0:
                self.state = P.MachState.IDLE
