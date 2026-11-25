"""Raise the bit out of the cut while a job is paused for high spindle load, and put it back
(ours, forum request 2026-11-25; Setup > Spindle > "Raise the bit when it pauses").

Runs after the job is in feed hold (the UI holds it when the load stays above the limit):
  system mode -> note the machine position -> Z straight up to the top of its travel (X/Y stay)
  -> spindle off (wait until it stops) -> **wait for the user** (confirm()) -> spindle back on at
  its old speed (wait until within 5 %) -> Z down rapid to LOWER_CLEAR_MM above the spot, then the
  last LOWER_CLEAR_MM at LOWER_FEED -> leave system mode. The UI then resumes the job (Cycle Start).
Same moves as the return half of the manual tool change (toolchange.py), without the XY trip.

TODO(hw): that the controller accepts system mode (0x0A) and 0x25 moves while a program is in feed
hold, keeps the rest of the program, and resumes it with Cycle Start after 0x0B. Until that is
checked on the machine this is the riskiest part of gDeck: air-cut test it with the spindle
unplugged (set the load limit low and push on the spindle / use a light cut in foam).
"""
from . import Routine
from .. import protocol as P

LOWER_CLEAR_MM = 5.0
LOWER_FEED = 300.0          # mm/min for the last few mm back into the cut


class LoadRetract(Routine):
    NAME = "retract"
    SYSTEM_MODE = P.SystemMode.GENERAL

    def __init__(self, settings, spindle_rpm=0, spindle_target=0):
        super().__init__(settings)
        self.spindle_rpm = spindle_rpm          # speed when the job paused (0 = was off)
        self.spindle_target = spindle_target
        self.return_to = None                   # machine position, mm
        self.waiting = None                     # None | 'resume'

    def attach(self, machine):
        super().attach(machine)
        homed = machine.homed
        if not homed or not all(homed[:3]):
            self.fail("The machine isn't homed: can't raise the bit safely.")
            return
        self.enter_mode()
        self.set_timeout(2, "Failed to enter system mode to raise the bit")
        self.state = "IDLE"
        self.status = "Raising the bit."
        self.stale_pos()

    def top(self):
        z = self.cfg("axis_min_travel")[2], self.cfg("axis_max_travel")[2]
        return max(z)

    def confirm(self):
        """The user tapped Resume: put the bit back."""
        if self.waiting == "resume":
            self.waiting = None
            self.state = "SPINDLE_ON"

    def service(self):
        st, mp = self.state, self.mpos
        if st == "IDLE":
            if not self.in_system_mode():
                self.enter_mode()
                return
            if self.need_pos():
                return
            self.return_to = list(mp)
            if mp[2] < self.top() - 0.01:
                self.move_to(mp[0], mp[1], self.top(), mp[3])
            self.state = "RAISING"
            self.set_timeout(15, "Failed to raise the bit")
        elif st == "RAISING":
            if self.steppers_running:
                return
            self.status = "Switching the spindle off."
            self.m.send(P.spindle_off())
            self.state = "SPINDLE_OFF"
            self.set_timeout(15, "The spindle didn't stop")
        elif st == "SPINDLE_OFF":
            self.m.send(P.request_spindle_current())
            if self.m.spindle.get("rpm"):
                return
            self._deadline = None
            self.waiting = "resume"
            self.state = "WAIT_USER"
            self.status = "Bit raised and spindle off."
        elif st == "WAIT_USER":
            return
        elif st == "SPINDLE_ON":
            self.status = "Starting the spindle."
            if self.spindle_rpm > 0:
                self.m.send(P.spindle_frequency(float(self.spindle_target or self.spindle_rpm)))
                self.m.send(P.spindle_forward())
            self.state = "SPINUP"
            self.set_timeout(20, "The spindle didn't get back up to speed")
        elif st == "SPINUP":
            target = float(self.spindle_target or self.spindle_rpm) * self.m.overrides[1] / 100.0
            if self.spindle_rpm > 0 and target > 0:
                self.m.send(P.request_spindle_current())
                if abs(self.m.spindle.get("rpm", 0) - target) / target > 0.05:
                    return
            r = self.return_to
            self.status = "Lowering the bit back into the cut."
            self.move_to(r[0], r[1], min(r[2] + LOWER_CLEAR_MM, self.top()), r[3])
            self.state = "LOWER_FAST"
            self.set_timeout(15, "Failed to lower the bit")
        elif st == "LOWER_FAST":
            if self.steppers_running:
                return
            r = self.return_to
            self.move_to(r[0], r[1], r[2], r[3], LOWER_FEED)
            self.state = "LOWER"
            self.set_timeout(LOWER_CLEAR_MM / LOWER_FEED * 60.0 + 10.0, "Failed to lower the bit")
        elif st == "LOWER":
            if self.steppers_running:
                return
            self.finish(True, "Back in the cut")
