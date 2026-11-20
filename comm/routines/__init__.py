"""Pi-driven machine routines: homing, probing (corners, hole center), tool setter, manual tool change.

gDeck runs these on the Pi, not in the controller: it switches the controller into a
"system mode" (0x0A), then moves it step by step (0x25 move to machine position, 0x20 move by a
distance), reading back STEPPERS_STARTED / STOPPED, probe / tool setter status codes, home
switches and machine position, with a timeout on each step.

Use: machine.run_routine(Homing(settings, "all")); Machine.poll() steps it; when it finishes the
machine emits routine_done(name, ok, message). `settings` is anything with get(key) using
ui.settings.store keys (mm, mm/min).

ALL OF THESE MOVE THE MACHINE: air-cut test with the spindle unplugged before real use.
"""
from .. import protocol as P

STEP_S = 0.1          # routines are stepped every 100 ms


class Routine:
    NAME = "routine"
    SYSTEM_MODE = P.SystemMode.GENERAL

    def __init__(self, settings):
        self.settings = settings
        self.m = None
        self.state = "IDLE"
        self.finished = False
        self.ok = None
        self.message = ""
        self.status = ""              # one line for the UI ("Probing X axis", ...)
        self.steppers_running = False
        self.mpos_ready = False
        self._deadline = None
        self._deadline_msg = ""
        self._next = 0.0
        self.now = 0.0

    # ------------------------------------------------------------ plumbing

    def attach(self, machine):
        self.m = machine
        self.now = machine.clock()
        machine.add_listener(self._event)

    @property
    def mpos(self):
        """Machine position, mm (STATUS_LITE every 100 ms, MPOS_LITE when asked)."""
        return self.m.status["mpos"]

    def step(self, now):
        if self.finished or now < self._next:
            return
        self._next = now + STEP_S
        self.now = now
        if self._deadline is not None and now > self._deadline:
            self.fail(self._deadline_msg)
            return
        self.service()

    def service(self):
        raise NotImplementedError

    def _event(self, kind, **info):
        if kind == "steppers":
            self.steppers_running = info["running"]
        elif kind == "mpos":
            self.mpos_ready = True
        self.on_event(kind, **info)

    def on_event(self, kind, **info):
        pass

    def finish(self, ok, message=""):
        if self.finished:
            return
        self.finished, self.ok, self.message = True, ok, message
        self.status = message
        if self.m is not None:
            self.m.remove_listener(self._event)
            self.leave()

    def leave(self):
        """What to send at the end. RTS-X: sysModeExit after every routine."""
        self.m.send(P.exit_system_mode())

    def fail(self, message):
        self.finish(False, message)

    def abort(self, message="Aborted"):
        self.finish(False, message)

    # ------------------------------------------------------------ helpers

    def set_timeout(self, seconds, message):
        self._deadline = self.now + seconds
        self._deadline_msg = message

    def sys_state(self):
        return self.m.status["state"]

    def in_system_mode(self):
        return self.sys_state() == P.MachState.SYSTEM_CTRL

    def enter_mode(self, mode=None):
        self.m.send(P.enter_system_mode(self.SYSTEM_MODE if mode is None else mode))

    def need_pos(self):
        """True (and asks for MPOS, 0xD8) until a fresh machine position has arrived."""
        if not self.mpos_ready:
            self.m.send(P.request_mpos())
            return True
        return False

    def stale_pos(self):
        self.mpos_ready = False

    def move_to(self, x, y, z, a, feed=0.0):
        """jogMpos (0x25): machine position, mm; feed 0 = the controller's rapid."""
        self.steppers_running = True
        self.m.send(P.move_machine(float(x), float(y), float(z), float(a), float(feed)))

    def move_by(self, x, y, z, a, speed=0.0):
        """jogDistance (0x20): relative move, mm; speed 0 = the controller's default."""
        self.steppers_running = True
        self.m.send(P.jog_distance(float(x), float(y), float(z), float(a), float(speed)))

    def cfg(self, key):
        return self.settings.get(key)


from .homing import Homing          # noqa: E402,F401
from .probing import Probing        # noqa: E402,F401
from .hole import HoleCenter        # noqa: E402,F401
from .toolset import ToolSetter     # noqa: E402,F401
from .toolchange import ManualToolChange   # noqa: E402,F401
