#!/usr/bin/env python3
"""Headless tests for the Run, Files, Probe and Tools logic and the web upload page:
python3 ui/tests/test_screens.py

Everything runs against comm.controllers.rts.fake.FakeController; nothing here is a test of the real machine.
"""
import json
import math
import os
import struct
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from comm import params as PARAMS                         # noqa: E402
from comm.controllers.rts import protocol as P                        # noqa: E402
from comm.controllers.rts.fake import FakeController                  # noqa: E402
from comm.controllers.rts.machine import Machine                      # noqa: E402
from ui.files import logic as F                          # noqa: E402
from ui.machine.logic import MachinePanel                # noqa: E402
from ui.macros import Macros                             # noqa: E402
from ui.probe.logic import ProbePanel                    # noqa: E402
from ui.run.logic import RunPanel                        # noqa: E402
from ui.settings.store import Store                      # noqa: E402
from ui.tools.logic import ToolsPanel, startup_outputs   # noqa: E402
from ui.web.server import Bridge, UploadServer           # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Rig:
    def __init__(self, homed=True, **store):
        self.tmp = tempfile.mkdtemp(prefix="gdeck-screens-")
        self.jobs = os.path.join(self.tmp, "gcode")
        os.makedirs(self.jobs)
        self.fake = FakeController()
        # work zero inside the default travel (X/Y 0..100, Z -100..0) so JOB fits
        self.fake.offset = [10.0, 10.0, -50.0, 0.0]
        self.clock = Clock()
        self.events = []
        self.machine = Machine(self.fake, clock=self.clock, on_event=self._event)
        self.store = Store(os.path.join(self.tmp, "cfg"))
        for k, v in store.items():
            self.store.set(k, v)
        self.trash = F.Trash(os.path.join(self.tmp, "trash"), clock=lambda: 1000.0 + self.clock.t)
        self.panel = MachinePanel(lambda: self.machine, self.store)
        self.run_panel = RunPanel(lambda: self.machine, self.store, self.trash, clock=self.clock)
        self.tools = ToolsPanel(lambda: self.machine, self.store)
        self.probe = ProbePanel(lambda: self.machine, self.store, self.tools)
        self.machine.start()
        if homed:
            self.fake.homed = [True] * 4
        self.run(10)

    def _event(self, kind, **info):
        self.events.append((kind, info))
        for p in (self.run_panel, self.tools, self.probe):
            p.on_event(kind, **info)

    def run(self, steps=10, dt=0.05):
        for _ in range(steps):
            self.clock.t += dt
            self.machine.poll()

    def until(self, cond, limit=4000):
        for _ in range(limit):
            if cond():
                return
            self.run(1, 0.02)
        raise AssertionError("condition not reached")

    def write(self, name, lines):
        p = os.path.join(self.jobs, name)
        with open(p, "w") as f:
            f.write("\n".join(lines) + "\n")
        return p


JOB = ["G21 G90", "G0 Z5", "G0 X0 Y0", "G1 Z-1 F300", "G1 X50 F1000", "G1 Y30", "G0 Z5", "M30"]


class BedHoleTests(unittest.TestCase):
    """Bed holes on the Run screen (ui/bedholes.py, owner 2026-12-17). Work zero = machine X10 Y10."""

    def rig(self, **kw):
        rig = Rig(**kw)
        with open(os.path.join(rig.store.dir, "holes.json"), "w") as f:
            json.dump({"defaults": {"hole_d": 6, "head_d": 13, "head_h": 3},
                       "grids": [{"origin": [40, 10], "pitch": 50, "cols": 2, "rows": 2}]}, f)
        return rig

    def test_marked_screw_in_the_path_warns(self):
        rig = self.rig()
        rp, bh = rig.run_panel, rig.run_panel.bedholes
        rp.tooling.save_tool(1, 6.0)
        rig.store.set("current_tool", 1)
        self.assertEqual(len(bh.map()), 4)
        rp.load(rig.write("job.nc", JOB))
        self.assertIsNone(rp.screw_problem())                    # no screws marked
        bh.set_screw(bh.map().by_id["90,60"], True)               # off the job
        self.assertIsNone(rp.screw_problem())
        bh.set_screw(bh.map().by_id["40,10"], True)               # on the X cut (work Y0)
        text = rp.screw_problem()
        self.assertIn("Line 5", text)
        self.assertIn("hits the screw at machine X40.0 Y10.0", text)
        self.assertIn(text, "\n\n".join(rp.start_warnings()))
        self.assertTrue(rp.can_start()[0])                        # a warning, not a refusal
        rig.fake.offset[1] = -20.0                                # work Y0 at machine Y-20: clear
        rig.run(10)
        self.assertIsNone(rp.screw_problem())

    def test_bit_size_from_the_tool_list(self):
        rig = self.rig()
        rp, bh = rig.run_panel, rig.run_panel.bedholes
        rp.tooling.save_tool(1, 6.0)
        rp.tooling.save_tool(2, 30.0)
        rig.store.set("current_tool", 1)
        bh.set_screw(bh.map().by_id["40,10"], True)
        # passes 15 mm from the hole: clear with 6 mm (6.5 + 3 + 2 = 11.5), not with 30 mm
        near = ["G21 G90", "G0 Z5", "G0 X0 Y15", "G1 Z-1 F300", "G1 X50 F1000", "G0 Z5", "M30"]
        rp.load(rig.write("a.nc", near))
        self.assertIsNone(rp.screw_problem())
        rp.load(rig.write("b.nc", ["T2 M6"] + near))
        self.assertIn("Line 6 (T2, ⌀30 mm)", rp.screw_problem())
        rp.load(rig.write("c.nc", ["T5 M6"] + near))              # not in the list: no clash
        self.assertIn("Bit size not known for T5", rp.screw_problem())   # found, but said
        rp.load(rig.write("d.nc", ["T5 M6"] + near[:-2] + ["G1 Y0", "G1 X0", "M30"]))
        self.assertIn("hits the screw", rp.screw_problem())
        self.assertIn("Bit size not known for T5", rp.screw_problem())

    def test_drill_bore_card_in_inches_and_mm(self):
        # Owner, 2026-12-17: feeds and speeds in inches or mm, with a switch
        rig = self.rig()
        bh = rig.run_panel.bedholes
        hole = bh.map().by_id["40,10"]
        form = bh.job_form(hole, 6.35, imperial=False)
        self.assertEqual(form.units, "mm")
        self.assertEqual(form.text("feed"), "500 mm/min")
        self.assertEqual(form.text("bit_d"), "6.35 mm")
        self.assertEqual(form.text("depth"), "Tap to set")
        self.assertEqual(form.problem(), "Set the depth below Z0.")
        form.set_units("in")
        self.assertEqual(rig.store.get("bedholes_job_units"), "in")
        self.assertEqual(form.text("feed"), "19.69 in/min")
        self.assertEqual(form.text("bit_d"), "0.25 in")
        self.assertEqual(form.text("rpm"), "18000 rpm")
        self.assertIsNone(form.set("feed", 40))                    # 40 in/min, saved in mm
        self.assertAlmostEqual(PARAMS.value("bedholes.feed", rig.store), 1016.0)
        self.assertIsNone(form.set("depth", 0.5))
        self.assertAlmostEqual(form.mm("depth"), 12.7)
        self.assertIsNone(form.set("rpm", 16000))
        self.assertEqual(PARAMS.value("bedholes.rpm", rig.store), 16000)
        self.assertIn("to 393.7008 in/min", form.set("feed", 1000))   # 25400 mm/min: past the top
        self.assertAlmostEqual(PARAMS.value("bedholes.feed", rig.store), 1016.0)   # unchanged
        self.assertIsNone(form.kind())                              # 1/4" bit, 6 mm hole
        self.assertEqual(form.problem(), "The bit is wider than the hole.")
        form.set("hole_d", 0.25)
        self.assertEqual(form.kind(), "drill")
        form.set("hole_d", 0.5)
        self.assertEqual(form.kind(), "bore")
        self.assertIsNone(form.problem())
        # the next card starts in inches, the last choice
        self.assertEqual(bh.job_form(hole, None, imperial=False).units, "in")

    def test_hole_job_is_written_and_loaded(self):
        rig = self.rig()
        os.environ["GDECK_JOB_DIR"] = rig.jobs
        try:
            rp = rig.run_panel
            hole = rp.bedholes.map().by_id["40,10"]
            path, kind, why = rp.hole_job(hole, 10.0, 4.0, 6.0)
        finally:
            del os.environ["GDECK_JOB_DIR"]
        self.assertIsNone(why)
        self.assertEqual(kind, "bore")
        self.assertEqual(os.path.dirname(path), rig.jobs)
        self.assertEqual(rp.file.path, path)
        self.assertEqual(rp.file.errors, [])
        tp = rp.file.toolpath
        # centred on machine X40 Y10 = work X30 Y0, bit centre on radius 2
        self.assertAlmostEqual(tp.hi[0], 32.0, places=2)
        self.assertAlmostEqual(tp.lo[2], -4.0, places=3)
        self.assertTrue(rp.can_start()[0])
        self.assertEqual(rp.hole_job(hole, 4.0, 4.0, 6.0)[2],
                         "The bit (⌀6 mm) is wider than the hole (⌀4 mm).")


class FilesTests(unittest.TestCase):
    def test_list_sorts_and_filters(self):
        d = tempfile.mkdtemp()
        for name in ("b.nc", "a.gcode", ".hidden.nc", "readme.pdf"):
            open(os.path.join(d, name), "w").close()
        os.mkdir(os.path.join(d, "sub"))
        self.assertEqual([e.name for e in F.list_dir(d)], ["sub", "a.gcode", "b.nc"])

    def test_trash_restore_and_auto_empty(self):
        d = tempfile.mkdtemp()
        now = [1000.0]
        t = F.Trash(os.path.join(d, "trash"), clock=lambda: now[0])
        p = os.path.join(d, "job.nc")
        with open(p, "w") as f:
            f.write("G0X1\n")
        item = t.put(p)
        self.assertFalse(os.path.exists(p))
        self.assertEqual([i["name"] for i in t.items()], ["job.nc"])
        self.assertEqual(t.restore(item["id"]), p)
        self.assertTrue(os.path.exists(p))
        t.put(p)
        now[0] += 6 * F.DAY
        self.assertEqual(t.auto_empty(7), 0)
        now[0] += 2 * F.DAY
        self.assertEqual(t.auto_empty(7), 1)
        self.assertEqual(t.items(), [])
        self.assertEqual(t.auto_empty(0), 0)

    def test_upload_names_are_safe(self):
        d = tempfile.mkdtemp()
        p = F.save_upload("../../etc/evil.nc", b"G0X1\n", d)
        self.assertEqual(os.path.dirname(p), d)
        with self.assertRaises(ValueError):
            F.save_upload("photo.jpg", b"x", d)


