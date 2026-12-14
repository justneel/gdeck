"""grblHAL's serial protocol: text lines out, text lines back, plus single real-time bytes.

Reference: grblHAL (github.com/grblHAL/core) and Grbl 1.1's interface docs. Replies are lines:
"ok", "error:N", "ALARM:N", "<status report>", "[MSG:...]", "[GC:...]", "[PRB:...]", "[G54:...]",
"$N=value", "[VER:...]", "[OPT:...]" and the welcome line "GrblHAL 1.1f ['$' or '$HELP' for help]".

Pure functions only (no I/O): comm/controllers/grblhal/machine.py drives them.
"""
import re

from ... import state as P

# ---- real-time commands (single bytes, never part of a line) ----
RESET = b"\x18"
STATUS = b"?"
HOLD = b"!"
START = b"~"
JOG_CANCEL = b"\x85"
SAFETY_DOOR = b"\x84"
FEED_100 = b"\x90"
FEED_UP_10 = b"\x91"
FEED_DOWN_10 = b"\x92"
SPINDLE_100 = b"\x99"
SPINDLE_UP_10 = b"\x9a"
SPINDLE_DOWN_10 = b"\x9b"

AXES = "XYZA"

# grblHAL alarm codes (grbl/alarms.h) that matter to the UI.
ALARM_HARD_LIMIT = 1
ALARM_ESTOP = 10
ALARM_HOMING_REQUIRED = 11
ALARM_MOTOR_FAULT = 17

ALARMS = {
    1: "Hard limit triggered", 2: "Move beyond the machine's travel (soft limit)",
    3: "Reset while moving: position may be lost", 4: "Probe already triggered before probing",
    5: "Probe didn't touch", 6: "Homing reset", 7: "Door opened while homing",
    8: "Homing: pull-off didn't clear the switch", 9: "Homing: switch not found",
    10: "E-stop", 11: "Homing required", 12: "Limit switch engaged", 13: "Probe protection",
    14: "Spindle fault", 15: "Homing: auto-squaring switch not found", 16: "Self test failed",
    17: "Motor fault (servo driver alarm)", 18: "Homing failed", 19: "Modbus exception",
    20: "I/O expander fault", 21: "Settings storage failed",
}

ERROR_LOCKED = 9                   # error:9, G-code locked out during an alarm
ERRORS = {
    1: "Expected a letter", 2: "Bad number format", 3: "Invalid $ command", 4: "Negative value",
    5: "Homing is disabled", 8: "Not idle", 9: "Locked by an alarm", 10: "Soft limits need homing",
    15: "Jog beyond the machine's travel", 16: "Invalid jog command", 20: "Unsupported G-code",
    21: "Modal group conflict", 22: "Feed rate missing", 23: "Value must be an integer",
    24: "Two commands need axis words", 25: "Word repeated", 26: "No axis words",
    27: "Bad line number", 28: "Value missing", 29: "Work offset not supported",
    30: "G53 needs G0 or G1", 31: "Axis words not allowed", 32: "No axis words in plane",
    33: "Invalid target", 34: "Arc radius error", 35: "No offsets in plane", 36: "Unused words",
    37: "G43 axis error", 38: "Tool number too large", 79: "E-stop active",
}

# grblHAL state name -> (our MachState, our SysMode). The UI is written against RealTime's states;
# these are the closest meanings. Alarms other than E-stop / motor fault map to TIMEOUT ("not
# ready"), never to a state that allows manual motion.
_STATES = {
    "Idle": (P.MachState.IDLE, None),
    "Run": (P.MachState.CYCLE, None),
    "Hold": (P.MachState.HOLD, None),
    "Door": (P.MachState.HOLD, None),
    "Jog": (P.MachState.SYSTEM_CTRL, P.SysMode.JOG_DISTANCE),
    "Home": (P.MachState.SYSTEM_CTRL, P.SysMode.HOMING),
    "Check": (P.MachState.IDLE, None),
    "Tool": (P.MachState.TOOLCHANGE_START, None),
    "Sleep": (P.MachState.TIMEOUT, None),
}

