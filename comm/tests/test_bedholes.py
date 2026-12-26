#!/usr/bin/env python3
"""Bed holes: the hole file, screw clashes and the drill / bore job:
python3 comm/tests/test_bedholes.py"""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, ROOT)

from comm.gcode import bedholes as BH                       # noqa: E402
from comm.gcode.toolpath import build                       # noqa: E402

GRID = {"name": "50 mm grid", "defaults": {"hole_d": 6, "thread": "M6", "head_d": 13, "head_h": 3},
        "grids": [{"origin": [151.17, 180], "pitch": 50, "cols": [0, 1, 4, 5, 6, 9, 10],
                   "rows": 10}]}


class FileTests(unittest.TestCase):
    def test_owners_grid(self):
        m = BH.HoleMap.parse(GRID)
        self.assertEqual(len(m), 70)
        xs = sorted({h.x for h in m.holes})
        self.assertEqual([round(x - 151.17, 6) for x in xs], [0, 50, 200, 250, 300, 450, 500])
        self.assertEqual(sorted({h.y for h in m.holes})[-1], 630.0)
        h = m.by_id["351.17,280"]
        self.assertEqual((h.hole_d, h.head_d, h.head_h, h.thread), (6.0, 13.0, 3.0, "M6"))

    def test_example_file_is_the_owners_grid(self):
        m = BH.HoleMap.load(os.path.join(ROOT, "examples", "bed-holes", "50mm-grid.json"))
        self.assertEqual(sorted(m.by_id), sorted(BH.HoleMap.parse(GRID).by_id))

    def test_overrides_single_holes_and_duplicates(self):
        m = BH.HoleMap.parse({"defaults": {"head_d": 10},
                              "grids": [{"origin": [0, 0], "pitch": [10, 20], "cols": 2, "rows": 1,
                                         "head_h": 4}],
                              "holes": [{"x": 10, "y": 0}, {"x": 5.5, "y": -3, "head_d": 16}]})
        self.assertEqual([h.id for h in m.holes], ["0,0", "10,0", "5.5,-3"])
        self.assertEqual(m.by_id["10,0"].head_h, 4.0)          # the grid's, not the single one's
        self.assertEqual(m.by_id["5.5,-3"].head_d, 16.0)
        self.assertEqual(m.nearest(9, 1, 3).id, "10,0")
        self.assertIsNone(m.nearest(50, 50, 3))

    def test_bad_files(self):
        for bad in ([], {}, {"grids": [{"origin": [0], "pitch": 5}]},
                    {"grids": [{"origin": [0, 0], "pitch": "5"}]},
                    {"holes": [{"x": 1}]}, {"holes": [{"x": 1, "y": 2, "head_d": -1}]},
                    {"grids": [{"origin": [0, 0], "pitch": 5, "cols": 0}]}):
            with self.assertRaises(BH.HoleFileError, msg=bad):
                BH.HoleMap.parse(bad)
        d = tempfile.mkdtemp()
        p = os.path.join(d, "h.json")
        with open(p, "w") as f:
            f.write("{nope")
        with self.assertRaises(BH.HoleFileError):
            BH.HoleMap.load(p)
        with open(p, "w") as f:
            json.dump(GRID, f)
        self.assertEqual(len(BH.HoleMap.load(p)), 70)


def screw(x, y, head_d=13.0, head_h=3.0):
    return BH.Hole(x, y, 6.0, "M6", head_d, head_h)


class ClashTests(unittest.TestCase):
    OFF = (100.0, 100.0)                     # work = machine - offset

    def check(self, lines, screws, r=3.0, **kw):
        return BH.clashes(build(["G21 G90"] + lines), screws, self.OFF, lambda t: r, **kw)

    def test_cut_through_a_screw(self):
        s = screw(150, 100)                  # work X50 Y0
        found = self.check(["G0 Z5", "G0 X0 Y0", "G1 Z-2 F300", "G1 X100 F1000"], [s])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].line, 5)
        # the first move goes from an assumed start: not checked
        self.assertEqual(self.check(["G0 X100 Y0 Z-2"], [s]), [])
        self.assertLess(found[0].gap, 0)

    def test_clearance_counts_bit_head_and_gap(self):
        s = screw(150, 100)                  # head radius 6.5, bit 3, clearance 2 -> 11.5
        near = ["G0 Z5", "G0 X0 Y11", "G1 Z-2 F300", "G1 X100 F1000"]
        far = ["G0 Z5", "G0 X0 Y12", "G1 Z-2 F300", "G1 X100 F1000"]
        found = self.check(near, [s], clearance=2.0)
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0].gap, 1.5)               # 11 - 6.5 - 3
        self.assertEqual(self.check(far, [s], clearance=2.0), [])

    def test_passing_over_the_head(self):
        s = screw(150, 100)                  # head top work Z 3, + 2 clearance = 5
        self.assertEqual(self.check(["G0 X0 Y0 Z5", "G0 X100"], [s], z_clearance=2.0), [])
        self.assertEqual(len(self.check(["G0 X0 Y0 Z4.9", "G0 X100"], [s], z_clearance=2.0)), 1)
        # Z0 on the bed with 20 mm stock: the head top is at Z 23
        self.assertEqual(len(self.check(["G0 X0 Y0 Z10", "G0 X100"], [s], base_z=20.0)), 1)

    def test_only_the_part_of_a_move_below_the_top(self):
        s = screw(150, 100)
        # ramps down from Z10 at X0 to Z-10 at X100: below Z5 only from X25 on -> hits at X50
        self.assertEqual(len(self.check(["G0 X0 Y0 Z10", "G0 X0", "G1 X100 Z-10 F500"], [s])), 1)
        s2 = screw(110, 100)                 # work X10: the ramp is still above Z5 there
        self.assertEqual(self.check(["G0 X0 Y0 Z10", "G0 X0", "G1 X100 Z-10 F500"], [s2]), [])

    def test_bit_size_per_tool(self):
        s = screw(150, 100)
        prog = ["T1 M6", "G0 Z5", "G0 X0 Y14", "G1 Z-2 F300", "G1 X100 F1000",
                "T2 M6", "G0 Z5", "G0 X0 Y16", "G1 Z-2 F300", "G1 X100 F1000"]
        tp = build(["G21 G90"] + prog)
        self.assertEqual(sorted(set(tp.tool)), [1, 2])
        small = BH.clashes(tp, [s], self.OFF, {1: 3.0, 2: 3.0}.get)
        self.assertEqual(small, [])
        big = BH.clashes(tp, [s], self.OFF, {1: 3.0, 2: 10.0}.get)
        self.assertEqual([(c.line, c.tool) for c in big], [(11, 2)])

    def test_moves_before_m6_use_the_start_tool(self):
        tp = build(["G21 G90", "G0 X1", "T3", "G0 X2", "M6", "G0 X3"])
        self.assertEqual(list(tp.tool), [-1, -1, 3])