class RunTests(unittest.TestCase):
    def test_debug_spindle_off_warns_and_strips(self):
        rig = Rig(debug_no_spindle=True)
        rig.run_panel.load(rig.write("s.nc", ["G21", "M3 S10000", "G1 X5 F500", "M5", "M30"]))
        self.assertTrue(any("DEBUG" in w for w in rig.run_panel.start_warnings()))
        self.assertIsNone(rig.run_panel.start())
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertNotIn("M3S10000", rig.fake.executed)
        self.assertIn("S10000", rig.fake.executed)

    def test_load_checks_every_line(self):
        rig = Rig()
        p = rig.write("bad.nc", ["G0 X1", "G38.2 Z-10", "G1 X2 F100"])
        self.assertIsNone(rig.run_panel.load(p))
        self.assertEqual(len(rig.run_panel.file.errors), 1)
        ok, why = rig.run_panel.can_start()
        self.assertFalse(ok)
        self.assertIn("can't run", why)

    def test_job_outside_travel_cannot_start(self):
        # Owner, 2026-11-24: the preview showed a job leaving the machine from the current work
        # zero; Start must refuse it, not just draw it.
        rig = Rig()
        rig.run_panel.load(rig.write("job.nc", JOB))
        self.assertTrue(rig.run_panel.can_start()[0])
        rig.run_panel.load(rig.write("wide.nc", JOB[:-1] + ["G0 X95", "M30"]))   # X reaches 90
        ok, why = rig.run_panel.can_start()
        self.assertFalse(ok)
        self.assertIn("outside the machine's travel", why)
        self.assertIn("X goes 0.0 to 95.0 mm", why)
        self.assertIn("5.0 mm past the + end", why)
        self.assertNotIn("Z goes", why)
        self.assertIsNotNone(rig.run_panel.start())
        self.assertEqual(rig.fake.executed, [])
        rig.fake.offset[2] = -98.0                     # Z0 2 mm above the bottom: Z-1 still fits,
        rig.fake.offset[0] = 0.0                       # X moved over so X95 fits
        rig.run(10)
        self.assertTrue(rig.run_panel.can_start()[0])
        rig.fake.offset[2] = -99.5                     # now Z-1 is past the bottom
        rig.run(10)
        ok, why = rig.run_panel.can_start()
        self.assertFalse(ok)
        self.assertIn("past the bottom end", why)

    def test_travel_problem_shows_on_load_and_follows_the_work_zero(self):
        # Owner, 2026-11-24: the error must show when the file loads (before Start, even before
        # homing) and change as soon as the work zero moves.
        rig = Rig(homed=False)
        self.assertIsNone(rig.run_panel.travel_problem())               # no file
        rig.run_panel.load(rig.write("wide.nc", JOB[:-1] + ["G0 X95", "M30"]))
        self.assertIn("X goes 0.0 to 95.0 mm", rig.run_panel.travel_problem())
        self.assertEqual(rig.run_panel.can_start()[1], "Home the machine first.")
        rig.fake.offset[0] = 0.0                                         # re-zero X further left
        rig.run(10)
        self.assertIsNone(rig.run_panel.travel_problem())
        rig.fake.offset[0] = 20.0
        rig.run(10)
        self.assertIn("15.0 mm past the + end", rig.run_panel.travel_problem())

    def test_go_to_start_moves_to_the_first_cut_then_hides(self):
        # Owner, 2026-12-14: before a job, a button sends the bit to where cutting starts.
        rig = Rig()
        rig.run_panel.load(rig.write("job.nc", ["G21 G90", "G0 Z5", "G0 X20 Y30", "G1 Z-1 F300",
                                                "G1 X50 F1000", "G0 Z5", "M30"]))
        self.assertEqual(rig.run_panel.start_point(), (20.0, 30.0, 5.0))
        rig.fake.mpos[2] = rig.fake.offset[2] - 10.0          # bit 10 mm below Z0: lift first
        rig.run(5)
        self.assertTrue(rig.run_panel.can_go_to_start()[0])
        self.assertIsNone(rig.run_panel.go_to_start())
        self.assertTrue(rig.run_panel.going_to_start())
        self.assertFalse(rig.run_panel.can_start()[0])      # no Start while it moves
        rig.until(lambda: not rig.run_panel.going_to_start())
        rig.until(lambda: not rig.machine.busy)
        self.assertEqual(rig.fake.executed[-2:], [">G90G0Z5", ">G90G0X20Y30"])
        self.assertEqual([round(rig.fake.mpos[i] - rig.fake.offset[i], 3) for i in range(3)],
                         [20.0, 30.0, 5.0])
        self.assertIsNone(rig.run_panel.last_result)
        self.assertTrue(rig.run_panel.can_start()[0])

    def test_go_to_start_lowers_z_last_and_stop_is_not_a_job_abort(self):
        rig = Rig(origin_prompt=True)
        rig.run_panel.load(rig.write("job.nc", JOB))          # first cut starts at X0 Y0 Z5
        rig.fake.mpos[2] = rig.fake.offset[2] + 20.0
        rig.run(5)
        self.assertIn("X 0.0 Y 0.0 Z 5.0 mm", rig.run_panel.go_to_start_text())
        self.assertIsNone(rig.run_panel.go_to_start())
        rig.run(1)
        rig.run_panel.stop_go_to_start()
        rig.until(lambda: not rig.machine.busy)
        self.assertFalse(rig.run_panel.going_to_start())
        self.assertIsNone(rig.run_panel.last_result)       # not shown as an aborted job
        self.assertEqual(rig.fake.executed, [">G90G0X0Y0"])

    def test_go_to_start_needs_a_known_start(self):
        rig = Rig()
        rig.run_panel.load(rig.write("j.nc", ["G21 G90", "G0 X5 Y5", "G1 Z-1 F300", "M30"]))
        ok, why = rig.run_panel.can_go_to_start()
        self.assertFalse(ok)
        self.assertIn("wherever the bit is", why)
        self.assertIsNotNone(rig.run_panel.go_to_start())
        self.assertEqual(rig.fake.executed, [])

    def test_driver_alarm_during_a_job_holds_it(self):
        # Owner, 2026-12-14: an unplugged Y motor raised its driver alarm but the controller kept
        # running (state never MOTOR_ERROR). gDeck feed-holds the job and won't resume it while
        # the alarm is on.
        rig = Rig()
        rig.fake.lines_per_poll = 1
        rig.run_panel.load(rig.write("job.nc", JOB))
        self.assertIsNone(rig.run_panel.start())
        rig.until(lambda: rig.run_panel.running() and (rig.machine.current_line or 0) >= 3)
        rig.fake.motor_errors = 1 << 2                         # Y2, silently
        rig.until(lambda: rig.run_panel.paused())
        self.assertIn("alarm", rig.run_panel.resume())
        self.assertTrue(rig.run_panel.paused())
        rig.fake.motor_errors = 0
        rig.until(lambda: not rig.run_panel.motor_fault())
        self.assertIsNone(rig.run_panel.resume())
        rig.until(lambda: rig.run_panel.last_result == "complete")

    def test_run_to_completion_with_popup_and_progress(self):
        rig = Rig()
        rig.run_panel.load(rig.write("job.nc", JOB))
        self.assertIn("About", " ".join(rig.run_panel.info()))
        self.assertIsNone(rig.run_panel.start())
        rig.run(2)
        self.assertEqual(rig.panel.jog_locked(), "Jogging disabled while a program is running")
        rig.until(lambda: rig.run_panel.last_result == "complete")
        pr = rig.run_panel.current_prompt()
        self.assertEqual(pr.kind, "complete")
        line, total, frac, *_ = rig.run_panel.progress()
        self.assertEqual((line, total, frac), (8, 8, 1.0))
        self.assertTrue(os.path.exists(rig.run_panel.file.path))   # not deleted by default

    def test_start_resets_overrides_to_100(self):
        # Owner, 2026-12-03: every job starts at 100 % feed and spindle.
        rig = Rig()
        rig.run_panel.load(rig.write("job.nc", JOB))
        rig.run_panel.feed(1)
        rig.run_panel.spindle(-1)
        rig.run(10)
        self.assertEqual(tuple(rig.machine.overrides), (110, 90))
        self.assertIsNone(rig.run_panel.start())
        self.assertEqual(tuple(rig.machine.overrides), (100, 100))
        rig.run(10)
        self.assertEqual(rig.fake.overrides, [100, 100])

    def test_no_popup_when_turned_off_and_delete_after_run(self):
        rig = Rig(program_end_popup=False)
        path = rig.write("once.nc", JOB)
        rig.run_panel.load(path)
        rig.run_panel.set_delete_after_run(True)
        self.assertTrue(rig.store.get("delete_after_run"))          # remembered
        rig.run_panel.start()
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertIsNone(rig.run_panel.current_prompt())
        self.assertFalse(os.path.exists(path))
        self.assertEqual([i["name"] for i in rig.trash.items()], ["once.nc"])
        self.assertIsNone(rig.run_panel.file)

    def test_aborted_job_keeps_the_file(self):
        rig = Rig()
        path = rig.write("long.nc", ["G1 X%.1f F100" % (i * 0.2) for i in range(300)])
        rig.run_panel.load(path)
        rig.run_panel.set_delete_after_run(True)
        rig.run_panel.start()
        rig.run(3)
        rig.run_panel.abort()
        rig.run(3)
        self.assertEqual(rig.run_panel.last_result, "aborted")
        self.assertTrue(os.path.exists(path))

    def _abort_run(self, rig):
        sent = []
        real = rig.machine.mdi
        rig.machine.mdi = lambda line: (sent.append(line), real(line))[1]
        rig.run_panel.load(rig.write("long.nc", ["G1 X%.1f F100" % (i * 0.2) for i in range(300)]))
        rig.run_panel.start()
        rig.run(3)
        rig.run_panel.abort()
        for _ in range(60):
            rig.run(2)
            rig.run_panel.tick()
        return sent

    def test_abort_runs_the_after_abort_gcode_default_m9(self):
        rig = Rig()
        self.assertEqual(self._abort_run(rig), ["M9"])

    def test_abort_gcode_can_be_changed_or_cleared(self):
        rig = Rig()
        rig.store.set("job_gcode", {"abort": ["M9", "M65 P0"]})
        self.assertEqual(self._abort_run(rig), ["M9", "M65 P0"])
        rig = Rig()
        rig.store.set("job_gcode", {"abort": []})
        self.assertEqual(self._abort_run(rig), [])

    def test_hold_and_resume(self):
        rig = Rig()
        rig.run_panel.load(rig.write("long.nc", ["G1 X%.1f F100" % (i * 0.2) for i in range(300)]))
        rig.run_panel.start()
        rig.until(lambda: rig.fake.state == P.MachState.CYCLE)
        rig.run_panel.hold()
        rig.run(30)                       # streaming must not resume it by itself
        self.assertTrue(rig.run_panel.paused())
        rig.run_panel.resume()
        rig.run(3)
        self.assertFalse(rig.run_panel.paused())

    def test_m6_runs_the_tool_change_card(self):
        rig = Rig(toolchange_mode=1, toolset_enable=True, toolset_location=[10.0, 20.0, -50.0],
                  manual_toolchange_location=[300.0, 10.0, -20.0], current_tool=1)
        rig.fake.contacts = {(2, -1): -90.0}
        rig.run_panel.load(rig.write("tc.nc", ["G21", "G1 X10 F500", "T3 M6", "G1 X20", "M30"]))
        self.assertEqual(rig.run_panel.start_warnings(), [])      # manual + tool setter: fine
        rig.run_panel.start()
        rig.until(lambda: rig.run_panel.toolchange is not None and
                  rig.run_panel.toolchange.waiting == "clear")
        pr = rig.run_panel.current_prompt()
        self.assertEqual(pr.kind, "toolchange")
        self.assertEqual(pr.title, "Tool change: T3")
        self.assertEqual(pr.buttons[0][0], "tc_ok")
        rig.run_panel.press("tc_ok")
        rig.until(lambda: rig.run_panel.toolchange.waiting == "change")
        self.assertIn("Done: T3", rig.run_panel.current_prompt().buttons[0][1])
        rig.run_panel.press("tc_ok")
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertEqual(rig.store.get("current_tool"), 3)
        self.assertIn("F500", rig.fake.executed)          # feed re-sent after the change
        self.assertEqual(rig.fake.executed[2:4], ["T3", "M6"])

    def test_upload_loads_only_when_asked_and_idle(self):
        rig = Rig()
        a = rig.write("a.nc", JOB)
        self.assertEqual(rig.run_panel.upload(a, False), (False, "Saved a.nc."))
        self.assertIsNone(rig.run_panel.file)
        loaded, _ = rig.run_panel.upload(a, True)
        self.assertTrue(loaded)
        rig.run_panel.start()
        rig.run(2)
        b = rig.write("b.nc", JOB)
        loaded, msg = rig.run_panel.upload(b, True)
        self.assertFalse(loaded)
        self.assertIn("program is running", msg)
        self.assertEqual(rig.run_panel.file.name, "a.nc")

    def _ticks(self, rig, n):
        for _ in range(n):
            rig.run(1)
            rig.run_panel.tick()

    def test_new_version_of_loaded_file_asks_to_load(self):
        rig = Rig()
        rp = rig.run_panel
        a = rig.write("a.nc", JOB)
        rp.load(a)
        self._ticks(rig, 30)
        self.assertIsNone(rp.current_prompt())            # unchanged: no popup
        rig.write("a.nc", JOB + ["G0 X1"])                # new version arrives
        self._ticks(rig, 60)
        pr = rp.current_prompt()
        self.assertEqual(pr.kind, "reload")
        self.assertEqual([b[0] for b in pr.buttons], ["reload_yes", "reload_no"])
        rp.press("reload_no")                             # keep: not asked again for it
        self._ticks(rig, 60)
        self.assertIsNone(rp.current_prompt())
        self.assertEqual(len(rp.file.lines), len(JOB))
        rig.write("a.nc", JOB + ["G0 X2", "G0 X3"])       # another new version
        self._ticks(rig, 60)
        self.assertEqual(rp.current_prompt().kind, "reload")
        rp.press("reload_yes")
        self.assertEqual(len(rp.file.lines), len(JOB) + 2)
        self._ticks(rig, 60)
        self.assertIsNone(rp.current_prompt())

    def test_new_version_while_running_does_not_ask(self):
        rig = Rig()
        rp = rig.run_panel
        a = rig.write("a.nc", JOB)
        rp.load(a)
        rp.start()
        self._ticks(rig, 2)
        rig.write("a.nc", JOB + ["G0 X1"])
        self._ticks(rig, 60)
        self.assertNotEqual(getattr(rp.current_prompt(), "kind", None), "reload")

    def test_spindle_error_allows_start_with_warning(self):
        rig = Rig()
        rig.run_panel.load(rig.write("job.nc", JOB))
        rig.fake.state = P.MachState.SPINDLE_ERROR
        rig.run(2)
        self.assertTrue(rig.run_panel.can_start()[0])
        self.assertIn("spindle", rig.run_panel.start_warnings()[0].lower())

    def test_start_warns_when_z_is_below_zero(self):
        rig = Rig()
        rig.run_panel.load(rig.write("job.nc", JOB))
        rig.run(2)
        self.assertFalse(any("below Z zero" in w for w in rig.run_panel.start_warnings()))
        rig.fake.mpos[2] = rig.fake.offset[2] - 5.0
        rig.run(4)
        self.assertTrue(any("below Z zero" in w for w in rig.run_panel.start_warnings()))

    def test_hold_during_spindle_spinup_cancels_the_job(self):
        rig = Rig()
        rig.run_panel.load(rig.write("job.nc", JOB))
        rig.run(2)
        self.assertIsNone(rig.run_panel.start())
        rig.fake.state = P.MachState.SPINDLE_SPINWAIT
        rig.run(4)
        rig.run_panel.hold()
        rig.run(2)
        self.assertFalse(rig.run_panel.running())

    def test_rapidchange_jobs_are_refused(self):
        rig = Rig(toolchange_mode=2)
        rig.run_panel.load(rig.write("tc.nc", ["T2 M6", "G0 X1"]))
        self.assertIn("RapidChange", rig.run_panel.start())


