#!/usr/bin/env python3
"""Headless tests for homing by itself after a parked shutdown: python3 ui/tests/test_autohome.py

AutoHome (ui/autohome.py) on a MachinePanel driving comm.controllers.rts.fake.FakeController.
"""
import os
import struct
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))

from comm.controllers.rts import protocol as P      # noqa: E402
from ui.autohome import AutoHome                    # noqa: E402
from test_machine import Rig                        # noqa: E402

PARKED = [5.0, 5.0, -5.0, 0.0]          # Exit > Park near home first: 5 mm from each home end


class AutoHomeTests(unittest.TestCase):
    def rig(self, on=True, parked="XYZ", state=None, **store):
        rig = Rig(homed=False, auto_home_after_park=on, parked_axes=parked, **store)
        rig.fake.mpos = list(PARKED)
        if state is not None:
            rig.fake.state = state
        rig.run(4)
        rig.auto = AutoHome(rig.panel, rig.store, clock=rig.clock)
        return rig

    def ask(self, rig, limit_s=3):
        """Tick until it asks (the 2 s settle, plus the recovery MDI after the VFD answers), at
        most limit_s; returns what tick() said along the way."""
        out = []
        for _ in range(int(limit_s * 10)):
            rig.clock.t += 0.1
            rig.machine.poll()
            what = rig.auto.tick()
            if what:
                out.append(what)
            if what == "ask":
                break
        return out

    def count_down(self, rig, seconds):
        out = []
        for _ in range(int(seconds * 10)):
            rig.clock.t += 0.1
            rig.machine.poll()
            what = rig.auto.tick()
            if what:
                out.append(what)
        return out

    def test_counts_down_then_homes_with_the_slow_pass_only(self):
        rig = self.rig()
        self.assertIsNone(rig.auto.tick())                       # settling first
        self.assertEqual(self.ask(rig), ["ask"])
        self.assertEqual(rig.auto.remaining(), 7)
        self.assertEqual(self.count_down(rig, 6.5), [])
        self.assertEqual(rig.auto.remaining(), 1)
        self.assertEqual(self.count_down(rig, 1), ["home"])
        self.assertIsNone(rig.auto.home())
        self.assertTrue(rig.machine.routine.slow_only)
        rig.run(200)
        moves = [struct.unpack("<5f", p) for p in rig.sent(0x20)]
        self.assertEqual([v[4] for v in moves], [200.0, 200.0, 200.0])
        self.assertTrue(rig.panel.all_homed())
        self.assertEqual(self.count_down(rig, 10), [])          # once per connection

    def test_waits_for_the_vfd(self):
        """Power-on: SPINDLE_ERROR until the VFD answers (USB capture 2026-11-16), then IDLE."""
        rig = self.rig(state=P.MachState.SPINDLE_ERROR)
        self.assertEqual(self.count_down(rig, 3), [])
        rig.fake.state = P.MachState.IDLE
        self.assertEqual(self.ask(rig), ["ask"])

    def test_vfd_drop_closes_and_waits_again(self):
        rig = self.rig()
        self.assertEqual(self.ask(rig), ["ask"])
        rig.fake.state = P.MachState.SPINDLE_ERROR
        self.assertEqual(self.count_down(rig, 1), ["close"])
        rig.fake.state = P.MachState.IDLE
        self.assertEqual(self.ask(rig), ["ask"])
        self.assertEqual(rig.auto.remaining(), 7)              # a fresh countdown

    def test_cancel_and_estop_stop_it_for_this_connection(self):
        rig = self.rig()
        self.assertEqual(self.ask(rig), ["ask"])
        rig.auto.cancel()
        self.assertEqual(self.count_down(rig, 10), [])
        self.assertEqual(rig.sent(0x20), [])
        rig = self.rig()
        self.assertEqual(self.ask(rig), ["ask"])
        rig.fake.state = P.MachState.ESTOP
        self.assertEqual(self.count_down(rig, 1), ["stop"])
        rig.fake.state = P.MachState.IDLE
        self.assertEqual(self.count_down(rig, 10), [])

    def test_reconnect_asks_again(self):
        rig = self.rig()
        self.ask(rig)
        rig.auto.cancel()
        machine, rig.machine = rig.machine, None
        self.assertIsNone(rig.auto.tick())
        rig.machine = machine                      # same object, but seen as gone in between
        self.assertEqual(self.ask(rig), ["ask"])

    def test_not_asked(self):
        for over in ({"on": False}, {"parked": ""}, {"parked": "XY"},          # off / not parked
                     {"state": P.MachState.ESTOP}):
            rig = self.rig(**over)
            self.assertEqual(self.ask(rig), [], over)
        rig = self.rig()
        for _ in range(30):
            rig.clock.t += 0.1
            self.assertIsNone(rig.auto.tick(can_ask=False))                   # popup open
        self.assertEqual(rig.auto.tick(), "ask")                              # asks once it's gone
        rig = self.rig()
        rig.fake.homed = [True, False, False, False]                          # not a power-on
        rig.run(4)
        self.assertEqual(self.ask(rig), [])

    def test_moved_while_off_fails_without_a_fast_move(self):
        rig = self.rig()
        rig.fake.mpos = [300.0, 5.0, -5.0, 0.0]
        rig.run(4)
        self.assertEqual(self.ask(rig), ["ask"])
        self.assertIsNone(rig.auto.home())
        rig.run(200)
        self.assertIsNone(rig.machine.routine)
        self.assertTrue(all(struct.unpack("<5f", p)[4] == 200.0 for p in rig.sent(0x20)))
        self.assertFalse(rig.panel.all_homed())

    def test_each_controller_says_what_limits_it(self):
        rig = self.rig()
        self.assertEqual(rig.auto.limit_text(), "Slow pass only: each axis moves at most 15 mm "
                         "toward its home end.")
        self.assertIn('0.59"', rig.auto.limit_text("in"))
        rig.store.set("controller_firmware", "grblhal")
        self.assertTrue(rig.auto.wanted())
        self.assertIn("stopped after %d s" % round(rig.auto.time_limit_s()), rig.auto.limit_text())


if __name__ == "__main__":
    unittest.main()
