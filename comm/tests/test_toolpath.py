"""Toolpath feed tracking and the preview's speed groups."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.gcode.toolpath import (SPEED_MAIN, SPEED_MEDIUM, SPEED_RAPID, SPEED_SLOW,  # noqa: E402
                                 build, speed_groups)


def group_of(groups, i):
    return next(g for g, idx in groups.items() if i in idx)


class SpeedGroupTests(unittest.TestCase):
    def test_feed_per_segment(self):
        tp = build(["G21 G90", "G0 X10", "G1 Z-1 F300", "G1 X50 F1500"])
        self.assertEqual(list(tp.feed), [0.0, 300.0, 1500.0])

    def test_inch_feed_in_mm(self):
        tp = build(["G20 G90", "G1 X1 F10"])
        self.assertAlmostEqual(tp.feed[0], 254.0, places=3)

    def test_groups(self):
        tp = build(["G21 G90",
                    "G0 X10 Y10",            # 0 rapid
                    "G1 Z-2 F300",           # 1 slow plunge (0.2x)
                    "G1 X200 F1500",         # 2 main feed (most distance)
                    "G1 Y20 F1000",          # 3 medium (0.67x)
                    "G1 X210 F1600",         # 4 main (slightly faster still main)
                    "G1 X230 Y30 F5000"])     # 5 fast G1 travel -> rapid
        g = speed_groups(tp)
        self.assertEqual([group_of(g, i) for i in range(len(tp))],
                         [SPEED_RAPID, SPEED_SLOW, SPEED_MAIN, SPEED_MEDIUM, SPEED_MAIN, SPEED_RAPID])

    def test_main_is_by_distance_not_count(self):
        lines = ["G21 G90", "G1 X300 F2000"] + ["G1 X%d F800" % (300 + k) for k in range(1, 20)]
        g = speed_groups(build(lines))
        self.assertIn(0, g[SPEED_MAIN])           # one long 2000 move beats 19 short 800 moves
        self.assertIn(1, g[SPEED_SLOW])

    def test_rapids_only(self):
        g = speed_groups(build(["G0 X10", "G0 Y10"]))
        self.assertEqual(g[SPEED_RAPID], [0, 1])


if __name__ == "__main__":
    unittest.main()