class DeeperFinalPassTests(unittest.TestCase):
    CUT = ["%", "(PART)", "G90G17", "G21", "(2D CONTOUR1)", "(T1)", "S24000M3", "G54", "M8",
           "G0X1Y1", "Z15", "G0Z5",
           "G1Z-0.4F800", "Z-1", "X2Y1Z-1.5", "X30Y1", "X30Y20", "X3Y20", "X2Y3Z-1", "X1Y2Z-0.4",
           "G0Z5", "X1Y1",
           "G1Z-0.9F800", "Z-1.5", "X2Y1Z-2", "X30Y1", "X30Y20", "X3Y20", "X2Y3Z-1.5", "X1Y2Z-0.9",
           "G0Z15", "M9", "M5", "M30", "%"]

    def test_makes_and_loads_a_new_file_next_to_the_old_one(self):
        rig = Rig()
        rp = rig.run_panel
        rp.load(rig.write("cut.ngc", self.CUT))
        old = rp.file.path
        plan, why = rp.final_pass_plan(0.3)
        self.assertIsNone(why)
        self.assertAlmostEqual(plan.new_z, -2.3)
        path, why = rp.make_final_pass(0.3)
        self.assertIsNone(why)
        self.assertEqual(os.path.basename(path), "cut-deeper.ngc")
        self.assertEqual(rp.file.path, path)               # loaded
        self.assertEqual(rp.file.errors, [])               # passes the controller layer's checks
        self.assertAlmostEqual(rp.file.toolpath.lo[2], -2.3)
        with open(old) as f:
            self.assertEqual(f.read().splitlines(), self.CUT)    # the original is untouched
        # again from the new file: -deeper2, not -deeper-deeper; never over an existing file
        path2, _ = rp.make_final_pass(0.2)
        self.assertEqual(os.path.basename(path2), "cut-deeper2.ngc")
        self.assertAlmostEqual(rp.file.toolpath.lo[2], -2.5)

    def test_setting_turns_the_feature_off(self):
        rig = Rig()
        rp = rig.run_panel
        rp.load(rig.write("cut.ngc", self.CUT))
        self.assertTrue(rp.final_pass_enabled() and rp.can_final_pass())     # on by default
        rig.store.set("final_pass_enabled", False)
        self.assertFalse(rp.final_pass_enabled())
        self.assertFalse(rp.can_final_pass())
        path, why = rp.make_final_pass(0.3)
        self.assertIsNone(path)
        self.assertEqual(sorted(os.listdir(rig.jobs)), ["cut.ngc"])

    def test_refused_while_running_or_without_a_file_or_a_program_it_cant_read(self):
        rig = Rig()
        rp = rig.run_panel
        self.assertFalse(rp.can_final_pass())
        self.assertIsNotNone(rp.make_final_pass(0.3)[1])
        rp.load(rig.write("flat.ngc", ["G21", "G0X1", "M30"]))
        path, why = rp.make_final_pass(0.3)
        self.assertIsNone(path)
        self.assertIn("No cutting moves", why)
        self.assertEqual(sorted(os.listdir(rig.jobs)), ["flat.ngc"])   # nothing written


class ForumFeatureTests(unittest.TestCase):
    """Requests from the Onefinity forum (2026-11-25): M0 messages, job G-code, tool run time,
    spindle load, final run time."""

    def test_m0_shows_its_message_and_resume_carries_on(self):
        rig = Rig()
        rig.run_panel.load(rig.write("m0.nc", JOB[:3] + ["(MSG, Flip the board)", "M0"] + JOB[3:]))
        self.assertIsNone(rig.run_panel.start())
        rig.until(lambda: rig.run_panel.current_prompt() is not None)
        p = rig.run_panel.current_prompt()
        self.assertEqual(p.kind, "m0")
        self.assertIn("Flip the board", p.text)
        self.assertTrue(rig.run_panel.paused())
        rig.run(40)
        self.assertEqual(rig.fake.executed[-1], "M0")          # still waiting
        rig.run_panel.press("m0_resume")
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertEqual(rig.fake.executed[-1], "M30")

    def test_job_gcode_runs_with_the_file(self):
        rig = Rig(job_gcode={"start": ["M64 P2"], "end": ["M65 P2"]})
        rig.run_panel.load(rig.write("j.nc", JOB))
        self.assertEqual(rig.run_panel.file.errors, [])
        self.assertIsNone(rig.run_panel.start())
        rig.until(lambda: rig.run_panel.last_result == "complete")
        ex = rig.fake.executed
        self.assertEqual(ex[0], "M64P2")
        self.assertEqual(ex[-2:], ["M65P2", "M30"])

    def test_job_gcode_setting_is_checked(self):
        from ui.settings.editor import Editor
        rig = Rig()
        ed = Editor(rig.store)
        self.assertIsNone(ed.set_job_gcode("tool_before", ["M65 P1", " G4  P1 ", ""]))
        self.assertEqual(ed.job_gcode("tool_before"), ["M65 P1", "G4 P1"])
        self.assertIn("Not saved", ed.set_job_gcode("start", ["G41"]))
        self.assertIn("M6", ed.set_job_gcode("start", ["T2 M6"]))
        self.assertIn("M30", ed.set_job_gcode("start", ["M30"]))
        self.assertIsNone(ed.set_job_gcode("tool_before", []))
        self.assertEqual(rig.store.get("job_gcode"), {})

    def test_tool_run_time_counts_spindle_on_time(self):
        rig = Rig(tools=[{"number": 3, "diameter": 6.0, "name": "1/4 downcut"}], current_tool=3)
        rig.run_panel.load(rig.write("r.nc", ["G21", "M3 S12000"] + ["G1 X%d F10" % i for i in range(2, 40)]
                                     + ["M5", "M30"]))
        rig.fake.spindle_rpm = 12000          # the fake doesn't run M3 itself; the spindle is on
        self.assertIsNone(rig.run_panel.start())
        for _ in range(400):
            rig.run(1, 0.25)
            rig.run_panel.tick()
            if rig.run_panel.last_result:
                break
        t = rig.run_panel.tooling.run_time(3)
        self.assertGreater(t, 1.0)
        self.assertLessEqual(t, rig.run_panel.elapsed() + 0.5)
        rig.run_panel.tooling.save_tool(3, 6.0, "renamed")
        self.assertEqual(rig.run_panel.tooling.run_time(3), t)    # editing keeps it
        rig.run_panel.tooling.reset_run_time(3)
        self.assertEqual(rig.run_panel.tooling.run_time(3), 0.0)

    def test_load_history_kept_until_next_file(self):
        """Highest spindle load per line is recorded during the run, stays after it, and goes
        when another file is loaded (owner, 2026-12-01)."""
        from ui.run.logic import LOAD_STEPS, load_step
        self.assertEqual((load_step(5), load_step(10), load_step(90), load_step(100)),
                         (0, 0, LOAD_STEPS - 1, LOAD_STEPS - 1))
        rig = Rig()
        rp = rig.run_panel
        rp.load(rig.write("h.nc", ["G21 G90", "G0 Z5", "G0 X0 Y0", "G1 Z-1 F300"] +
                          ["G1 X%d Y%d F1000" % (i % 40, i % 25) for i in range(100)] + ["G0 Z5", "M30"]))
        rig.fake.lines_per_poll = 1
        rig.fake.spindle_rpm = 12000
        rig.fake.spindle_load = 20.0
        rig.fake.write(P.request_spindle_current())
        self.assertIsNone(rp.start())
        v0 = rp.load_version
        for _ in range(2000):
            rig.run(1, 0.1)
            rig.fake.spindle_load = 80.0 if (rig.machine.current_line or 0) >= 60 else 20.0
            rp.tick()
            if rp.last_result:
                break
        self.assertEqual(rp.last_result, "complete")
        self.assertTrue(rp.load_by_line)
        self.assertGreater(rp.load_version, v0)
        self.assertEqual(max(rp.load_by_line.values()), 80.0)
        self.assertLess(min(rp.load_by_line.values()), 80.0)
        rig.run(10)
        rp.tick()                                  # after the run: nothing is added
        n = len(rp.load_by_line)
        rig.run(10)
        rp.tick()
        self.assertEqual(len(rp.load_by_line), n)
        rp.load(rig.write("other.nc", JOB))
        self.assertEqual(rp.load_by_line, {})

    def test_spindle_load_and_final_time(self):
        rig = Rig()
        rig.fake.spindle_load = 55.0
        rig.fake.write(P.request_spindle_current())
        rig.run(2)
        self.assertEqual(rig.machine.spindle["load"], 55.0)
        rig.run_panel.load(rig.write("f.nc", JOB))
        rig.run_panel.start()
        rig.until(lambda: rig.run_panel.last_result == "complete")
        took = rig.run_panel.elapsed()
        rig.run(50)
        rig.run_panel.press("ok")                                  # the "Program complete" card
        self.assertEqual(rig.run_panel.elapsed(), took)            # the run time stays


class LoadPauseTests(unittest.TestCase):
    """Setup > Spindle > Pause the job on high spindle load (owner, 2026-11-25)."""
    LONG = ["G21 G90", "G0 Z5", "G0 X0 Y0", "G1 Z-1 F300"] + \
        ["G1 X%d Y%d F1000" % (i % 40, i % 25) for i in range(300)] + ["G0 Z5", "M30"]

    def start(self, **store):
        rig = Rig(**dict({"load_pause": True, "load_pause_pct": 80}, **store))
        rig.fake.lines_per_poll = 1
        rig.fake.spindle_rpm = 18000
        rig.run_panel.load(rig.write("load.nc", self.LONG))
        self.assertIsNone(rig.run_panel.start())
        rig.until(lambda: (rig.machine.current_line or 0) > 20)
        return rig

    def step(self, rig, n=1, dt=0.1):
        for _ in range(n):
            rig.run(1, dt)
            rig.run_panel.tick()

    def test_short_spike_doesnt_pause(self):
        rig = self.start()
        rig.fake.spindle_load = 95.0
        self.step(rig, 3)                        # 0.3 s
        rig.fake.spindle_load = 30.0
        self.step(rig, 10)
        self.assertIsNone(rig.run_panel.overload)
        self.assertEqual(rig.fake.sent(0x04), [])

    def test_off_by_default(self):
        rig = self.start(load_pause=False)
        rig.fake.spindle_load = 99.0
        self.step(rig, 20)
        self.assertIsNone(rig.run_panel.overload)

    def test_pause_raise_and_back_into_the_cut(self):
        rig = self.start()
        rig.fake.spindle_load = 85.0
        self.step(rig, 10)
        self.assertIsNotNone(rig.run_panel.overload)
        self.assertEqual(len(rig.fake.sent(0x04)), 1)            # feed hold
        rig.until(lambda: rig.run_panel.retract is not None and rig.run_panel.retract.waiting)
        p = rig.run_panel.current_prompt()
        self.assertEqual(p.kind, "load")
        self.assertIn("85 %", p.text)
        self.assertIn("load_resume", [b[0] for b in p.buttons])
        cut_z = rig.run_panel.retract.return_to[2]
        self.assertEqual(rig.fake.mpos[2], 0.0)                   # Z at the top
        self.assertEqual(rig.fake.spindle_rpm, 0)                 # spindle off
        line = rig.machine.current_line
        self.step(rig, 30)
        self.assertEqual(rig.machine.current_line, line)          # nothing runs meanwhile
        rig.fake.spindle_load = 20.0
        rig.run_panel.press("load_resume")
        rig.until(lambda: rig.run_panel.retract is None)
        last = struct.unpack("<5f", rig.fake.sent(0x25)[-1])
        self.assertAlmostEqual(last[2], cut_z, places=3)          # back at the cut's depth
        self.assertEqual(last[4], 300.0)                          # the last 5 mm slowly
        self.assertGreater(rig.fake.spindle_rpm, 0)               # spindle back on
        self.assertIsNone(rig.run_panel.overload)
        rig.until(lambda: rig.run_panel.last_result == "complete")

    def test_pause_without_raising(self):
        rig = self.start(load_retract=False)
        rig.fake.spindle_load = 90.0
        self.step(rig, 10)
        rig.until(lambda: rig.fake.state == P.MachState.HOLD)
        self.step(rig, 2)
        self.assertIsNone(rig.run_panel.retract)
        self.assertEqual(rig.fake.sent(0x25), [])                 # no move
        self.assertTrue(rig.run_panel.paused())
        rig.fake.spindle_load = 10.0
        rig.run_panel.resume()                                    # Start button = Resume
        rig.until(lambda: rig.run_panel.last_result == "complete")

    def test_ignored_while_spinning_up(self):
        rig = self.start()
        rig.fake.spindle_load = 99.0
        for _ in range(10):
            rig.machine.spindle["target"] = 24000            # 18000 rpm is < 90 % of it
            self.step(rig)
        self.assertIsNone(rig.run_panel.overload)

    def test_limit_setting_is_checked(self):
        from ui.settings.editor import Editor
        ed = Editor(Rig().store)
        self.assertIsNone(ed.set_load_pause_pct(75))
        self.assertIn("10 to 100", ed.set_load_pause_pct(150))


