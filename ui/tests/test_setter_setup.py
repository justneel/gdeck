#!/usr/bin/env python3
"""Headless tests for the tool setter setup wizard (ui/tools/setter_setup.py):
python3 ui/tests/test_setter_setup.py

Fake controller only. The wizard never moves the machine; the tests move the fake directly.
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from comm.controllers.rts.fake import FakeController                 # noqa: E402
from comm.controllers.rts.machine import Machine                     # noqa: E402
from ui.machine.logic import MachinePanel                            # noqa: E402
from ui.settings.store import Store                                  # noqa: E402
from ui.tools.setter_setup import SetterSetup                        # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Rig:
    def __init__(self, homed=True, connected=True):
        self.fake = FakeController()
        self.clock = Clock()
        self.machine = Machine(self.fake, clock=self.clock,
                               on_event=lambda k, **i: self.panel.on_event(k, **i)) \
            if connected else None
        self.store = Store(tempfile.mkdtemp(prefix="gdeck-setter-"), rtsx_conf="/nonexistent")
        self.store.set("toolset_location", [1.0, 2.0, -3.0])
        self.panel = MachinePanel(lambda: self.machine, self.store)
        self.wiz = SetterSetup(self.panel, self.store)
        if self.machine:
            self.machine.start()
            if homed:
                self.fake.homed = [True] * 4
            self.run()

    def run(self, steps=12):
        for _ in range(steps):
            self.clock.t += 0.1
            self.machine.poll()

    def move_to(self, x, y, z):
        self.fake.mpos = [x, y, z, 0.0]
        self.run()


class SetterSetupTests(unittest.TestCase):
    def test_needs_connection_and_homing(self):
        self.assertIn("Not connected", Rig(connected=False).wiz.start())
        rig = Rig(homed=False)
        self.assertIn("Home", rig.wiz.start())
        self.assertFalse(rig.wiz.active)

    def test_full_run_saves_xy_from_center_and_z_from_clearance(self):
        rig = Rig()
        self.assertIsNone(rig.wiz.start())
        self.assertEqual(rig.wiz.step, "intro")
        self.assertIsNone(rig.wiz.next())
        rig.move_to(700.0, 20.0, -5.0)
        self.assertIsNone(rig.wiz.next())                   # xy -> z
        rig.move_to(701.0, 21.0, -12.3456)
        self.assertIsNone(rig.wiz.next())                   # z: start height captured
        self.assertEqual(rig.wiz.start_z, -12.346)
        self.assertEqual(rig.store.get("toolset_location"), [1.0, 2.0, -3.0])   # not yet
        rig.move_to(702.12345, 22.5, -60.0)
        self.assertIsNone(rig.wiz.next())                   # center: saved
        self.assertEqual(rig.wiz.step, "done")
        self.assertEqual(rig.store.get("toolset_location"), [702.123, 22.5, -12.346])
        self.assertIn(("Tool setter X", "702.1 mm"), rig.wiz.rows())
        self.assertIn("Tool setter installed", rig.wiz.done_note())
        self.assertIsNone(rig.wiz.next())
        self.assertFalse(rig.wiz.active)

    def test_cancel_and_back_keep_the_old_position(self):
        rig = Rig()
        rig.wiz.start()
        rig.wiz.next()
        rig.wiz.next()
        self.assertEqual(rig.wiz.step, "z")
        rig.wiz.back()
        self.assertEqual(rig.wiz.step, "xy")
        rig.wiz.next()
        rig.wiz.next()
        rig.wiz.cancel()
        self.assertFalse(rig.wiz.active)
        self.assertEqual(rig.store.get("toolset_location"), [1.0, 2.0, -3.0])

    def test_refuses_a_start_height_below_the_setter(self):
        rig = Rig()
        rig.wiz.start()
        rig.wiz.next()
        rig.wiz.next()                                      # xy -> z
        rig.move_to(700.0, 20.0, -50.0)
        rig.wiz.next()                                      # start height -50
        rig.move_to(700.0, 20.0, -40.0)                     # "just above" is higher than that
        why = rig.wiz.next()
        self.assertIn("higher than the start height", why)
        self.assertEqual(rig.wiz.step, "center")
        self.assertEqual(rig.store.get("toolset_location"), [1.0, 2.0, -3.0])

    def test_waits_for_a_jog_to_stop(self):
        rig = Rig()
        rig.wiz.start()
        rig.wiz.next()
        rig.wiz.next()
        rig.panel.jogging = lambda: True                    # a step jog still queued
        self.assertIn("Wait", rig.wiz.next())
        self.assertEqual(rig.wiz.step, "z")
        rig.panel.jogging = lambda: False
        self.assertIsNone(rig.wiz.next())

    def test_inch_display(self):
        rig = Rig()
        rig.panel.units = lambda: "in"
        self.assertEqual(rig.wiz.fmt(25.4), "1.000 in")


if __name__ == "__main__":
    unittest.main()
