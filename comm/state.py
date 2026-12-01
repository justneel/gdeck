"""gDeck's own machine vocabulary, the same for every controller (comm/controllers/*).

The UI and the routines use these names; each controller maps its own reports onto them.
The numbering is stock RealTime's (comm/controllers/rts/protocol.py uses it on the wire), because
that is where gDeck started; other controllers translate (comm/controllers/grblhal/protocol.py).
"""
import enum

AXES = "XYZA"
MOTORS = ("X", "Y1", "Y2", "Z", "A")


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


class SystemMode(enum.IntEnum):
    """0x0A argument. STATUS_LITE reports the same numbers (SysMode)."""
    GENERAL = 0
    HOMING = 1
    PROBING = 2
    TOOL_SET = 3
    TOOL_CHANGE = 4
    RESTORE = 7


# Machine states in which manual motion (jog, MDI, homing, probing) is allowed. SPINDLE_ERROR is
# here on purpose: the spindle not answering has nothing to do with moving the axes (owner's
# decision). STARVED with no job running means the planner ran empty after a program.
MANUAL_OK = (MachState.IDLE, MachState.SPINDLE_ERROR, MachState.STARVED, None)


# ---- machine settings gDeck keeps (ui/settings/store.py), in RTS-X's numbering ----

class SpindleMode(enum.IntEnum):
    IGNORE = 255
    MANUAL = 0
    OUTPUT = 1
    REDLINE = 2
    LASER_PWM = 3
    HUANYANG = 4


# Spindle modes that can run in reverse (a VFD the controller drives). MANUAL / OUTPUT switch a
# router on and off; they can't reverse. Ours, for "spin the bit in reverse for X/Y probing".
REVERSIBLE = (SpindleMode.REDLINE, SpindleMode.HUANYANG)


class ToolChangeMode(enum.IntEnum):
    DISABLED = 0
    MANUAL = 1
    RAPID_CHANGE = 2
