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
from . import PLUGIN
from .dialect import gcode_layer

NOT_RTSCE = ("The controller runs grblHAL, but not RTS-CE. Check Setup > Preferences > "
             "Controller firmware and restart gDeck.")


class RtsceMachine(GrblMachine):
    firmware = "rtsce"
    OUTPUT_PORT_BASE = 0                   # OUT0-OUT3 = aux outputs P0-P3

    def __init__(self, link, gcode=None, **kw):
        self.board = None                  # last [RTS:...] report (expander, inputs, vm, vm_ok)
        self.expressions = False           # EXPR in [NEWOPT:]: the controller runs NGC itself
        super().__init__(link, gcode=gcode or gcode_layer(), **kw)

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
