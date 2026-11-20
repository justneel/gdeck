#!/usr/bin/env python3
"""Headless tests for the Run, Files, Probe and Tools logic and the web upload page:
python3 ui/tests/test_screens.py

Everything runs against redline.fake.FakeController; nothing here is a test of the real machine.
"""
import json
import os
import struct
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from redline import protocol as P                        # noqa: E402
from redline.fake import FakeController                  # noqa: E402
from redline.machine import Machine                      # noqa: E402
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
        self.tmp = tempfile.mkdtemp(prefix="rcnc-screens-")
        self.jobs = os.path.join(self.tmp, "gcode")
        os.makedirs(self.jobs)
        self.fake = FakeController()
        self.clock = Clock()
        self.events = []
        self.machine = Machine(self.fake, clock=self.clock, on_event=self._event)
        self.store = Store(os.path.join(self.tmp, "cfg"), rtsx_conf="/nonexistent")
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
    def test_load_checks_every_line(self):
        rig = Rig()
        p = rig.write("bad.nc", ["G0 X1", "G38.2 Z-10", "G1 X2 F100"])
        self.assertIsNone(rig.run_panel.load(p))
        self.assertEqual(len(rig.run_panel.file.errors), 1)
        ok, why = rig.run_panel.can_start()
        self.assertFalse(ok)
        self.assertIn("can't run", why)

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
        path = rig.write("long.nc", ["G1 X%d F100" % i for i in range(300)])
        rig.run_panel.load(path)
        rig.run_panel.set_delete_after_run(True)
        rig.run_panel.start()
        rig.run(3)
        rig.run_panel.abort()
        rig.run(3)
        self.assertEqual(rig.run_panel.last_result, "aborted")
        self.assertTrue(os.path.exists(path))

    def test_hold_and_resume(self):
        rig = Rig()
        rig.run_panel.load(rig.write("long.nc", ["G1 X%d F100" % i for i in range(300)]))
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

    def test_spindle_error_allows_start_with_warning(self):
        rig = Rig()
        rig.run_panel.load(rig.write("job.nc", JOB))
        rig.fake.state = P.MachState.SPINDLE_ERROR
        rig.run(2)
        self.assertTrue(rig.run_panel.can_start()[0])
        self.assertIn("spindle", rig.run_panel.start_warnings()[0].lower())

    def test_rapidchange_jobs_are_refused(self):
        rig = Rig(toolchange_mode=2)
        rig.run_panel.load(rig.write("tc.nc", ["T2 M6", "G0 X1"]))
        self.assertIn("RapidChange", rig.run_panel.start())


class ProbeToolsTests(unittest.TestCase):
    def test_probe_choices_remembered_and_run(self):
        rig = Rig()
        rig.probe.set_mode("Z")
        rig.probe.set_source("workpiece")
        again = ProbePanel(lambda: rig.machine, rig.store)
        self.assertEqual((again.mode, again.source), ("Z", "workpiece"))
        rig.fake.mpos = [100.0, 100.0, -20.0, 0.0]
        rig.fake.contacts = {(2, -1): -30.0}
        self.assertIsNone(rig.probe.start())
        rig.until(lambda: rig.probe.result is not None)
        self.assertTrue(rig.probe.result[0], rig.probe.result)
        self.assertEqual([struct.unpack("<f", p[1:5])[0] for p in rig.fake.sent(0x13)], [0.0])

    def test_hole_center_from_the_panel(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "redline", "tests"))
        from test_routines import round_hole
        rig = Rig()
        rig.probe.set_mode("HOLE")
        self.assertEqual(ProbePanel(lambda: rig.machine, rig.store).mode, "HOLE")
        self.assertFalse(rig.probe.needs_diameter())        # tool diameter optional for a hole
        self.assertIn("hole diameter", rig.probe.start())   # not set yet
        rig.probe.set_hole_diameter(30.0)
        rig.fake.mpos = [50.0, 60.0, -40.0, 0.0]
        rig.fake.contacts = round_hole(52.0, 58.5, 30.0, 0.0)
        self.assertIsNone(rig.probe.start())
        rig.until(lambda: rig.probe.result is not None)
        self.assertTrue(rig.probe.result[0], rig.probe.result)
        self.assertIn("X 30.000 mm, Y 30.000 mm", rig.probe.result[1])
        self.assertEqual([struct.unpack("<f", p[1:5])[0] for p in rig.fake.sent(0x13)], [0.0, 0.0])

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


class ToolModeTests(unittest.TestCase):
    """Setup > Tool > Manual tool changes (ui/tooling.py): table / diameter / none."""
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
        self.assertEqual(rig.tools.tooling.current_text(False), "T1")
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

    def test_diameter_mode_asks_every_time(self):
        rig = Rig(current_tool=3, tool_select="diameter", tool_diameters=[6.35, 3.175],
                  current_diameter=6.35, **self.TC)
        self.assertEqual(rig.tools.tooling.current_text(True), "⌀0.25 in")
        # same T number as before, same diameter: the change still runs
        pr = self._job_change(rig, ["G21", "T3 M6", "G1 X20 F500", "M30"])
        self.assertEqual(pr.title, "Tool change")
        self.assertEqual([b[1] for b in pr.buttons], ["3.175 mm", "6.35 mm", "Abort job"])
        rig.run_panel.press(pr.buttons[1][0])
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertEqual(rig.store.get("current_diameter"), 6.35)
        # from the Tools screen: no tool number asked, diameter picked at the change step
        self.assertIsNone(rig.tools.change_tool())
        rig.until(lambda: rig.tools.waiting() == "clear")
        rig.tools.press("tc_ok")
        rig.until(lambda: rig.tools.waiting() == "change")
        pr = rig.tools.toolchange_prompt(False)
        self.assertEqual(pr.buttons[-1], ("abort", "Stop", "abort"))
        rig.tools.press(pr.buttons[0][0])
        rig.until(lambda: rig.tools.result is not None)
        self.assertEqual(rig.tools.result, (True, "3.175 mm bit is in."))
        self.assertEqual(rig.tools.tooling.current_diameter(), 3.175)

    def test_none_mode_just_changes(self):
        rig = Rig(tool_select="none", **self.TC)
        self.assertEqual(rig.tools.tooling.current_text(False), "")
        pr = self._job_change(rig, ["G21", "M6", "G1 X20 F500", "M30"])   # no T: fine here
        self.assertEqual(pr.buttons[0], ("tc_ok", "Done: new bit is in", "go"))
        self.assertIn("the new bit", pr.text)
        rig.run_panel.press("tc_ok")
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertIsNone(rig.tools.tooling.current_diameter())

    def test_diameter_mode_needs_tracking(self):
        rig = Rig(tool_select="diameter", tool_track_diameter=False)
        self.assertEqual(rig.tools.tooling.mode(), "none")
        self.assertFalse(rig.tools.tooling.probe_uses_diameter())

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
        rig = Rig(tool_select="none")
        self.assertIsNone(rig.probe.ask_diameter()[1])
        rig = Rig(tool_select="table", current_tool=0)
        self.assertIsNone(rig.probe.ask_diameter()[1])
        rig = Rig(tool_select="diameter")
        self.assertEqual(rig.probe.ask_diameter()[1], "Set this diameter on the loaded bit")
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
        rig.run_panel.load(rig.write("long.nc", ["G1 X%d F100" % i for i in range(300)]))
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
            self.assertIn("Send files to the CNC", page)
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


if __name__ == "__main__":
    unittest.main()