class ProbeToolsTests(unittest.TestCase):
    def test_probe_choices_remembered_and_run(self):
        rig = Rig()
        rig.probe.set_mode("Z")
        rig.probe.set_source("workpiece")
        again = ProbePanel(lambda: rig.machine, rig.store)
        self.assertEqual((again.mode, again.source), ("Z", "workpiece"))
        rig.fake.mpos = [100.0, 100.0, -20.0, 0.0]
        rig.fake.contacts = {(2, -1): -30.0}
        # Owner, 2026-12-14: Z only never asks for a diameter (the touch is straight down)...
        self.assertFalse(rig.probe.needs_diameter())
        rig.probe.set_mode("XYZ")                           # ...X / Y never guess it: Start asks
        self.assertTrue(rig.probe.needs_diameter())
        self.assertIn("tool diameter", rig.probe.start())
        rig.probe.set_mode("Z")
        self.assertIsNone(rig.probe.start())
        rig.until(lambda: rig.probe.result is not None)
        self.assertTrue(rig.probe.result[0], rig.probe.result)
        self.assertEqual([struct.unpack("<f", p[1:5])[0] for p in rig.fake.sent(0x13)], [0.0])

    def test_hole_center_from_the_panel(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "comm", "tests"))
        from test_routines import round_hole
        rig = Rig()
        rig.probe.set_mode("HOLE")
        self.assertEqual(ProbePanel(lambda: rig.machine, rig.store).mode, "HOLE")
        self.assertTrue(rig.probe.needs_diameter())         # the tool diameter is asked for too
        self.assertIn("hole diameter", rig.probe.start(6.0))  # not set yet
        rig.probe.set_hole_diameter(30.0)
        rig.fake.mpos = [50.0, 60.0, -40.0, 0.0]
        rig.fake.contacts = round_hole(52.0, 58.5, 30.0, 6.0)
        self.assertIn("tool diameter", rig.probe.start())
        self.assertIsNone(rig.probe.start(6.0))
        rig.until(lambda: rig.probe.result is not None)
        self.assertTrue(rig.probe.result[0], rig.probe.result)
        self.assertIn("X 30.000 mm, Y 30.000 mm", rig.probe.result[1])
        self.assertEqual([struct.unpack("<f", p[1:5])[0] for p in rig.fake.sent(0x13)], [0.0, 0.0])

    def test_rod_center_from_the_panel(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "comm", "tests"))
        from test_routines import round_rod
        rig = Rig()
        rig.probe.set_mode("ROD")
        self.assertIn("rod diameter", rig.probe.start(6.0))
        rig.probe.set_round_diameter(20.0)
        self.assertEqual((rig.probe.rod_diameter(), rig.probe.hole_diameter()), (20.0, 0.0))
        rig.fake.mpos = [50.0, 60.0, -30.0, 0.0]
        rig.fake.contacts = round_rod(52.0, 58.5, -40.0, 20.0, 6.0)
        self.assertIsNone(rig.probe.start(6.0))
        rig.until(lambda: rig.probe.result is not None)
        self.assertTrue(rig.probe.result[0], rig.probe.result)
        self.assertIn("X 20.000 mm, Y 20.000 mm", rig.probe.result[1])
        self.assertAlmostEqual(rig.fake.offset[0], 52.0, 2)
        self.assertAlmostEqual(rig.fake.offset[1], 58.5, 2)

    def mark(self, rig, x, y, z=-40.0):
        rig.fake.mpos = [x, y, z, 0.0]
        rig.run(10)
        n = len(rig.probe.hand.points)
        self.assertIsNone(rig.probe.hand.mark())
        rig.until(lambda: rig.probe.hand.reading is None)
        return len(rig.probe.hand.points) - n

    def by_hand(self, mode="HOLE"):
        rig = Rig()
        rig.probe.set_mode(mode)
        rig.probe.set_by_hand(True)
        self.assertFalse(rig.probe.needs_diameter())        # the center doesn't need it
        self.assertIsNone(rig.probe.hand_begin())
        return rig, rig.probe.hand

    def test_center_by_hand(self):
        for mode, size in (("HOLE", 26.0), ("ROD", 14.0)):
            rig, h = self.by_hand(mode)
            rig.probe.set_diameter(6.0)
            rig.store.set("tool_track_diameter", False)
            for i, (dx, dy) in enumerate(((10, 0), (0, 10), (-10, 0), (0, -10))):
                self.assertEqual(h.side(), ("right", "back", "left", "front")[i])
                self.assertIsNone(h.fit)
                self.assertEqual(self.mark(rig, 50 + dx, 40 + dy), 1)
            self.assertFalse(h.shown)                        # the screen shows the result once
            self.assertAlmostEqual(h.fit["center"][0], 50.0, 3)
            self.assertFalse(h.fit["warn"])
            if h.fit["diameter"] is not None:
                self.assertAlmostEqual(h.fit["diameter"], size, 3)
            moves = len(rig.fake.sent(0x25)) + len(rig.fake.sent(0x20))
            self.assertIsNone(rig.probe.hand_use())
            rig.until(lambda: rig.probe.result is not None)
            self.assertTrue(rig.probe.result[0], rig.probe.result)
            self.assertAlmostEqual(rig.fake.offset[0], 50.0, 2)
            self.assertAlmostEqual(rig.fake.offset[1], 40.0, 2)
            self.assertEqual(len(rig.fake.sent(0x25)) + len(rig.fake.sent(0x20)), moves)
            self.assertEqual(rig.fake.mpos[:2], [50.0, 30.0])     # the bit stayed
            self.assertFalse(h.on)

    def test_center_by_hand_uses_the_tool_diameter_for_the_size(self):
        rig, h = self.by_hand("ROD")
        h._tool = lambda: 6.0
        h.restart()
        for dx, dy in ((10, 0), (0, 10), (-10, 0), (0, -10)):
            self.mark(rig, 50 + dx, 40 + dy)
        self.assertAlmostEqual(h.fit["diameter"], 14.0, 3)
        h.rod = False
        h._refit()
        self.assertAlmostEqual(h.fit["diameter"], 26.0, 3)
        h._tool = lambda: 8.0                                  # another bit: the marks don't fit it
        h.check()
        self.assertEqual(h.points, [])
        self.assertIn("tool diameter changed", h.error)

    def test_center_by_hand_warns_undoes_and_adds(self):
        rig, h = self.by_hand()
        for dx, dy in ((10, 0), (0, 10), (-10, 0), (0, -11)):
            self.mark(rig, 50 + dx, 40 + dy)
        self.assertTrue(h.fit["warn"])
        h.undo()
        self.assertIsNone(h.fit)
        self.assertEqual(self.mark(rig, 40.0, 40.0), 0)          # the same spot as point 3
        self.assertIn("same spot as point 3", h.error)
        self.mark(rig, 50.0, 30.0)
        self.assertFalse(h.fit["warn"])
        self.mark(rig, 50 + 7.0711, 40 + 7.0711)                # a fifth one
        self.assertEqual(len(h.points), 5)
        self.assertAlmostEqual(h.fit["center"][1], 40.0, 3)

    def test_center_by_hand_refusals(self):
        rig, h = self.by_hand()
        rig.machine.status["spindle_on"] = True
        self.assertIn("spindle off", h.mark())
        rig.machine.status["spindle_on"] = False
        rig.panel.step(dx=1)
        self.assertIn("jog", h.mark())                         # still moving
        rig.until(lambda: not h.moving())
        rig.run(10)
        self.mark(rig, 60.0, 40.0)
        h.on_event("routine_done", {"name": "homing", "ok": True})
        self.assertEqual(h.points, [])
        self.assertIn("homed", h.error)
        rig = Rig(homed=False)
        rig.probe.set_mode("HOLE")
        rig.probe.set_by_hand(True)
        self.assertIn("Home", rig.probe.hand_begin())

    def test_reverse_spin_for_hole_from_the_panel(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "comm", "tests"))
        from test_routines import round_hole
        from ui import features
        features.PROBE_SPIN = True
        self.addCleanup(setattr, features, "PROBE_SPIN", False)
        rig = Rig()
        rig.store.set("probe_reverse_spin", True)
        rig.store.set("probe_reverse_rpm", 7000)
        rig.probe.set_mode("Z")
        self.assertEqual(rig.probe.reverse_rpm(), 0)              # never for Z
        rig.probe.set_mode("HOLE")
        rig.probe.set_hole_diameter(30.0)
        self.assertIn("reverse at 7000 rpm", rig.probe.description())
        rig.store.set("spindle_mode", 0)                          # manual router: can't reverse
        self.assertIn("VFD", rig.probe.start(6.0))
        rig.store.set("spindle_mode", 4)                          # Huanyang VFD
        rig.fake.mpos = [50.0, 60.0, -40.0, 0.0]
        rig.fake.contacts = round_hole(52.0, 58.5, 30.0, 0.0)
        self.assertIsNone(rig.probe.start(6.0))
        rig.until(lambda: rig.probe.result is not None)
        self.assertTrue(rig.probe.result[0], rig.probe.result)
        self.assertEqual(len(rig.fake.sent(0x72)), 12)
        self.assertEqual(rig.fake.spindle_dir, 0)

    def test_xyz_needs_a_tool_diameter(self):
        rig = Rig()
        rig.probe.set_mode("XYZ")
        self.assertIn("diameter", rig.probe.start())
        rig.tools.save_tool(1, 6.35, "1/4 upcut")
        rig.tools.set_current_tool(1)
        self.assertEqual(rig.probe.tool_diameter()[0], 6.35)

    def test_startup_outputs(self):
        rig = Rig(output_startup=[False, True, False, True])
        self.assertEqual(startup_outputs(rig.machine, rig.store), [1, 3])
        rig.run(5)
        self.assertEqual(rig.fake.outputs, [False, True, False, True])
        self.assertEqual([o[2] for o in rig.tools.outputs()], [False, True, False, True])

    def test_estop_does_not_touch_outputs(self):
        rig = Rig()
        rig.tools.toggle_output(0)
        rig.run(3)
        rig.fake.state = P.MachState.ESTOP
        rig.run(5)
        self.assertEqual([op for op in rig.fake.opcodes() if op == 0x30], [0x30])

    def test_measure_tool_needs_setter_then_sets_offset(self):
        rig = Rig()
        self.assertIn("tool setter is off", rig.tools.measure_tool())
        rig.store.set("toolset_enable", True)
        rig.store.set("toolset_location", [10.0, 20.0, -50.0])
        rig.store.set("spindle_reference", -70.0)
        rig.fake.contacts = {(2, -1): -80.0}
        self.assertIsNone(rig.tools.measure_tool())
        rig.until(lambda: rig.tools.result is not None)
        self.assertTrue(rig.tools.result[0], rig.tools.result)
        self.assertAlmostEqual(rig.fake.tool_offset, -150.0, 3)

    def test_macros(self):
        rig = Rig()
        m = Macros(rig.store, lambda: rig.machine, rig.jobs)
        self.assertIn("not assigned", m.run(0))
        m.write(0, "Park", ["G53 G0 Z0", "G53 G0 X0 Y0"])
        self.assertEqual(m.assigned()[0][1], "Park")
        self.assertIsNone(m.run(0))
        rig.until(lambda: not rig.machine.busy)
        self.assertEqual(rig.fake.executed[-2:], ["G53G0Z0", "G53G0X0Y0"])


