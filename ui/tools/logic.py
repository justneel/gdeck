"""The Tools screen's behaviour, without GTK (unit-tested): current tool and its length, the tool
setter, manual tool change, a small tool table, the spindle, and the 4 outputs.

Tool length: the spindle reference is measured once with no tool in the spindle; a tool's
offset = reference + tool setter reading, sent to the controller.

Which tool is in the spindle, names, diameters and the tool-change modes: ui/tooling.py.

Outputs: the 4 controller outputs, with the labels from Setup > I/O. "On at start-up"
(Setup > I/O) switches an output on every time this UI connects to the controller, e.g. the
power for a VFD. The E-stop doesn't touch the outputs (owner's wiring); neither do we.
"""
from comm import state as P
from comm.state import MANUAL_OK
from comm.routines import ManualToolChange, ToolSetter

from ..tooling import Tooling


def startup_outputs(machine, store):
    """Switch on the outputs marked "On at start-up". Returns the output numbers switched."""
    on = [i for i, flag in enumerate(store.get("output_startup")) if flag]
    for i in on:
        machine.set_output(i, True)
    return on



def gap_index(center, top, heights, spacing):
    """Where a dragged row goes: the number of other rows whose middle is above `center` (the
    floating row's centre), laying the other rows out from `top` with their recorded heights."""
    y, idx = top, 0
    for h in heights:
        if center <= y + h / 2:
            break
        idx += 1
        y += h + spacing
    return idx

class ToolsPanel:
    def __init__(self, machine, store):
        self._machine = machine
        self.store = store
        self.routine = None
        self.result = None
        self.tooling = Tooling(store)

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
        return self.tooling.set_current_tool(n)

    def table(self):
        return self.tooling.table()

    def tool(self, n):
        return self.tooling.tool(n)

    def current_diameter(self):
        return self.tooling.current_diameter() or 0.0

    def save_tool(self, number, diameter=0.0, name="", unit=None):
        return self.tooling.save_tool(number, diameter, name, unit)

    def move_tool(self, number, index):
        return self.tooling.move_tool(number, index)

    def delete_tool(self, number):
        self.tooling.delete_tool(number)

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

    def change_tool(self, n=None):
        """Manual tool change outside a program (moves to the change position, waits, measures).
        Tracking numbers: n = the tool to put in. Otherwise n is ignored (when names / diameters
        are tracked, the change step asks which tool was put in)."""
        tl = self.tooling
        if tl.tracks_number():
            if n is None or n < 1 or n > 255:
                return "Tool number must be 1 to 255."
            if n == self.current_tool():
                return "%s is already in the spindle." % tl.label(n)
        else:
            n = 0
        m = self.machine
        why = self._ready(need_setter=False)
        if why:
            return why
        nxt, now = tl.change_labels(n)
        return self._run(ManualToolChange(self.store, next_tool=n, current_tool=self.current_tool(),
                                          next_label=nxt, current_label=now,
                                          spindle_reference=self.store.get("spindle_reference"),
                                          old_tool_offset=(m.tool_offset or 0.0),
                                          warn_move=False))   # the Tools screen already asked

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

    def press(self, button, diameter=None, unit=None):
        """A tool-change card button: 'tc_ok', 'tc_tool:<id>' or 'abort'."""
        if button == "abort":
            self.stop()
        elif self.running() and isinstance(self.routine, ManualToolChange):
            self.tooling.press(self.routine, button, diameter, unit)

    def toolchange_prompt(self, imperial):
        r = self.routine if self.running() else None
        if not isinstance(r, ManualToolChange):
            return None
        return self.tooling.prompt(r, imperial, "Stop", steps=False)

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
            self.tooling.changed(r)
            imperial = self.store.get("imperial_units")
            m = self.machine
            if m is not None and m.modal is not None:
                imperial = m.modal.units == "in"
            self.result = (True, "%s%s" % (self.tooling.done_text(r, imperial),
                                           " Re-zero Z: no tool setter." if r.needs_z_reprobe else ""))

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
