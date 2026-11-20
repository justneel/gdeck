#!/usr/bin/env python3
"""Headless tests for the Pi-side routines against the fake controller:
python3 redline/tests/test_routines.py

They check the command sequences and the results (offsets set, tool offset), not real motion.
"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from redline import protocol as P                                   # noqa: E402
from redline.fake import FakeController                             # noqa: E402
from redline.machine import Machine                                 # noqa: E402
from redline.routines import HoleCenter, Homing, ManualToolChange, Probing, ToolSetter   # noqa: E402
from redline.routines.probing import plan                           # noqa: E402
from redline.settings import Hardware                               # noqa: E402

SETTINGS = {
    "axis_max_travel": [1227.0, 1228.0, -160.0, 720.0],
    "axis_min_travel": [0.0, 0.0, 0.0, -720.0],
    "axis_home_coarse": [-2000.0, -2000.0, 2000.0, -2000.0],
    "axis_home_fine": [-200.0, -200.0, 200.0, -200.0],
    "stall_threshold_coarse": [150, 150, 150, 150],
    "stall_threshold_fine": [100, 100, 100, 100],
    "rotary_enable": False,
    "probe_coarse": 1000.0, "probe_fine": 100.0, "probe_dimensions": [54.0, 54.0, 15.0],
    "toolset_location": [10.0, 20.0, -50.0], "toolset_coarse": 500.0, "toolset_fine": 100.0,
    "toolset_enable": True, "manual_toolchange_location": [300.0, 10.0, -20.0],
}


class Settings(dict):
    def get(self, key):
        return self[key]


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def rig(**over):
    fc = FakeController()
    clock = Clock()
    events = []
    m = Machine(fc, clock=clock, on_event=lambda k, **i: events.append((k, i)))
    m.start()
    s = Settings(SETTINGS)
    s.update(over)
    for _ in range(20):
        clock.t += 0.01
        m.poll()
    return m, fc, clock, events, s


def run(m, clock, until, limit=5000):
    for _ in range(limit):
        clock.t += 0.01
        m.poll()
        if until():
            return True
    raise AssertionError("timed out; routine state %s" % (m.routine and m.routine.state))


def done(events):
    return [i for k, i in events if k == "routine_done"]


class HomingTests(unittest.TestCase):
    def test_home_all_order_and_exit(self):
        m, fc, clock, ev, s = rig()
        fc.mpos = [500.0, 400.0, -60.0, 0.0]
        m.run_routine(Homing(s, "all"))
        run(m, clock, lambda: m.routine is None)
        self.assertEqual(done(ev)[-1]["ok"], True, done(ev))
        homes = [p[0] for p in fc.sent(0x10)]
        self.assertEqual(homes, [2, 2, 0, 0, 1, 1])        # Z, X, Y: coarse + fine each
        self.assertEqual(fc.homed[:3], [True, True, True])
        self.assertIn(0x0B, fc.opcodes())
        self.assertEqual(fc.sent(0x0A)[0], bytes([1]))      # homing system mode

    def test_rotary_false_skips_a_even_if_enabled(self):
        m, fc, clock, ev, s = rig(rotary_enable=True)
        m.run_routine(Homing(s, "all", rotary=False))
        run(m, clock, lambda: m.routine is None)
        self.assertEqual(done(ev)[-1]["ok"], True, done(ev))
        self.assertNotIn(3, [p[0] for p in fc.sent(0x10)])

    def test_coarse_move_covers_travel(self):
        m, fc, clock, ev, s = rig()
        m.run_routine(Homing(s, "X"))
        run(m, clock, lambda: m.routine is None)
        first = struct.unpack("<5f", fc.sent(0x20)[0])
        self.assertAlmostEqual(first[0], -1227.0 - 25)
        self.assertAlmostEqual(first[4], 2000.0)

    def test_stepper_sets_stall_threshold(self):
        m, fc, clock, ev, s = rig()
        m.hardware = Hardware.STEPPER
        m.run_routine(Homing(s, "Z"))
        run(m, clock, lambda: m.routine is None)
        thresholds = [(p[0], p[1], struct.unpack("<i", p[2:6])[0]) for p in fc.sent(0x82)]
        self.assertEqual(thresholds, [(27, 2, 150), (27, 2, 100)])

    def test_switch_hardware_fails_without_switch(self):
        m, fc, clock, ev, s = rig()
        m.hardware = Hardware.EXTERNAL
        fc.settings["home_pos"][0] = 0.0
        r = Homing(s, "X")
        m.run_routine(r)
        fc.homing_axis = None                      # the coarse move will miss
        orig = fc._handle

        def no_home(op, payload):
            if op == 0x10:
                fc.rx.append((op, payload))
                return
            orig(op, payload)
        fc._handle = no_home
        run(m, clock, lambda: m.routine is None)
        self.assertFalse(done(ev)[-1]["ok"])
        self.assertIn("X home switch", done(ev)[-1]["message"])
        self.assertIn(0x0B, fc.opcodes())


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.m, self.fc, self.clock, self.ev, self.s = rig()
        self.fc.homed = [True] * 4
        self.fc.mpos = [100.0, 100.0, -20.0, 0.0]

    def test_plan_stock_is_front_left_block(self):
        self.assertEqual(plan("block", "FL", [54, 50, 15]),
                         dict(dx=-1, dy=-1, x_dim=54.0, y_dim=50.0, z_set=15.0, lower=10))

    def test_probe_z_sets_plate_thickness(self):
        self.fc.contacts = {(2, -1): -40.0}
        self.m.run_routine(Probing(self.s, "Z"))
        run(self.m, self.clock, lambda: self.m.routine is None)
        self.assertTrue(done(self.ev)[-1]["ok"], done(self.ev))
        sets = [(p[0], round(struct.unpack("<f", p[1:5])[0], 3)) for p in self.fc.sent(0x13)]
        self.assertEqual(sets, [(2, 15.0)])
        self.assertAlmostEqual(self.fc.mpos[2], -20.0)       # back at the start height
        self.assertEqual(self.fc.sent(0x51), [struct.pack("<f", 6.35)])

    def test_probe_fails_without_contact(self):
        self.fc.contacts = {(2, -1): -400.0}                 # below the travel limit
        self.m.run_routine(Probing(self.s, "Z"))
        run(self.m, self.clock, lambda: self.m.routine is None)
        self.assertFalse(done(self.ev)[-1]["ok"])
        self.assertEqual(self.fc.sent(0x13), [])

    def test_xyz_every_corner_lands_zero_on_the_corner(self):
        """Workpiece corner at machine (200, 150), top at Z -40; block 54 x 50 x 15 on it.
        The tool starts 10 mm from the face it will touch (over the block / workpiece)."""
        from redline.routines.probing import CORNERS
        cx, cy, top, td = 200.0, 150.0, -40.0, 6.0
        for source in ("block", "workpiece"):
            for corner in CORNERS:
                m, fc, clock, ev, s = rig(probe_dimensions=[54.0, 50.0, 15.0])
                fc.homed = [True] * 4
                p = plan(source, corner, [54.0, 50.0, 15.0])
                face_x = cx - p["dx"] * p["x_dim"]
                face_y = cy - p["dy"] * p["y_dim"]
                z_touch = top + (15.0 if source == "block" else 0.0)
                # the tool touches with its edge: its centre is a radius short of the face
                fc.contacts = {(2, -1): z_touch, (0, p["dx"]): face_x - p["dx"] * td / 2,
                               (1, p["dy"]): face_y - p["dy"] * td / 2}
                fc.mpos = [face_x + p["dx"] * 10, face_y + p["dy"] * 10, z_touch + 20, 0.0]
                m.run_routine(Probing(s, "XYZ", source, corner, td))
                run(m, clock, lambda: m.routine is None)
                self.assertTrue(done(ev)[-1]["ok"], (source, corner, done(ev)))
                # work zero must be the workpiece corner and top
                self.assertAlmostEqual(cx - fc.offset[0], 0.0, 2, (source, corner))
                self.assertAlmostEqual(cy - fc.offset[1], 0.0, 2, (source, corner))
                self.assertAlmostEqual(top - fc.offset[2], 0.0, 2, (source, corner))


def round_hole(cx, cy, dia, td):
    """fake contacts for a round hole: the bit (diameter td) touches the wall along X or Y."""
    import math
    r = (dia - td) / 2              # how far the bit center can go from the hole center

    def wall(ax, d):
        def f(start):
            other = start[1 - ax] - (cy, cx)[ax]
            if abs(other) >= r:
                return start[ax]     # already against the wall
            c = (cx, cy)[ax]
            return c + d * math.sqrt(r * r - other * other)
        return f
    return {(0, +1): wall(0, +1), (0, -1): wall(0, -1), (1, +1): wall(1, +1), (1, -1): wall(1, -1)}


class HoleTests(unittest.TestCase):
    def rig(self, start, dia=25.0, td=6.0, hole=None):
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.contacts = round_hole(300.4, 200.7, dia if hole is None else hole, td)
        fc.mpos = [300.4 + start[0], 200.7 + start[1], -30.0, 0.0]
        r = HoleCenter(s, dia, td)
        m.run_routine(r)
        run(m, clock, lambda: m.routine is None)
        return r, fc, ev

    def test_finds_center_from_off_center_start(self):
        for start in ((0, 0), (4, -5), (-6.5, 3), (0, 9)):
            r, fc, ev = self.rig(start)
            self.assertTrue(done(ev)[-1]["ok"], (start, done(ev)))
            self.assertAlmostEqual(fc.offset[0], 300.4, 2, start)
            self.assertAlmostEqual(fc.offset[1], 200.7, 2, start)
            self.assertAlmostEqual(r.diameters["X"], 25.0, 2, start)
            self.assertAlmostEqual(r.diameters["Y"], 25.0, 2, start)
            self.assertAlmostEqual(fc.mpos[0], 300.4, 2)            # left at the center
            self.assertAlmostEqual(fc.mpos[2], -30.0)                # Z untouched
            self.assertEqual(r.results, {"X": 0.0, "Y": 0.0})
            self.assertIn("X 25.000 mm", r.summary())

    def test_search_stops_short_when_hole_is_bigger_than_entered(self):
        # entered 25 mm, real hole 80 mm: the wall is out of reach, so it must stop, not drive on
        r, fc, ev = self.rig((0, 0), dia=25.0, td=6.0, hole=80.0)
        self.assertFalse(done(ev)[-1]["ok"])
        self.assertIn("No X wall", done(ev)[-1]["message"])
        self.assertLessEqual(abs(fc.mpos[0] - 300.4), 25.0 + 1e-6)
        self.assertEqual(fc.sent(0x13), [])

    def test_refuses_hole_too_small_for_the_bit(self):
        s = Settings(SETTINGS)
        with self.assertRaises(ValueError):
            HoleCenter(s, 8.0, 6.35)
        with self.assertRaises(ValueError):
            HoleCenter(s, 0, 6.35)


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.m, self.fc, self.clock, self.ev, self.s = rig()
        self.fc.homed = [True] * 4
        run(self.m, self.clock, lambda: self.m.homed and all(self.m.homed))

    def test_measure_tool_sets_offset(self):
        self.fc.contacts = {(2, -1): -80.0}
        r = ToolSetter(self.s, "tool", spindle_reference=-70.0)
        self.m.run_routine(r)
        run(self.m, self.clock, lambda: self.m.routine is None)
        self.assertTrue(done(self.ev)[-1]["ok"], done(self.ev))
        self.assertAlmostEqual(struct.unpack("<f", self.fc.sent(0x52)[-1])[0], -150.0, 3)
        self.assertEqual(self.fc.sent(0x0A)[0], bytes([3]))
        self.assertAlmostEqual(self.fc.mpos[2], 0.0)             # left raised over the setter

    def test_manual_toolchange_in_program(self):
        self.fc.contacts = {(2, -1): -90.0}
        self.fc.mpos = [50.0, 60.0, -30.0, 0.0]
        tc = ManualToolChange(self.s, next_tool=3, current_tool=1, return_to=[50.0, 60.0, -30.0, 0.0],
                              spindle_rpm=0, spindle_reference=-70.0, old_tool_offset=-10.0)
        self.m.run_routine(tc, during_job=True)
        run(self.m, self.clock, lambda: tc.waiting == "clear")
        self.assertAlmostEqual(self.fc.mpos[2], 0.0)
        tc.confirm()
        run(self.m, self.clock, lambda: tc.waiting == "change")
        self.assertEqual(self.fc.mpos[:3], [300.0, 10.0, -20.0])
        tc.confirm()
        run(self.m, self.clock, lambda: self.m.routine is None)
        self.assertTrue(done(self.ev)[-1]["ok"], done(self.ev))
        self.assertAlmostEqual(tc.new_tool_offset, -160.0, 3)
        # back to the old XY and the old Z corrected for the new tool: -30 - (-10) + (-160)
        self.assertEqual([round(v, 3) for v in self.fc.mpos[:3]], [50.0, 60.0, -180.0])
        self.assertIn(0x0B, self.fc.opcodes())


if __name__ == "__main__":
    unittest.main()
