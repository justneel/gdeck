"""Home by itself after a parked shutdown (Setup > Preferences > Power, off by default).

Owner's request (2026-12-03): when Exit's "Park near home first" parked the machine before the
last shutdown, the next power-on can home without a tap. Once the controller is ready (connected,
settings pushed, E-stop out, motors OK and the VFD answering: the USB capture of 2026-11-16 shows
the controller in SPINDLE_ERROR from power-on until the VFD answers, then IDLE) and only homing is
left, and has stayed so for a moment (home.auto_settle_s, 2 s: right after the VFD answers gDeck
sends its cycle stop / abort / G54, and the state may still change), a dialog counts down
(Setup > Parameters > Homing, 7 s by default). Unless Cancel is tapped it homes all axes at the
slow speed only (MachinePanel.home(slow_only=True)), limited per controller (its
SLOW_HOME_FROM_PARK):
  stock ("distance"): only the 15 mm slow pass of each axis (comm/controllers/rts/homing.py);
  grblHAL ("time"): $H with $25 slowed to $24, stopped by a soft reset after a time limit
  (comm/controllers/grblhal/settings.py slow_home_limit_s; its $H can't skip the search).
An axis not where it was parked makes the homing fail; Home all on the Machine screen then homes
the usual way.

Asked once per controller connection: Cancel, a failure or any other outcome isn't asked again
until the controller reconnects (a power cycle). The countdown stops without homing if another
popup replaces it, or if E-stop is pressed; it doesn't start while another popup is open. If the machine stops being ready for another reason
(the VFD drops out again) the dialog closes and waits for it to be ready again.

No GTK here (unit-tested); ui/app.py feeds it and shows the dialog.
"""
import math
import time

from comm import controllers
from comm import params as PARAMS
from comm import state as P

from . import controller


class AutoHome:
    """waiting -> (ready) counting -> (time up) home. tick() says what to do."""

    def __init__(self, panel, store, clock=time.monotonic):
        self.panel, self.store, self.clock = panel, store, clock
        self.deadline = None       # countdown end while the dialog is up
        self._done_for = None      # the Machine this was already decided for
        self._ready_since = None   # when ready() last became true while waiting

    @property
    def counting(self):
        return self.deadline is not None

    def countdown_s(self):
        return int(PARAMS.value("home.auto_countdown_s", self.store))

    def remaining(self):
        return max(0, int(math.ceil(self.deadline - self.clock()))) if self.counting else 0

    def limit_kind(self):
        """"distance", "time" or False: the selected controller's SLOW_HOME_FROM_PARK."""
        return getattr(controllers.get(controller.name(self.store)), "SLOW_HOME_FROM_PARK", False)

    def supported(self):
        return bool(self.limit_kind())

    def time_limit_s(self):
        """grblHAL: how long the slow $H may run (comm.controllers.grblhal.settings)."""
        from comm.controllers.grblhal import settings as GS
        return GS.slow_home_limit_s({k: self.store.get(k) for k in GS.KEYS})

    def limit_text(self, units="mm"):
        """What limits the movement, for the dialog."""
        if self.limit_kind() == "time":
            return ("Slow speed only, stopped after %d s (grblHAL searches until it finds the "
                    "switch, so the time is the limit)." % round(self.time_limit_s()))
        xy = PARAMS.value("home.fine_xy", self.store)
        z = PARAMS.value("home.fine_z", self.store)
        f, u = (25.4, '"') if units == "in" else (1.0, " mm")
        d = ("%g%s" % (round(xy / f, 2), u)) if xy == z else \
            ("%g%s (Z %g%s)" % (round(xy / f, 2), u, round(z / f, 2), u))
        return "Slow pass only: each axis moves at most %s toward its home end." % d

    def parked(self):
        """Every axis to home was parked at the last Exit."""
        parked = self.store.get("parked_axes") or ""
        return all(a in parked for a in self.panel.axes())

    def wanted(self):
        """The setting is on, the machine was parked, and this controller can do it."""
        return bool(self.store.get("auto_home_after_park")) and self.parked() and self.supported()

    def ready(self):
        """Everything but homing is ready, and no axis is homed yet (a fresh power-on)."""
        m = self.panel.machine
        if m is None or m.routine is not None:
            return False
        # Stock reports which axes are homed (None: not heard yet). gDeck's grblHAL backend
        # only knows after its own $H, so None there means not homed.
        if m.homed is None and self.limit_kind() != "time":
            return False
        if any(self.panel.homed(a) for a in self.panel.axes()):
            return False
        left = [c.title for c in self.panel.checks() if not c.ok]
        return left == ["Machine homed"] and self.panel._idle() and not self.panel.jogging()

    def tick(self, can_ask=True):
        """None, "ask" (show the dialog), "close" (take it down, keep waiting), "stop" (take it
        down, done for this connection) or "home" (take it down and home now).
        can_ask False (another popup is open): wait, don't cover it."""
        m = self.panel.machine
        if m is None:
            self._done_for = None
            return self._stop("close") if self.counting else None
        if self._done_for is m:
            return None
        if not self.counting:
            if not (self.wanted() and self.ready()):
                self._ready_since = None
                return None
            now = self.clock()
            if self._ready_since is None:
                self._ready_since = now
            if can_ask and now - self._ready_since >= PARAMS.value("home.auto_settle_s", self.store):
                self.deadline = now + self.countdown_s()
                return "ask"
            return None
        if m.status.get("state") == P.MachState.ESTOP:
            self._done_for = m
            return self._stop("stop")
        if not self.wanted() or not self.ready():
            return self._stop("close")
        if self.clock() >= self.deadline:
            self._done_for = m
            return self._stop("home")
        return None

    def _stop(self, what):
        self.deadline = self._ready_since = None
        return what

    def cancel(self):
        """Cancel tapped, or another popup took the countdown's place: not again this connection."""
        self.deadline = self._ready_since = None
        self._done_for = self.panel.machine

    def home(self):
        """Home now (time up, or Home now tapped). Returns why it couldn't start, or None."""
        self.deadline = None
        self._done_for = self.panel.machine
        return self.panel.home("all", slow_only=True)
