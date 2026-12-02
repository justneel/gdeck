"""Turn the machine off after a while with nobody using it (Setup > Preferences > Power).

Owner's request (2026-11-27): on by default, adjustable time (30 minutes to start with). When the
time is up a dialog counts down 30 seconds; unless Cancel is tapped, the touchscreen shuts down
(same command as Exit > Shut down).

What counts as use: a tap or key on the screen, the gamepad, a file arriving from the web page,
and anything the machine is doing (a job, running or paused; a routine such as homing; any motion;
the spindle on). While any of that lasts the clock doesn't run, so it never shuts down mid-job.

No GTK here (unit-tested); ui/app.py feeds it and shows the dialog. It never parks: the machine
doesn't move with nobody watching, whatever the Exit popup's "Park near home first" says.
"""
import math
import time

from comm import params as PARAMS
from comm import state as P

COUNTDOWN_S = 30        # default; Setup > Parameters (idle.countdown_s)
MIN_MINUTES, MAX_MINUTES = 1, 24 * 60

# Machine states where nothing moves (an E-stop or motor error left alone still counts as idle).
STILL = (None, P.MachState.IDLE, P.MachState.TIMEOUT, P.MachState.ESTOP,
         P.MachState.MOTOR_ERROR, P.MachState.SPINDLE_ERROR)


def machine_busy(m):
    """True while the controller is doing something the shutdown mustn't cut short."""
    if m is None:
        return False
    return bool(m.busy or m.status.get("state") not in STILL or m.status.get("spindle_on"))


def minutes_error(v):
    """Message for a bad "after how many minutes" value, or None."""
    if v != int(v) or not MIN_MINUTES <= v <= MAX_MINUTES:
        return "%d to %d minutes." % (MIN_MINUTES, MAX_MINUTES)
    return None


class IdleTimer:
    """watching -> (time up) counting -> (30 s) shut down. tick() says what to do."""

    def __init__(self, store, clock=time.monotonic):
        self.store, self.clock = store, clock
        self.last = clock()
        self.deadline = None             # countdown end while the dialog is up

    @property
    def counting(self):
        return self.deadline is not None

    def enabled(self):
        return bool(self.store.get("auto_power_off"))

    def timeout_s(self):
        return max(MIN_MINUTES, int(self.store.get("auto_power_off_min"))) * 60

    def activity(self, cancels=False):
        """Someone used the machine. Screen taps don't stop a countdown (the dialog covers the
        screen: only its Cancel does); the gamepad and the machine do (cancels=True)."""
        if self.counting and not cancels:
            return
        self.deadline = None
        self.last = self.clock()

    def cancel(self):
        self.activity(cancels=True)

    def remaining(self):
        """Whole seconds left on the countdown (0 when not counting)."""
        if not self.counting:
            return 0
        return max(0, int(math.ceil(self.deadline - self.clock())))

    def tick(self, busy):
        """Called often. Returns None, "ask" (show the countdown), "cancel" (take it down: the
        machine got busy or the setting was switched off) or "shutdown"."""
        now = self.clock()
        if busy or not self.enabled():
            was = self.counting
            self.deadline, self.last = None, now
            return "cancel" if was else None
        if self.counting:
            if now >= self.deadline:
                self.deadline = None
                self.last = now          # if the shutdown command fails, start over
                return "shutdown"
            return None
        if now - self.last >= self.timeout_s():
            self.deadline = now + PARAMS.value("idle.countdown_s", self.store)
            return "ask"
        return None
