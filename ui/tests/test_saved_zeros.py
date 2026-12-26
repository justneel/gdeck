#!/usr/bin/env python3
"""Headless tests for the saved zeros: python3 ui/tests/test_saved_zeros.py"""
import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from ui.saved_zeros import CONFIRM_S, SavedZeros            # noqa: E402
from ui.settings.store import Store                         # noqa: E402
from ui.tests.test_machine import Rig                       # noqa: E402


def rig_at(mpos, offset, **kw):
    rig = Rig(homed=True, **kw)
    rig.fake.mpos, rig.fake.offset = list(mpos) + [0.0], list(offset) + [0.0]
    rig.run()
    rig.zeros = SavedZeros(rig.panel, clock=rig.clock)
    return rig


class SavedZerosTest(unittest.TestCase):
    def setUp(self):
        self.rig = rig_at((200.0, 300.0, -10.0), (50.0, 312.4, -40.0))
        self.z = self.rig.zeros

    def offset(self):
        return tuple(round(v, 3) for v in self.rig.machine.work_offset[:3])

    def test_y_only_comes_back_from_anywhere(self):
        self.assertIsNone(self.z.save(" Fence ", "Y"))
        self.assertEqual(self.z.all(), [("Fence", {"Y": 312.4})])
        self.rig.fake.offset = [77.0, 10.0, -33.0, 0.0]
        self.rig.fake.mpos = [5.0, 640.0, -2.0, 0.0]
        self.rig.run()
        self.rig.clear()
        self.assertIsNone(self.z.use("fence"))
        self.rig.run()
        self.assertEqual(self.offset(), (77.0, 312.4, -33.0))       # X and Z left alone
        self.assertEqual([p[0] for p in self.rig.sent(0x13)], [1])
        self.assertEqual(self.rig.sent(0x40), [])                   # nothing moves
        self.assertIsNone(self.z.tick())
        self.assertEqual(self.z.unavailable(), "")

    def test_x_and_y(self):
        self.z.save("Corner", "XY")
        self.rig.fake.offset = [0.0] * 4
        self.rig.run()
        self.assertIsNone(self.z.use("Corner"))
        self.rig.run()
        self.assertEqual(self.offset(), (50.0, 312.4, 0.0))

    def test_inches(self):
        self.z.save("Fence", "Y")
        self.rig.machine.modal.units = "in"
        self.assertEqual(self.z.text({"Y": 25.4}), "Y 1.0000 in")
        self.rig.fake.offset = [0.0] * 4
        self.rig.run()
        self.assertIsNone(self.z.use("Fence"))
        self.rig.run()
        self.assertAlmostEqual(self.rig.machine.work_offset[1], 312.4, delta=0.002)
        self.assertIsNone(self.z.tick())
        self.assertEqual(self.z.unavailable(), "")

    def test_kept_across_a_restart(self):
        self.z.save("Fence", "Y")
        self.assertEqual(Store(self.rig.store.dir).get("saved_zeros"),
                         [{"name": "Fence", "pos": {"Y": 312.4}}])

    def test_names(self):
        self.assertIsNotNone(self.z.save("  ", "Y"))
        self.assertIsNotNone(self.z.save("Fence", ""))
        self.z.save("Fence", "Y")
        self.z.save("FENCE", "X")                                   # same name: replaced
        self.assertEqual(self.z.all(), [("FENCE", {"X": 50.0})])
        self.z.save("Stop", "Y")
        self.assertIn("already", self.z.rename("Stop", "fence"))
        self.assertIsNone(self.z.rename("FENCE", "Fence"))
        self.assertIsNone(self.z.rename("Stop", "Back"))
        self.assertEqual([n for n, _p in self.z.all()], ["Back", "Fence"])
        self.z.delete("Back")
        self.assertEqual([n for n, _p in self.z.all()], ["Fence"])
        self.assertIsNotNone(self.z.use("Back"))

    def test_needs_homing(self):
        self.z.save("Fence", "Y")
        self.rig.fake.homed = [False] * 4
        self.rig.run(30)
        self.rig.clear()
        self.assertEqual(self.z.use("Fence"), "Home first")
        self.assertEqual(self.z.save("Other", "Y"), "Home first")
        self.assertEqual(self.rig.sent(0x13), [])

    def test_clears_the_stock_rotation_and_always_asks_then(self):
        self.z.save("Fence", "Y")
        self.assertIn("Fence", self.z.confirm_text("Fence"))
        self.rig.store.set("wcs_zero_prompt", False)
        self.assertIsNone(self.z.confirm_text("Fence"))
        rot = self.rig.panel.rotation
        rot.set(1.0, "front", 100.0, self.rig.machine.work_offset)
        self.assertIn("clears the stock rotation", self.z.confirm_text("Fence"))
        self.assertIsNone(self.z.use("Fence"))
        self.assertFalse(rot.active())

    def test_says_when_the_controller_ends_up_elsewhere(self):
        self.z.save("Fence", "Y")
        self.assertIsNone(self.z.use("Fence"))
        self.rig.run()
        self.rig.fake.offset[1] = 300.0
        self.rig.run()
        self.assertIsNone(self.z.tick())                            # still waiting
        self.assertIn("confirm", self.z.unavailable())
        self.rig.clock.t += CONFIRM_S + 1
        self.assertIn("didn't confirm the zero Fence", self.z.tick())
        self.assertIsNone(self.z.tick())                            # said once

    def test_bad_entries_are_skipped(self):
        self.rig.store.set("saved_zeros", ["x", {"name": "A"}, {"name": "B", "pos": {"Z": 1}},
                                           {"name": "C", "pos": {"X": "2"}}])
        self.assertEqual(self.z.all(), [("C", {"X": 2.0})])


if __name__ == "__main__":
    unittest.main()
