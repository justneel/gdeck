"""When the motor error dialog may open or change, without GTK (unit-tested).

A servo driver's alarm line flickers for a moment when it is reset or re-enabled: after one Reset
the mask pulsed X, Y, a one-second MOTOR_ERROR state, then Z (owner's wood-crash test,
2026-12-14), and every pulse opened another dialog with its own Reset. So the dialog waits until
the mask has stopped changing, a little longer right after a Reset, and never more than
MAX_WAIT_S after the first change.
"""
import time

QUIET_S = 1.5          # no change in the mask for this long: it is real
AFTER_RESET_S = 3.5    # ... this long within RESET_WINDOW_S of a Reset (drivers settle)
RESET_WINDOW_S = 10.0
MAX_WAIT_S = 8.0       # a mask that never stops changing still shows by now


class MotorAlarmSettle:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.first = None              # when the current burst of changes began
        self.last = None               # the latest change
        self.reset_at = None
        self.unknown = False           # a controller said "alarm, no motor named"

    def changed(self, unknown=False):
        now = self.clock()
        if self.first is None:
            self.first = now
        self.last = now
        self.unknown = self.unknown or bool(unknown)

    def reset_sent(self):
        self.reset_at = self.clock()

    def pending(self):
        return self.first is not None

    def due(self):
        """True once the dialog may be built from the mask as it is now (then call done())."""
        if self.first is None:
            return False
        now = self.clock()
        recent = self.reset_at is not None and now - self.reset_at < RESET_WINDOW_S
        return now - self.last >= (AFTER_RESET_S if recent else QUIET_S) or \
            now - self.first >= MAX_WAIT_S

    def done(self):
        unknown, self.first, self.last, self.unknown = self.unknown, None, None, False
        return unknown
