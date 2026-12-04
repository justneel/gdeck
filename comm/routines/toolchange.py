"""Manual tool change, for an M6 in a program or from the Tools screen.

Sequence:
  Z up to the top of its travel -> spindle off (wait until it stops) -> **user confirms the machine is clear**
  -> XY to manual_toolchange_location, then down to its Z -> **user changes the tool, taps Done**
  -> tool setter measures it (when the tool setter is enabled) and sets the tool offset ->
  (in a program) Z up, back to where the program stopped, spindle back on at its speed (waits
  until within 5 %), Z down to the old height corrected for the new tool length.
The controller then carries on with the program when the routine leaves system mode.

`waiting` is the prompt the UI must show while the routine waits for the user (confirm()): "the
machine will move rapidly, confirm it's clear", then "change the tool". `next_label` / `current_label` are what
the prompts call the tools (the UI passes tool names, or "the new bit" when it doesn't track
tool numbers); `chosen_tool` is where the UI records which listed tool the user put in.

Without a tool setter (toolset_enable off) the measurement is skipped and `needs_z_reprobe` is set
so the UI can tell the user to re-probe Z. Every step has a timeout except the two user waits.
TODO(hw): that the controller resumes the program when the routine leaves system mode after a
tool change request.
MOVES THE MACHINE: air-cut test with the spindle unplugged first.
"""
from . import Routine
from .toolset import ToolSetter
from .. import state as P


