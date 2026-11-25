"""Wire protocol of the Redline / RealTime RTS-1 controller: framing, opcodes, reply decoding.

Pure functions, no I/O. Source: docs/protocol.md. This module knows
nothing about G-code; comm.gcode is the only G-code layer.

Never add builders for 0xF0 (bootloader) or the factory opcodes here.
"""
import enum
import struct

START, END = 0x01, 0xFF


# ---------------------------------------------------------------- framing

def frame(opcode, payload=b""):
    """Host -> controller: 01 | LEN_lo LEN_hi | OPCODE | payload | FF, LEN = whole frame."""
    body = bytes([opcode]) + bytes(payload)
    return bytes([START]) + (len(body) + 4).to_bytes(2, "little") + body + bytes([END])


class FrameReader:
    """Controller -> host: 01 | LEN | TYPE | data | FF (1-byte LEN = whole frame).

    feed() bytes as they arrive; yields (type, data) for every complete, well-formed frame.
    Garbage is skipped one byte at a time, as RTS-X does.
    """

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            i = self.buf.find(START)
            if i < 0:
                self.buf.clear()
                break
            del self.buf[:i]
            if len(self.buf) < 2:
                break
            n = self.buf[1]
            if n < 4:
                del self.buf[:1]
                continue
            if len(self.buf) < n:
                break
            if self.buf[n - 1] != END:
                del self.buf[:1]
                continue
            out.append((self.buf[2], bytes(self.buf[3:n - 1])))
            del self.buf[:n]
        return out


# ---------------------------------------------------------------- enums

class MachState(enum.IntEnum):
    """Byte 1 of STATUS_LITE indexes this list."""
    TIMEOUT = 0
    IDLE = 1
    CYCLE = 2
    HOLD = 3
    STOPPING = 4
    STARVED = 5
    RESUME = 6
    ENTER_SYSTEM_CTRL = 7
    SYSTEM_CTRL = 8
    MOTOR_ERROR = 9
    ESTOP = 10
    MDI_EXECUTING = 11
    SPINDLE_CHANGE = 12
    SPINDLE_DELAY = 13
    SPINDLE_USER_ON = 14
    SPINDLE_USER_OFF = 15
    SPINDLE_SPINWAIT = 16
    SPINDLE_COMPLETE = 17
    TOOLCHANGE_START = 18
    RESTORE = 19
    SPINDLE_ERROR = 20
    DWELL_START = 21
    DWELL = 22


class SysMode(enum.IntEnum):
    """STATUS_LITE byte 1: what the controller is doing in system control. Same numbering as the 0x0A
    argument (SystemMode). Seen in a USB capture (2026-11-16): 0 between moves, 1 right after 0x0A 01,
    5 during 0x20 distance moves (homing seeks), 6 during 0x21 velocity jogs; 2-4 and 7 inferred.
    RTS-X's own names for these are one off. Don't copy them."""
    IDLE = 0
    HOMING = 1
    PROBING = 2
    TOOL_SET = 3
    TOOL_CHANGE = 4
    JOG_DISTANCE = 5
    JOG_SPEED = 6
    RESTORE = 7


class Reply(enum.IntEnum):
    IDENT = 0x01
    STATUS = 0x02
    JSON = 0xA0
    STATUS_CODE = 0xA1
    ERROR_CODE = 0xA2
    STATUS_LITE = 0xB0
    OVERRIDES_LITE = 0xB1
    WCS_OFFSETS_LITE = 0xB2
    FILE_COUNT = 0xA3
    HOMING_STATUS = 0xA4
    PROBE_LITE = 0xB4
    TOOLSET_LITE = 0xB5
    INPUTS_LITE = 0xB8
    OUTPUTS_LITE = 0xBA
    UNITS_LITE = 0xBB
    HOMED_LITE = 0xBC
    MOTOR_ERRORS_LITE = 0xBE
    HOME_SWITCHES = 0xBF
    TOOL_SELECT = 0xC0
    CURRENT_WCS = 0xC2
    TOOL_DIAMETER = 0xD0
    TOOL_OFFSET = 0xD1
    SPINDLE_STATE = 0xD2
    SPINDLE_CURRENT = 0xD3
    SPINDLE_TARGET = 0xD4
    STREAM_BUFFER = 0xD5
    MOTOR_BUFFER = 0xD6
    CURRENT_LINE = 0xD7
    MPOS_LITE = 0xD8
    TOOLSET_RESULT = 0xD9
    SPINDLE_OFFSET = 0xDA
    DWELL_TIMER = 0xDB
    PAUSE_STARTED = 0xDC


