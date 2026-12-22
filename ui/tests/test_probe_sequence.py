#!/usr/bin/env python3
"""The probe confirmation's route (ui/probe/sequence.py) against the real routine on the fake
controller: every point the picture goes through must be one the routine really drives to.
python3 ui/tests/test_probe_sequence.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.routines import Probing                                                 # noqa: E402
from comm.routines.probing import CORNERS                                         # noqa: E402
from comm.tests.test_routines import done, rig, run                               # noqa: E402
from ui.probe import sequence as S                                                # noqa: E402

DIMS = [54.0, 50.0, 15.0]
CX, CY, TOP, TD = 200.0, 150.0, -40.0, 6.0        # workpiece corner and top, in machine coordinates


def drive(mode, source, corner):
    """Run the routine from where the picture starts it; return (sequence, machine points moved to)."""
    seq = S.build(mode, source, corner, TD, DIMS)
    m, fc, clock, ev, s = rig(probe_dimensions=list(DIMS))
    fc.homed = [True] * 4
    ix, iy, _ = CORNERS[corner]

    def mach(p):
        return [CX + p[0], CY + p[1], TOP + p[2], 0.0]

    from comm.routines.probing import plan
    pl = plan(source, corner, DIMS)
    fc.contacts = {(2, -1): TOP + pl["z_set"],
                   (0, pl["dx"]): CX - pl["dx"] * pl["x_dim"] - pl["dx"] * TD / 2,
                   (1, pl["dy"]): CY - pl["dy"] * pl["y_dim"] - pl["dy"] * TD / 2}
    fc.mpos = mach(seq.legs[0].a)
    fc.offset[2] = TOP                      # work Z zero = the top of the workpiece (X / Y only)
    got, orig = [], fc._move

    def move(target):
        orig(target)
        got.append(list(fc.mpos))
    fc._move = move
    m.run_routine(Probing(s, mode, source, corner, TD))
    run(m, clock, lambda: m.routine is None)
    assert done(ev)[-1]["ok"], (mode, source, corner, done(ev))
    return seq, [mach_inv(p) for p in got], mach


def mach_inv(p):
    return (p[0] - CX, p[1] - CY, p[2] - TOP)


class SequenceTests(unittest.TestCase):
    def check_route(self, mode, source, corner, skip_last):
        seq, got, _ = drive(mode, source, corner)
        legs = seq.legs[:-1] if skip_last else seq.legs
        for lg in legs:
            ok = any(all(abs(a - b) < 0.01 for a, b in zip(lg.b, g)) for g in got)
            self.assertTrue(ok, (mode, source, corner, lg.b, got))

    def test_xyz_route_is_the_routines(self):
        for source in ("block", "workpiece"):
            for corner in CORNERS:
                self.check_route("XYZ", source, corner, False)

    def test_single_axis_route_is_the_routines(self):
        for mode in ("X", "Y"):
            for source in ("block", "workpiece"):
                for corner in CORNERS:
                    self.check_route(mode, source, corner, False)

    def test_contacts_are_on_the_touched_faces(self):
        for corner in CORNERS:
            ix, iy, _ = CORNERS[corner]
            seq = S.build("XYZ", "block", corner, TD, DIMS)
            z, x, y = seq.contacts()
            self.assertAlmostEqual(z[2], 15.0)                       # block top
            self.assertAlmostEqual(abs(x[0]), abs(seq.block.x1 if ix > 0 else seq.block.x0))
            self.assertEqual(x[0] > 0, ix > 0)                       # inner face, away from the corner
            self.assertEqual(y[1] > 0, iy > 0)
            seq = S.build("XYZ", "workpiece", corner, TD, DIMS)
            z, x, y = seq.contacts()
            self.assertEqual((x[0], y[1], z[2]), (0.0, 0.0, 0.0))    # the workpiece's own faces

    def test_bit_starts_outside_the_edge_on_a_workpiece_and_inside_for_a_block(self):
        seq = S.build("X", "workpiece", "FL", TD, DIMS)
        self.assertLess(seq.legs[0].a[0], 0)                         # left of the left edge
        seq = S.build("X", "block", "FL", TD, DIMS)
        self.assertGreater(seq.legs[0].a[0], DIMS[0])                # right of the block

    def test_timeline_and_state(self):
        seq = S.build("XYZ", "block", "FL", TD, DIMS)
        self.assertGreater(seq.total, 3)
        pos, cur, reached, flash = S.at(seq, 0)
        self.assertEqual((pos, cur, reached), (seq.legs[0].a, 0, []))
        _, _, reached, flash = S.at(seq, seq.legs[0].t1 + 0.01)
        self.assertEqual(reached, [0])
        self.assertGreater(flash, 0.9)
        _, _, reached, _ = S.at(seq, seq.total)
        self.assertEqual(len(reached), 3)

    def test_rod_route_is_the_routines(self):
        from comm.routines import RodCenter
        from comm.tests.test_routines import round_rod
        seq = S.build("ROD", "workpiece", "FL", TD, DIMS, 25.0)
        self.assertEqual(len(seq.contacts()), 5)                 # top, two in X, two in Y
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.contacts = round_rod(CX, CY, TOP, 25.0, TD)
        a = seq.legs[0].a
        fc.mpos = [CX + a[0], CY + a[1], TOP + a[2], 0.0]
        got, orig = [], fc._move

        def move(target):
            orig(target)
            got.append(mach_inv(fc.mpos))
        fc._move = move
        m.run_routine(RodCenter(s, 25.0, TD))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        for lg in seq.legs:
            if lg.b[2] == 10.0 and lg.b[:2] != (0.0, 0.0):
                continue                     # the last lift: the routine makes it after the X repeat
            self.assertTrue(any(all(abs(p - q) < 0.01 for p, q in zip(lg.b, g)) for g in got),
                            (lg.b, got))

    def test_hole_and_z(self):
        seq = S.build("HOLE", "workpiece", "FL", 0.0, DIMS, 25.0)
        self.assertEqual(len(seq.contacts()), 4)
        seq = S.build("Z", "block", "FR", 0.0, DIMS)
        self.assertEqual(len(seq.contacts()), 1)
        self.assertEqual(seq.steps, [("Z", "top")])


class ShiftTextTests(unittest.TestCase):
    def test_only_the_probed_axes_are_shown(self):
        from ui.probe.logic import ProbePanel

        class Store(dict):
            def set(self, k, v):
                self[k] = v
        p = ProbePanel(lambda: None, Store())
        self.assertEqual(p.shift_text(), "")
        p.shifts = {"Z": 0.3}
        self.assertEqual(p.shift_text(), "Moved from old position:  Z +0.300 mm")
        p.shifts = {"X": 0.12, "Y": -0.05, "Z": 0.3}
        self.assertIn("X +0.120   Y -0.050   Z +0.300", p.shift_text())


if __name__ == "__main__":
    unittest.main()
