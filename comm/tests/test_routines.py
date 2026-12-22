#!/usr/bin/env python3
"""Headless tests for the Pi-side routines against the fake controller:
python3 comm/tests/test_routines.py

They check the command sequences and the results (offsets set, tool offset), not real motion.
"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.controllers.rts import protocol as P                                   # noqa: E402
from comm.controllers.rts.fake import FakeController                             # noqa: E402
from comm.controllers.rts.machine import Machine                                 # noqa: E402
from comm.controllers.rts.homing import Homing
from comm.routines import (HoleCenter, ManualToolChange, Probing, RodCenter, SetCenter,  # noqa: E402
                           ToolSetter)
from comm.routines.center import fit_circle   # noqa: E402
from comm.routines.probing import plan                           # noqa: E402
from comm.controllers.rts.settings import Hardware                               # noqa: E402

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
    "home_xy_together": True, "axis_velocity": [15240.0, 9525.0, 7620.0, 21600.0],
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


    # ---- owner's machine, 2026-11-23 (USB capture): what went wrong on the first real homing

    def test_owners_ident_is_switch_hardware(self):
        self.assertEqual(P.decode_ident(bytes([1, 1, 6, 3]))["hardware"], Hardware.EXTERNAL)
        self.assertEqual(P.decode_ident(bytes([0, 1, 6, 3]))["hardware"], Hardware.STEPPER)

    def test_switch_hardware_homes_like_stock(self):
        """Stock RTS-X on this machine: 0x0A 01, 0x10 02, 0x20 Z +165 @ 2000; no stall threshold."""
        m, fc, clock, ev, s = rig(axis_max_travel=[816.0, 816.0, -160.0, 720.0])
        m.hardware = Hardware.EXTERNAL
        m.run_routine(Homing(s, "Z"))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        self.assertEqual(fc.sent(0x82), [])
        first = struct.unpack("<5f", fc.sent(0x20)[0])
        self.assertEqual(first, (0.0, 0.0, 165.0, 0.0, 2000.0))

    def test_home_all_moves_match_stock_capture(self):
        """Every 0x20 of stock RTS-X's Home all on the owner's machine (USB capture 2026-11-23,
        Z starting on its switch), in order: axis, distance, speed."""
        m, fc, clock, ev, s = rig(axis_max_travel=[816.0, 816.0, -160.0, 720.0])
        m.hardware = Hardware.EXTERNAL
        fc.switches[3] = True
        m.run_routine(Homing(s, "all"))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        moves = [struct.unpack("<5f", p) for p in fc.sent(0x20)]
        stock = [(2, -10, 0), (2, 165, 2000), (2, -5, 0), (2, 15, 200),
                 (0, -841, 2000), (0, 5, 0), (0, -15, 200),
                 (1, -841, 2000), (1, 5, 0), (1, -15, 200)]
        got = [(next(i for i in range(4) if v[i]), round(v[next(i for i in range(4) if v[i])]), v[4])
               for v in moves]
        self.assertEqual(got, stock)
        self.assertEqual([p[0] for p in fc.sent(0x10)], [2, 2, 0, 0, 1, 1])
        self.assertEqual(fc.sent(0x82), [])

    # ---- X and Y travel home together (forum request, 2026-11-25)

    def _rehome(self, **over):
        m, fc, clock, ev, s = rig(axis_max_travel=[816.0, 816.0, -160.0, 720.0], **over)
        m.hardware = Hardware.EXTERNAL
        fc.homed = [True, True, True, False]
        fc.mpos = [500.0, 400.0, -60.0, 0.0]
        for _ in range(60):                       # HOMED_LITE / position arrive
            clock.t += 0.01
            m.poll()
        m.run_routine(Homing(s, "all"))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        return [struct.unpack("<5f", p) for p in fc.sent(0x20)], fc

    def test_rehome_moves_x_and_y_together_after_z(self):
        moves, fc = self._rehome()
        z_moves = [v for v in moves if v[2]]
        shared = moves[len(z_moves)]
        self.assertEqual([round(v) for v in shared[:4]], [-480, -380, 0, 0])   # to 20 mm from home
        self.assertEqual(shared[4], 9525.0 / 2)
        self.assertEqual([p[0] for p in fc.sent(0x10)], [2, 2, 0, 0, 1, 1])   # each still homes
        self.assertEqual(fc.homed[:3], [True, True, True])

    def _parked(self, mpos, parked="XYZ"):
        m, fc, clock, ev, s = rig()
        fc.mpos = list(mpos)
        r = Homing(s, "all", parked=parked)
        m.run_routine(r)
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        return r, fc, [struct.unpack("<5f", p) for p in fc.sent(0x20)]

    def test_parked_goes_straight_to_the_slow_pass(self):
        """Parked 5 mm from each home end (Exit > Park near home first): one slow 15 mm pass each."""
        r, fc, moves = self._parked([5.0, 5.0, -5.0, 0.0])
        self.assertEqual([p[0] for p in fc.sent(0x10)], [2, 0, 1])
        self.assertEqual([(round(v[0]), round(v[1]), round(v[2]), v[4]) for v in moves],
                         [(0, 0, 15, 200.0), (-15, 0, 0, 200.0), (0, -15, 0, 200.0)])
        self.assertEqual(r.quick_axes, ["Z", "X", "Y"])
        self.assertEqual(fc.homed[:3], [True, True, True])

    def test_parked_axis_moved_while_off_homes_at_full_speed(self):
        r, fc, moves = self._parked([300.0, 5.0, -5.0, 0.0])
        self.assertEqual([p[0] for p in fc.sent(0x10)], [2, 0, 0, 0, 1])   # X: slow miss, coarse, fine
        x = [v for v in moves if v[0]]
        self.assertEqual([(round(v[0]), v[4]) for v in x[:2]], [(-15, 200.0), (-1252, 2000.0)])
        self.assertEqual(r.quick_axes, ["Z", "Y"])
        self.assertEqual(fc.homed[:3], [True, True, True])

    def _slow_only(self, mpos, parked="XYZ", switches=None):
        m, fc, clock, ev, s = rig()
        if switches is not None:
            m.hardware = Hardware.EXTERNAL
            fc.switches = list(switches)
        fc.mpos = list(mpos)
        m.run_routine(Homing(s, "all", parked=parked, slow_only=True))
        run(m, clock, lambda: m.routine is None)
        return done(ev)[-1], fc, [struct.unpack("<5f", p) for p in fc.sent(0x20)]

    def test_slow_only_homes_parked_axes_with_the_slow_pass(self):
        """Automatic homing after a parked shutdown (ui/autohome.py): the slow pass only."""
        res, fc, moves = self._slow_only([5.0, 5.0, -5.0, 0.0])
        self.assertTrue(res["ok"], res)
        self.assertEqual([(round(v[0]), round(v[1]), round(v[2]), v[4]) for v in moves],
                         [(0, 0, 15, 200.0), (-15, 0, 0, 200.0), (0, -15, 0, 200.0)])
        self.assertEqual(fc.homed[:3], [True, True, True])

    def test_slow_only_never_falls_back_to_the_fast_seek(self):
        res, fc, moves = self._slow_only([300.0, 5.0, -5.0, 0.0])     # X moved while off
        self.assertFalse(res["ok"])
        self.assertIn("Homing X: not at the parked spot", res["message"])
        self.assertTrue(all(v[4] == 200.0 for v in moves), moves)     # nothing fast
        self.assertEqual(len(moves), 2)                                # Z, then X's miss: stopped
        self.assertFalse(fc.homed[1])

    def test_slow_only_fails_unparked_axis_or_pressed_switch(self):
        res, _fc, moves = self._slow_only([5.0, 5.0, -5.0, 0.0], parked="XY")
        self.assertFalse(res["ok"])
        self.assertIn("Homing Z", res["message"])
        self.assertEqual(moves, [])
        res, _fc, moves = self._slow_only([5.0, 5.0, -5.0, 0.0], switches=[False, False, False, True, False])
        self.assertFalse(res["ok"])
        self.assertIn("already pressed", res["message"])
        self.assertEqual(moves, [])                                    # no default-speed back-off

    def test_not_parked_homes_as_usual(self):
        r, fc, _ = self._parked([5.0, 5.0, -5.0, 0.0], parked="")
        self.assertEqual([p[0] for p in fc.sent(0x10)], [2, 2, 0, 0, 1, 1])
        self.assertEqual(r.quick_axes, [])

    def test_rehome_together_off_or_not_homed(self):
        moves, _ = self._rehome(home_xy_together=False)
        self.assertFalse(any(v[0] and v[1] for v in moves))
        m, fc, clock, ev, s = rig()
        fc.mpos = [500.0, 400.0, -60.0, 0.0]              # never homed: position unknown
        m.run_routine(Homing(s, "all"))
        run(m, clock, lambda: m.routine is None)
        self.assertFalse(any(v[0] and v[1] for v in (struct.unpack("<5f", p) for p in fc.sent(0x20))))

    def test_no_jog_stop_reaches_the_controller_while_homing(self):
        m, fc, clock, ev, s = rig()
        m.hardware = Hardware.EXTERNAL
        m.run_routine(Homing(s, "all"))
        for _ in range(50):                         # the UI's refresh used to call this each time
            m.jog_stop()
            clock.t += 0.01
            m.poll()
        self.assertNotIn(0x21, fc.opcodes())

    def test_homing_error_stops_all_motion(self):
        m, fc, clock, ev, s = rig()
        m.hardware = Hardware.EXTERNAL
        m.run_routine(Homing(s, "Z"))
        run(m, clock, lambda: fc.sent(0x20))
        n = len(fc.rx)
        fc._reply(P.Reply.ERROR_CODE, bytes([249, 0, 0, 0, 0]))
        clock.t += 0.01
        m.poll()
        after = [op for op, _ in fc.rx[n:]]
        self.assertIsNone(m.routine)
        self.assertLess(after.index(0x05), after.index(0x03))   # cycle stop, then abort
        r = done(ev)[-1]
        self.assertFalse(r["ok"])
        self.assertIn("homing error", r["message"])
        self.assertIn("motion was stopped", r["message"])

    def test_motor_error_stops_all_motion(self):
        m, fc, clock, ev, s = rig()
        m.hardware = Hardware.EXTERNAL
        m.run_routine(Homing(s, "Z"))
        run(m, clock, lambda: fc.sent(0x20))
        fc.state = P.MachState.MOTOR_ERROR
        run(m, clock, lambda: m.routine is None, limit=50)
        self.assertIn(0x03, fc.opcodes())
        self.assertIn("motor reported an error", done(ev)[-1]["message"])

    def test_spindle_error_names_the_reason(self):
        m, fc, clock, ev, s = rig()
        fc.state = P.MachState.SPINDLE_ERROR
        run(m, clock, lambda: m.status["state"] == P.MachState.SPINDLE_ERROR)
        m.run_routine(Homing(s, "Z"))
        run(m, clock, lambda: m.routine is None)
        msg = done(ev)[-1]["message"]
        self.assertIn("Failed to enter homing mode", msg)
        self.assertIn("VFD isn't answering", msg)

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
        self.m.run_routine(Probing(self.s, "Z", tool_diameter=6.35))
        run(self.m, self.clock, lambda: self.m.routine is None)
        self.assertTrue(done(self.ev)[-1]["ok"], done(self.ev))
        sets = [(p[0], round(struct.unpack("<f", p[1:5])[0], 3)) for p in self.fc.sent(0x13)]
        self.assertEqual(sets, [(2, 15.0)])
        self.assertAlmostEqual(self.fc.mpos[2], -30.0)       # on a 15 mm block: 10 mm above the block's top
        self.assertEqual(self.fc.sent(0x51), [struct.pack("<f", 6.35)])

    def test_probe_fails_without_contact(self):
        self.fc.contacts = {(2, -1): -400.0}                 # below the travel limit
        self.m.run_routine(Probing(self.s, "Z", tool_diameter=6.35))
        run(self.m, self.clock, lambda: self.m.routine is None)
        self.assertFalse(done(self.ev)[-1]["ok"])
        self.assertEqual(self.fc.sent(0x13), [])

    def test_xyz_every_corner_lands_zero_on_the_corner(self):
        """Workpiece corner at machine (200, 150), top at Z -40; block 54 x 50 x 15 on it.
        The tool starts 10 mm from the face it will touch (over the block / workpiece)."""
        from comm.routines.probing import CORNERS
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
                # ends raised over the touched faces' corner: X0 Y0 on a workpiece, the
                # block's tip on a block (owner, 2026-12-20)
                self.assertAlmostEqual(fc.mpos[0], face_x, 2, (source, corner))
                self.assertAlmostEqual(fc.mpos[1], face_y, 2, (source, corner))
                self.assertGreater(fc.mpos[2], z_touch, (source, corner))

    def test_single_axis_x_and_y_move_only_that_axis(self):
        """Mode X / Y: no Z touch, no raise or lower, only the search toward the face (plus the
        back-off); the axis is set so X0 / Y0 is the workpiece edge, the others are untouched."""
        from comm.routines.probing import CORNERS
        cx, cy, top, td = 200.0, 150.0, -40.0, 6.0
        for mode in ("X", "Y"):
            for source in ("block", "workpiece"):
                for corner in CORNERS:
                    m, fc, clock, ev, s = rig(probe_dimensions=[54.0, 50.0, 15.0])
                    fc.homed = [True] * 4
                    p = plan(source, corner, [54.0, 50.0, 15.0])
                    face_x = cx - p["dx"] * p["x_dim"]
                    face_y = cy - p["dy"] * p["y_dim"]
                    fc.contacts = {(0, p["dx"]): face_x - p["dx"] * td / 2,
                                   (1, p["dy"]): face_y - p["dy"] * td / 2}
                    # beside the face, 12 mm short of it, at the touching height
                    fc.mpos = [face_x - p["dx"] * 12, face_y - p["dy"] * 12, top - 6, 0.0]
                    if mode == "X":
                        fc.mpos[1] = cy + p["dy"] * 30
                    else:
                        fc.mpos[0] = cx + p["dx"] * 30
                    log = record_moves(fc)
                    start = list(fc.mpos)
                    m.run_routine(Probing(s, mode, source, corner, td))
                    run(m, clock, lambda: m.routine is None)
                    self.assertTrue(done(ev)[-1]["ok"], (mode, source, corner, done(ev)))
                    self.assertEqual(log[-1][0], [2], (mode, source, corner))   # the final raise
                    moved = set(i for mv in log[:-1] for i in mv[0])
                    self.assertEqual(moved, {0 if mode == "X" else 1}, (mode, source, corner))
                    ax = 0 if mode == "X" else 1
                    edge = (cx, cy)[ax]
                    self.assertAlmostEqual(edge - fc.offset[ax], 0.0, 2, (mode, source, corner))
                    for other in (0, 1):
                        if other != ax:
                            self.assertAlmostEqual(fc.mpos[other], start[other], 3)
                    self.assertEqual([p[0] for p in fc.sent(0x13)], [ax])

    def test_run_ends_10_mm_above_z_zero(self):
        """Every probe run raises Z to 10 mm above the touched surface (work Z zero on a workpiece,
        the block's top on a 15 mm block: a Z-only block probe used to stay put), never lowering."""
        from comm.routines.probing import CORNERS
        cx, cy, top, td = 200.0, 150.0, -40.0, 6.0
        for mode in ("Z", "XYZ"):
            for source in ("block", "workpiece"):
                m, fc, clock, ev, s = rig(probe_dimensions=[54.0, 50.0, 15.0])
                fc.homed = [True] * 4
                p = plan(source, "FL", [54.0, 50.0, 15.0])
                face_x, face_y = cx - p["dx"] * p["x_dim"], cy - p["dy"] * p["y_dim"]
                z_touch = top + (15.0 if source == "block" else 0.0)
                fc.contacts = {(2, -1): z_touch, (0, p["dx"]): face_x - p["dx"] * td / 2,
                               (1, p["dy"]): face_y - p["dy"] * td / 2}
                fc.mpos = [face_x + p["dx"] * 10, face_y + p["dy"] * 10, top + 30, 0.0]
                m.run_routine(Probing(s, mode, source, "FL", td))
                run(m, clock, lambda: m.routine is None)
                self.assertTrue(done(ev)[-1]["ok"], (mode, source, done(ev)))
                # 10 mm above what was touched: Z zero on a workpiece, the block's top on a block
                self.assertAlmostEqual(fc.mpos[2], z_touch + 10.0, 2, (mode, source))
        # one axis: from below, up to zero + 10 (Z zero = machine -40; never past the top limit, 0)
        m, fc, clock, ev, s = rig(probe_dimensions=[54.0, 50.0, 15.0])
        fc.homed = [True] * 4
        fc.contacts = {(0, 1): 98.0}
        fc.mpos = [90.0, 100.0, -46.0, 0.0]
        fc.offset[2] = -40.0
        m.run_routine(Probing(s, "X", "workpiece", "FL", td))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        self.assertAlmostEqual(fc.mpos[2], -30.0, 2)

    def test_one_axis_without_z_zero_lifts_10_mm(self):
        """X or Y alone with Z not set (Z work offset 0): lift 10 mm from where the bit is, not
        to the top of travel."""
        for mode, contacts in (("X", {(0, 1): 98.0}), ("Y", {(1, 1): 108.0})):
            m, fc, clock, ev, s = rig(probe_dimensions=[54.0, 50.0, 15.0])
            fc.homed = [True] * 4
            fc.contacts = contacts
            fc.mpos = [90.0, 100.0, -46.0, 0.0]
            fc.offset[2] = 0.0
            m.run_routine(Probing(s, mode, "workpiece", "FL", 6.0))
            run(m, clock, lambda: m.routine is None)
            self.assertTrue(done(ev)[-1]["ok"], (mode, done(ev)))
            self.assertAlmostEqual(fc.mpos[2], -36.0, 2, mode)

    def test_shifts_report_how_far_zero_moved(self):
        """Z only: just Z. XYZ: all three. The shift is new work position minus the old one."""
        cx, cy, top, td = 200.0, 150.0, -40.0, 6.0
        m, fc, clock, ev, s = rig(probe_dimensions=[54.0, 50.0, 15.0])
        fc.homed = [True] * 4
        fc.offset[2] = -41.5                      # work Z zero is 1.5 mm off the real top
        fc.contacts = {(2, -1): top}
        fc.mpos = [100.0, 100.0, top + 20, 0.0]
        r = Probing(s, "Z", "workpiece", "FL", td)
        m.run_routine(r)
        run(m, clock, lambda: m.routine is None)
        self.assertEqual(list(r.shifts), ["Z"])
        self.assertAlmostEqual(r.shifts["Z"], -1.5, 3)      # was reading +1.5, now 0
        m, fc, clock, ev, s = rig(probe_dimensions=[54.0, 50.0, 15.0])
        fc.homed = [True] * 4
        fc.contacts = {(2, -1): top, (0, 1): cx - td / 2, (1, 1): cy - td / 2}
        fc.mpos = [cx - 10, cy - 10, top + 20, 0.0]
        r = Probing(s, "XYZ", "workpiece", "FL", td)
        m.run_routine(r)
        run(m, clock, lambda: m.routine is None)
        self.assertEqual(sorted(r.shifts), ["X", "Y", "Z"])


def record_moves(fc):
    """Wrap the fake's moves: [(moving axes, armed, spindle direction, rx index)]."""
    log, orig = [], fc._move

    def move(target):
        moving = [i for i in range(4) if abs(target[i] - fc.mpos[i]) > 1e-4]
        log.append((moving, fc.armed, fc.spindle_dir, len(fc.rx)))
        orig(target)
    fc._move = move
    return log


class ReverseSpinTests(unittest.TestCase):
    """Ours: bit spins in reverse during X/Y search moves only, off the moment it touches."""

    def check(self, fc, log, searches):
        probes = [e for e in log if e[1] == "probe"]
        self.assertEqual(len(probes), searches)
        for moving, _, spin, i in probes:
            want = -1 if moving[0] in (0, 1) else 0          # never during the Z touch
            self.assertEqual(spin, want, (moving, spin))
        for moving, armed, spin, _ in log:
            if armed is None:
                self.assertNotEqual(spin, 1)                # never forward
        # after each X/Y touch the next thing sent toward motion is the spindle-off
        for moving, _, spin, i in probes:
            if spin != -1:
                continue
            after = [op for op, _ in fc.rx[i:] if op in (0x73, 0x20, 0x25)]
            self.assertEqual(after[0], 0x73, after[:3])
        self.assertEqual(fc.spindle_dir, 0)
        self.assertEqual(fc.spindle_rpm, 0)
        self.assertEqual(fc.sent(0x71), [])
        self.assertEqual(set(struct.unpack("<f", p)[0] for p in fc.sent(0x74)), {6000.0})

    def test_xyz_spins_reverse_for_xy_searches_only(self):
        m, fc, clock, ev, s = rig(probe_dimensions=[54.0, 50.0, 15.0])
        fc.homed = [True] * 4
        p = plan("block", "FL", [54.0, 50.0, 15.0])
        face_x, face_y, z = 200.0 - p["dx"] * 54, 150.0 - p["dy"] * 50, -25.0
        fc.contacts = {(2, -1): z, (0, p["dx"]): face_x - p["dx"] * 3,
                       (1, p["dy"]): face_y - p["dy"] * 3}
        fc.mpos = [face_x + p["dx"] * 10, face_y + p["dy"] * 10, z + 20, 0.0]
        log = record_moves(fc)
        m.run_routine(Probing(s, "XYZ", "block", "FL", 6.0, reverse_rpm=6000))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        self.check(fc, log, searches=6)                     # Z, X, Y: coarse + fine each
        self.assertEqual(len(fc.sent(0x72)), 4)
        self.assertAlmostEqual(200.0 - fc.offset[0], 0.0, 2)

    def test_z_only_never_spins(self):
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.mpos = [100.0, 100.0, -20.0, 0.0]
        fc.contacts = {(2, -1): -40.0}
        m.run_routine(Probing(s, "Z", tool_diameter=6.35, reverse_rpm=6000))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"])
        self.assertEqual([op for op in fc.opcodes() if op in (0x71, 0x72, 0x73, 0x74)], [])

    def test_hole_spins_reverse_for_each_search(self):
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.contacts = round_hole(300.4, 200.7, 25.0, 6.0)
        fc.mpos = [302.0, 199.0, -30.0, 0.0]
        log = record_moves(fc)
        m.run_routine(HoleCenter(s, 25.0, 6.0, reverse_rpm=6000))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        self.check(fc, log, searches=12)                    # 3 passes x 2 walls x coarse + fine
        self.assertAlmostEqual(fc.offset[0], 300.4, 2)

    def test_probe_and_hole_refuse_an_unknown_tool_diameter(self):
        """No default: the controller needs a diameter (0x51 with 0 -> "invalid diameter"), so the
        UI asks and the routines won't start without one. Z only is the exception (owner,
        2026-12-14): the touch is straight down, and the controller gets RTS-X's 6.35."""
        m, fc, clock, ev, s = rig()
        for make in (lambda: Probing(s, "XYZ", "block", "FL", 0.0),
                     lambda: Probing(s, "X", "block", "FL", 0.0),
                     lambda: HoleCenter(s, 25.0, 0.0)):
            with self.assertRaises(ValueError):
                make()
        self.assertEqual(Probing(s, "Z").tool_diameter, 6.35)

    def test_hole_sends_the_tool_diameter_before_the_first_search(self):
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.contacts = round_hole(300.4, 200.7, 25.0, 6.0)
        fc.mpos = [302.0, 199.0, -30.0, 0.0]
        m.run_routine(HoleCenter(s, 25.0, 6.0))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        ops = fc.opcodes()
        self.assertLess(ops.index(0x51), ops.index(0x60))
        self.assertAlmostEqual(struct.unpack("<f", bytes(fc.sent(0x51)[0])[-4:])[0], 6.0, 3)

    def _back_off_feeds(self, params):
        """Feed of every 0x25 move sent during a hole-center run."""
        m, fc, clock, ev, s = rig(params=params)
        fc.homed = [True] * 4
        fc.contacts = round_hole(300.4, 200.7, 25.0, 6.0)
        fc.mpos = [302.0, 199.0, -30.0, 0.0]
        m.run_routine(HoleCenter(s, 25.0, 6.0))
        run(m, clock, lambda: m.routine is None, limit=20000)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        return [struct.unpack("<5f", bytes(p)[:20])[4] for p in fc.sent(0x25)]

    def _z_backoff(self, start_above_top, params=None):
        """Z probe from `start_above_top` mm above the touch: how far up the back-off goes."""
        m, fc, clock, ev, s = rig(params=params or {}, probe_dimensions=[54.0, 50.0, 15.0])
        fc.homed = [True] * 4
        top = -40.0
        fc.contacts = {(2, -1): top}
        fc.mpos = [100.0, 100.0, top + start_above_top, 0.0]
        m.run_routine(Probing(s, "Z", "workpiece", "FL", 6.0))
        run(m, clock, lambda: m.routine is None, limit=20000)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        z = [struct.unpack("<5f", bytes(p)[:20])[2] for p in fc.sent(0x25)]
        return z[1] - top                       # 0x25 #1 is the coarse search, #2 the back-off

    def test_backoff_never_exceeds_the_distance_travelled(self):
        """The back-off (2 mm) is cut to how far the bit moved to touch: 1 mm of travel -> 1 mm
        back; a long search still backs off 2 mm; a touch at the very start gets the minimum."""
        self.assertAlmostEqual(self._z_backoff(1.0), 1.0, 2)
        self.assertAlmostEqual(self._z_backoff(20.0), 2.0, 2)
        self.assertAlmostEqual(self._z_backoff(0.05), 0.2, 2)
        self.assertAlmostEqual(self._z_backoff(0.05, {"probe.min_backoff": 0.5}), 0.5, 2)

    def test_hole_backoff_is_cut_to_the_distance_travelled(self):
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.contacts = round_hole(300.4, 200.7, 25.0, 6.0)      # +X wall touches at x = 309.9
        fc.mpos = [309.1, 200.7, -30.0, 0.0]                   # 0.8 mm from it
        m.run_routine(HoleCenter(s, 25.0, 6.0))
        run(m, clock, lambda: m.routine is None, limit=20000)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        x = [struct.unpack("<5f", bytes(p)[:20])[0] for p in fc.sent(0x25)]
        self.assertAlmostEqual(x[1], 309.9 - 0.8, 2)           # not 2 mm (the setting)

    def test_backoff_and_return_speed_params(self):
        """probe.backoff_speed: the 6 back-offs before the slow touches; probe.return_speed: the
        return-to-start and move-to-center moves (2 per pass, 6 in all). 0 = the
        controller's rapid (feed 0, the old behaviour), and they are independent."""
        rapid = self._back_off_feeds({})
        self.assertNotIn(120.0, rapid)
        self.assertNotIn(700.0, rapid)
        both = self._back_off_feeds({"probe.backoff_speed": 120.0, "probe.return_speed": 700.0})
        self.assertEqual(both.count(120.0), 6)               # one back-off per wall touch
        self.assertEqual(both.count(700.0), 6)               # per pass: the return and the move to the center
        self.assertEqual([0.0 if f in (120.0, 700.0) else f for f in both], rapid)
        only_back = self._back_off_feeds({"probe.backoff_speed": 120.0})
        self.assertEqual((only_back.count(120.0), only_back.count(0.0)), (6, rapid.count(0.0) - 6))

    def test_failure_switches_spindle_off(self):
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.contacts = round_hole(300.4, 200.7, 80.0, 6.0)   # wall out of reach: search fails
        fc.mpos = [300.4, 200.7, -30.0, 0.0]
        m.run_routine(HoleCenter(s, 25.0, 6.0, reverse_rpm=6000))
        run(m, clock, lambda: m.routine is None)
        self.assertFalse(done(ev)[-1]["ok"])
        self.assertEqual(fc.spindle_dir, 0)

    def test_abort_while_spinning_switches_spindle_off(self):
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.mpos = [302.0, 199.0, -30.0, 0.0]
        fc.contacts = round_hole(300.4, 200.7, 25.0, 6.0)
        r = HoleCenter(s, 25.0, 6.0, reverse_rpm=6000)
        m.run_routine(r)
        run(m, clock, lambda: fc.spindle_dir == -1)
        m.abort()
        self.assertEqual(fc.spindle_dir, 0)
        self.assertEqual(fc.opcodes()[-2:], [0x73, 0x0B])

    def test_spindle_that_never_reaches_speed_fails(self):
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.mpos = [302.0, 199.0, -30.0, 0.0]
        fc.contacts = round_hole(300.4, 200.7, 25.0, 6.0)
        orig = fc._handle

        def no_spin(op, payload):                           # manual router: ignores 0x72
            orig(op, payload)
            fc.spindle_rpm = 0
        fc._handle = no_spin
        m.run_routine(HoleCenter(s, 25.0, 6.0, reverse_rpm=6000))
        run(m, clock, lambda: m.routine is None)
        self.assertFalse(done(ev)[-1]["ok"])
        self.assertIn("reverse", done(ev)[-1]["message"])
        self.assertEqual(fc.sent(0x20) + fc.sent(0x25), [])  # never moved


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


def round_rod(cx, cy, top, dia, td):
    """fake contacts for a standing rod: its top under the bit, its sides below the top."""
    import math
    r = (dia + td) / 2              # how close the bit center gets to the rod center

    def side(ax, d):
        def f(start):
            other = start[1 - ax] - (cy, cx)[ax]
            if abs(other) >= r or start[2] >= top:
                return start[ax] + d * 1e6               # passes beside / over it
            return (cx, cy)[ax] - d * math.sqrt(r * r - other * other)
        return f

    def down(start):
        return top if math.hypot(start[0] - cx, start[1] - cy) < r else -1e6
    return {(0, +1): side(0, +1), (0, -1): side(0, -1), (1, +1): side(1, +1),
            (1, -1): side(1, -1), (2, -1): down}


class RodTests(unittest.TestCase):
    CX, CY, TOP = 300.4, 200.7, -60.0

    def rig(self, start=(0, 0), dia=25.0, td=6.0, rod=None, at=None, **over):
        m, fc, clock, ev, s = rig(**over)
        fc.homed = [True] * 4
        cx, cy = at or (self.CX, self.CY)
        fc.contacts = round_rod(cx, cy, self.TOP, dia if rod is None else rod, td)
        fc.mpos = [cx + start[0], cy + start[1], self.TOP + 12.0, 0.0]
        self.path = [list(fc.mpos)]
        orig = fc._move

        def move(target):
            orig(target)
            self.path.append(list(fc.mpos))
        fc._move = move
        r = RodCenter(s, dia, td)
        m.run_routine(r)
        run(m, clock, lambda: m.routine is None)
        return r, fc, ev

    def test_finds_center_from_off_center_start(self):
        for start in ((0, 0), (4, -5), (-6.5, 3), (0, 9)):
            r, fc, ev = self.rig(start)
            self.assertTrue(done(ev)[-1]["ok"], (start, done(ev)))
            self.assertAlmostEqual(fc.offset[0], self.CX, 2, start)
            self.assertAlmostEqual(fc.offset[1], self.CY, 2, start)
            self.assertAlmostEqual(r.diameters["X"], 25.0, 2, start)
            self.assertAlmostEqual(r.diameters["Y"], 25.0, 2, start)
            self.assertAlmostEqual(fc.mpos[0], self.CX, 2)          # ends over the center
            self.assertAlmostEqual(fc.mpos[1], self.CY, 2)
            self.assertAlmostEqual(fc.mpos[2], self.TOP + 10.0)      # probe.safe_z above the top
            self.assertEqual([p[0] for p in fc.sent(0x13)], [0, 1])  # X and Y zero only, not Z
            self.assertIn("X 25.000 mm", r.summary())

    def test_never_moves_through_the_rod(self):
        import math
        for start in ((0, 0), (4, -5)):
            self.rig(start)
            for a, b in zip(self.path, self.path[1:]):
                for k in range(21):
                    p = [u + (w - u) * k / 20 for u, w in zip(a, b)]
                    if p[2] < self.TOP - 1e-6:
                        self.assertGreaterEqual(math.hypot(p[0] - self.CX, p[1] - self.CY),
                                                15.5 - 1e-3, (a, b))
                if abs(a[0] - b[0]) + abs(a[1] - b[1]) > 1e-3:   # sideways and down never together
                    self.assertAlmostEqual(a[2], b[2], 3)

    def test_stops_going_down_when_the_rod_is_bigger_than_entered(self):
        r, fc, ev = self.rig(dia=25.0, rod=60.0)
        self.assertFalse(done(ev)[-1]["ok"])
        self.assertIn("going down", done(ev)[-1]["message"])
        self.assertAlmostEqual(fc.mpos[2], self.TOP)                 # stopped on the rod
        self.assertEqual(fc.sent(0x13), [])

    def test_top_not_found(self):
        r, fc, ev = self.rig(start=(40, 0))
        self.assertFalse(done(ev)[-1]["ok"])
        self.assertIn("top of the rod wasn't found", done(ev)[-1]["message"])
        self.assertGreaterEqual(fc.mpos[2], self.TOP + 12.0 - 25.0 - 1e-6)

    def test_refuses_when_there_is_no_room_to_go_around(self):
        r, fc, ev = self.rig(at=(15.0, 200.0))
        self.assertIn("too close to the end of X travel", done(ev)[-1]["message"])
        self.assertEqual(len(self.path), 1)                          # nothing moved

    def test_needs_diameters(self):
        for args in ((0, 6.0), (25.0, 0)):
            with self.assertRaises(ValueError):
                RodCenter(Settings(SETTINGS), *args)


class FitCircleTests(unittest.TestCase):
    @staticmethod
    def on(cx, cy, r, *degs):
        import math
        return [(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))
                for a in degs]

    def test_exact(self):
        for degs in ((0, 90, 180, 270), (10, 130, 250), (0, 40, 95, 200, 310)):
            x, y, r, worst = fit_circle(self.on(812.3, 41.7, 9.5, *degs))
            self.assertAlmostEqual(x, 812.3, 6)
            self.assertAlmostEqual(y, 41.7, 6)
            self.assertAlmostEqual(r, 9.5, 6)
            self.assertLess(worst, 1e-6)

    def test_small_errors_average_out_and_show(self):
        pts = self.on(100.0, 50.0, 20.0, 0, 90, 180, 270)
        pts[0] = (pts[0][0] + 0.1, pts[0][1])
        x, y, r, worst = fit_circle(pts)
        self.assertLess(abs(x - 100.0), 0.06)
        self.assertLess(abs(y - 50.0), 0.01)
        self.assertGreater(worst, 0.01)

    def test_refuses_what_gives_no_center(self):
        for pts in ([(0, 0), (1, 0)], [(0, 0), (1, 0), (2, 0), (3, 0)], [(5, 5)] * 4,
                    self.on(0, 0, 10, 0, 20, 40, 60)):
            with self.assertRaises(ValueError):
                fit_circle(pts)

    def test_set_center_moves_nothing(self):
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.mpos = [310.0, 200.0, -30.0, 0.0]
        m.run_routine(SetCenter(s, (300.4, 200.7), "ok"))
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        self.assertAlmostEqual(fc.offset[0], 300.4, 2)
        self.assertAlmostEqual(fc.offset[1], 200.7, 2)
        self.assertEqual(fc.sent(0x25) + fc.sent(0x20), [])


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

    def test_toolchange_already_at_changer_no_warning(self):
        self.fc.contacts = {(2, -1): -90.0}
        self.fc.mpos = [300.0, 10.0, -20.0, 0.0]
        tc = ManualToolChange(self.s, next_tool=3, current_tool=1, spindle_reference=-70.0)
        self.m.run_routine(tc)
        seen = []
        run(self.m, self.clock, lambda: seen.append(tc.waiting) or tc.waiting == "change")
        self.assertNotIn("clear", seen)
        self.assertEqual(self.fc.mpos[:3], [300.0, 10.0, -20.0])     # never raised
        tc.confirm()
        run(self.m, self.clock, lambda: self.m.routine is None)
        self.assertTrue(done(self.ev)[-1]["ok"], done(self.ev))
        self.assertAlmostEqual(tc.new_tool_offset, -160.0, 3)         # probed after the confirm

    def test_toolchange_warn_move_false_skips_clear(self):
        self.fc.mpos = [50.0, 60.0, -30.0, 0.0]
        tc = ManualToolChange(self.s, next_tool=3, current_tool=1, spindle_reference=-70.0,
                              warn_move=False)
        self.m.run_routine(tc)
        seen = []
        run(self.m, self.clock, lambda: seen.append(tc.waiting) or tc.waiting == "change")
        self.assertNotIn("clear", seen)


