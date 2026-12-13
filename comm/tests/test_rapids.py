#!/usr/bin/env python3
"""Restoring rapid moves in Personal Use output: python3 comm/tests/test_rapids.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.gcode.block import parse                                    # noqa: E402
from comm.gcode.rapids import RapidsError, restore_rapids              # noqa: E402
from comm.gcode.toolpath import build                                 # noqa: E402

HEAD = ["%", "(PART)", "(T1 D=6.35 - ZMIN=-6)", "G90G17", "G21", ""]


def personal(lines):
    """What Fusion for Personal Use writes: every G0 a G1 (feed modal, so no F on it). A line
    that relied on a modal G0 now relies on the G1 before it: same text."""
    return [t.replace("G0", "G1") if parse(t).has("G0") else t for t in lines]


def pocket(depths=(-2, -4, -6)):
    """Fusion-style: clearance, retract links, plunge from feed height, passes, retract."""
    out = HEAD + ["(Pocket1)", "T1 M6", "S18000M3", "G54", "G0X10Y10", "Z15", "G0Z5",
                  "G1Z1F300", "Z%g" % depths[0], "G1X40F1000", "Y30", "X10", "Y10"]
    for d in depths[1:]:
        out += ["G0Z5", "X20Y20", "Z1", "G1Z%gF300" % d, "G1X40F1000", "Y30", "X10", "Y10"]
    out += ["G0Z15", "M5", "M30", "%"]
    return out


def g0_lines(lines):
    """Lines that move as G0 (written or modal)."""
    out, motion = [], None
    for n, t in enumerate(lines, 1):
        b = parse(t)
        for c in b.codes:
            if c in ("G0", "G1", "G2", "G3"):
                motion = c
        if motion == "G0" and any(a in b.words for a in "XYZ"):
            out.append(n)
    return out


class RestoreTests(unittest.TestCase):
    def test_restores_fusions_own_rapids_line_for_line(self):
        orig = pocket()
        r = restore_rapids(personal(orig), rapid_mm_min=5000)
        self.assertEqual(len(r.lines), len(orig))
        self.assertTrue(set(r.changed) <= set(g0_lines(orig)))    # never a move Fusion fed
        # retracts, links at Z5 and the drop to Z15 / Z5 come back; the Z1 drops stay feed
        # (Z1 is where the plunges start: safe height is 1 + 1 mm)
        want = {n for n in g0_lines(orig) if orig[n - 1] not in ("Z1",)}
        want.discard(g0_lines(orig)[0])                           # first XY: Z still unknown
        self.assertEqual(set(r.changed), want)
        self.assertEqual(r.safe_z_mm[-1], 2.0)
        self.assertGreater(r.seconds_saved, 0)
        before = build(personal(orig), rapid_mm_min=5000).seconds
        after = build(r.lines, rapid_mm_min=5000).seconds
        self.assertLess(after, before)

    def test_cut_path_is_unchanged(self):
        orig = pocket()
        r = restore_rapids(personal(orig))
        a, b = build(personal(orig)), build(r.lines)
        self.assertEqual(list(a.pts), list(b.pts))                # same points, same order
        cut_a = [i for i in range(len(a.kind)) if a.kind[i]]
        cut_b = [i for i in range(len(b.kind)) if b.kind[i]]
        self.assertTrue(set(cut_b) <= set(cut_a))
        for i in cut_b:                                           # feeds of the cuts untouched
            self.assertEqual(a.feed[i], b.feed[i])

    def test_modal_g1_and_feed_are_put_back(self):
        lines = ["G21 G90", "G1 Z5 F300", "G1 Z10 F2000", "X5 Y5", "Z1", "X6 Y6", "Z12", "X0Y0",
                 "Z0.5", "M30"]
        r = restore_rapids(lines, margin_mm=1.0)
        self.assertEqual(r.lines[2], "G0Z10")                     # up: rapid, F moved on
        self.assertEqual(r.lines[3], "G1F2000X5 Y5")              # cut at Z10 keeps its feed
        self.assertEqual(r.lines[4], "Z1")                        # plunge (G1 already back)
        self.assertEqual(r.lines[6], "G0Z12")
        self.assertEqual(r.lines[7], "G0X0Y0")                    # link at 12, above 10 + 1
        self.assertEqual(r.lines[8], "G1Z0.5")

    def test_n_words_and_comments_kept(self):
        lines = ["N10 G21 G90", "N15 G1 Z-1 F300", "N20 G1 X5", "N25 G1 Z5 (UP)", "N30 X9", "N35 Z1",
                 "N40 G1 Z-1", "N45 X10"]
        r = restore_rapids(lines)
        self.assertEqual(r.lines[3], "N25 G0Z5 (UP)")
        self.assertEqual(r.lines[4], "N30 G0X9")                  # link at 5, safe height 1 + 1
        self.assertEqual(r.lines[5], "N35 G1Z1")

    def test_single_full_depth_pass_with_tabs_keeps_its_feed(self):
        # one pass at -10 (stock top 0) that rises to -7 over a tab: cutting, never a rapid
        lines = ["G21 G90", "G1 X0 Y0 F1000", "Z5", "Z1", "Z-10 F300", "X20 F1000", "Z-7", "X25",
                 "Z-10", "X40", "Z5", "M30"]
        r = restore_rapids(lines)
        self.assertNotIn(8, r.changed)                            # X25 over the tab
        self.assertNotIn(9, r.changed)                            # Z-10 back down
        self.assertIn(7, r.changed)                               # Z-7: straight up, safe
        self.assertIn(11, r.changed)

    def test_vertical_stepdown_contour_is_not_a_link(self):
        # passes at -2 and -4 joined by straight drops (down, across, down): all cutting
        lines = ["G21 G90", "G1 X0 Y0 F1000", "Z5", "Z1 F300", "Z-2", "X30 F1000", "Z-4 F300",
                 "X0 F1000", "Z5", "M30"]
        r = restore_rapids(lines)
        self.assertEqual(r.changed, [3, 9])                       # first Z (above 1 + 1), last up

    def test_no_cuts_only_straight_ups(self):
        r = restore_rapids(["G21 G90", "G1 Z5 F500", "Z1", "Z8", "Z2"])
        self.assertEqual(r.changed, [4])
        self.assertEqual(r.safe_z_mm, [None])

    def test_inches(self):
        lines = ["G20 G90", "G1 X1 Y1 F40", "Z0.2", "Z0.04", "Z-0.1 F10", "X2 F40", "Z0.2", "X3",
                 "Z0.04"]
        r = restore_rapids(lines, margin_mm=1.0)
        self.assertAlmostEqual(r.safe_z_mm[0], 0.04 * 25.4 + 1.0)
        self.assertIn(8, r.changed)                               # link at 0.2 in = 5.08 mm

    def test_work_offset_change_starts_over(self):
        lines = ["G21 G90 G54", "G1 X0 Y0 F500", "Z20", "Z1", "Z-1 F100", "X5", "Z20",
                 "G55", "X50 Y50", "Z15", "X60"]
        r = restore_rapids(lines)
        self.assertEqual(r.safe_z_mm[-2], 2.0)                    # G54 part
        self.assertIn(7, r.changed)
        self.assertNotIn(9, r.changed)                            # G55: Z unknown again
        self.assertNotIn(11, r.changed)                           # nothing known to be safe

    def test_g91_and_homing_moves_untouched(self):
        lines = ["G21 G90", "G1 Z5 F500", "G91", "G1 Z5", "X10", "G90", "G28", "G1 Z-1", "X5"]
        r = restore_rapids(lines)
        self.assertNotIn(4, r.changed)
        self.assertNotIn(5, r.changed)
        self.assertNotIn(8, r.changed)

    def test_arcs_and_xyz_moves_never_change(self):
        lines = ["G21 G90", "G1 Z10 F500", "X0 Y0", "Z1", "Z-1", "G2 X10 I5 J0", "G1 X20 Y5 Z12",
                 "G3 X0 Y5 I-10 J0"]
        r = restore_rapids(lines)
        self.assertEqual(r.changed, [])

    def test_ngc_and_bad_lines_refused(self):
        with self.assertRaises(RapidsError):
            restore_rapids(["G21", "#1 = 5", "G1 Z#1"])
        with self.assertRaises(RapidsError):
            restore_rapids(["G21", "G1 X5 (oops"])

    def test_file_that_has_rapids_already_changes_nothing(self):
        r = restore_rapids(pocket())
        self.assertEqual(r.count, 0)
        self.assertEqual(r.lines, pocket())

    def test_running_twice_changes_nothing_more(self):
        once = restore_rapids(personal(pocket())).lines
        self.assertEqual(restore_rapids(once).lines, once)


if __name__ == "__main__":
    unittest.main()