class StockRotationTests(unittest.TestCase):
    """Probe > Stock rotation (ui/stock_rotation.py, ProbePanel angle_*, RunPanel, MachinePanel)."""

    def shared(self, rig):
        rig.probe = ProbePanel(lambda: rig.machine, rig.store, rig.tools, rotation=rig.panel.rotation)
        rig.run_panel = RunPanel(lambda: rig.machine, rig.store, rig.trash, clock=rig.clock,
                                 panel=rig.panel)
        return rig.panel.rotation

    def measure(self, rig, deg_tan=0.00719):
        """Two touches on the front edge of a conductive workpiece whose edge rises 0.00719 mm
        per mm of X (about 0.412 deg)."""
        p = rig.probe
        p.angle_begin()
        p.set_angle_edge("front")
        p.set_source("workpiece")
        for x in (20.0, 320.0):
            face = 40.0 + x * deg_tan
            rig.fake.contacts = {(1, +1): face}
            rig.fake.mpos = [x, face - 12.0, -58.0, 0.0]   # below Z0 (-50): no lowering
            rig.until(lambda: rig.machine.status["state"] == P.MachState.IDLE)
            self.assertIsNone(p.angle_touch())
            rig.until(lambda: p.result is not None and not p.running())
            self.assertTrue(p.result[0], p.result)

    def test_measure_confirm_run_and_clear_on_new_xy_zero(self):
        rig = Rig()
        rot = self.shared(rig)
        self.assertFalse(rot.active())
        self.measure(rig)
        self.assertEqual(rig.fake.sent(0x13), [])                 # no offset set by measuring
        deg, span = rig.probe.angle_pending
        self.assertAlmostEqual(deg, 0.412, 3)
        self.assertAlmostEqual(span, 300.0, 0)
        self.assertFalse(rot.active())                            # not until confirmed
        rig.probe.angle_confirm()
        self.assertTrue(rot.active())
        self.assertFalse(rig.probe.angle_on)
        self.assertEqual(rot.chip_text(), "↻ 0.412°")
        self.assertEqual(rot.banner_text(), "Stock rotation accounted for: 0.412°")
        # the loaded job is checked, previewed and run turned
        self.assertIsNone(rig.run_panel.load(rig.write("a.nc", JOB)))
        f = rig.run_panel.file
        self.assertAlmostEqual(f.rotation, 0.412, 3)
        self.assertAlmostEqual(f.toolpath.hi[1], 30.0 * math.cos(math.radians(0.412)) +
                               50.0 * math.sin(math.radians(0.412)), 3)
        self.assertFalse(rot.check(rig.machine))                  # same zero: kept
        # Z zero keeps it, X zero clears it (and the dialog says so first)
        self.assertIn("clears the stock rotation", rig.panel.confirm_text("zero", "X"))
        self.assertNotIn("rotation", rig.panel.confirm_text("zero", "Z") or "")
        rig.store.set("wcs_zero_prompt", False)                   # no prompt wanted: still asked
        self.assertIn("clears the stock rotation", rig.panel.confirm_text("zero", "XY"))
        rig.until(lambda: rig.panel._idle())
        self.assertIsNone(rig.panel.zero("Z"))
        rig.until(lambda: rig.panel._idle())
        self.assertTrue(rot.active())
        self.assertIsNone(rig.panel.zero("X"))
        rig.until(lambda: rig.panel._idle())
        self.assertFalse(rot.active())
        rig.run_panel.tick()                                      # the job is checked again
        self.assertEqual(rig.run_panel.file.rotation, 0.0)

    def test_offset_changed_another_way_clears_with_a_reason(self):
        rig = Rig()
        rot = self.shared(rig)
        rig.run(10)
        rot.set(1.5, "left", 200.0, rig.machine.work_offset)
        self.assertFalse(rot.check(rig.machine))
        rig.fake.offset[1] += 5.0                                 # e.g. G10 L20 Y0 in MDI
        rig.run(40)
        self.assertTrue(rot.check(rig.machine))
        self.assertIn("new X or Y zero", rot.last_cleared)

    def test_kept_over_a_restart_until_homed(self):
        """Power-on: the stored rotation stays while X / Y aren't homed, whatever offset the
        controller reports then; once homed, the same zero keeps it, another clears it."""
        for same in (True, False):
            rig = Rig(homed=False)
            rot = self.shared(rig)
            rot.set(0.4, "front", 300.0, [10.0, 10.0, -50.0, 0.0])
            rig.fake.offset = [0.0, 0.0, 0.0, 0.0]      # not settled before homing
            rig.run(40)
            self.assertFalse(rot.check(rig.machine))
            self.assertTrue(rot.active())
            rig.fake.offset = [10.0, 10.0, -50.0, 0.0] if same else [12.0, 10.0, -50.0, 0.0]
            rig.fake.homed = [True] * 4
            rig.until(lambda: rig.machine.homed and all(rig.machine.homed[:2]))
            rig.run(40)
            self.assertEqual(rot.check(rig.machine), not same)
            self.assertEqual(rot.active(), same)

    def test_xy_probe_clears_and_z_probe_keeps(self):
        rig = Rig()
        rot = self.shared(rig)
        rig.run(10)
        rot.set(0.3, "front", 300.0, rig.machine.work_offset)
        rig.probe.set_mode("Z")
        self.assertEqual(rig.probe.rotation_note(), "")
        rig.fake.mpos = [100.0, 100.0, -20.0, 0.0]
        rig.fake.contacts = {(2, -1): -30.0}
        self.assertIsNone(rig.probe.start())
        rig.until(lambda: rig.probe.result is not None)
        self.assertTrue(rot.active())
        rig.probe.set_mode("X")
        self.assertIn("clears the stock rotation", rig.probe.rotation_note())

    def test_large_angle_cancel_and_settings(self):
        rig = Rig()
        rot = self.shared(rig)
        self.assertFalse(rot.is_large(1.9))
        self.assertTrue(rot.is_large(-2.5))                       # probe.angle_warn default 2
        self.measure(rig, deg_tan=0.1)                            # about 5.7 deg: still measured
        self.assertTrue(rot.is_large(rig.probe.angle_pending[0]))
        rig.probe.angle_reject()                                  # Cancel: nothing set, start over
        self.assertFalse(rot.active())
        self.assertEqual(rig.probe.angle_step(), 1)
        rot.set(0.5, "front", 300.0, None)
        rig.store.set("stock_rotation_enabled", False)            # Setup turns the feature off
        self.assertEqual(rot.angle(), 0.0)
        self.assertEqual(rot.chip_text(), "")
        rig.store.set("stock_rotation_enabled", True)
        self.assertEqual(rot.angle(), 0.5)

    def test_step_jog_follows_only_with_the_checkbox(self):
        rig = Rig()
        rot = self.shared(rig)
        rot.set(90.0, "front", 300.0, None)
        self.assertEqual(rot.turn_step(1.0, 0.0), (1.0, 0.0))     # off by default
        rot.jog_follows = True
        x, y = rot.turn_step(1.0, 0.0)
        self.assertAlmostEqual(x, 0.0, 6)
        self.assertAlmostEqual(y, 1.0, 6)
        rot.set(1.0, "front", 300.0, None)                        # a new angle resets it
        self.assertFalse(rot.jog_follows)

    def corner_probe(self, rig, corner="FL"):
        """X, Y and Z on the workpiece from `corner`: the stock's left face at X 100, right at
        X 600, front at Y 50, back at Y 400, top at Z -40."""
        p = rig.probe
        p.set_mode("XYZ")
        p.set_source("workpiece")
        p.set_corner(corner)
        rig.fake.contacts = {(2, -1): -40.0, (0, +1): 100.0, (0, -1): 600.0,
                             (1, +1): 50.0, (1, -1): 400.0}
        x = 110.0 if "L" in corner else 590.0
        y = 60.0 if corner[0] == "F" else 390.0
        rig.fake.mpos = [x, y, -30.0, 0.0]
        rig.until(lambda: rig.machine.status["state"] == P.MachState.IDLE)
        self.assertIsNone(p.start(diameter=6.35))
        rig.until(lambda: p.result is not None and not p.running())
        self.assertTrue(p.result[0], p.result)

    def test_corner_probe_is_position_1(self):
        rig = Rig()
        rot = self.shared(rig)
        self.corner_probe(rig, "FL")
        p = rig.probe
        self.assertEqual(sorted(p.corner_touches["edges"]), ["front", "left"])
        p.store.set("angle_edge", "back")
        p.angle_edge = "back"                     # not at this corner: an edge that is
        p.angle_begin()
        self.assertEqual(p.angle_edge, "front")
        self.assertEqual(p.angle_step(), 2)
        self.assertTrue(p.angle_from_corner)
        self.assertEqual(p.angle_end(), "L")      # 1 drawn at the left end
        self.assertEqual(p.angle_edges_allowed(), ("left", "front"))
        p.set_angle_edge("back")                  # not at the probed corner: refused
        self.assertEqual(p.angle_edge, "front")
        self.assertEqual(p.angle_corner(), "FR")  # position 2: the front edge's right end
        seq = p.angle_sequence()                  # the confirmation's animation
        self.assertIsNone(seq.origin)
        self.assertTrue(seq.contacts())
        x1, y1, _ = p.angle_pts[1]
        self.assertAlmostEqual(y1, 50.0, 3)
        # position 2 at the right end of the front edge, 1.5 mm further back; the bit starts
        # 20 mm above the top (Z0 at -40), so it goes down first (a plain move)
        rig.fake.contacts = {(1, +1): 51.5}
        rig.fake.mpos = [x1 + 400.0, 40.0, -20.0, 0.0]
        rig.run(10)
        self.assertTrue(p.angle_lowers())
        self.assertEqual(p.angle_sequence().steps[0], ("Z", "down"))
        rig.until(lambda: rig.machine.status["state"] == P.MachState.IDLE)
        self.assertIsNone(p.angle_touch())
        rig.until(lambda: p.angle_pending is not None or (p.result and not p.running()))
        deg, span = p.angle_pending
        self.assertAlmostEqual(deg, math.degrees(math.atan2(1.5, 400.0)), 3)
        self.assertAlmostEqual(p.angle_pts[2][2], -48.0, 3)    # 8 mm below the top
        p.angle_confirm()
        self.assertTrue(rot.active())
        # the left edge from a back-right corner probe: X touches, 1 at the back
        self.corner_probe(rig, "BR")
        self.assertFalse(rot.active())            # a new X / Y zero cleared it
        p.angle_edge = "left"
        p.angle_begin()
        self.assertEqual(p.angle_edge, "back")
        p.set_angle_edge("right")
        self.assertEqual((p.angle_step(), p.angle_end()), (2, "B"))
        self.assertEqual((p.angle_corner(), p.angle_corner(1)), ("FR", "BR"))
        self.assertAlmostEqual(p.angle_pts[1][0], 600.0, 3)

    def test_position_1_can_be_probed_again_and_needs_the_same_source(self):
        rig = Rig()
        self.shared(rig)
        self.corner_probe(rig, "FL")
        p = rig.probe
        p.angle_begin()
        p.angle_select(1)
        self.assertEqual(p.angle_step(), 1)
        rig.fake.contacts = {(1, +1): 50.2}
        rig.fake.mpos = [130.0, 40.0, -45.0, 0.0]
        rig.until(lambda: rig.machine.status["state"] == P.MachState.IDLE)
        self.assertIsNone(p.angle_touch())
        rig.until(lambda: p.result is not None and not p.running())
        self.assertFalse(p.angle_from_corner)
        self.assertEqual(p.angle_step(), 2)       # on to position 2
        self.assertAlmostEqual(p.angle_pts[1][1], 50.2, 3)
        p.set_source("block")                     # the corner touch was on the workpiece
        self.assertEqual((p.angle_step(), p.angle_pts[1]), (1, None))
        p.set_source("workpiece")
        self.assertEqual(p.angle_step(), 2)
        self.assertTrue(p.angle_from_corner)

    def test_touches_too_close_say_so(self):
        rig = Rig()
        self.shared(rig)
        p = rig.probe
        p.angle_begin()
        p.set_angle_edge("left")
        p.set_source("workpiece")
        for y in (50.0, 50.4):
            rig.fake.contacts = {(0, +1): 30.0}
            rig.fake.mpos = [18.0, y, -58.0, 0.0]
            rig.until(lambda: rig.machine.status["state"] == P.MachState.IDLE)
            self.assertIsNone(p.angle_touch())
            rig.until(lambda: p.result is not None and not p.running())
        self.assertIsNone(p.angle_pending)
        self.assertIn("apart", p.result[1])