class Status(enum.IntEnum):
    SETTINGS_SAVED = 1
    PROBE_FAIL = 16
    PROBE_SUCCESS = 17
    TOOLSET_FAIL = 18
    TOOLSET_SUCCESS = 19
    TOOLCHANGE_REQUEST = 20
    TOOLCHANGE_SPINDLE = 21
    PLANNER_ACK = 65
    PLANNER_NACK = 66
    PROGRAM_END = 67
    STEPPERS_STARTED = 68
    STEPPERS_STOPPED = 69
    STEPPERS_ERROR = 70


ERRORS = {
    2: "invalid number format", 3: "invalid negative value", 4: "travel exceeded",
    5: "invalid tool number", 6: "unsupported G-code", 7: "undefined feed rate",
    8: "axis command conflict", 9: "word repeated", 10: "no axis words", 11: "value missing",
    12: "axis word not allowed", 13: "axis words missing in plane", 14: "invalid arc target",
    15: "invalid arc radius", 16: "offsets missing in plane", 249: "homing error",
    250: "MDI failed", 251: "invalid frequency", 252: "invalid diameter",
    253: "unsupported command", 254: "machine not ready", 255: "undefined error",
}

AXES = "XYZA"


# ---------------------------------------------------------------- commands (host -> controller)

def _f(*vals):
    return struct.pack("<%df" % len(vals), *vals)


def ident():                 return frame(0x01)
def abort():                 return frame(0x03)
def feed_hold():             return frame(0x04)
def cycle_stop():            return frame(0x05)
def cycle_start():           return frame(0x06)
def async_on():              return frame(0x08)
def async_off():             return frame(0x09)
def exit_system_mode():      return frame(0x0B)
def home_axis(axis):         return frame(0x10, [axis])
def zero_axis(axis):         return frame(0x11, [axis])
def feed_override_up():      return frame(0x14)
def feed_override_down():    return frame(0x15)
def reset_overrides():       return frame(0x16)
def request_offsets():       return frame(0x17)
def request_current_wcs():   return frame(0x19)
def spindle_override_up():   return frame(0x1A)
def spindle_override_down(): return frame(0x1B)
def request_status_lite():   return frame(0xB0)
def request_units():         return frame(0xBB)
def request_wcs_offsets():   return frame(0xB2)   # WCS_OFFSETS_LITE: active offset, 4 x f32 mm
def request_homed():         return frame(0xBC)   # HOMED_LITE: 4 x u8
def request_stream_buffer(): return frame(0xD5)
def request_motor_buffer():  return frame(0xD6)
def request_current_line():  return frame(0xD7)
def request_mpos():          return frame(0xD8)
def request_overrides():     return frame(0xB1)
def request_probe_state():   return frame(0xB4)   # PROBE_LITE: u8 probe input (RTS-X probe_state)
def request_toolset_state(): return frame(0xB5)
def request_inputs():        return frame(0xB8)
def request_outputs():       return frame(0xBA)
def request_motor_errors():  return frame(0xBE)


# Motor (driver) numbering of MOTOR_ERRORS_LITE bits and of 0x07 (RTS-X MessageMotorError).
MOTORS = ("X", "Y1", "Y2", "Z", "A")


def motor_reset(driver):
    """0x07: reset one closed-loop motor driver after a motor error (from
    its "Closed-Loop Motor Error Detected" dialog). driver = MOTORS index. Seen 2026-11-23: after an
    X crash stock sent 0x07 00; errors -> 0, homed flags -> 0, state MOTOR_ERROR -> IDLE."""
    return frame(0x07, [int(driver)])
def request_home_switches(): return frame(0xBF)   # RTS-X requestHomeSwitches (used while homing)
def request_tool_diameter(): return frame(0xD0)
def request_tool_offset():   return frame(0xD1)
def request_spindle_offset(): return frame(0xDA)   # NOT a request on fw 1.6.3 (rejected, 253); echoed after 0x77
def request_spindle_state(): return frame(0xD2)   # SPINDLE_STATE: u8 VFD connected
def request_spindle_current(): return frame(0xD3)
def request_spindle_target(): return frame(0xD4)
def probe_start():           return frame(0x60)   # arm the probe input (RTS-X probeStart)
def toolset_start():         return frame(0x61)   # arm the tool setter input (RTS-X toolsetStart)
def spindle_release():       return frame(0x70)   # user turned a manual spindle on/off: continue
def spindle_forward():       return frame(0x71)
def spindle_reverse():       return frame(0x72)
def spindle_off():           return frame(0x73)


