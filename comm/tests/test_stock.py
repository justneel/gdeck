#!/usr/bin/env python3
"""The stock comment and the check for cuts below the stock (comm/gcode/stock.py)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.gcode import stock as S                        # noqa: E402
from comm.gcode.operations import operations             # noqa: E402
from comm.gcode.toolpath import build                    # noqa: E402


class CommentTests(unittest.TestCase):
    def near(self, a, b):
        self.assertEqual(len(a), len(b))
        for x, y in zip(a, b):
            self.assertAlmostEqual(x, y, places=4)

    def test_origin_is_measured_from_the_lower_front_left_corner(self):
        s = S.from_lines(["%", "(part)", "G90 G17", "G21", "(STOCK/BLOCK, 100, 50, 51, 50, 25, 50)"])
        self.near(s.lo, (-50, -25, -50))
        self.near(s.hi, (50, 25, 1))                      # zero 1 mm below the raw top

    def test_units_from_before_or_after_the_comment(self):
        want = (101.6, 50.8, 12.7)
        c = "(STOCK/BLOCK,4.000, 2.000, 0.500,0.00, 0.00, 0.500)"
        self.near(S.from_lines(["G20", c]).size, want)
        self.near(S.from_lines([c, "G90 G20"]).size, want)
        self.near(S.from_lines(["(G20 is inches)", c, "G21"]).size, (4, 2, 0.5))
        self.near(S.from_lines([c]).size, (4, 2, 0.5))
        self.near(S.from_lines([c, "G0 X200"]).size, (4, 2, 0.5))

    def test_semicolon_and_lower_case(self):
        s = S.from_lines([";stock/block,100,70,30,50,35,30"])
        self.near(s.hi, (50, 35, 0))

    def test_unusable_comments_are_skipped(self):
        for bad in ("(STOCK/BLOCK, 100, 50, 20)", "(STOCK/BLOCK, 100, 50, 0, 0, 0, 0)",
                    "(STOCK/BLOCK, a, b, c, 0, 0, 0)", "(STOCK/BLOCK, nan, 5, 5, 0, 0, 0)",
                    "(STOCK 100 x 50)", "G1 X1"):
            self.assertIsNone(S.from_lines([bad]), bad)
        self.assertIsNotNone(S.from_lines(["(STOCK/BLOCK, 1, 2)", "(STOCK/BLOCK, 9, 9, 9, 0, 0, 9)"]))

    def test_written_comment_reads_back(self):
        s = S.make((100.5, 50, 18.25), (-3, 0, 18.25))
        self.assertEqual(S.from_lines(["G21", s.comment()]), s)

    def test_turned_about_the_work_zero(self):
        s = S.make((10, 4, 1), (0, 0, 1))
        self.near([v for p in s.corners(90) for v in p], [0, 0, 0, 10, -4, 10, -4, 0])

    def test_isnt_an_operation_name(self):
        ops = operations(["G21", "(STOCK/BLOCK, 9, 9, 9, 0, 0, 9)", "(2D Contour1)", "G1 X1"])
        self.assertEqual(ops, [(3, "2D Contour1")])


class OvercutTests(unittest.TestCase):
    STOCK = S.make((100, 50, 18), (0, 0, 18))

    def job(self, z):
        return build(["G21 G90", "G0 X0 Y0 Z5", "G1 Z-3 F300", "G1 X50", "T2 M6", "G1 Z%s" % z, "G1 X0"])

    def test_only_past_the_limit(self):
        self.assertIsNone(S.overcut(self.job(-18), self.STOCK, 0))
        self.assertIsNone(S.overcut(self.job(-19), self.STOCK, 1))
        deep, line, tool = S.overcut(self.job(-19.2), self.STOCK, 1)
        self.assertAlmostEqual(deep, 1.2, places=3)
        self.assertEqual((line, tool), (6, 2))
        self.assertIsNotNone(S.overcut(self.job(-18.2), self.STOCK, 0))

    def test_z0_on_the_bed(self):
        s = S.make((100, 50, 18), (0, 0, 0))
        self.assertIsNone(S.overcut(build(["G21 G90", "G1 X5 Z-1 F100"]), s, 1))
        self.assertIsNotNone(S.overcut(build(["G21 G90", "G1 X5 Z-1.5 F100"]), s, 1))

    def test_rapids_dont_count(self):
        self.assertIsNone(S.overcut(build(["G21 G90", "G1 X5 Z-1 F100", "G0 Z-40"]), self.STOCK, 1))


if __name__ == "__main__":
    unittest.main()
