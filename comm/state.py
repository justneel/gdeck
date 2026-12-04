"""gDeck's own machine vocabulary, the same for every controller (comm/controllers/*).

The UI and the routines use these names; each controller maps its own reports onto them
(comm/controllers/<name>/protocol.py). The numbers are gDeck's; a controller whose wire values
happen to match may use them directly.
"""
import enum

AXES = "XYZA"
MOTORS = ("X", "Y1", "Y2", "Z", "A")


class MachState(enum.IntEnum):
    """What the machine is doing."""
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
    """What the controller is doing in system control (state SYSTEM_CTRL): IDLE between moves,
    JOG_DISTANCE during distance moves (jog steps, homing seeks), JOG_SPEED during velocity jogs."""
    IDLE = 0
    HOMING = 1
    PROBING = 2
    TOOL_SET = 3
    TOOL_CHANGE = 4
    JOG_DISTANCE = 5
    JOG_SPEED = 6
    RESTORE = 7


class SystemMode(enum.IntEnum):
    """Which system mode a routine enters (Machine.routine_mode)."""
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


# ---- machine settings gDeck keeps (ui/settings/store.py) ----

class SpindleMode(enum.IntEnum):
    """How the spindle is driven. Which of these a controller offers, and under what name, is its
    SPINDLE_MODES (comm/controllers/<name>/)."""
    IGNORE = 255
    MANUAL = 0
    OUTPUT = 1
    VFD = 2              # the controller's own RS-485 VFD protocol
    LASER_PWM = 3
    HUANYANG = 4


# Spindle modes that can run in reverse (a VFD the controller drives). MANUAL / OUTPUT switch a
# router on and off; they can't reverse. Ours, for "spin the bit in reverse for X/Y probing".
REVERSIBLE = (SpindleMode.VFD, SpindleMode.HUANYANG)


class ToolChangeMode(enum.IntEnum):
    DISABLED = 0
    MANUAL = 1
    RAPID_CHANGE = 2
