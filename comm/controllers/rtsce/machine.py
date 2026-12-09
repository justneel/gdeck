"""GrblMachine for RTS-CE: its G-code layer, a firmware check from $I, the $RTS board report,
and no motor-fault query (RTS-CE 1.0.0 doesn't read the RTS-2's servo alarm inputs, so there is
nothing to ask; grblHAL's $SDS would only answer an error)."""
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
        super().__init__(link, gcode=gcode or gcode_layer(), **kw)

    @property
    def version(self):
        """RTS-CE's version from $I ("1.0.0"), None until it has answered."""
        return self.plugins.get(PLUGIN)

    def _ident_done(self):
        if PLUGIN not in self.plugins:
            self._wrong_firmware(NOT_RTSCE, "rtsce")
        elif self.motion_block == NOT_RTSCE:
            self.motion_block = None

    def query_motor_faults(self):
        pass

    def query_board(self):
        """$RTS: expander, inputs, motor supply (diagnostics; answers [RTS:...] lines)."""
        self._queue("$RTS", "query")

    def _on_bracket(self, tag, body):
        if tag != "RTS":
            return super()._on_bracket(tag, body)
        # Two kinds: board=...,image=...,board_ok=... and expander=...,in=...,vm=...,vm_ok=...
        # (a third, tca=<4 registers>, has no key=value pairs worth keeping).
        info = dict(kv.split("=", 1) for kv in body.split(",") if "=" in kv)
        if "tca" not in info:
            self.board = dict(self.board or {}, **info)
            self._emit("board", info=dict(self.board))
