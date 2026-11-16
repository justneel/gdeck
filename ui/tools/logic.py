"""The Tools screen's behaviour, without GTK (unit-tested): current tool and its length, the tool
setter, manual tool change, a small tool table, the spindle, and the 4 outputs.

Tool length (as RTS-X): the spindle reference is measured once with no tool in the
spindle; a tool's offset = reference + tool setter reading, sent with 0x52.

Outputs: the 4 controller outputs (0x30), with the labels from Setup > I/O. "On at start-up"
(Setup > I/O) switches an output on every time this UI connects to the controller, e.g. the
power for a VFD. The E-stop doesn't touch the outputs (owner's wiring); neither do we.
"""
from redline import protocol as P
from redline.machine import MANUAL_OK
from redline.routines import ManualToolChange, ToolSetter


def startup_outputs(machine, store):
    """Switch on the outputs marked "On at start-up". Returns the output numbers switched."""
    on = [i for i, flag in enumerate(store.get("output_startup")) if flag]
    for i in on:
        machine.set_output(i, True)
    return on


class ToolsPanel:
    def __init__(self, machine, store):
        self._machine = machine
        self.store = store
        self.routine = None
        self.result = None

    @property
    def machine(self):
        return self._machine()

    # ------------------------------------------------------------ tool

    def current_tool(self):
        return self.store.get("current_tool")

    def tool_offset(self):
        m = self.machine
        return None if m is None else m.tool_offset

    def set_current_tool(self, n):
        """Tell the UI which tool is in the spindle (no motion)."""
        if n < 0 or n > 255:
            return "Tool number must be 0 (none) to 255."
        self.store.set("current_tool", int(n))
        return None

    def table(self):
        return sorted(self.store.get("tools"), key=lambda t: t.get("number", 0))

    def tool(self, n):
        for t in self.store.get("tools"):
            if t.get("number") == n:
                return t
        return None

    def current_diameter(self):
        t = self.tool(self.current_tool())
        return float(t.get("diameter") or 0.0) if t else 0.0

    def save_tool(self, number, diameter, name=""):
        if number < 1 or number > 255:
            return "Tool number must be 1 to 255."
        if diameter < 0 or diameter > 100:
            return "Diameter must be 0 to 100 mm."
        tools = [t for t in self.store.get("tools") if t.get("number") != number]
        tools.append({"number": int(number), "diameter": float(diameter), "name": name.strip()})
        self.store.set("tools", tools)
        return None

    def delete_tool(self, number):
        self.store.set("tools", [t for t in self.store.get("tools") if t.get("number") != number])

    # ------------------------------------------------------------ tool setter / change

    def _ready(self, need_setter=True):
        m = self.machine
        if m is None or m.status["state"] is None:
            return "Not connected"
        if m.busy:
            return "Machine busy"
        if m.status["state"] not in MANUAL_OK:
            return "Machine not ready"
        if m.homed is None or not all(m.homed[:3]):
            return "Home the machine first."
        if need_setter and not self.store.get("toolset_enable"):
            return "The tool setter is off (Setup > Tool > General)."
        return None

    def _run(self, routine):
        why = self._ready(need_setter=isinstance(routine, ToolSetter))
        if why:
            return why
        try:
            self.machine.run_routine(routine)
        except RuntimeError as e:
            return str(e)
        self.routine = routine
        self.result = None
        return None

    def measure_tool(self):
        """Tool setter: measure the tool in the spindle. MOVES THE MACHINE."""
        return self._run(ToolSetter(self.store, "tool", self.store.get("spindle_reference")))

    def measure_reference(self):
        """Tool setter with NO tool in the spindle: the spindle reference. MOVES THE MACHINE."""
        return self._run(ToolSetter(self.store, "reference", self.store.get("spindle_reference")))

    def reset_offset(self):
        m = self.machine
        if m is None:
            return "Not connected"
        m.set_tool_offset(0.0)
        return None

    def change_tool(self, n):
        """Manual tool change outside a program (moves to the change position, waits, measures)."""
        if n < 1 or n > 255:
            return "Tool number must be 1 to 255."
        if n == self.current_tool():
            return "T%d is already in the spindle." % n
        m = self.machine
        why = self._ready(need_setter=False)
        if why:
            return why
        return self._run(ManualToolChange(self.store, next_tool=n, current_tool=self.current_tool(),
                                          spindle_reference=self.store.get("spindle_reference"),
                                          old_tool_offset=(m.tool_offset or 0.0)))

    def running(self):
        m = self.machine
        return self.routine is not None and m is not None and m.routine is self.routine

    def status(self):
        if self.running():
            return self.routine.status
        return self.result[1] if self.result else ""

    def waiting(self):
        r = self.routine
        return getattr(r, "waiting", None) if self.running() else None

    def confirm(self):
        if self.running() and hasattr(self.routine, "confirm"):
            self.routine.confirm()

    def stop(self):
        if self.running():
            self.machine.abort()

    def on_event(self, kind, **info):
        if kind != "routine_done" or self.routine is None or info.get("name") != self.routine.NAME:
            return
        r, self.routine = self.routine, None
        if not info["ok"]:
            self.result = (False, info.get("message", "Failed"))
            return
        if isinstance(r, ToolSetter):
            if r.purpose == "reference":
                self.store.set("spindle_reference", r.results["spindle_reference"])
                self.result = (True, "Spindle reference measured.")
            else:
                self.result = (True, "Tool length measured: offset %.3f mm." % r.results["tool_offset"])
        else:
            self.store.set("current_tool", r.next_tool)
            self.result = (True, "T%d is in.%s" % (r.next_tool, " Re-zero Z: no tool setter."
                                                    if r.needs_z_reprobe else ""))

    # ------------------------------------------------------------ spindle

    def spindle_on(self, rpm=None):
        m = self.machine
        if m is None:
            return "Not connected"
        rpm = int(rpm or self.store.get("spindle_rpm"))
        self.store.set("spindle_rpm", rpm)
        try:
            m.spindle_on(rpm)
        except RuntimeError as e:
            return str(e)
        return None

    def spindle_off(self):
        m = self.machine
        if m is not None:
            m.spindle_off()

    # ------------------------------------------------------------ outputs

    def outputs(self):
        """[(n, label, on or None, on at start-up)]"""
        m = self.machine
        states = m.outputs if m is not None and m.outputs else (None,) * 4
        labels = self.store.get("output_labels")
        start = self.store.get("output_startup")
        return [(i, labels[i], states[i], start[i]) for i in range(4)]

    def toggle_output(self, n):
        m = self.machine
        if m is None:
            return "Not connected"
        cur = m.outputs[n] if m.outputs else False
        m.set_output(n, not cur)
        return None

    def set_startup(self, n, on):
        self.store.set_item("output_startup", n, bool(on))
