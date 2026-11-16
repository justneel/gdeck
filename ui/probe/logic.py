"""The Probe screen's behaviour, without GTK (unit-tested).

Choices (remembered): Z only or X/Y/Z; probe block or directly on a conductive workpiece; which
corner (front-left, front-right, back-left, back-right). The tool diameter comes from the tool
table for the current tool, or is typed in. Start runs redline.routines.Probing.

Also a live "probe test": while the screen is open the probe input (0xB4) is read every 0.25 s,
so touching the block to the bit shows "Touching". Check it before every probe run.
"""
from redline import protocol as P
from redline.machine import MANUAL_OK
from redline.routines import Probing
from redline.routines.probing import CORNERS

SOURCES = (("block", "Probe block"), ("workpiece", "On the workpiece"))
MODES = (("XYZ", "X, Y and Z"), ("Z", "Z only"))
GRID = (("BL", "BR"), ("FL", "FR"))       # top view: back row, front row


class ProbePanel:
    def __init__(self, machine, store, tools=None):
        self._machine = machine
        self.store = store
        self.tools = tools                 # ToolsPanel: current tool's diameter
        self.mode = store.get("probe_mode") if store.get("probe_mode") in ("XYZ", "Z") else "XYZ"
        self.source = store.get("probe_source") if store.get("probe_source") in ("block", "workpiece") \
            else "block"
        self.corner = store.get("probe_corner") if store.get("probe_corner") in CORNERS else "FL"
        self.diameter = None               # typed-in diameter (mm), None = from the tool table
        self.routine = None
        self.result = None                 # (ok, text) of the last run

    @property
    def machine(self):
        return self._machine()

    # ------------------------------------------------------------ choices

    def set_mode(self, mode):
        self.mode = mode
        self.store.set("probe_mode", mode)

    def set_source(self, source):
        self.source = source
        self.store.set("probe_source", source)

    def set_corner(self, corner):
        self.corner = corner
        self.store.set("probe_corner", corner)

    def set_diameter(self, mm):
        self.diameter = float(mm) if mm else None

    def tool_diameter(self):
        """(mm, where it came from)."""
        if self.diameter is not None:
            return self.diameter, "typed in"
        if self.tools is not None:
            d = self.tools.current_diameter()
            if d:
                return d, "T%d in the tool table" % self.store.get("current_tool")
        return 0.0, "not set"

    def description(self):
        """What will happen, in words, for the card under the choices."""
        dims = self.store.get("probe_dimensions")
        name = CORNERS[self.corner][2].lower()
        if self.mode == "Z":
            if self.source == "block":
                return ("Put the probe block on the workpiece under the bit. Z0 = top of the "
                        "workpiece (block %.2f mm thick)." % dims[2])
            return "Bit above the workpiece. Z0 = the touched surface (needs a conductive workpiece)."
        if self.source == "block":
            return ("Put the probe block on the %s corner, bit over the block about 10 mm from its "
                    "inner edges. X0 Y0 = that corner, Z0 = top of the workpiece." % name)
        return ("Bit over the workpiece about 10 mm in from the %s corner. It touches the top, then "
                "both edges from outside. X0 Y0 = the corner, Z0 = the top." % name)

    # ------------------------------------------------------------ run

    def can_start(self):
        m = self.machine
        if m is None or m.status["state"] is None:
            return False, "Not connected"
        if m.busy:
            return False, "Machine busy"
        if m.status["state"] not in MANUAL_OK:
            return False, "Machine not ready"
        if m.homed is None or not all(m.homed[:3]):
            return False, "Home the machine first: probing moves to the travel limits."
        if self.mode == "XYZ" and self.tool_diameter()[0] <= 0:
            return False, "Enter the tool diameter (X/Y probing needs it)."
        return True, ""

    def start(self):
        """Returns None or a message. MOVES THE MACHINE: air-cut test first."""
        ok, why = self.can_start()
        if not ok:
            return why
        r = Probing(self.store, self.mode, self.source, self.corner, self.tool_diameter()[0])
        try:
            self.machine.run_routine(r)
        except RuntimeError as e:
            return str(e)
        self.routine = r
        self.result = None
        return None

    def stop(self):
        m = self.machine
        if m is not None and self.routine is not None and m.routine is self.routine:
            m.abort()

    def running(self):
        m = self.machine
        return self.routine is not None and m is not None and m.routine is self.routine

    def status(self):
        if self.running():
            return self.routine.status
        if self.result:
            return self.result[1]
        return ""

    def on_event(self, kind, **info):
        if kind == "routine_done" and info.get("name") == "probing" and self.routine is not None:
            r, self.routine = self.routine, None
            if info["ok"]:
                vals = ", ".join("%s%s" % (a, "0" if abs(v) < 1e-9 else "=%g" % v)
                                 for a, v in sorted(r.results.items()))
                self.result = (True, "Done. Set %s at the touched point%s." %
                               (vals, "s" if len(r.results) > 1 else ""))
            else:
                self.result = (False, info.get("message", "Probing failed"))

    # ------------------------------------------------------------ probe test

    def poll_input(self):
        m = self.machine
        if m is not None and not m.busy:
            m.send(P.request_probe_state())

    def touching(self):
        m = self.machine
        return None if m is None else m.probe_input
