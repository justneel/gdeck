"""Tool setter: measure the tool length, or the spindle reference.

Sequence: Z up to the top of its travel, XY to toolset_location, Z down to its Z, then coarse
search down at toolset_coarse (to the Z travel limit), back to 2 mm above the trip point, fine
search at toolset_fine, Z back up to the top over the setter. The controller reports the trip
(machine Z, mm).

purpose="tool":       tool offset = spindle reference + reading
purpose="reference":  spindle reference = -reading, and Z is re-set so the work Z doesn't jump.
                      No tool in the spindle.
`results` holds what was measured and sent.

MOVES THE MACHINE: air-cut test with the spindle unplugged first.
"""
from . import Routine, _num
from .. import state as P


class ToolSetter(Routine):
    NAME = "toolset"
    SYSTEM_MODE = P.SystemMode.TOOL_SET

    def __init__(self, settings, purpose="tool", spindle_reference=0.0, exit_mode=True):
        super().__init__(settings)
        self.purpose = purpose
        self.spindle_reference = float(spindle_reference or 0.0)
        self.exit_mode = exit_mode            # False when a tool change runs us inside its own mode
        self.toolset_status = None
        self.reading = None
        self.results = {}

    def on_event(self, kind, **info):
        if kind == "toolset":
            self.toolset_status = info["ok"]
        elif kind == "toolset_result":
            self.reading = info["z"]

    def attach(self, machine):
        super().attach(machine)
        self.state = "IDLE"
        self.status = "Moving to tool setter position."
        self.set_timeout(2, "Failed to enter toolset mode")

    def leave(self):
        if self.exit_mode:
            super().leave()

    def location(self):
        return [float(v) for v in self.cfg("toolset_location")]

    def service(self):
        st, mp = self.state, self.mpos
        loc = self.location()
        if st == "IDLE":
            if not self.in_system_mode():
                self.enter_mode()
                return
            self.state = "RAISE_Z"
            self.stale_pos()
            self.set_timeout(10, "Failed to reach safe Z height.")
        elif st == "RAISE_Z":
            if self.need_pos():
                return
            if mp[2] != 0:
                self.move_to(mp[0], mp[1], self.z_top(), mp[3])
            self.state = "WAIT_RAISE"
            self.set_timeout(5, "Failed to reach safe Z height.")
        elif st == "WAIT_RAISE":
            if self.steppers_running:
                return
            if mp[0] != loc[0] or mp[1] != loc[1]:
                self.move_to(loc[0], loc[1], self.z_top(), mp[3])
            self.state = "WAIT_POS"
            self.set_timeout(20, "Failed to reach toolset position")
        elif st == "WAIT_POS":
            if self.steppers_running:
                return
            self.move_to(loc[0], loc[1], loc[2], mp[3])
            self.state = "WAIT_LOWER"
            self.set_timeout(20, "Failed to reach toolset position")
        elif st == "WAIT_LOWER":
            if self.steppers_running:
                return
            self.probe(self.cfg("toolset_coarse"), "Probing tool setter.")
            self.state = "WAIT_PROBE"
        elif st == "WAIT_PROBE":
            if self.toolset_status is None:
                return
            if self.toolset_status and self.reading is not None:
                self.status = "Coarse probe success, retracting for fine probe."
                self.move_to(mp[0], mp[1], self.reading + self.param("toolset.backoff"), mp[3])
                self.state = "WAIT_RAISE_FINE"
                self.set_timeout(5, "Failed to retract for fine probe.")
            else:
                self.status = "Failed"
                self.move_to(loc[0], loc[1], self.z_top(), mp[3])
                self.state = "WAIT_SAFE"
                self.set_timeout(5, "Failed to reach safe Z height.")
        elif st == "WAIT_RAISE_FINE":
            if self.steppers_running:
                return
            self.probe(self.cfg("toolset_fine"), "Probing tool setter (fine speed).")
            self.state = "WAIT_PROBE_FINE"
        elif st == "WAIT_PROBE_FINE":
            if self.toolset_status is None:
                return
            self.status = "Success" if self.toolset_status else "Failed"
            self.move_to(loc[0], loc[1], self.z_top(), mp[3])
            self.state = "WAIT_SAFE"
            self.set_timeout(5, "Failed to reach safe Z height.")
        elif st == "WAIT_SAFE":
            if self.steppers_running:
                return
            if self.toolset_status and self.reading is not None:
                self.apply()
                self.finish(True, "Tool measured" if self.purpose == "tool" else "Spindle reference measured")
            else:
                self.fail("Failed to probe tool setter.")

    def probe(self, speed, text):
        speed = abs(float(speed))
        if speed <= 0:
            self.fail("Error: tool setter probe speed is zero.")
            return
        self.status = text
        self.toolset_status = None
        self.reading = None
        self.enter_mode()
        bottom = self.z_bottom()
        z0 = self.mpos[2]
        self.probe_to(self.mpos[0], self.mpos[1], bottom, speed, input="toolsetter")
        self.set_timeout(abs(bottom - z0) / (speed / 60.0) + 2, "Failed to measure tool length. Timeout.")

    def apply(self):
        if self.purpose == "tool":
            offset = round(self.spindle_reference + self.reading, 5)
            self.gcode("G43.1 Z%s" % _num(offset))
            self.m.refresh_tool_offset()
            self.results = {"reading": self.reading, "tool_offset": offset}
        else:
            # Keep the work Z where it was: Z work = machine - offset + delta.
            prev = self.spindle_reference
            delta = prev + self.reading
            off = self.m.work_offset[2] if self.m.work_offset else 0.0
            self.gcode("G10 L20 P0 Z%s" % _num((self.mpos[2] - off) + delta))
            self.m.set_spindle_reference(-1.0 * self.reading)
            self.m.refresh_offsets()
            self.results = {"reading": self.reading, "spindle_reference": -1.0 * self.reading}