_WELCOME = re.compile(r"^Grbl(HAL)?\s+(\S+)", re.I)
_SETTING = re.compile(r"^\$(\d+)=(.*)$")
_BRACKET = re.compile(r"^\[([A-Z0-9.]+):(.*)\]$")


def floats(text):
    out = []
    for part in text.split(","):
        try:
            out.append(float(part))
        except ValueError:
            return None
    return tuple(out)


def map_state(name, sub=None, alarm=None):
    """grblHAL state (+ substate) -> (MachState, SysMode)."""
    if name == "Alarm":
        if alarm == ALARM_ESTOP:
            return P.MachState.ESTOP, None
        if alarm == ALARM_MOTOR_FAULT:
            return P.MachState.MOTOR_ERROR, None
        return P.MachState.TIMEOUT, None
    return _STATES.get(name, (P.MachState.TIMEOUT, None))


def parse_status(text):
    """'<Idle|MPos:1,2,3|FS:0,0|WCO:...|Ov:100,100,100|Pn:XP|Ln:12|A:S|H:1,7>' -> dict.
    Only fields present in the report are returned (WCO and Ov come every few reports)."""
    if not (text.startswith("<") and text.endswith(">")):
        return None
    fields = text[1:-1].split("|")
    name, _, sub = fields[0].partition(":")
    st = {"grbl_state": name, "substate": int(sub) if sub.isdigit() else None}
    for f in fields[1:]:
        key, _, val = f.partition(":")
        if key in ("MPos", "WPos", "WCO"):
            v = floats(val)
            if v is not None:
                st[key] = v
        elif key == "FS":
            v = floats(val)
            if v:
                st["feed"] = v[0]
                if len(v) > 1:
                    st["rpm"] = v[1]
        elif key == "F":
            v = floats(val)
            if v:
                st["feed"] = v[0]
        elif key == "Ov":
            v = floats(val)
            if v and len(v) >= 3:
                st["overrides"] = (int(v[0]), int(v[2]))     # feed %, spindle % (rapid dropped)
        elif key == "Pn":
            st["pins"] = val
        elif key == "Ln":
            try:
                st["line"] = int(val)
            except ValueError:
                pass
        elif key == "A":
            st["accessories"] = val
        elif key == "H":
            parts = val.split(",")
            try:
                st["homed_flag"] = int(parts[0])
                if len(parts) > 1:
                    st["homed_mask"] = int(parts[1])
            except ValueError:
                pass
        elif key == "Bf":
            v = floats(val)
            if v and len(v) >= 2:
                st["buffer"] = (int(v[0]), int(v[1]))       # planner blocks free, rx bytes free
    return st


def parse_line(text):
    """One reply line -> (kind, data). Kinds: ok, error, alarm, status, msg, setting, bracket,
    welcome, other."""
    t = text.strip()
    if not t:
        return "empty", None
    if t == "ok":
        return "ok", None
    if t.startswith("error:"):
        try:
            return "error", int(t[6:])
        except ValueError:
            return "error", None
    if t.startswith("ALARM:"):
        try:
            return "alarm", int(t[6:])
        except ValueError:
            return "alarm", None
    if t.startswith("<"):
        return "status", parse_status(t)
    m = _SETTING.match(t)
    if m:
        return "setting", (int(m.group(1)), m.group(2))
    m = _BRACKET.match(t)
    if m:
        tag, body = m.group(1), m.group(2)
        if tag == "MSG":
            return "msg", body
        return "bracket", (tag, body)
    m = _WELCOME.match(t)
    if m:
        return "welcome", t
    return "other", t


class LineReader:
    """Bytes in, complete lines out (CR/LF stripped)."""

    def __init__(self):
        self.buf = b""

    def feed(self, data):
        self.buf += data
        *lines, self.buf = self.buf.split(b"\n")
        return [ln.rstrip(b"\r").decode("ascii", "replace") for ln in lines]


def jog_line(dx, dy, dz, da, feed_mm_min):
    """Relative jog in mm ($J= is never added to the program's modal state)."""
    words = "".join("%s%s" % (a, _num(d)) for a, d in zip(AXES, (dx, dy, dz, da)) if d)
    return "$J=G91G21%sF%s" % (words, _num(feed_mm_min))


def _num(v):
    s = ("%.4f" % float(v)).rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"