class ManualToolChange(Routine):
    NAME = "toolchange"
    SYSTEM_MODE = P.SystemMode.TOOL_CHANGE

    def __init__(self, settings, next_tool, current_tool=0, return_to=None, spindle_rpm=0,
                 spindle_target=0, spindle_reference=0.0, old_tool_offset=0.0, unload_only=False,
                 next_label=None, current_label=None, warn_move=True):
        super().__init__(settings)
        self.warn_move = warn_move             # False: the caller already warned (Tools screen)
        self.next_tool, self.current_tool = int(next_tool), int(current_tool)
        # What the prompts call the tools (the UI's names: "T3", "1/4 downcut", "the new bit").
        self.next_label = next_label or "tool T%d" % self.next_tool
        self.current_label = current_label or "tool T%d" % self.current_tool
        self.chosen_tool = 0                   # set by the UI: which listed tool was put in (0 = other)
        self.return_to = list(return_to) if return_to is not None else None   # machine pos, mm
        if self.return_to is not None:
            self.return_to[2] -= float(old_tool_offset or 0.0)
        self.spindle_rpm = spindle_rpm         # speed when the program stopped (0 = was off)
        self.spindle_target = spindle_target
        self.spindle_reference = spindle_reference
        self.unload_only = unload_only
        self.waiting = None                    # None | 'clear' | 'change'
        self.toolset = None
        self.new_tool_offset = None
        self.needs_z_reprobe = False

    def on_event(self, kind, **info):
        if self.toolset is not None:
            self.toolset._event(kind, **info)

    def attach(self, machine):
        super().attach(machine)
        homed = machine.homed
        if not homed or not all(homed[:3]):
            self.fail("Home the machine before tool changes.")
            return
        self.enter_mode()
        self.set_timeout(2, "Failed to enter tool change mode.")
        self.state = "IDLE"
        self.status = "Manual tool change"
        self.stale_pos()

    def location(self):
        return [float(v) for v in self.cfg("manual_toolchange_location")]

    def at_changer(self, tol=None):
        """The gantry is already at the tool change position (X, Y and Z)."""
        if tol is None:
            tol = self.param("toolchange.position_tol")
        mp, loc = self.mpos, self.location()
        return mp is not None and all(abs(mp[i] - loc[i]) <= tol for i in range(3))

    def confirm(self):
        """The user tapped OK on the current prompt."""
        if self.waiting == "clear":
            self.waiting = None
            self.state = "GOTO_POS"
        elif self.waiting == "change":
            self.waiting = None
            self.state = "CHANGED"

    def service(self):
        st, mp = self.state, self.mpos
        loc = self.location()
        if st == "IDLE":
            if not self.in_system_mode():
                self.enter_mode()
                return
            if self.need_pos():
                return
            if self.at_changer():
                pass                           # already there: no raise, no warning
            elif mp[2] != 0:
                self.status = "Raising tool."
                self.move_to(mp[0], mp[1], self.z_top(), mp[3])
            self.state = "SAFE_Z"
            self.set_timeout(5, "Failed to reach safe Z height")
        elif st == "SAFE_Z":
            if self.steppers_running:
                return
            self.status = "Switching spindle off."
            self.spindle(None)
            self.state = "SPINDLE_SAFE"
            self.set_timeout(8, "Failed to disable spindle")
        elif st == "SPINDLE_SAFE":
            self.m.refresh_spindle()
            if self.m.spindle.get("rpm"):
                self.spindle(None)
                return
            if self.at_changer() or not self.warn_move:
                self.state = "GOTO_POS"        # no move to warn about (or already warned)
                return
            self.waiting = "clear"
            self.state = "WAIT_CLEAR"
            self._deadline = None
            self.status = ("Remove %s. The machine will move to the tool change position."
                           % self.current_label if self.unload_only else
                           "Next: %s. The machine will move rapidly to the tool change "
                           "position." % self.next_label)
        elif st == "WAIT_CLEAR":
            return
        elif st == "GOTO_POS":
            self.status = "Moving to manual tool change position."
            if self.at_changer():
                self.state = "WAIT_LOWER"
                return
            if mp[0] != loc[0] or mp[1] != loc[1]:
                self.move_to(loc[0], loc[1], self.z_top(), mp[3])
            self.state = "WAIT_POS"
            self.set_timeout(10, "Failed to reach tool change position")
        elif st == "WAIT_POS":
            if self.steppers_running:
                return
            if mp[2] != loc[2]:
                self.move_to(loc[0], loc[1], loc[2], mp[3])
            self.state = "WAIT_LOWER"
            self.set_timeout(5, "Failed to reach manual tool change position")
        elif st == "WAIT_LOWER":
            if self.steppers_running:
                return
            self._deadline = None
            self.waiting = "change"
            self.state = "WAIT_USER"
            self.status = ("Remove %s, then tap Done." % self.current_label if self.unload_only
                           else "Put in %s, then tap Done." % self.next_label)
        elif st == "WAIT_USER":
            return
        elif st == "CHANGED":
            if self.unload_only:
                self.gcode("G43.1 Z0")
                self.new_tool_offset = 0.0
                self.after_measure()
            elif self.cfg("toolset_enable"):
                self.status = "Measuring the new tool."
                self.toolset = ToolSetter(self.settings, "tool", self.spindle_reference, exit_mode=False)
                self.toolset.m = self.m
                self.toolset.SYSTEM_MODE = P.SystemMode.TOOL_SET
                self.toolset.state = "IDLE"
                self.state = "TOOLSET"
                self._deadline = None
            else:
                self.needs_z_reprobe = True
                self.after_measure()
        elif st == "TOOLSET":
            ts = self.toolset
            ts.step(self.now)
            self.status = ts.status
            if not ts.finished:
                return
            self.toolset = None
            if not ts.ok:
                self.fail("Measure tool length with tool setter failed. " + ts.message)
                return
            self.new_tool_offset = ts.results["tool_offset"]
            self.after_measure()
        elif st == "RETURN_RAISE":
            if self.need_pos():
                return
            if mp[2] != 0:
                self.move_to(mp[0], mp[1], self.z_top(), mp[3])
            self.state = "RETURN_WAIT"
            self.set_timeout(5, "Failed to raise Z axis to safe position")
        elif st == "RETURN_WAIT":
            if self.steppers_running:
                return
            self.status = "Returning to work position."
            r = self.return_to
            self.move_to(r[0], r[1], 0.0, r[3])
            self.state = "RETURN_POS"
            self.set_timeout(25, "Failed to return to original position")
        elif st == "RETURN_POS":
            if self.steppers_running:
                return
            self.status = "Restoring spindle."
            if self.spindle_rpm > 0:
                self.spindle(float(self.spindle_target or self.spindle_rpm))
            self.state = "SPINDLE_RESTORE"
            self.set_timeout(8, "Failed to restore spindle state")
        elif st == "SPINDLE_RESTORE":
            target = float(self.spindle_target or self.spindle_rpm) * self.m.overrides[1] / 100.0
            if self.spindle_rpm > 0 and target > 0:
                self.m.refresh_spindle()
                if abs(self.m.spindle.get("rpm", 0) - target) / target > 0.05:
                    return
            r = self.return_to
            target_z = r[2] + float(self.new_tool_offset or 0.0)
            top = self.cfg("axis_min_travel")[2]
            if target_z > top:
                target_z = top
            self.move_to(r[0], r[1], target_z, r[3])
            self.state = "RETURN_LOWER"
            self.set_timeout(25, "Failed to return to original position")
        elif st == "RETURN_LOWER":
            if self.steppers_running:
                return
            self.finish(True, "Tool change complete")

    def after_measure(self):
        if self.return_to is not None:
            self.stale_pos()
            self.state = "RETURN_RAISE"
            self.set_timeout(2, "Lost communication with controller (Raise Z axis)")
        else:
            self.finish(True, "Tool change complete")