class ToolModeTests(unittest.TestCase):
    """Setup > Tools > Tool tracking (ui/tooling.py): number / name / diameter switches."""
    TC = dict(toolchange_mode=1, toolset_enable=True, toolset_location=[10.0, 20.0, -50.0],
              manual_toolchange_location=[300.0, 10.0, -20.0])

    def _job_change(self, rig, lines):
        rig.fake.contacts = {(2, -1): -90.0}
        rig.run_panel.load(rig.write("tc.nc", lines))
        rig.run_panel.start()
        rig.until(lambda: rig.run_panel.toolchange is not None and
                  rig.run_panel.toolchange.waiting == "clear")
        rig.run_panel.press("tc_ok")
        rig.until(lambda: rig.run_panel.toolchange.waiting == "change")
        return rig.run_panel.current_prompt()

    def test_table_mode_uses_names(self):
        rig = Rig(current_tool=1, **self.TC)
        rig.tools.save_tool(3, 6.35, "1/4 downcut")
        self.assertEqual(rig.tools.tooling.label(3), "1/4 downcut")
        self.assertEqual(rig.tools.tooling.label(2), "T2")
        self.assertEqual(rig.tools.tooling.current_text(False), "T1  ·  no diameter")
        pr = self._job_change(rig, ["G21", "G1 X10 F500", "T3 M6", "G1 X20", "M30"])
        self.assertEqual(pr.title, "Tool change: 1/4 downcut")
        self.assertEqual(pr.buttons[0], ("tc_ok", "Done: 1/4 downcut is in", "go"))
        self.assertIn("1/4 downcut", pr.text)
        rig.run_panel.press("tc_ok")
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertEqual(rig.store.get("current_tool"), 3)
        self.assertEqual(rig.tools.tooling.current_diameter(), 6.35)
        self.assertIn("Tools: 1/4 downcut", rig.run_panel.info()[-1])

    def test_table_mode_skips_same_tool(self):
        rig = Rig(current_tool=3, **self.TC)
        rig.run_panel.load(rig.write("tc.nc", ["G21", "T3 M6", "G1 X20 F500", "M30"]))
        rig.run_panel.start()
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertFalse(any(k == "routine_done" for k, _ in rig.events))

    PICK = dict(tool_track_number=False, tool_track_name=True, tool_track_diameter=True)

    def test_pick_mode_asks_which_tool_every_time(self):
        """Number off, name / diameter on: every M6 stops and asks which listed tool went in."""
        rig = Rig(current_tool=1, **self.PICK, **self.TC)
        rig.tools.save_tool(1, 6.35, "1/4 downcut")
        rig.tools.save_tool(2, 3.175, "")
        self.assertEqual(rig.tools.tooling.mode(), "pick")
        self.assertEqual(rig.tools.tooling.current_text(False), "1/4 downcut  ·  ⌀6.35 mm")
        # the program asks for T1, which is "in": the change still runs (numbers aren't tracked)
        pr = self._job_change(rig, ["G21", "T1 M6", "G1 X20 F500", "M30"])
        self.assertEqual(pr.title, "Tool change")
        # first only the animation card (Cancel); the tool list follows 5 s later
        self.assertEqual([b[1] for b in pr.buttons], ["Cancel"])
        rig.run_panel.toolchange._change_since -= 6
        pr = rig.run_panel.current_prompt()
        self.assertEqual([b[1] for b in pr.buttons],
                         ["1/4 downcut  ·  ⌀6.35 mm", "no name  ·  ⌀3.175 mm", "Unknown tool",
                          "Cancel"])
        rig.run_panel.press(pr.buttons[1][0])
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertEqual(rig.store.get("current_tool"), 2)
        self.assertEqual(rig.tools.tooling.current_diameter(), 3.175)
        # from the Tools screen: nothing asked up front, the tool is picked at the change step
        self.assertIsNone(rig.tools.change_tool())
        rig.until(lambda: rig.tools.waiting() == "change")     # screen popup already warned: no 2nd
        pr = rig.tools.toolchange_prompt(False)
        self.assertEqual([b[0] for b in pr.buttons], ["abort"])
        rig.tools.routine._change_since -= 6
        pr = rig.tools.toolchange_prompt(False)
        self.assertEqual(pr.buttons[-1], ("abort", "Stop", "abort"))
        rig.tools.press(pr.buttons[0][0])
        rig.until(lambda: rig.tools.result is not None)
        self.assertEqual(rig.tools.result, (True, "1/4 downcut  ·  ⌀6.35 mm is in."))
        self.assertEqual(rig.store.get("current_tool"), 1)

    def test_pick_not_in_list_means_unknown(self):
        rig = Rig(current_tool=1, **self.PICK, **self.TC)
        rig.tools.save_tool(1, 6.35, "a")
        pr = self._job_change(rig, ["G21", "T5 M6", "G1 X20 F500", "M30"])
        rig.run_panel.toolchange._change_since -= 6
        rig.run_panel.press("tc_tool:0")
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertEqual(rig.store.get("current_tool"), 0)
        self.assertIsNone(rig.tools.tooling.current_diameter())

    def test_unknown_tool_text_and_optional_diameter(self):
        rig = Rig(current_tool=1, **self.PICK, **self.TC)
        tl = rig.tools.tooling
        rig.tools.save_tool(1, 6.35, "a")
        self.assertTrue(tl.asks_unknown_diameter("tc_tool:0"))
        self.assertFalse(tl.asks_unknown_diameter("tc_tool:1"))
        # skipped diameter: "Unknown tool", not "no tool"
        self._job_change(rig, ["G21", "T5 M6", "G1 X20 F500", "M30"])
        rig.run_panel.press("tc_tool:0")
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertEqual(tl.current_text(False), "Unknown tool")
        # a diameter entered at the change: 'Unknown 1/4" tool', and probing can use it
        self._job_change(rig, ["G21", "T5 M6", "G1 X20 F500", "M30"])
        rig.run_panel.press("tc_tool:0", 6.35, "in")
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertEqual(tl.current_text(False), 'Unknown 1/4" tool')
        self.assertEqual(tl.current_diameter(), 6.35)
        self.assertEqual(tl.tool_unit(0), "in")
        # a real tool clears it; "no tool" only when set so
        tl.set_current_tool(1)
        self.assertEqual(tl.current_text(False), "a  ·  ⌀6.35 mm")
        tl.set_current_tool(0)
        self.assertEqual(tl.current_text(False), "no tool")
        self.assertIsNone(tl.current_diameter())
        # diameters not tracked: never asks, plain text
        rig.store.set("tool_track_diameter", False)
        tl.set_unknown(6.35, "in")
        self.assertFalse(tl.asks_unknown_diameter("tc_tool:0"))
        self.assertEqual(tl.current_text(False), "Unknown tool")

    def test_labels_follow_the_switches(self):
        rig = Rig()
        tl = rig.tools.tooling
        rig.tools.save_tool(3, 6.35, "downcut")
        combos = {(True, True, True): ("downcut", "T3  ·  downcut  ·  ⌀6.35 mm"),
                  (True, False, False): ("T3", "T3"),
                  (False, True, False): ("downcut", "downcut"),
                  (False, False, True): ("⌀6.35 mm", "⌀6.35 mm"),
                  (True, False, True): ("T3", "T3  ·  ⌀6.35 mm")}
        for (n, nm, d), want in combos.items():
            rig.store.set("tool_track_number", n)
            rig.store.set("tool_track_name", nm)
            rig.store.set("tool_track_diameter", d)
            self.assertEqual((tl.label(3), tl.full_label(3)), want, (n, nm, d))
        rig.store.set("tool_track_number", False)
        rig.store.set("tool_track_name", False)
        rig.store.set("tool_track_diameter", False)
        self.assertEqual(tl.mode(), "none")
        self.assertFalse(tl.probe_uses_diameter())

    def test_diameter_shown_in_the_unit_it_was_entered_in(self):
        """Owner, 2026-11-24: sizes entered in inches showed in mm in the list."""
        from ui.tooling import fmt_tool_dia
        rig = Rig(current_tool=1)
        tl = rig.tools.tooling
        rig.tools.save_tool(1, 6.35, "downcut", unit="in")
        rig.tools.save_tool(2, 5.0, "", unit="in")
        rig.tools.save_tool(3, 6.0, "", unit="mm")
        rig.tools.save_tool(4, 3.175, "")                 # no unit: the machine's (mm here)
        self.assertEqual(tl.full_label(1), 'T1  ·  downcut  ·  ⌀1/4"')
        self.assertEqual(tl.full_label(2), 'T2  ·  ⌀0.1969"')
        self.assertEqual(tl.full_label(3), "T3  ·  ⌀6 mm")
        self.assertEqual(tl.full_label(4), "T4  ·  ⌀3.175 mm")
        self.assertEqual(tl.full_label(4, imperial=True), 'T4  ·  ⌀1/8"')
        rig.tools.save_tool(1, 6.35, "downcut v2")        # editing without a new unit keeps it
        self.assertEqual(tl.tool_unit(1), "in")
        self.assertEqual(fmt_tool_dia(12.7, "in"), '1/2"')

    def test_reorder_when_numbers_are_off(self):
        """Owner, 2026-11-24: without numbers, the tool list is in the owner's order (drag to
        reorder); editing a tool keeps its place. With numbers it's sorted by T number."""
        rig = Rig(**self.PICK)
        tl = rig.tools.tooling
        for n, name in ((1, "a"), (2, "b"), (3, "c")):
            rig.tools.save_tool(n, 0.0, name)
        order = lambda: [t["name"] for t in tl.table()]     # noqa: E731
        self.assertEqual(order(), ["a", "b", "c"])
        self.assertIsNone(rig.tools.move_tool(3, 0))
        self.assertEqual(order(), ["c", "a", "b"])
        self.assertIsNone(rig.tools.move_tool(3, 99))         # past the end: last
        self.assertEqual(order(), ["a", "b", "c"])
        rig.tools.save_tool(1, 6.35, "a2")                     # edit: stays first
        self.assertEqual(order(), ["a2", "b", "c"])
        rig.tools.save_tool(tl.next_id(), 0.0, "d")            # new: bottom
        self.assertEqual(order(), ["a2", "b", "c", "d"])
        self.assertIn("isn't in the list", rig.tools.move_tool(42, 0))
        rig.tools.move_tool(4, 0)
        rig.store.set("tool_track_number", True)               # numbers: sorted by T number
        self.assertEqual([t["number"] for t in tl.table()], [1, 2, 3, 4])

    def test_gap_index_from_the_recorded_layout(self):
        """Where a dragged tool row lands: the slot under the floating row's centre."""
        from ui.tools.logic import gap_index
        hs, top, sp = [60, 60, 90], 100, 8          # two rows, then a taller one (cut time line)
        self.assertEqual(gap_index(90, top, hs, sp), 0)        # above everything
        self.assertEqual(gap_index(129, top, hs, sp), 0)       # just above row 0's middle
        self.assertEqual(gap_index(131, top, hs, sp), 1)       # just past it
        self.assertEqual(gap_index(100 + 68 + 31, top, hs, sp), 2)
        self.assertEqual(gap_index(100 + 136 + 44, top, hs, sp), 2)   # tall row: its middle
        self.assertEqual(gap_index(100 + 136 + 46, top, hs, sp), 3)
        self.assertEqual(gap_index(10000, top, hs, sp), 3)     # below everything: last
        self.assertEqual(gap_index(50, top, [], sp), 0)

    def test_none_mode_just_changes(self):
        rig = Rig(tool_track_number=False, tool_track_name=False, tool_track_diameter=False, **self.TC)
        self.assertEqual(rig.tools.tooling.current_text(False), "")
        pr = self._job_change(rig, ["G21", "M6", "G1 X20 F500", "M30"])   # no T: fine here
        self.assertEqual(pr.buttons[0], ("tc_ok", "Done: new bit is in", "go"))
        self.assertIn("the new bit", pr.text)
        rig.run_panel.press("tc_ok")
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertIsNone(rig.tools.tooling.current_diameter())

    def test_probe_asks_for_missing_diameter_and_can_save_it(self):
        rig = Rig(current_tool=2)
        rig.tools.save_tool(2, 0.0, "vee")
        rig.probe.set_mode("XYZ")
        self.assertTrue(rig.probe.can_start()[0])       # Start is allowed: it asks
        self.assertTrue(rig.probe.needs_diameter())
        text, check = rig.probe.ask_diameter()
        self.assertIn("vee has no diameter", text)
        self.assertEqual(check, "Set this diameter on vee")
        self.assertIn("diameter", rig.probe.start())     # no answer: refused
        rig.fake.mpos = [300.0, 200.0, -10.0, 0.0]
        rig.fake.contacts = {(2, -1): -40.0, (0, -1): 290.0, (1, -1): 190.0}
        self.assertIsNone(rig.probe.start(3.0, save=False))   # this run only
        rig.until(lambda: rig.probe.result is not None and rig.probe.can_start()[0])
        self.assertTrue(rig.probe.result[0], rig.probe.result)
        self.assertTrue(rig.probe.needs_diameter())
        rig.fake.mpos = [300.0, 200.0, -10.0, 0.0]
        self.assertIsNone(rig.probe.start(6.35, save=True))
        rig.until(lambda: rig.probe.routine is None)
        self.assertEqual(rig.tools.tool(2), {"number": 2, "diameter": 6.35, "name": "vee"})
        self.assertFalse(rig.probe.needs_diameter())
        self.assertEqual(rig.probe.tool_diameter(), (6.35, "vee"))

    def test_probe_checkbox_only_with_a_tool_to_save_to(self):
        rig = Rig(tool_track_number=False, tool_track_name=False, tool_track_diameter=False)
        self.assertIsNone(rig.probe.ask_diameter()[1])
        rig = Rig(current_tool=0)
        self.assertIsNone(rig.probe.ask_diameter()[1])
        rig = Rig(current_tool=4, **self.PICK)
        rig.tools.save_tool(4, 0.0, "")
        self.assertEqual(rig.probe.ask_diameter()[1], "Set this diameter on Tool")
        rig.tools.tooling.save_current_diameter(3.175)
        self.assertEqual(rig.probe.tool_diameter()[0], 3.175)

    def test_probe_without_tool_diameter_uses_typed(self):
        rig = Rig(current_tool=1, tool_probe_diameter=False)
        rig.tools.save_tool(1, 6.35, "")
        rig.probe.set_mode("XYZ")
        self.assertTrue(rig.probe.needs_diameter())      # the tool's diameter isn't used
        self.assertIsNone(rig.probe.ask_diameter()[1])
        rig.fake.contacts = {(2, -1): -40.0, (0, -1): 290.0, (1, -1): 190.0}
        rig.fake.mpos = [300.0, 200.0, -10.0, 0.0]
        self.assertIsNone(rig.probe.start(4.0))
        self.assertEqual(rig.probe.tool_diameter(), (4.0, "typed in"))


