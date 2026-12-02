#!/usr/bin/env python3
"""Setup > Parameters (comm/params.py): python3 comm/tests/test_params.py

The defaults must be the numbers the code had before the table existed, and a changed value must
reach the routine / G-code that uses it.
"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm import params as PARAMS                                     # noqa: E402
from comm.controllers import grblhal, rts                             # noqa: E402
from comm.controllers.rts.homing import Homing, moves                 # noqa: E402
from comm.routines import HoleCenter                                  # noqa: E402
from comm.routines.probing import plan                                # noqa: E402
from comm.tests.test_preprocess import texts                          # noqa: E402
from comm.tests.test_routines import done, rig, run                   # noqa: E402


class Registry(unittest.TestCase):
    def tearDown(self):
        PARAMS.configure({})

    def test_defaults_are_the_old_numbers(self):
        old = {"probe.backoff": 2.0, "probe.fine_distance": 2.5, "probe.safe_z": 10.0,
               "probe.default_tool_diameter": 6.35, "probe.block_depth": 10.0,
               "probe.workpiece_depth": 8.0, "hole.min_gap": 3.0, "home.overtravel_xy": 25.0,
               "home.overtravel_z": 5.0, "home.backoff_xy": 5.0, "home.fine_xy": 15.0,
               "home.xy_clearance": 20.0, "retract.clearance": 5.0, "retract.feed": 300.0,
               "gcode.peck_clearance": 0.254, "idle.countdown_s": 30, "mdi.history": 20,
               "spindle.timeout": 20.0, "toolchange.position_tol": 0.05}
        for k, v in old.items():
            self.assertEqual(PARAMS.value(k), v, k)
        self.assertEqual(moves("X"), (10.0, 5.0, -15.0))
        self.assertEqual(moves("Z"), (-10.0, -5.0, 15.0))

    def test_every_default_is_in_range_and_grouped(self):
        for p in PARAMS.PARAMS:
            self.assertTrue(p.lo <= p.default <= p.hi, p.key)
            self.assertIn(p.group, PARAMS.GROUPS, p.key)
        self.assertEqual(len(PARAMS.BY_KEY), len(PARAMS.PARAMS))
        for a, b in PARAMS.LESS_THAN:
            self.assertLess(PARAMS.BY_KEY[a].default, PARAMS.BY_KEY[b].default)

    def test_override_range_and_broken_values(self):
        s = {"params": {"probe.backoff": 3.0}}
        self.assertEqual(PARAMS.value("probe.backoff", s), 3.0)
        self.assertEqual(PARAMS.value("probe.backoff", {"params": {"probe.backoff": 999}}), 2.0)
        self.assertEqual(PARAMS.value("probe.backoff", {"params": {"probe.backoff": "x"}}), 2.0)
        self.assertEqual(PARAMS.value("mdi.history", {"params": {"mdi.history": 7.6}}), 8)
        self.assertEqual(PARAMS.value("probe.backoff", {}), 2.0)        # no "params" key
        self.assertEqual(PARAMS.clean({"nope": 1, "probe.backoff": True, "probe.safe_z": 4}),
                         {"probe.safe_z": 4})

    def test_check_and_with_value(self):
        self.assertIsNone(PARAMS.check("probe.backoff", 2.4))
        self.assertIn("less than", PARAMS.check("probe.backoff", 2.5))
        self.assertIn("less than", PARAMS.check("probe.fine_distance", 1.0))
        self.assertIn("to", PARAMS.check("probe.safe_z", -1.0))
        self.assertEqual(PARAMS.with_value({"probe.safe_z": 4.0}, "probe.safe_z", 10.0), {})
        self.assertEqual(PARAMS.with_value({}, "mdi.history", 50), {"mdi.history": 50})


class ReachesTheCode(unittest.TestCase):
    def tearDown(self):
        PARAMS.configure({})

    def test_homing_overtravel_and_backoff(self):
        m, fc, clock, ev, s = rig(params={"home.overtravel_xy": 40.0, "home.backoff_xy": 7.0})
        m.run_routine(Homing(s, "X"))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        moves_x = [struct.unpack("<5f", p)[0] for p in fc.sent(0x20)]
        self.assertAlmostEqual(moves_x[0], -1227.0 - 40)
        self.assertIn(7.0, [round(v, 3) for v in moves_x])

    def test_home_ends_follow_the_backoff(self):
        v = {"axis_home_coarse": [-1, -1, 1], "params": {"home.backoff_xy": 8.0}}
        self.assertEqual(rts.home_ends(v)["X"], (-1, 8.0))
        self.assertEqual(rts.home_ends(v)["Z"], (1, 5.0))
        self.assertEqual(grblhal.home_ends(v)["Y"], (-1, 8.0))

    def test_probe_plan_depths(self):
        s = {"params": {"probe.block_depth": 12.0, "probe.workpiece_depth": 4.0}}
        self.assertEqual(plan("block", "FL", [54, 50, 15], s)["lower"], 12.0)
        self.assertEqual(plan("workpiece", "FL", [54, 50, 15], s)["lower"], 4.0)

    def test_hole_min_gap(self):
        with self.assertRaises(ValueError):
            HoleCenter({"params": {"hole.min_gap": 10.0}}, 12.0, 6.0)
        h = HoleCenter({"params": {"hole.small_gap": 4.0, "hole.backoff": 1.5}}, 12.0, 6.0)
        self.assertEqual(h.backoff, 1.5)

    def test_peck_clearance_is_process_wide(self):
        PARAMS.configure({"gcode.peck_clearance": 0.5})
        out = texts(["G0 Z5", "G73 X0 Y0 Z-2 R0 Q1 F60"])
        self.assertEqual(out[3:], ["G1Z-1F60", "G0Z-0.5", "G1Z-2F60", "G0Z5"])


if __name__ == "__main__":
    unittest.main()