class SystemMode(enum.IntEnum):
    """0x0A argument. STATUS_LITE reports the same numbers (SysMode)."""
    GENERAL = 0
    HOMING = 1
    PROBING = 2
    TOOL_SET = 3
    TOOL_CHANGE = 4
    RESTORE = 7


def enter_system_mode(mode):
    """0x0A: the Pi takes over motion (homing, probing, tool set / change). STATUS_LITE then
    reports SYSTEM_CTRL. Leave with exit_system_mode() (0x0B)."""
    return frame(0x0A, [int(mode)])


def set_output(n, on):
    """0x30: output 0..3 on/off."""
    return frame(0x30, [int(n), 1 if on else 0])


def set_tool_diameter(mm):
    """0x51: tool diameter, mm (RTS-X sends it before probing)."""
    return frame(0x51, _f(mm))


def set_tool_offset(mm):
    """0x52: tool length offset, mm (RTS-X: spindle reference + tool setter reading)."""
    return frame(0x52, _f(mm))


def set_spindle_offset(mm):
    """0x77 (RTS-X setSpindleOffset): spindle reference (Z home to the tool setter, no tool), mm.
    RTS-X stores minus the tool setter reading."""
    return frame(0x77, _f(mm))


def spindle_frequency(rpm):
    """0x74 (RTS-X spindleFrequency): target spindle speed."""
    return frame(0x74, _f(rpm))


def set_axis_position(axis, value_mm):
    """0x13: make the current work position of `axis` read `value_mm` (always mm)."""
    return frame(0x13, bytes([axis]) + _f(value_mm))


def set_work_offset(index, axis, value_mm):
    """0x18: work offset `index` (0 = G54) for `axis`, mm (RTS-X converts to mm)."""
    return frame(0x18, bytes([index, axis]) + _f(value_mm))


def jog_distance(x, y, z, a, speed):
    return frame(0x20, _f(x, y, z, a, speed))


def jog_velocity(x, y, z, a):
    """0x21: each axis -1.0..1.0, a fraction of the jog speed set with
    0x24. RTS-X's analog stick sends its clamped deflection; arrows in speed mode send +-1."""
    return frame(0x21, _f(x, y, z, a))


def set_jog_speed(speed):
    """0x24: the jog speed 0x21 fractions scale, in the controller's
    units per minute (RTS-X sends jog_speeds[index] from its settings)."""
    return frame(0x24, _f(speed))


def move_machine(x, y, z, a, feed):
    """0x25: move to machine position (RTS-X jogMpos)."""
    return frame(0x25, _f(x, y, z, a, feed))


def modify_setting(number, axis, value):
    """0x82: change one controller setting. int (and bool) values go
    as int32, float as float32, like RTS-X. Numbers: comm.settings.Num."""
    if isinstance(value, (bool, int)):
        arg = struct.pack("<i", int(value))
    elif isinstance(value, float):
        arg = struct.pack("<f", value)
    else:
        raise TypeError("setting value must be int or float, not %r" % (value,))
    return frame(0x82, bytes([int(number), int(axis)]) + arg)


def request_all_settings():
    """0x80: the controller answers with JSON settings messages (0xA0). Read-only."""
    return frame(0x80)


def mdi(line):
    """0x40: RTS-X sends '>' + the uppercased line with spaces removed."""
    return frame(0x40, (">" + line).encode("ascii"))


def program_line(line):
    """0x41: one streamed program line, comments already stripped."""
    return frame(0x41, line.encode("ascii"))


# ---------------------------------------------------------------- reply decoding

def decode_ident(data):
    """IDENT payload -> {"text": str|None, "hardware": int|None}.

    RTS-X accepts a binary IDENT (frame 01 LEN 01 <b0> <0|1> .. FF);
    b0 + 1 is the hardware type (comm.settings.Hardware). The owner's
    RTS-2 (fw 1.6.3) sends 01 01 06 03 = type 2, EXTERNAL (homing switches), and stock RTS-X homes it
    with switches (USB captures). A text form ("!I:Real Time Stepper") means old firmware."""
    if len(data) >= 2 and data[1] in (0, 1) and data[0] < 16:
        return {"text": None, "hardware": data[0] + 1}
    return {"text": data.decode("ascii", "replace"), "hardware": None}


def decode_json(data):
    """0xA0 payload -> dict, or None if it isn't a JSON object."""
    import json
    try:
        msg = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return msg if isinstance(msg, dict) else None


