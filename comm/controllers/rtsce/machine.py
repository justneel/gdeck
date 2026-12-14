"""GrblMachine for RTS-CE: its G-code layer, a firmware check from $I, the $RTS board report.

What $I says about the build:
  - EXPR in [NEWOPT:] (NGC expressions compiled in, the owner's build): the G-code layer switches
    to the dialect with ngc on, so #parameters / expressions / O-codes go to the controller as
    written instead of being worked out by gDeck.
  - a version with "-gdeck" (github.com/justneel/rts-ce, 1.0.0-gdeck1 on): the RTS-2's servo
    driver alarms raise alarm 17 and $SDS names the driver, so motor faults are asked for as on
    generic grblHAL. RealTime's 1.0.0 doesn't read those inputs: no query (its $SDS only errors).
"""
from ..grblhal.machine import GrblMachine
from . import PLUGIN, SPINDLE_IDS
from .dialect import gcode_layer

# $REBOOTs gDeck sent to switch the spindle, across connections (each restart is a new
# connection): a controller that keeps coming back with the old $395 isn't restarted forever.
_spindle_restarts = [0]
MAX_SPINDLE_RESTARTS = 2
# Settings reach the EEPROM when the controller is next idle, not with the ok: wait before the
# restart (2026-12-14: an immediate $REBOOT came back with the old $395 once).
RESTART_DELAY_S = 2.0

NOT_RTSCE = ("The controller runs grblHAL, but not RTS-CE. Check Setup > Preferences > "
             "Controller firmware and restart gDeck.")


class RtsceMachine(GrblMachine):
    firmware = "rtsce"
    OUTPUT_PORT_BASE = 0                   # OUT0-OUT3 = aux outputs P0-P3

    def __init__(self, link, gcode=None, **kw):
        self.board = None                  # last [RTS:...] report (expander, inputs, vm, vm_ok)
        self.expressions = False           # EXPR in [NEWOPT:]: the controller runs NGC itself
        self.spindle_running = None        # $395 as the controller started with (read at connect)
        self.restarting = False            # $REBOOT due: the USB port goes away and comes back
        self._restart_at = None
        super().__init__(link, gcode=gcode or gcode_layer(), **kw)

    def _queue_connect(self):
        self._queue("$395", "query")       # answered "$395=N" before the push sets it
        super()._queue_connect()

    def _on_line(self, text):
        if self.spindle_running is None and text.startswith("$395="):
            self.spindle_running = text[5:].strip()
        return super()._on_line(text)

    def _setting_accepted(self, text):
        """$395 takes effect only at start-up: restart the controller when the push changed it
        (once; the next connect reads the new value). The USB port drops and gDeck reconnects."""
        if not text.startswith("$395="):
            return
        new = text[5:].strip()
        if self.spindle_running is None or new == self.spindle_running or self.restarting:
            return
        if _spindle_restarts[0] >= MAX_SPINDLE_RESTARTS:
            self._emit("message", text="The controller still starts with its old spindle after "
                       "%d restarts. Switch it off and on." % _spindle_restarts[0])
            return
        self.restarting = True
        self._restart_at = self.clock() + RESTART_DELAY_S
        self._emit("message", text="Restarting the controller to switch the spindle")

    def poll(self):
        super().poll()
        if self._restart_at is not None and self.clock() >= self._restart_at \
                and self.job is None and self.routine is None:
            self._restart_at = None
            _spindle_restarts[0] += 1
            self._queue("$REBOOT", "cmd")

    def set_setting(self, key, value, axis=None):
        """Setup > Spindle on RTS-CE: the mode is $395 (restart when changed), max RPM is $30."""
        if key == "spindle_mode":
            self._require_idle()
            sid = SPINDLE_IDS.get(int(value))
            if sid is not None:
                self._queue("$395=%d" % sid, "setting")
            self._emit("setting_sent", key=key, axis=axis, value=value)
        elif key == "spindle_max_rpm":
            self._require_idle()
            self._queue("$30=%d" % int(value), "setting")
            self._emit("setting_sent", key=key, axis=axis, value=value)
        else:
            super().set_setting(key, value, axis)

    @property
    def version(self):
        """RTS-CE's version from $I ("1.0.0"), None until it has answered."""
        return self.plugins.get(PLUGIN)

    @property
    def driver_faults(self):
        """The build reads the servo driver alarm inputs (the owner's -gdeck builds)."""
        return "-gdeck" in (self.version or "")

    def _ident_done(self):
        if PLUGIN not in self.plugins:
            self._wrong_firmware(NOT_RTSCE, "rtsce")
        elif self.motion_block == NOT_RTSCE:
            self.motion_block = None

    def query_motor_faults(self):
        if self.driver_faults:
            super().query_motor_faults()

    def query_board(self):
        """$RTS: expander, inputs, motor supply (diagnostics; answers [RTS:...] lines)."""
        self._queue("$RTS", "query")

    def _on_bracket(self, tag, body):
        if tag == "NEWOPT" and "EXPR" in body.split(",") and not self.expressions:
            self.expressions = True
            self.gcode = gcode_layer(ngc=True)
        if tag != "RTS":
            return super()._on_bracket(tag, body)
        # Two kinds: board=...,image=...,board_ok=... and expander=...,in=...,vm=...,vm_ok=...
        # (a third, tca=<4 registers>, has no key=value pairs worth keeping).
        info = dict(kv.split("=", 1) for kv in body.split(",") if "=" in kv)
        if "tca" not in info:
            self.board = dict(self.board or {}, **info)
            self._emit("board", info=dict(self.board))