class GamepadNetworkTests(unittest.TestCase):
    def test_sticks_jog_and_release_stops(self):
        from ui.gamepad import JS_AXIS, JS_BUTTON, Gamepad
        rig = Rig()
        gp = Gamepad(rig.panel, rig.store)
        gp.feed(0, 32767, JS_AXIS, 0)              # left stick full right
        x, y, z, a = struct.unpack("<4f", rig.fake.sent(0x21)[-1])
        self.assertEqual((x, y, z), (1.0, 0.0, 0.0))
        gp.feed(0, 0, JS_AXIS, 0)                  # let go
        self.assertEqual(struct.unpack("<4f", rig.fake.sent(0x21)[-1]), (0, 0, 0, 0))
        gp.feed(0, 1, JS_BUTTON, 5)                # R1: faster
        self.assertEqual(rig.panel.speed_level, 2)
        gp.feed(0, 1, JS_BUTTON, 2)                # hold "only X"
        gp.feed(0, 20000, JS_AXIS, 1)              # stick down-left diagonal
        gp.feed(0, -20000, JS_AXIS, 0)
        x, y, *_ = struct.unpack("<4f", rig.fake.sent(0x21)[-1])
        self.assertLess(x, 0)
        self.assertEqual(y, 0.0)
        gp.close()
        self.assertEqual(struct.unpack("<4f", rig.fake.sent(0x21)[-1]), (0, 0, 0, 0))

    def test_gamepad_cannot_jog_during_a_job(self):
        from ui.gamepad import JS_AXIS, Gamepad
        rig = Rig()
        rig.run_panel.load(rig.write("long.nc", ["G1 X%.1f F100" % (i * 0.2) for i in range(300)]))
        rig.run_panel.start()
        rig.run(3)
        gp = Gamepad(rig.panel, rig.store)
        n = len(rig.fake.sent(0x21)) + len(rig.fake.sent(0x24))
        gp.feed(0, 32767, JS_AXIS, 0)
        self.assertEqual(len(rig.fake.sent(0x21)) + len(rig.fake.sent(0x24)), n)

    def test_learn_a_button(self):
        from ui.gamepad import JS_BUTTON, Gamepad, config
        rig = Rig()
        gp = Gamepad(rig.panel, rig.store)
        gp.learn = ("button", "faster")
        gp.feed(0, 1, JS_BUTTON, 7)
        self.assertEqual(config(rig.store)["buttons"]["faster"], 7)
        self.assertIsNone(gp.learn)

    def test_wifi_list_parsing(self):
        from ui.settings.network import Network

        def run(cmd, timeout=20):
            if "list" in cmd:
                return 0, "no:Shop:70:WPA2\nyes:Home\\:5G:55:WPA2\nno:Shop:40:WPA2\nno::90:\n", ""
            return 0, "", ""
        nets = Network(run=run).wifi_list()
        self.assertEqual([(n["ssid"], n["active"]) for n in nets], [("Home:5G", True), ("Shop", False)])
        self.assertEqual(nets[1]["signal"], 70)


class WebTests(unittest.TestCase):
    def test_port_80_redirect_added_once(self):
        from ui.web.server import redirect_port
        calls = []
        have = {"rule": False}

        def run(args):
            calls.append(args[3])
            if args[3] == "-C":
                return 0 if have["rule"] else 1
            have["rule"] = True
            return 0
        self.assertTrue(redirect_port(run=run))
        self.assertTrue(redirect_port(run=run))
        self.assertEqual(calls, ["-C", "-A", "-C"])
        self.assertFalse(redirect_port(run=lambda args: 1))

    def test_upload_urls_follow_the_real_port(self):
        from ui.settings.network import Network
        net = Network(run=lambda cmd, timeout=20: (0, "2: wlan0    inet 192.168.1.50/24 brd x\n", ""))
        self.assertEqual(net.upload_urls(), ["http://192.168.1.50/"])
        net.web_port = 8000
        self.assertEqual(net.upload_urls(), ["http://192.168.1.50:8000/"])
        net.web_port = None
        self.assertEqual(net.upload_urls(), [])

    def test_upload_page(self):
        rig = Rig()
        status = {"state": "Ready"}
        calls = []

        def uploaded(path, load):
            calls.append((os.path.basename(path), load))
            return rig.run_panel.upload(path, load)
        srv = UploadServer(Bridge(lambda: rig.jobs, lambda: status, uploaded), port=0, public_port=None,
                           host="127.0.0.1")
        self.assertTrue(srv.start(), srv.error)
        port = srv.httpd.server_address[1]
        base = "http://127.0.0.1:%d" % port
        try:
            page = urllib.request.urlopen(base + "/").read().decode()
            self.assertIn("Job files", page)
            req = urllib.request.Request(base + "/api/upload?name=part.nc&load=1",
                                         data="\n".join(JOB).encode(), method="PUT")
            r = json.loads(urllib.request.urlopen(req).read())
            self.assertTrue(r["ok"] and r["loaded"], r)
            self.assertEqual(calls, [("part.nc", True)])
            files = json.loads(urllib.request.urlopen(base + "/api/files").read())
            self.assertEqual([f["name"] for f in files], ["part.nc"])
            self.assertEqual(rig.run_panel.file.name, "part.nc")
        finally:
            srv.stop()


