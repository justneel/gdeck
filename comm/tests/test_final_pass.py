#!/usr/bin/env python3
"""A deeper final pass made from a program: python3 comm/tests/test_final_pass.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.gcode.final_pass import FinalPassError, final_pass, lowest_z    # noqa: E402

HEAD = ["%", "(PART)", "(T1 D=6.35 - ZMIN=-4)", "G90G17", "G21", "(NOTE (1))", ""]


def contour(name, depths, tool="T1", first=True, ramp=0.6, start=(10.0, 5.0)):
    """Fusion-style 2D contour: ramped in and out, one pass per depth, Z modal in the contour."""
    out = ["(%s)" % name, "(%s)" % tool, "S24000M3", "G17G90", "G54", "M8",
           "G0X%gY%g" % start, "Z15.24", "G0Z5.08"]
    prev = None
    for d in depths:
        if prev is not None:
            out += ["G0Z5.08", "X%gY%g" % start]
        a = (prev if prev is not None else 0.0) - ramp
        out += ["G1Z%gF812.8" % (a + 0.1), "Z%g" % a,
                "X11Y5.5Z%g" % ((a + d) / 2), "X12Y6Z%g" % d,
                "X30Y6F2438.4", "G3X32Y8I0J2", "G1X32Y20", "X30Y22", "X12Y22",
                "X11Y21.5Z%g" % ((a + d) / 2), "X10Y21Z%g" % a]
        prev = d
    return out


END = ["G0Z15.24", "M9", "M5", "M30", "%"]
CUTOUT = HEAD + contour("2D CONTOUR1", [-1.0, -2.0, -3.0]) + END


def zs(lines):
    out = []
    for t in lines:
        if t[:1] in "GXYZ" and "Z" in t and not t.startswith("G0"):
            out.append(float(t.split("Z")[1].split("F")[0].split("I")[0]))
    return out


class FinalPassTests(unittest.TestCase):
    def test_repeats_only_the_lowest_pass_lowered(self):
        r = final_pass(CUTOUT, 0.3)
        self.assertAlmostEqual(r.old_z, -3.0)
        self.assertAlmostEqual(r.new_z, -3.3)
        self.assertEqual(r.passes, 1)
        self.assertEqual(r.op, "2D CONTOUR1")
        z = zs(r.lines)
        self.assertAlmostEqual(min(z), -3.3, 6)
        self.assertEqual(sum(1 for t in r.lines if t.startswith("G1Z")), 1)   # one plunge
        self.assertEqual(lowest_z(r.lines), -3.3)

    def test_keeps_setup_feeds_and_ending(self):
        r = final_pass(CUTOUT, 0.3, "part.ngc")
        for keep in ("S24000M3", "M8", "G54", "G21", "G1Z-2.8F812.8", "X30Y6F2438.4", "G3X32Y8I0J2",
                     "G0Z5.08", "M9", "M5", "M30"):
            self.assertIn(keep, r.lines)
        self.assertEqual(r.lines[-2:], ["M30", "%"])
        self.assertEqual(r.lines[0], "%")
        self.assertIn("(FINAL PASS 0.3 MM DEEPER, MADE FROM PART.NGC)", r.lines[1])
        i = r.lines.index("S24000M3")
        self.assertEqual(r.lines[i + 4:i + 7], ["G0X10Y5", "Z15.24", "G0Z5.08"])  # same approach

    def test_ramp_ends_move_together(self):
        r = final_pass(CUTOUT, 0.5)
        # the lead-in ramp and lead-out ramp of the last pass keep their height above the floor
        self.assertIn("Z-3.5", "".join(r.lines))
        self.assertIn("X10Y21Z-3.1", r.lines)          # was Z-2.6 (previous pass floor - ramp...)

    def test_single_pass_program(self):
        p = HEAD + contour("2D CONTOUR1", [-1.5]) + END
        r = final_pass(p, 0.2)
        self.assertAlmostEqual(min(zs(r.lines)), -1.7, 6)
        self.assertEqual(r.lines.count("S24000M3"), 1)

    def test_last_operation_deepest_wins_and_earlier_ones_dropped(self):
        p = (HEAD + contour("POCKET1", [-1.0, -2.0], "T1")
             + ["G0Z15.24"] + contour("2D CONTOUR2", [-2.0, -4.0], "T2", start=(0, 0)) + END)
        r = final_pass(p, 0.3)
        self.assertEqual(r.op, "2D CONTOUR2")
        self.assertNotIn("(POCKET1)", r.lines)
        self.assertAlmostEqual(min(zs(r.lines)), -4.3, 6)
        self.assertEqual(r.lines.count("S24000M3"), 1)
        self.assertEqual(r.lines[-2:], ["M30", "%"])

    def test_deepest_in_an_earlier_operation_then_a_shallower_one(self):
        p = (HEAD + contour("DEEP", [-3.0, -6.0]) + ["G0Z15.24"]
             + contour("SHALLOW", [-1.0], "T2", start=(0, 0)) + END)
        r = final_pass(p, 0.3)
        self.assertEqual(r.op, "DEEP")
        self.assertEqual(r.lines[-2:], ["M30", "%"])      # the program's own ending is kept
        self.assertAlmostEqual(min(zs(r.lines)), -6.3, 6)
        self.assertNotIn("(SHALLOW)", r.lines)

    def test_inches(self):
        p = [l.replace("G21", "G20") for l in CUTOUT]
        r = final_pass(p, 2.54)                       # 0.1 in
        self.assertAlmostEqual(min(zs(r.lines)), -3.1, 6)
        self.assertAlmostEqual(r.old_z, -3.0 * 25.4)

    def test_tabs_warn(self):
        p = list(CUTOUT)
        i = len(p) - 1 - p[::-1].index("X30Y22")      # last pass: lift over a tab, then back down
        p[i:i] = ["Z-2.0", "X25Y22", "Z-3.0"]
        r = final_pass(p, 0.3)
        self.assertTrue(r.warnings and "tabs" in r.warnings[0])
        self.assertFalse(final_pass(CUTOUT, 0.3).warnings)

    def test_comments_on_z_lines_survive(self):
        p = list(CUTOUT)
        p = [t + " (DOWN)" if t == "X12Y6Z-3" else t for t in p]
        r = final_pass(p, 0.3)
        self.assertIn("X12Y6Z-3.3 (DOWN)", r.lines)

    def test_refusals(self):
        with self.assertRaises(FinalPassError):
            final_pass(CUTOUT, 0)
        with self.assertRaises(FinalPassError):
            final_pass(["G21", "G0X1", "M30"], 0.3)
        with self.assertRaises(FinalPassError):
            final_pass(CUTOUT + ["G91", "G1X1"], 0.3)
        with self.assertRaises(FinalPassError):
            final_pass(["G21", "G1Z#5F100"], 0.3)
        # a pass whose first move has no Z (Z set by a rapid before it)
        bad = ["G21", "G0X0Y0", "G0Z-3", "G1X5F500", "G0Z5", "M30"]
        with self.assertRaises(FinalPassError):
            final_pass(bad, 0.3)

    def test_refuses_a_pass_that_is_not_flat(self):
        import math
        p = ["G21", "G90", "(3D PARALLEL1)", "S18000M3", "G0X0Y0", "Z5", "G1Z-1F600"]
        for row in range(3):                       # Z follows a surface the whole way
            for i in range(40):
                x = i * 2 if row % 2 == 0 else (39 - i) * 2
                p.append("X%gY%gZ%.3f" % (x, row * 3, -3 + 2 * math.sin(i / 6.0)))
            p.append("Y%g" % ((row + 1) * 3))
        p += ["G0Z5", "M30"]
        with self.assertRaises(FinalPassError) as c:
            final_pass(p, 0.3)
        self.assertIn("flat cut", str(c.exception))
        # a spiral / helical pass: Z falls along the whole path
        h = ["G21", "G90", "G0X10Y0", "Z5", "G1Z0F500"]
        h += ["G2X10Y0I-10J0Z%g" % (-0.5 * (i + 1)) for i in range(6)] + ["G0Z5", "M30"]
        with self.assertRaises(FinalPassError):
            final_pass(h, 0.3)

    def test_two_chains_both_repeated(self):
        a = contour("2D CONTOUR1", [-1.0, -2.0], start=(10.0, 5.0))
        b = contour("2D CONTOUR1", [-1.0, -2.0], first=False, start=(50.0, 5.0))[2:]
        p = HEAD + a + ["G0Z5.08"] + b + END
        r = final_pass(p, 0.25)
        self.assertEqual(r.passes, 2)
        self.assertEqual(sum(1 for t in r.lines if t.startswith("G1Z")), 2)
        self.assertEqual(sum(1 for t in r.lines if t in ("X10Y5", "X50Y5", "G0X10Y5", "G0X50Y5")), 3)


if __name__ == "__main__":
    unittest.main()
