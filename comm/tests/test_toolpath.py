"""Toolpath feed tracking, the preview's speed groups and the travel check's move bounds."""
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


class MoveBoundsTests(unittest.TestCase):
    def test_rapids_count_and_the_start_position_does_not(self):
        # X and Z set, Y never: Y is wherever the tool already is, so it isn't checked
        tp = build(["G21 G90", "G0 Z25", "G0 X-5", "G1 Z-3 F300", "G1 X40"])
        self.assertEqual(tp.move_lo[0], -5.0)
        self.assertEqual(tp.move_hi[0], 40.0)
        self.assertEqual((tp.move_lo[2], tp.move_hi[2]), (-3.0, 25.0))
        self.assertEqual(tp.move_lo[1], float("inf"))
        self.assertEqual(tp.outside([-10, -10, -5], [50, 50, 30]), [])
        self.assertEqual(tp.outside([-10, -10, -5], [50, 50, 20]), [(2, -3.0, 25.0)])

    def test_inches_and_zero_length_moves(self):
        tp = build(["G20 G90", "G0 X0 Y0", "G0 X1"])
        self.assertEqual((tp.move_lo[0], tp.move_hi[0]), (0.0, 25.4))
        self.assertEqual((tp.move_lo[1], tp.move_hi[1]), (0.0, 0.0))

    def test_arc_bulge_counts(self):
        tp = build(["G21 G90", "G0 X0 Y0", "G2 X20 Y0 I10 J0 F500"])   # CW half circle up to Y10
        self.assertAlmostEqual(tp.move_hi[1], 10.0, places=1)

    def test_g18_g19_arcs_are_curved(self):
        # Fusion's XZ / YZ lead-ins (owner's files, 2026-11-24) were drawn as straight chords.
        # G18: G2 is clockwise looking from +Y, so X0 -> X20 around X10 dips to Z-10
        tp = build(["G21 G90", "G0 X0 Y0 Z0", "G18 G2 X20 Z0 I10 K0 F500"])
        self.assertGreater(len(tp), 10)
        self.assertAlmostEqual(tp.lo[2], -10.0, places=1)
        self.assertEqual(tp.hi[1], 0.0)
        # G19: G2 is clockwise looking from +X, so Y0 -> Y20 around Y10 rises to Z10
        tp = build(["G21 G90", "G0 X0 Y0 Z0", "G19 G2 Y20 Z0 J10 K0 F500"])
        self.assertAlmostEqual(tp.hi[2], 10.0, places=1)
        self.assertEqual(tp.hi[0], 0.0)
        # G18 by R, with Y as the helix axis
        tp = build(["G21 G90", "G0 X0 Y0 Z0", "G18 G3 X20 Y6 Z0 R10 F500"])
        self.assertAlmostEqual(tp.hi[2], 10.0, places=1)
        self.assertAlmostEqual(tp.hi[1], 6.0)
        # a Fusion lead-in: the arc ends heading up, into the next G1
        tp = build(["G21 G90", "G0 X76.019 Y15.177 Z-7.643",
                    "G18 G3 X74.754 Z-7.72 I-0.635 K0 F1000"])
        j = 6 * (len(tp) - 1)
        self.assertGreater(tp.pts[j + 5], tp.pts[j + 2])

    def test_machine_moves_forget_the_axis(self):
        tp = build(["G21 G90", "G0 Z5", "G53 G0 Z0", "G0 X10"])
        self.assertEqual(tp.move_hi[2], 5.0)        # G53 Z (machine top) isn't a work Z
        tp = build(["G21 G90", "G0 X1 Y1 Z1", "G28", "G91 G0 X500"])
        self.assertEqual(tp.move_hi[0], 1.0)        # after G28 incremental X is from an unknown place


class FirstCutTests(unittest.TestCase):
    """Run screen's "Go to start": where the first cutting move starts."""

    def test_start_of_the_plunge(self):
        tp = build(["G21 G90", "G0 Z5", "G0 X10 Y20", "G1 Z-1 F300", "G1 X50"])
        self.assertEqual(tp.first_cut, (10.0, 20.0, 5.0))
        self.assertTrue(tp.first_cut_known)

    def test_inches_and_arcs(self):
        tp = build(["G20 G90", "G0 X1 Y1 Z0.2", "G2 X2 Y1 I0.5 J0 F20"])
        self.assertEqual(tuple(round(v, 3) for v in tp.first_cut), (25.4, 25.4, 5.08))
        self.assertTrue(tp.first_cut_known)

    def test_unknown_axis(self):
        tp = build(["G21 G90", "G0 X10 Y20", "G1 Z-1 F300"])   # Z never set before the cut
        self.assertEqual(tp.first_cut[:2], (10.0, 20.0))
        self.assertFalse(tp.first_cut_known)

    def test_after_g53_not_known(self):
        tp = build(["G21 G90", "G0 X1 Y1 Z5", "G53 G0 Z0", "G1 X5 F300"])
        self.assertFalse(tp.first_cut_known)

    def test_no_cuts(self):
        tp = build(["G21 G90", "G0 X10 Y20 Z5"])
        self.assertIsNone(tp.first_cut)


if __name__ == "__main__":
    unittest.main()