class WebPageTests(unittest.TestCase):
    """Web interface v2 (docs/web-ui.md, owner 2026-11-25) through the real server."""

    def setUp(self):
        from ui.web.api import WebApi
        self.rig = rig = Rig()
        rig.machine_panel = rig.panel
        self.api = WebApi(lambda: rig.machine, rig.run_panel, rig.panel, rig.store, rig.trash,
                          job_dir=lambda: rig.jobs, clock=rig.clock)
        b = Bridge(lambda: rig.jobs, lambda: {}, rig.run_panel.upload, api=self.api)
        self.srv = UploadServer(b, port=0, public_port=None, host="127.0.0.1")
        self.assertTrue(self.srv.start(), self.srv.error)
        self.base = "http://127.0.0.1:%d" % self.srv.httpd.server_address[1]

    def tearDown(self):
        self.srv.stop()

    def test_replies_are_one_write_and_nagle_is_off(self):
        """Unbuffered replies (headers, then body) stalled ~40 ms each on Finder's many requests."""
        import http.client
        import socket
        from ui.web.server import make_handler
        H = make_handler(self.srv.bridge)
        self.assertEqual(H.wbufsize, -1)
        c = http.client.HTTPConnection("127.0.0.1", self.srv.httpd.server_address[1])
        c.request("GET", "/api/status")
        c.getresponse().read()
        c.close()
        self.assertTrue(hasattr(socket, "TCP_NODELAY"))

    def get(self, path):
        import urllib.error
        try:
            r = urllib.request.urlopen(self.base + path)
            return r.status, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def jget(self, path):
        code, data = self.get(path)
        return code, json.loads(data)

    def post(self, path, body=None, header=True):
        import urllib.error
        req = urllib.request.Request(self.base + path, data=json.dumps(body or {}).encode(),
                                     method="POST", headers={"X-gDeck": "1"} if header else {})
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def put(self, name, text, d="", load=0):
        req = urllib.request.Request(self.base + "/api/upload?name=%s&dir=%s&load=%d" % (
            urllib.parse.quote(name), urllib.parse.quote(d), load), data=text.encode(), method="PUT")
        return json.loads(urllib.request.urlopen(req).read())

    def test_status_and_toolpath(self):
        rig = self.rig
        rig.run_panel.load(rig.write("job.nc", JOB))
        code, st = self.jget("/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(st["file"], "job.nc")
        self.assertEqual([a["axis"] for a in st["axes"]], ["X", "Y", "Z"])
        self.assertFalse(st["can_stop"])
        for k in ("progress", "feed", "spindle", "outputs", "prompt", "tool_pos"):
            self.assertIn(k, st)
        code, meta = self.jget("/api/toolpath")
        n = meta["segments"]
        self.assertGreater(n, 0)
        code, data = self.get("/api/toolpath.bin")
        self.assertEqual(len(data), n * 21)
        x1 = struct.unpack("<%df" % n, data[8 * n:12 * n])
        self.assertIn(50.0, [round(v, 3) for v in x1])

    def test_hold_and_abort_only_while_running_and_need_the_header(self):
        rig = self.rig
        code, r = self.post("/api/hold")
        self.assertEqual(code, 409)
        rig.run_panel.load(rig.write("long.nc", ["G21", "G0 Z5"] + ["G1 X%d F100" % (i % 40) for i in range(400)]
                                     + ["M30"]))
        self.assertIsNone(rig.run_panel.start())
        rig.until(lambda: rig.machine.status["state"] == P.MachState.CYCLE)
        self.assertEqual(self.post("/api/abort", header=False)[0], 403)      # another site can't
        self.assertTrue(rig.run_panel.running())
        code, r = self.post("/api/hold")
        self.assertEqual(code, 200, r)
        rig.run(5)
        self.assertTrue(rig.run_panel.paused())
        self.assertIn(0x04, rig.fake.opcodes())
        self.assertEqual(self.post("/api/output", {"n": 0, "on": True})[0], 409)   # not during a job
        code, r = self.post("/api/abort")
        self.assertEqual(code, 200, r)
        self.assertFalse(rig.run_panel.running())
        self.assertEqual(self.post("/api/resume")[0], 404)                   # no remote Resume

    def test_files(self):
        rig = self.rig
        self.assertEqual(self.post("/api/mkdir", {"dir": "", "name": "signs"})[0], 200)
        r = self.put("a.nc", "G0 X1\n")
        self.assertTrue(r["ok"], r)
        r = self.put("project/parts/b.nc", "G0 X2\n", d="signs")        # folder upload
        self.assertTrue(os.path.exists(os.path.join(rig.jobs, "signs", "project", "parts", "b.nc")))
        code, ls = self.jget("/api/ls?dir=")
        self.assertEqual([f["name"] for f in ls["folders"]], ["signs"])
        self.assertEqual([f["name"] for f in ls["files"]], ["a.nc"])
        self.assertEqual(self.post("/api/rename", {"path": "a.nc", "name": "front.nc"})[0], 200)
        self.assertEqual(self.post("/api/rename", {"path": "front.nc", "name": "front.pdf"})[0], 400)
        self.assertEqual(self.post("/api/move", {"paths": ["front.nc"], "to": "signs"})[0], 200)
        self.assertTrue(os.path.exists(os.path.join(rig.jobs, "signs", "front.nc")))
        self.assertEqual(self.post("/api/move", {"paths": ["signs"], "to": "signs/project"})[0], 400)
        # outside the job files
        self.assertEqual(self.jget("/api/ls?dir=..")[0], 400)
        self.assertEqual(self.post("/api/delete", {"paths": ["../cfg"]})[0], 400)
        self.assertEqual(self.get("/api/download?path=../cfg/settings.json")[0], 400)
        code, data = self.get("/api/download?path=signs/front.nc")
        self.assertEqual(data, b"G0 X1\n")
        code, info = self.jget("/api/info?path=signs/front.nc")
        self.assertEqual((info["lines"], info["error_count"]), (1, 0))
        # delete -> trash -> restore / purge
        self.assertEqual(self.post("/api/delete", {"paths": ["signs/front.nc", "signs/project"]})[0], 200)
        code, trash = self.jget("/api/trash")
        self.assertEqual(sorted(t["name"] for t in trash), ["front.nc", "project"])
        fid = next(t["id"] for t in trash if t["name"] == "front.nc")
        self.assertEqual(self.post("/api/restore", {"ids": [fid]})[0], 200)
        self.assertTrue(os.path.exists(os.path.join(rig.jobs, "signs", "front.nc")))
        pid = next(t["id"] for t in trash if t["name"] == "project")
        self.assertEqual(self.post("/api/purge", {"ids": [pid]})[0], 200)
        self.assertEqual(self.jget("/api/trash")[1], [])
        # load on the touchscreen
        code, r = self.post("/api/load", {"path": "signs/front.nc"})
        self.assertEqual(code, 200, r)
        self.assertEqual(rig.run_panel.file.name, "front.nc")
        self.assertEqual(self.jget("/api/ls?dir=signs")[1]["loaded"], "signs/front.nc")
        self.post("/api/rename", {"path": "signs/front.nc", "name": "back.nc"})   # loaded: follows
        self.assertEqual(rig.run_panel.file.name, "back.nc")

    def test_running_file_cant_be_moved_or_deleted(self):
        rig = self.rig
        os.makedirs(os.path.join(rig.jobs, "d"))
        p = os.path.join(rig.jobs, "d", "run.nc")
        with open(p, "w") as f:
            f.write("\n".join(["G21", "G0 Z5"] + ["G1 X%d F100" % (i % 40) for i in range(400)] + ["M30"]))
        rig.run_panel.load(p)
        rig.run_panel.start()
        rig.run(3)
        self.assertEqual(self.post("/api/delete", {"paths": ["d"]})[0], 409)
        self.assertEqual(self.post("/api/move", {"paths": ["d/run.nc"], "to": ""})[0], 409)
        self.assertEqual(self.post("/api/load", {"path": "d/run.nc"})[0], 409)
        self.assertTrue(os.path.exists(p))
        rig.run_panel.abort()

    def test_events_stream_and_alerts(self):
        import threading
        rig, got = self.rig, []

        def reader():
            r = urllib.request.urlopen(self.base + "/api/events", timeout=10)
            for raw in r:
                line = raw.decode().strip()
                if line.startswith("data:"):
                    got.append(json.loads(line[5:]))
                    if got[-1]["type"] == "job_finished":
                        return
        t = threading.Thread(target=reader, daemon=True)
        t.start()
        time.sleep(0.2)
        rig.run_panel.load(rig.write("e.nc", JOB))
        self.api.on_event("program_start")
        rig.run_panel.start()
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.api.on_event("done", job="program")
        t.join(5)
        self.assertEqual([e["type"] for e in got], ["job_started", "job_finished"])
        self.assertEqual(got[1]["file"], "e.nc")
        code, recent = self.jget("/api/events/recent?after=%d" % got[0]["id"])
        self.assertEqual([e["type"] for e in recent], ["job_finished"])

    def test_toolchange_waiting_alert_repeats_after_a_minute(self):
        from ui.card import Prompt
        rig = self.rig
        rig.run_panel.prompt = Prompt("toolchange", "Tool change", "Put T2 in")
        self.api.tick()
        rig.clock.t += 61
        self.api.tick()
        self.api.tick()
        kinds = [(e["type"], e.get("again")) for e in self.api.events.recent()]
        self.assertEqual(kinds, [("toolchange_waiting", False), ("toolchange_waiting", True)])


class ShareTests(unittest.TestCase):
    """The job-files share (ui/web/dav.py) through the real server, as Finder talks to it."""

    def setUp(self):
        from ui.web.dav import Share
        d = tempfile.mkdtemp()
        self.jobs, self.meta = os.path.join(d, "gcode"), os.path.join(d, "meta")
        os.makedirs(self.jobs)
        self.trash = F.Trash(os.path.join(d, "trash"))
        self.share = Share(self.jobs, self.meta, trash_put=self.trash.put)
        self.bridge = Bridge(lambda: self.jobs, lambda: {}, lambda p, l: (False, ""))
        self.bridge.share = self.share
        self.srv = UploadServer(self.bridge, port=0, public_port=None, host="127.0.0.1")
        self.assertTrue(self.srv.start(), self.srv.error)
        self.port = self.srv.httpd.server_address[1]
        import http.client
        self.conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)

    def tearDown(self):
        self.conn.close()
        self.srv.stop()

    def req(self, method, path, body=None, headers=None):
        """One request on a kept-alive connection (Finder reuses it)."""
        self.conn.request(method, path, body=body, headers=headers or {})
        r = self.conn.getresponse()
        return r.status, dict(r.getheaders()), r.read()

    def test_finder_like_session(self):
        st, h, _ = self.req("OPTIONS", "/cnc/")
        self.assertEqual(st, 200)
        self.assertIn("2", h["DAV"])                       # class 2 = Finder mounts read/write
        self.assertEqual(self.req("MKCOL", "/cnc/signs")[0], 201)
        self.assertEqual(self.req("PUT", "/cnc/signs/door%20sign.nc", b"G0X1\n")[0], 201)
        self.assertEqual(self.req("PUT", "/cnc/signs/door%20sign.nc", b"G0X2\n")[0], 204)
        # Finder's AppleDouble file: kept out of the job files
        self.assertEqual(self.req("PUT", "/cnc/signs/._door%20sign.nc", b"meta")[0], 201)
        self.assertEqual(sorted(os.listdir(os.path.join(self.jobs, "signs"))), ["door sign.nc"])
        self.assertTrue(os.path.exists(os.path.join(self.meta, "signs", "._door sign.nc")))
        st, _, body = self.req("PROPFIND", "/cnc/signs/", headers={"Depth": "1"})
        self.assertEqual(st, 207)
        self.assertIn(b"/cnc/signs/door%20sign.nc", body)
        self.assertIn(b"/cnc/signs/._door%20sign.nc", body)
        self.assertIn(b"<D:getcontentlength>5</D:getcontentlength>", body)
        st, _, body = self.req("PROPFIND", "/cnc/", b'<?xml version="1.0"?><D:propfind '
                               b'xmlns:D="DAV:"><D:prop><D:resourcetype/><D:quota-available-bytes/>'
                               b'<A:appledoubleheader xmlns:A="http://www.apple.com/webdav_fs/props/"/>'
                               b'</D:prop></D:propfind>', {"Depth": "0"})
        self.assertIn(b"<D:collection/>", body)
        self.assertIn(b"404 Not Found", body)             # the Apple property we don't keep
        st, _, body = self.req("GET", "/cnc/signs/door%20sign.nc", headers={"Range": "bytes=2-"})
        self.assertEqual((st, body), (206, b"X2\n"))
        # rename, then delete: delete goes to the Pi's trash, and the ._ file goes with the folder
        st, _, _ = self.req("MOVE", "/cnc/signs/door%20sign.nc",
                            headers={"Destination": "http://127.0.0.1:%d/cnc/signs/door.nc"
                                     % self.port})
        self.assertEqual(st, 201)
        self.assertEqual(self.req("DELETE", "/cnc/signs/door.nc")[0], 204)
        self.assertEqual([i["name"] for i in self.trash.items()], ["door.nc"])
        self.assertEqual(self.req("DELETE", "/cnc/signs")[0], 204)
        self.assertFalse(os.path.exists(os.path.join(self.meta, "signs")))

    def test_chunked_upload_and_part_file(self):
        body = b"".join(b"%x\r\n%s\r\n" % (len(c), c) for c in (b"G0 X1\n", b"G1 Y2\n")) + b"0\r\n\r\n"
        st, _, _ = self.req("PUT", "/cnc/big.nc", body, {"Transfer-Encoding": "chunked"})
        self.assertEqual(st, 201)
        with open(os.path.join(self.jobs, "big.nc"), "rb") as f:
            self.assertEqual(f.read(), b"G0 X1\nG1 Y2\n")
        self.assertEqual(os.listdir(self.jobs), ["big.nc"])   # no .part left behind

    def test_busy_while_writing_and_locked(self):
        seen = []
        path = os.path.realpath(os.path.join(self.jobs, "a.nc"))

        def chunks():
            yield b"G0"
            seen.append(path in self.share.busy_paths())
            self.assertFalse(os.path.exists(path))            # not under its name until done
            yield b"X1\n"
        self.share.put("/cnc/a.nc", chunks())
        self.assertEqual(seen, [True])
        self.assertEqual(self.share.busy_paths(), set())
        lock = (b'<?xml version="1.0"?><D:lockinfo xmlns:D="DAV:"><D:lockscope><D:exclusive/>'
                b'</D:lockscope><D:locktype><D:write/></D:locktype><D:owner>mac</D:owner></D:lockinfo>')
        st, h, body = self.req("LOCK", "/cnc/new.nc", lock, {"Timeout": "Second-600"})
        self.assertEqual(st, 201)                              # lock on a new name makes it
        new = os.path.realpath(os.path.join(self.jobs, "new.nc"))
        self.assertIn(new, self.share.busy_paths())
        e = F.list_dir(self.jobs)[1]
        self.assertTrue(F.copying(e, self.share.busy_paths(), now=e.mtime + 60))
        self.assertEqual(self.req("UNLOCK", "/cnc/new.nc",
                                  headers={"Lock-Token": h["Lock-Token"]})[0], 204)
        self.assertNotIn(new, self.share.busy_paths())

    def test_stays_inside_the_job_files(self):
        for bad in ("/cnc/..%2f..%2fetc%2fpasswd", "/cnc/a/../../x.nc"):
            st, _, _ = self.req("PUT", bad, b"x")
            self.assertIn(st, (403, 409), bad)
        os.symlink("/etc", os.path.join(self.jobs, "out"))
        self.assertEqual(self.req("GET", "/cnc/out/hosts")[0], 403)
        self.assertEqual(self.req("DELETE", "/cnc/")[0], 403)

    def test_off_and_full(self):
        self.bridge.share = None
        self.assertEqual(self.req("PROPFIND", "/cnc/", headers={"Depth": "0"})[0], 404)
        self.assertEqual(self.req("GET", "/api/files")[0], 200)  # upload page unaffected
        self.share.reserve = 1 << 60
        self.bridge.share = self.share
        self.assertEqual(self.req("PUT", "/cnc/x.nc", b"G0\n")[0], 507)
        self.assertEqual(os.listdir(self.jobs), [])

    def test_share_urls(self):
        from ui.settings.network import Network
        net = Network(run=lambda cmd, timeout=20: (0, "2: wlan0    inet 192.168.1.50/24 brd x\n", ""))
        self.assertEqual(net.share_urls(), ["http://192.168.1.50/cnc/"])
        net.web_port = None
        self.assertEqual(net.share_urls(), [])

    def test_files_screen_share_note(self):
        self.assertIsNone(F.share_banner([]))
        title, addr = F.share_banner(["http://192.168.1.50/cnc/"])
        self.assertEqual(title, "Network drive is on")
        self.assertEqual(addr, "http://192.168.1.50/cnc/")


class FolderWatchTests(unittest.TestCase):
    def test_copying_and_watch(self):
        d = tempfile.mkdtemp()
        now = [10000.0]
        w = F.FolderWatch(interval=1.0, clock=lambda: now[0])
        w.prime(d)
        p = os.path.join(d, "a.nc")
        with open(p, "w") as f:
            f.write("G0X1\n")
        os.utime(p, (now[0], now[0]))
        self.assertFalse(w.changed(d))                   # too soon after prime
        now[0] += 1.5
        self.assertTrue(w.changed(d))                    # new file, still settling
        e = F.list_dir(d)[0]
        self.assertTrue(F.copying(e, now=now[0]))
        now[0] += 5
        self.assertFalse(F.copying(e, now=now[0]))
        self.assertTrue(w.changed(d))                    # settled: row turns loadable
        now[0] += 5
        self.assertFalse(w.changed(d))
        self.assertFalse(F.copying(e, now=e.mtime - 3600))   # Pi clock behind: not "copying"


class RestoreRapidsTests(unittest.TestCase):
    # Personal Use style: no G0, rapids written as G1
    SLOW = ["G21 G90", "G1 X0 Y0 F1000", "Z5", "Z1 F300", "Z-1", "X40 F1000", "Y20", "Z5",
            "X10 Y10", "Z1", "Z-1 F300", "X30 F1000", "Z5", "M30"]

    def test_load_with_rapids_shows_and_runs_the_changed_lines(self):
        rig = Rig()
        rp = rig.run_panel
        path = rig.write("slow.nc", self.SLOW)
        self.assertFalse(rp.rapids_default())                    # off the first time
        self.assertIsNone(rp.load(path, rapids=True))
        self.assertTrue(rig.store.get("rapids_last"))            # remembered
        self.assertEqual(len(rp.file.lines), len(self.SLOW))     # line for line
        self.assertEqual(rp.file.lines[8], "G0X10Y10")
        self.assertTrue(any(t.startswith("Rapids restored: ") for t in rp.info()))
        self.assertGreater(rp.file.toolpath.rapid_mm, 0)          # the preview draws them as rapids
        with open(path) as f:
            self.assertEqual(f.read().splitlines(), self.SLOW)   # file untouched
        # without: as written
        rp.load(path, rapids=False)
        self.assertEqual(rp.file.lines, self.SLOW)
        self.assertFalse(rig.store.get("rapids_last"))

    def test_uploads_and_reloads_use_the_last_choice(self):
        rig = Rig()
        rp = rig.run_panel
        path = rig.write("slow.nc", self.SLOW)
        rp.load(path, rapids=True)
        loaded, _ = rp.upload(rig.write("up.nc", self.SLOW), True)
        self.assertTrue(loaded and rp.file.rapids)
        rp.press("reload_yes")
        self.assertTrue(rp.file.rapids)

    def test_setting_turns_it_off(self):
        rig = Rig(rapids_last=True)
        rp = rig.run_panel
        rig.store.set("rapids_enabled", False)
        self.assertFalse(rp.rapids_default())
        rp.load(rig.write("slow.nc", self.SLOW), rapids=True)
        self.assertEqual(rp.file.lines, self.SLOW)
        self.assertEqual(rp.rapids_text(), "")
        self.assertTrue(rig.store.get("rapids_last"))            # choice kept for when it's back on

    def test_program_it_cant_read_is_loaded_as_written(self):
        rig = Rig()
        rp = rig.run_panel
        lines = ["G21 G90", "#1 = 5", "G1 Z#1 F100", "M30"]
        rp.load(rig.write("vars.ngc", lines), rapids=True)
        self.assertEqual(rp.file.lines, lines)
        self.assertTrue(rp.rapids_text().startswith("Rapids not restored: "))


if __name__ == "__main__":
    unittest.main()
