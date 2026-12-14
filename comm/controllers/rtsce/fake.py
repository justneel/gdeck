"""FakeGrbl as RTS-CE 1.0.0 (or the owner's 1.0.0-gdeck1, gdeck_build=True): $I with [NEWOPT:...PROBES=3] and [PLUGIN:RTS-CE v1.0.0], a tool
setter that only a G38 with P1 can touch (toolsetter_contacts), $RTS, $DFU. Not taken from a
controller: the replies follow RTS-CE's source (board/board.c, board/rts_io.c, grbl/report.c)."""
import re

from ..grblhal.fake import FakeGrbl

_P1 = re.compile(r"P\s*1(?![\d.])")


class FakeRtsce(FakeGrbl):
    OUTPUT_PORT_BASE = 0

    def __init__(self, *a, gdeck_build=False, **kw):
        """gdeck_build: the owner's 1.0.0-gdeck1 (EXPR in [NEWOPT:], servo alarms, $SDS)."""
        self.entered_dfu = False
        self.toolsetter_contacts = {}        # like contacts, for G38 ... P1 only
        self.gdeck_build = gdeck_build
        self.plugin = "RTS-CE v1.0.0-gdeck2" if gdeck_build else "RTS-CE v1.0.0"
        self.reboots = 0
        super().__init__(*a, **kw)
        self.settings.update({30: "1000.000", 395: "0"})   # RealTime's defaults: PWM spindle
        self.spindle = 0                         # the spindle running ($395 at start-up)

    def _dollar(self, line):
        if line == "$SDS" and not self.gdeck_build:
            self._say("error:3")                 # RealTime's 1.0.0: no driver status
            return
        m = re.fullmatch(r"\$(\d+)", line)
        if m:
            self._say("$%s=%s" % (m.group(1), self.settings.get(int(m.group(1)), "0")))
            self._say("ok")
            return
        if line == "$REBOOT":                    # USB drops; the controller starts again
            self._say("ok")
            self.reboots += 1
            self.spindle = int(self.settings[395])
            return
        if line != "$I":
            return super()._dollar(line)
        self._say("[VER:1.1f.20261127:]")
        self._say("[OPT:VNMSL,35,%d,3,0]" % self.rx_size)
        self._say("[NEWOPT:ENUMS,RT+,HOME,%sPROBES=3]" % ("EXPR," if self.gdeck_build else ""))
        if self.plugin:
            self._say("[PLUGIN:%s]" % self.plugin)
        self._say("ok")

    def _board_dollar(self, line):
        if line == "$DFU":
            self.entered_dfu = True
        elif line == "$RTS":
            self._say("[RTS:board=RTS-2,image=rts-ce-rts2,board_ok=1]")
            self._say("[RTS:expander=found,read=ok,in=0x0000,cache=0x0000,out=0x%04X,probe=0,"
                      "caps=3,vm=%d,vm_ok=%d]" % (sum(1 << b for b, on in zip((12, 13, 14, 11),
                                                                              self.outputs) if on),
                                                   0 if self.estop else 2890, 0 if self.estop else 1))
            self._say("[RTS:tca=0x0000,0x0000,0x03FF,0x07FF]")
            if self.gdeck_build:
                # bits: driver 1 X, 2 Y1, 3 Y2, 4 Z, 5 A; the generic fake's faults are X, Y, Y2, Z
                drv = self.faults & 0x0F
                self._say("[RTS:driver_fault_in=0x%02X,driver_faults=0x%02X]" % (drv, drv))
        else:
            return False
        return True

    def _gcode(self, body):
        up = body.upper()
        if "G38" in up and _P1.search(up):
            plate, self.contacts = self.contacts, self.toolsetter_contacts
            try:
                return super()._gcode(_P1.sub("", up))
            finally:
                self.contacts = plate
        return super()._gcode(body)
