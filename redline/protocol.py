"""Wire protocol of the Redline / RealTime RTS-1 controller: framing, opcodes, reply decoding.

Pure functions, no I/O. Source: docs/protocol.md. This module knows
nothing about G-code; redline.gcode is the only G-code layer.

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
    UNDEFINED = 0
    IDLE = 1
    HOMING = 2
    PROBING = 3
    TOOL_SET = 4
    TOOL_CHANGE = 5
    JOG_DISTANCE = 6
    JOG_SPEED = 7
    RESTORE = 8


class Reply(enum.IntEnum):
    IDENT = 0x01
    STATUS = 0x02
    JSON = 0xA0
    STATUS_CODE = 0xA1
    ERROR_CODE = 0xA2
    STATUS_LITE = 0xB0
    OVERRIDES_LITE = 0xB1
    WCS_OFFSETS_LITE = 0xB2
    UNITS_LITE = 0xBB
    HOMED_LITE = 0xBC
    CURRENT_WCS = 0xC2
    STREAM_BUFFER = 0xD5
    MOTOR_BUFFER = 0xD6
    CURRENT_LINE = 0xD7
    MPOS_LITE = 0xD8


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
    as int32, float as float32, like RTS-X. Numbers: redline.settings.Num."""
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

    RTS-X accepts a binary IDENT (frame 01 LEN 01 <hw> <0|1> .. FF) and emits byte 0 as the hardware
    type (redline.settings.Hardware). docs/protocol.md also lists a text form ("!I:Real Time Stepper").
    TODO(hw): which one firmware 1.6.3 sends."""
    if len(data) >= 2 and data[1] in (0, 1) and data[0] < 16:
        return {"text": None, "hardware": data[0]}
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


def decode_current_wcs(data):
    """CURRENT_WCS (0xC2): byte 0 = index, 0..5 = G54..G59, 6.. = G59.1.., 255 = none."""
    if not data or data[0] == 255:
        return None
    return data[0]