class JobTests(unittest.TestCase):
    def test_drill_pecks(self):
        lines, kind = BH.make_hole_job(10, 20, 6, 5, 6, feed=500, plunge=200, rpm=18000,
                                       safe_z=5, peck=2)
        self.assertEqual(kind, "drill")
        self.assertIn("M3 S18000", lines)
        self.assertIn("G0 X10 Y20", lines)
        plunges = [ln for ln in lines if ln.startswith("G1 Z")]
        self.assertEqual(plunges, ["G1 Z-2 F200", "G1 Z-4 F200", "G1 Z-5 F200"])
        self.assertEqual(lines[-2:], ["M5", "M2"])
        tp = build(lines)
        self.assertAlmostEqual(tp.lo[2], -5.0)

    def test_bore_helix_and_size(self):
        lines, kind = BH.make_hole_job(10, 20, 10, 3, 6, feed=500, plunge=200, rpm=0,
                                       helix_pitch=1)
        self.assertEqual(kind, "bore")
        self.assertNotIn("M3", " ".join(lines))
        tp = build(lines)
        self.assertAlmostEqual(tp.lo[2], -3.0, places=3)
        # the bit centre runs on radius 2 around the hole: hole = 2 * 2 + 6 = 10
        self.assertAlmostEqual(tp.hi[0], 12.0, places=2)
        self.assertAlmostEqual(tp.lo[0], 8.0, places=1)
        self.assertEqual(sum(1 for ln in lines if ln.startswith("G3")), 4)   # 3 turns + bottom

    def test_refusals(self):
        with self.assertRaises(BH.HoleJobError):
            BH.make_hole_job(0, 0, 6, 5, 8, feed=500, plunge=200, rpm=0)     # bit too wide
        with self.assertRaises(BH.HoleJobError):
            BH.make_hole_job(0, 0, 6, 0, 6, feed=500, plunge=200, rpm=0)     # no depth


class NearHolesTests(unittest.TestCase):
    def test_same_answer_as_checking_every_move(self):
        import random
        rnd = random.Random(4)
        lines, z = ["G21 G90", "T1 M6", "G0 Z5", "G0 X0 Y0"], 5
        for i in range(400):
            if i == 200:
                lines.append("T2 M6")
            z = rnd.choice((5, 4, 1, -3, -8))
            reach = 400 if i % 20 == 0 else 25
            lines.append("G1 X%.2f Y%.2f Z%d F900" % (rnd.uniform(-reach, reach) / 2,
                                                      rnd.uniform(-reach, reach) / 2, z))
        tp = build(lines)
        holes = BH.HoleMap.parse(dict(GRID, grids=[{"origin": [0, 0], "pitch": 25, "cols": 20,
                                                    "rows": 20}])).holes
        radius = {1: 3.0, 2: 6.35}.get
        near = BH.NearHoles(tp, 3 + 2.0)
        hits = 0
        for _ in range(12):
            off = (rnd.uniform(100, 350), rnd.uniform(100, 350))
            want = BH.clashes(tp, holes, off, lambda t: radius(t, 1.0))
            got = near.clashes(holes, off, lambda t: radius(t, 1.0))
            self.assertEqual([(c.hole.id, c.line, c.tool, round(c.gap, 6)) for c in got],
                             [(c.hole.id, c.line, c.tool, round(c.gap, 6)) for c in want])
            hits += len(got)
        self.assertGreater(hits, 100)

    def test_nothing_below_the_heads(self):
        self.assertEqual(BH.NearHoles(build(["G21 G90", "G0 Z20", "G1 X9 F100"]), 5).clashes(
            BH.HoleMap.parse(GRID).holes, (0, 0), lambda t: 3.0), [])


if __name__ == "__main__":
    unittest.main()