def decode_status_lite(data):
    """STATUS_LITE payload (after the type byte): state, sysmode, MPOS x4, feed, target feed, spindle."""
    if len(data) < 27:
        return None
    state, mode = data[0], data[1]
    mpos = struct.unpack_from("<4f", data, 2)
    feed, target = struct.unpack_from("<2f", data, 18)
    return {
        "state": MachState(state) if state in MachState._value2member_map_ else state,
        "sysmode": SysMode(mode) if mode in SysMode._value2member_map_ else mode,
        "mpos": mpos, "feed": feed, "target_feed": target, "spindle_on": bool(data[26]),
    }


# In the decoders below, data[0] is the byte after the type byte. Lengths are checked; anything short returns None.

def decode_wcs_offsets(data):
    """WCS_OFFSETS_LITE (0xB2): the active work offset, f32 x4, mm (RTS-X: work = mpos - offset)."""
    if len(data) < 16:
        return None
    return struct.unpack_from("<4f", data, 0)


def decode_homed(data):
    """HOMED_LITE (0xBC): one byte per axis X, Y, Z, A; non-zero = homed."""
    if len(data) < 4:
        return None
    return tuple(bool(b) for b in data[:4])


def decode_units(data):
    """UNITS_LITE (0xBB): byte 0 == 0 -> 'mm' (RTS-X: metric), else 'in'."""
    if not data:
        return None
    return "mm" if data[0] == 0 else "in"


def _bits(byte, n):
    return tuple(bool(byte & (1 << i)) for i in range(n))


def decode_home_switches(data):
    """HOME_SWITCHES (0xBF): byte 0 bit i = switch i (RTS-X: 0 X, 1 Y1, 2 Y2, 3 Z, 4 A)."""
    return _bits(data[0], 5) if data else None


def decode_outputs(data):
    """OUTPUTS_LITE (0xBA): byte 0 bit i = output i on (4 outputs)."""
    return _bits(data[0], 4) if data else None


def decode_inputs(data):
    """INPUTS_LITE (0xB8): byte 0 bit i = input i (8 inputs)."""
    return _bits(data[0], 8) if data else None


def decode_motor_errors(data):
    """MOTOR_ERRORS_LITE (0xBE): byte 0 bit i = motor i error (5 motors)."""
    return _bits(data[0], 5) if data else None


def decode_overrides(data):
    """OVERRIDES_LITE (0xB1): feed %, spindle %."""
    return (data[0], data[1]) if len(data) >= 2 else None


def decode_i32(data):
    """CURRENT_LINE (0xD7), TOOL_SELECT (0xC0): little-endian int32."""
    return struct.unpack_from("<i", data, 0)[0] if len(data) >= 4 else None


def decode_f32(data):
    """TOOL_OFFSET / TOOL_DIAMETER / TOOLSET_RESULT / SPINDLE_OFFSET: one float (mm)."""
    return struct.unpack_from("<f", data, 0)[0] if len(data) >= 4 else None


def decode_mpos(data):
    """MPOS_LITE (0xD8): machine position f32 x4, mm."""
    return struct.unpack_from("<4f", data, 0) if len(data) >= 16 else None


def decode_spindle_current(data):
    """SPINDLE_CURRENT (0xD3): RTS-X reads bytes 0-1 as a big-endian speed (its spindle_current
    signal is the actual RPM) and bytes 2-3 as signed torque / 10."""
    if len(data) < 2:
        return None
    return (data[0] << 8) + data[1]


def decode_spindle_load(data):
    """SPINDLE_CURRENT (0xD3) bytes 2-3: signed big-endian torque x10; RTS-X shows |torque| / 10 as
    the spindle's load in % (a 0-100 bar, green to yellow at 75, red at 100). None if absent."""
    if len(data) < 4:
        return None
    return abs(struct.unpack(">h", bytes(data[2:4]))[0]) / 10.0


def decode_spindle_target(data):
    return (data[0] << 8) + data[1] if len(data) >= 2 else None


def decode_error(data):
    """ERROR_CODE (0xA2): u8 code, then (RTS-X) u32 line number. Returns (code, line or None)."""
    if not data:
        return None
    line = struct.unpack_from("<I", data, 1)[0] if len(data) >= 5 else None
    return data[0], line


def decode_current_wcs(data):
    """CURRENT_WCS (0xC2): byte 0 = index, 0..5 = G54..G59, 6.. = G59.1.., 255 = none."""
    if not data or data[0] == 255:
        return None
    return data[0]
