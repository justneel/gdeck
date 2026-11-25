"""Preview line width: passes close together on screen get thinner lines (owner, 2026-11-24)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.gcode.toolpath import build  # noqa: E402


def stepdowns(gap_mm, layers=20):
    """A 100 mm wall cut in `layers` passes gap_mm apart in Z."""
    lines = ["G21 G90", "G0 X0 Y0 Z1"]
    for k in range(1, layers + 1):
        lines += ["G1 Z%.3f F300" % (-k * gap_mm), "G1 X100 F1500", "G0 Z1", "G0 X0"]
    return build(lines)


class LineWidthTests(unittest.TestCase):
    def setUp(self):
        try:
            from ui.run import preview
        except ImportError:                                   # no GTK here
            self.skipTest("needs GTK")
        self.p = preview

    def front(self, scale):
        """Front view (looking along +Y): screen x = X, screen y = -Z, scale px per mm."""
        return (scale, 0.0, 0.0, 0.0, -scale)

    def test_close_stepdowns_get_thin_lines(self):
        p = self.p
        tp = stepdowns(0.5)                       # 0.5 mm apart = 2 px at 4 px/mm: would merge
        w = p.line_width(tp, *self.front(4.0))
        self.assertLess(w, 2.0)
        self.assertGreaterEqual(w, p.WIDTH_MIN)

    def test_zooming_in_widens_them_again(self):
        p = self.p
        tp = stepdowns(0.5)
        self.assertEqual(p.line_width(tp, *self.front(40.0)), p.WIDTH_MAX)
        self.assertLess(p.line_width(tp, *self.front(4.0)), p.line_width(tp, *self.front(8.0)))

    def test_sparse_and_empty_jobs_keep_full_width(self):
        p = self.p
        self.assertEqual(p.line_width(stepdowns(10.0, 3), *self.front(4.0)), p.WIDTH_MAX)
        self.assertEqual(p.line_width(build(["G0 X10"]), *self.front(4.0)), p.WIDTH_MAX)

    def test_sampling_big_files_gives_about_the_same_width(self):
        p = self.p
        tp = stepdowns(0.3, layers=60)
        lines = ["G21 G90", "G0 X0 Y0 Z1"]                 # same wall in 0.1 mm segments
        for k in range(1, 61):
            lines += ["G1 Z%.3f F300" % (-k * 0.3)]
            lines += ["G1 X%.1f F1500" % (i / 10) for i in range(1, 1001)]
            lines += ["G0 Z1", "G0 X0"]
        fine = build(lines)
        self.assertGreater(len(fine), 4 * p.WIDTH_SAMPLES)
        self.assertAlmostEqual(p.line_width(fine, *self.front(5.0)),
                               p.line_width(tp, *self.front(5.0)), delta=0.3)


class DepthShadeTests(unittest.TestCase):
    def setUp(self):
        try:
            from ui.run import preview
        except ImportError:                                   # no GTK here
            self.skipTest("needs GTK")
        self.p = preview

    def test_layers_go_deepest_first_and_get_brighter(self):
        p = self.p
        tp = stepdowns(1.0, layers=16)            # Z -1 .. -16
        cuts = [i for i in range(len(tp)) if tp.kind[i]]
        levels = p.depth_levels(tp, cuts)
        self.assertEqual(sum(len(lv) for lv in levels), len(cuts))
        z = [[(tp.pts[6 * i + 2] + tp.pts[6 * i + 5]) / 2 for i in lv] for lv in levels if lv]
        self.assertLess(max(z[0]), min(z[-1]))    # deepest level first
        rgb = (0.25, 0.5, 1.0)
        self.assertEqual(p.depth_shade(rgb, p.DEPTH_LEVELS - 1), rgb)
        self.assertAlmostEqual(p.depth_shade(rgb, 0)[2], p.DEPTH_DIM)
        self.assertLess(p.depth_shade(rgb, 3)[2], p.depth_shade(rgb, 4)[2])

    def test_flat_job_is_all_full_brightness(self):
        p = self.p
        tp = build(["G21 G90", "G0 X0 Y0 Z-1", "G1 X50 F300", "G1 Y50"])
        cuts = [i for i in range(len(tp)) if tp.kind[i]]
        self.assertEqual(p.depth_levels(tp, cuts)[-1], cuts)


if __name__ == "__main__":
    unittest.main()