class StockAngleTests(unittest.TestCase):
    """Stock rotation: two EdgeTouch runs on one edge (comm/routines/angle.py)."""

    def test_edge_angle_math(self):
        from comm.routines.angle import edge_angle
        # front edge, right end 300 mm along and 2.157 mm further back: about 0.412 deg CCW
        deg, d = edge_angle("front", (100.0, 50.0), (400.0, 52.157))
        self.assertAlmostEqual(deg, 0.412, 3)
        self.assertAlmostEqual(d, 300.008, 3)
        self.assertAlmostEqual(edge_angle("back", (400.0, 52.157), (100.0, 50.0))[0], 0.412, 3)
        # left edge, top end 2 mm further left: CCW
        self.assertAlmostEqual(edge_angle("left", (100.0, 50.0), (98.0, 250.0))[0],
                               0.573, 3)
        self.assertAlmostEqual(edge_angle("right", (98.0, 250.0), (100.0, 50.0))[0], 0.573, 3)
        with self.assertRaises(ValueError):
            edge_angle("front", (100.0, 50.0), (100.5, 50.0))

    def test_two_touches_on_every_edge_set_no_offset(self):
        """The stock's edge runs at 0.5 deg; each touch finds it where the fake's contact is,
        and the angle between the two touches is the edge's. No work offset is ever set."""
        import math
        from comm.routines.angle import EDGES, EdgeTouch, edge_angle, EDGE_PLAN
        t = math.tan(math.radians(0.5))
        for source in ("block", "workpiece"):
            for edge in EDGES:
                m, fc, clock, ev, s = rig(probe_dimensions=[54.0, 50.0, 15.0])
                fc.homed = [True] * 4
                mode, corner = EDGE_PLAN[edge]
                p = plan(source, corner, [54.0, 50.0, 15.0])
                touches = []
                for along in (100.0, 400.0):
                    if mode == "Y":       # edge along X: face Y grows with X
                        face = 150.0 + along * t
                        fc.contacts = {(1, p["dy"]): face}
                        fc.mpos = [along, face - p["dy"] * 12, -46.0, 0.0]
                    else:                 # edge along Y: face X shrinks as Y grows (CCW)
                        face = 200.0 - along * t
                        fc.contacts = {(0, p["dx"]): face}
                        fc.mpos = [face - p["dx"] * 12, along, -46.0, 0.0]
                    r = EdgeTouch(s, edge, source, 6.0)
                    run(m, clock, lambda: m.status["state"] == P.MachState.IDLE)
                    m.run_routine(r)
                    run(m, clock, lambda: m.routine is None)
                    self.assertTrue(done(ev)[-1]["ok"], (source, edge, done(ev)))
                    touches.append(r.touch)
                deg, dist = edge_angle(edge, touches[0], touches[1])
                self.assertAlmostEqual(deg, 0.5, 3, (source, edge, touches))
                self.assertAlmostEqual(dist, 300.0 / math.cos(math.radians(0.5)), 1)
                self.assertEqual(fc.sent(0x13), [], (source, edge))

    def test_above_the_top_lowers_first_without_probing_z(self):
        """Z set and the bit above the workpiece: a plain move down to probe.workpiece_depth
        below the top (no G38 in Z), then the Y search from there."""
        from comm.routines.angle import EdgeTouch
        from comm.routines.probing import z_zero_of
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.offset = [0.0, 0.0, -60.0, 0.0]
        m.work_offset = tuple(fc.offset)          # as the next offsets poll reports it
        zero = z_zero_of(m)
        self.assertIsNotNone(zero)
        fc.contacts = {(1, +1): 150.0, (2, -1): zero}   # a Z probe would stop on the top
        fc.mpos = [200.0, 140.0, zero + 20.0, 0.0]
        r = EdgeTouch(s, "front", "workpiece", 6.0)
        run(m, clock, lambda: m.status["state"] == P.MachState.IDLE)
        m.run_routine(r)
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        self.assertAlmostEqual(r.touch[1], 150.0, 3)
        self.assertAlmostEqual(r.touch[2], zero - 8.0, 3)   # past the top: Z wasn't probed

    def test_below_the_top_or_z_unset_does_not_lower(self):
        from comm.routines.angle import EdgeTouch
        m, fc, clock, ev, s = rig()
        fc.homed = [True] * 4
        fc.contacts = {(1, +1): 150.0}
        fc.mpos = [200.0, 140.0, -20.0, 0.0]          # Z offset 0: Z not set
        r = EdgeTouch(s, "front", "workpiece", 6.0)
        run(m, clock, lambda: m.status["state"] == P.MachState.IDLE)
        m.run_routine(r)
        run(m, clock, lambda: m.routine is None)
        self.assertTrue(done(ev)[-1]["ok"], done(ev))
        self.assertAlmostEqual(r.touch[2], -20.0, 3)


if __name__ == "__main__":
    unittest.main()
