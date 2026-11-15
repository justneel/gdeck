"""A fake controller for tests and for running the UI on a desktop. Speaks the wire protocol
(redline.protocol) well enough to exercise the Machine executor; it does not move anything or
interpret G-code beyond recording it.
"""
import json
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


class FakeController:
    """Use as a link: Machine(FakeController()). Records every frame it receives in `rx`."""

    def __init__(self, nack_every=0, lines_per_poll=4):
        self.rx = []                 # (opcode, payload) in arrival order
        self.out = bytearray()
        self.state = P.MachState.IDLE
        self.mpos = [0.0, 0.0, 0.0, 0.0]
        self.buffer = []             # program lines accepted, not yet "executed"
        self.executed = []
        self.mdi_busy = 0
        self.nack_every, self._n = nack_every, 0
        self.lines_per_poll = lines_per_poll
        self.settings = json.loads(json.dumps(FAKE_SETTINGS))
        self.hardware = None         # set to 1/2 to answer IDENT in the binary form
        self.homed = [False] * 4
        self.offset = [0.0] * 4      # active work offset, mm (work = mpos - offset)
        self.jog_speed = 0.0         # 0x24, mm/min
        self.jog_vel = [0.0] * 4     # 0x21 fractions
        self.units = 0               # UNITS_LITE byte (0 = mm)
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
    def opcodes(self):
        return [op for op, _ in self.rx]

    def sent(self, opcode):
        return [p for op, p in self.rx if op == opcode]

    def _reply(self, kind, data=b""):
        self.out += bytes([P.START, len(data) + 4, kind]) + data + bytes([P.END])

    def _handle(self, op, payload):
        self.rx.append((op, payload))
        if op == 0x01:
            if self.hardware is None:
                self._reply(P.Reply.IDENT, b"!I:Real Time Stepper 1.6.3")
            else:
                self._reply(P.Reply.IDENT, bytes([self.hardware, 1, 6, 3]))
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
            if self.nack_every and self._n % self.nack_every == 0:
                self._reply(P.Reply.STATUS_CODE, bytes([P.Status.PLANNER_NACK]))
            else:
                self.buffer.append(payload.decode())
                self._reply(P.Reply.STATUS_CODE, bytes([P.Status.PLANNER_ACK]))
        elif op == 0x06:
            if self.buffer:
                self.state = P.MachState.CYCLE
        elif op == 0x10:
            self.homed[payload[0]] = True          # homes instantly, to machine 0
            self.mpos[payload[0]] = 0.0
        elif op == 0x13:
            axis, = payload[:1]
            self.offset[axis] = self.mpos[axis] - struct.unpack("<f", payload[1:5])[0]
        elif op == 0x18:
            index, axis = payload[0], payload[1]
            if index == 0:
                self.offset[axis] = struct.unpack("<f", payload[2:6])[0]
        elif op == 0x20:
            d = struct.unpack("<5f", payload)
            for i in range(4):
                self.mpos[i] += d[i]
        elif op == 0x21:
            self.jog_vel = list(struct.unpack("<4f", payload))
        elif op == 0x24:
            self.jog_speed = struct.unpack("<f", payload)[0]
        elif op == 0xB2:
            self._reply(P.Reply.WCS_OFFSETS_LITE, struct.pack("<4f", *self.offset))
        elif op == 0xBC:
            self._reply(P.Reply.HOMED_LITE, bytes(int(h) for h in self.homed))
        elif op == 0xBB:
            self._reply(P.Reply.UNITS_LITE, bytes([self.units]))
        elif op == 0x40:
            self._fake_move(payload.decode())
            self.executed.append(payload.decode())
            self.mdi_busy = 2
            self.state = P.MachState.MDI_EXECUTING
        elif op == 0x03:
            self.buffer.clear()
            self.state = P.MachState.IDLE
        elif op == 0xB0:
            self._tick()
            data = bytes([self.state, P.SysMode.IDLE]) + struct.pack("<4f", *self.mpos) \
                + struct.pack("<2f", 0, 0) + b"\x00"
            self._reply(P.Reply.STATUS_LITE, data)

    def _fake_move(self, line):
        """MDI: only absolute G0 moves are acted on (G53 = machine coordinates), enough for the UI."""
        import re
        text = line.lstrip(">").upper()
        if not re.search(r"G0(?!\d)", text):
            return
        machine = "G53" in text
        for letter, value in re.findall(r"([XYZA])(-?[\d.]+)", text):
            i = "XYZA".index(letter)
            self.mpos[i] = float(value) + (0.0 if machine else self.offset[i])

    def _tick(self):
        """One status poll = some time passes (0.1 s)."""
        if any(self.jog_vel):
            for i in range(4):
                self.mpos[i] += self.jog_vel[i] * self.jog_speed / 600.0
        if self.state == P.MachState.CYCLE:
            for _ in range(min(self.lines_per_poll, len(self.buffer))):
                self.executed.append(self.buffer.pop(0))
            if not self.buffer:
                self.state = P.MachState.STARVED
        elif self.state == P.MachState.MDI_EXECUTING:
            self.mdi_busy -= 1
            if self.mdi_busy <= 0:
                self.state = P.MachState.IDLE
