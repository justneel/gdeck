"""Tool setter setup: find the tool setter's X, Y and Z start height by jogging (no GTK, unit-tested).

Steps:
  1. intro
  2. jog X/Y until the spindle is roughly over the setter
  3. jog Z so the longest tool clears the setter: this machine Z is the start height
     (toolset_location[2], where the routine starts its search down)
  4. lower Z until the bit is just above the setter and center it: this machine X/Y is saved
  5. done: toolset_location = [X, Y, Z start] (machine mm, rounded to 3 decimals)
Needs the machine homed and ready to start, and only saves at the last step; Cancel keeps the old
position. It also:
  - has Back;
  - waits for motion to stop before Next (a position read mid-jog would be wrong);
  - refuses a start height below the height where the bit was "just above the setter" in step 4
    (the search would start inside the setter).
The wizard itself never moves the machine: the user jogs. The position is a Pi-side setting.
"""
from comm.state import MANUAL_OK

MM_PER_IN = 25.4

STEPS = ("intro", "xy", "z", "center", "done")

TEXT = {
    "intro": "This guides you through setting the tool setter's position. You jog the machine; "
             "nothing moves on its own.",
    "xy": "Jog until the spindle is roughly over the tool setter. You refine it in step 3.",
    "z": "Jog Z up or down so your longest tool will clear the tool setter, with some room to "
         "spare. This is where measuring starts its search down.",
    "center": "Put a bit in (or use the spindle nose), lower Z until it's just above the tool "
              "setter, and center it over the setter.",
    "done": "Tool setter setup complete. The position has been saved.",
}


class SetterSetup:
    def __init__(self, panel, store):
        self.panel = panel               # MachinePanel: the machine, jog state, units, Stop
        self.store = store
        self.step = None
        self.start_z = None              # captured at the end of step "z" (machine mm)
        self.xy = None                   # captured at the end of step "center"
        self.saved = None

    @property
    def machine(self):
        return self.panel.machine

    def units(self):
        return self.panel.units()

    # ------------------------------------------------------------ state

    def not_ready(self):
        """Why the wizard can't start, or None (needs: homed and ready)."""
        m = self.machine
        if m is None or m.status["state"] is None:
            return "Not connected."
        if m.homed is None or not all(m.homed[:3]):
            return "Home the machine before setting up the tool setter."
        if m.busy or m.status["state"] not in MANUAL_OK:
            return "The machine isn't ready. Check that it isn't busy."
        return None

    def _moving(self):
        m = self.machine
        return m is not None and (self.panel.jogging() or m.status.get("state") not in MANUAL_OK)

    def mpos(self):
        m = self.machine
        if m is None or m.status.get("mpos") is None:
            return None
        return [float(v) for v in m.status["mpos"][:3]]

    @property
    def index(self):
        return STEPS.index(self.step) if self.step else -1

    def text(self):
        return TEXT.get(self.step, "")

    # ------------------------------------------------------------ steps

    def start(self):
        why = self.not_ready()
        if why:
            return why
        self.step = "intro"
        self.start_z = self.xy = self.saved = None
        return None

    def next(self):
        """Go on to the next step; returns an error string, or None."""
        if self.step == "done":
            self.step = None
            return None
        if self.step in ("z", "center"):
            if self.machine is None or self.machine.status.get("state") is None:
                return "Not connected."
            if self._moving():
                return "Wait for the machine to stop."
            pos = self.mpos()
            if self.step == "z":
                self.start_z = round(pos[2], 3)
            else:
                if pos[2] > self.start_z:
                    return ("The bit is higher than the start height from step 2 (%s). Go Back "
                            "and raise the start height, or lower the bit to just above the "
                            "tool setter." % self.fmt(self.start_z))
                self.xy = [round(pos[0], 3), round(pos[1], 3)]
                self.saved = [self.xy[0], self.xy[1], self.start_z]
                self.store.set("toolset_location", list(self.saved))
        self.step = STEPS[self.index + 1]
        return None

    def back(self):
        if self.step in ("xy", "z", "center"):
            self.step = STEPS[self.index - 1]

    def cancel(self):
        """Leave without saving (only the last step saves). Stops any jog."""
        if self.step != "done":
            self.panel.stop()
        self.step = None

    @property
    def active(self):
        return self.step is not None

    # ------------------------------------------------------------ display

    def fmt(self, mm):
        if mm is None:
            return "-"
        if self.units() == "in":
            return "%.3f in" % (mm / MM_PER_IN)
        return "%.1f mm" % mm

    def rows(self):
        """[(label, value)] for the step: live position, then what's been captured."""
        pos = self.mpos()
        out = []
        if self.step in ("xy", "z", "center") and pos:
            out.append(("Machine position", "   ".join(
                "%s %s" % (a, self.fmt(v)) for a, v in zip("XYZ", pos))))
        if self.step in ("center", "done") and self.start_z is not None:
            out.append(("Start height Z", self.fmt(self.start_z)))
        if self.step == "done" and self.saved:
            out.append(("Tool setter X", self.fmt(self.saved[0])))
            out.append(("Tool setter Y", self.fmt(self.saved[1])))
        return out

    def done_note(self):
        if self.step == "done" and not self.store.get("toolset_enable"):
            return "\"Tool setter installed\" is off in Setup > Tools: turn it on to measure tools."
        return ""
