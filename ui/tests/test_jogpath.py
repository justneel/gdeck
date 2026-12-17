#!/usr/bin/env python3
"""Go to start back along the jog path (ui/jogpath.py): python3 ui/tests/test_jogpath.py

Against comm.controllers.rts.fake.FakeController only; nothing here is a test of the real machine.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))
sys.path.insert(0, HERE)

from test_screens import JOB, Rig                         # noqa: E402
from ui.jogpath import JogPath, simplify                  # noqa: E402


class Routine:
    def __init__(self, name):
        self.NAME = name


def at(rig, x, y, z, sample=True):
    """Put the bit at machine x, y, z (as a jog would) and let the path see it."""
    rig.fake.mpos[:3] = [x, y, z]
    rig.run(3)
    if sample:
        rig.run_panel.jog_path.sample(rig.machine)


class SimplifyTests(unittest.TestCase):
    def test_keeps_corners_drops_points_along_a_line(self):
        pts = [[0, 0, 0], [1, 0, 0], [2, 0.1, 0], [3, 0, 0], [3, 1, 0], [3, 2, 0], [3, 3, 5]]
        self.assertEqual(simplify(pts), [[0, 0, 0], [3, 0, 0], [3, 2, 0], [3, 3, 5]])

    def test_legs_lift_first_lower_last(self):
        steps = JogPath.legs([0, 0, -10], [(0, 0, 0), (50, 0, -5), (50, 50, -5), (60, 50, 2)])
        self.assertEqual(steps, [("z", 0), ("xy", 50, 0), ("z", -5), ("xy", 50, 50),
                                 ("z", 2), ("xy", 60, 50)])


class JogPathTests(unittest.TestCase):
    def test_tool_change_between_files_goes_back_around_the_clamp(self):
        # Owner, 2026-12-16: after a job, jog clear of the clamps, change the tool, load the next
        # file; Go to start goes back the way the bit came out, then to the start.
        rig = Rig(origin_prompt=True)
        jp = rig.run_panel.jog_path
        at(rig, 40, 20, -45, sample=False)
        jp.job_ended(rig.machine)                     # where the job left the bit
        at(rig, 40, 20, -20)                          # up
        at(rig, 22, 20, -20)                          # left, past the clamp
        at(rig, 5, 20, -20)
        at(rig, 5, 90, -20)                           # towards the front
        jp.paused = False
        at(rig, 90, 90, -30, sample=False)            # the tool change's own moves aren't jogs
        rig.machine.routine = Routine("toolchange")
        jp.sample(rig.machine)
        rig.machine.routine = None
        rig.fake.tool_offset = 2.0                    # the new bit is longer
        rig.machine.refresh_tool_offset()
        rig.run(5)
        self.assertEqual(rig.machine.tool_offset, 2.0)
        rig.run_panel.load(rig.write("next.nc", JOB))  # first cut starts at X0 Y0 Z5
        self.assertEqual(rig.run_panel.path_label(), "Go to start via jog path")
        self.assertIn("back along the way you jogged away",
                      rig.run_panel.go_to_start_text())
        self.assertIsNone(rig.run_panel.go_to_start())
        rig.until(lambda: not rig.run_panel.going_to_start())
        rig.until(lambda: not rig.machine.busy)
        self.assertEqual(rig.fake.executed, [
            ">G90G53G0Z0",                            # up first, as the tool change came here
            ">G90G53G0X5Y90", ">G90G53G0Z-18",        # 2 mm higher: same tip height
            ">G90G53G0X5Y20", ">G90G53G0X40Y20",      # around the clamp
            ">G90G53G0Z-43",                          # where the job ended (tip work Z 5)
            ">G90G0Z5", ">G90G0X0Y0"])                # then to the start as before
        self.assertFalse(jp.usable())                 # used up
        self.assertEqual(rig.run_panel.path_label(), "Go to start")

    def test_tool_change_before_the_first_job_after_probing(self):
        # Owner, 2026-12-16: probe with one bit, jog away, change to the cutting bit, then start.
        rig = Rig()
        jp = rig.run_panel.jog_path
        at(rig, 30, 30, -40, sample=False)
        jp.on_event(rig.machine, "routine_done", {"name": "probing", "ok": True})
        at(rig, 30, 30, -10)
        at(rig, 30, 95, -10)
        self.assertEqual(len(jp.return_moves(rig.machine, 0.0)), 2)
        at(rig, 30, 95, -10)
        self.assertEqual(jp.return_moves(rig.machine, 0.0), [(30, 30, -10), (30, 30, -40)])

    def test_zero_button_starts_a_new_path(self):
        rig = Rig()
        jp = rig.run_panel.jog_path
        rig.panel.jog_path = jp                       # shared, as in the app
        at(rig, 30, 30, -40, sample=False)
        self.assertIsNone(rig.panel.zero("XY"))
        rig.until(lambda: not rig.machine.busy)
        at(rig, 30, 30, -10)
        self.assertEqual(jp.return_moves(rig.machine, 0.0), [(30, 30, -40)])

    def test_dropped_by_homing_and_a_job_start(self):
        rig = Rig()
        jp = rig.run_panel.jog_path
        jp.job_ended(rig.machine)
        at(rig, 50, 50, -10)
        self.assertTrue(jp.usable())
        jp.on_event(rig.machine, "routine_done", {"name": "homing", "ok": True})
        self.assertFalse(jp.usable())
        jp.job_ended(rig.machine)
        at(rig, 50, 60, -10)
        jp.on_event(rig.machine, "program_start", {})
        self.assertFalse(jp.usable())
        jp.job_ended(rig.machine)
        rig.machine.homed = (False, False, False, False)   # e.g. after an E-stop
        jp.sample(rig.machine)
        self.assertFalse(jp.usable())

    def test_no_jog_no_path_and_turned_off(self):
        rig = Rig()
        jp = rig.run_panel.jog_path
        at(rig, 10, 10, -45, sample=False)
        jp.job_ended(rig.machine)
        rig.run_panel.load(rig.write("next.nc", JOB))
        self.assertEqual(rig.run_panel.path_label(), "Go to start")   # still where the job ended
        at(rig, 60, 60, -10)
        self.assertEqual(rig.run_panel.path_label(), "Go to start via jog path")
        rig.store.set("jog_path_return", False)
        self.assertEqual(rig.run_panel.path_label(), "Go to start")
        self.assertIsNone(rig.run_panel.go_to_start())
        rig.until(lambda: not rig.run_panel.going_to_start())
        self.assertEqual(rig.fake.executed, [">G90G0X0Y0", ">G90G0Z5"])

    def test_stopped_part_way_keeps_the_path(self):
        rig = Rig()
        jp = rig.run_panel.jog_path
        at(rig, 40, 20, -45, sample=False)
        jp.job_ended(rig.machine)
        at(rig, 40, 20, -10)
        at(rig, 90, 20, -10)
        rig.run_panel.load(rig.write("next.nc", JOB))
        self.assertIsNone(rig.run_panel.go_to_start())
        rig.run(1)
        rig.run_panel.stop_go_to_start()
        rig.until(lambda: not rig.machine.busy)
        self.assertTrue(jp.usable())
        self.assertFalse(jp.paused)


if __name__ == "__main__":
    unittest.main()
