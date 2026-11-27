#!/usr/bin/env python3
"""Headless tests for ui/gcode_edit.py (typing several G-code lines, job G-code from a file):
python3 ui/tests/test_gcode_edit.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_screens import JOB, Rig                      # noqa: E402

from ui.gcode_edit import LinesModel, keyboard, resolve_job_gcode, type_key  # noqa: E402
from ui.mdi import MdiModel                             # noqa: E402
from ui.settings.editor import Editor                   # noqa: E402


def typed(m, keys):
    for k in keys:
        m.press(k)
    return m


class Lines(unittest.TestCase):
    def test_enter_starts_a_new_line(self):
        m = typed(LinesModel(), list("M64P2") + ["enter"] + list("G4P1"))
        self.assertEqual(m.lines, ["M64 P2", "G4 P1"])
        self.assertEqual(m.result(), ["M64 P2", "G4 P1"])

    def test_tap_a_line_edit_insert_and_remove(self):
        m = LinesModel(["G0 Z5", "M65 P2"])
        self.assertEqual(m.cur, 1)
        m.select(0)
        typed(m, ["enter"] + list("G4P1"))
        self.assertEqual(m.lines, ["G0 Z5", "G4 P1", "M65 P2"])
        typed(m, ["clear", "back"])              # empty line + ⌫ removes it
        self.assertEqual(m.lines, ["G0 Z5", "M65 P2"])
        self.assertEqual(m.cur, 0)
        m.delete(1)
        self.assertEqual(m.lines, ["G0 Z5"])
        m.delete(0)
        self.assertEqual(m.lines, [""])
        self.assertEqual(m.result(), [])

    def test_full_keyboard_text_is_upper_case(self):
        m = LinesModel()
        m.set_text("m64 p2")
        self.assertEqual(m.text, "M64 P2")

    def test_same_typing_and_keyboard_choice_as_mdi(self):
        rig = Rig()
        mdi = MdiModel(rig.panel, rig.store)
        mdi.set_keyboard("full")
        self.assertEqual(keyboard(rig.store), "full")
        self.assertEqual(type_key("G0", "X"), "G0 X")
        self.assertEqual(typed(mdi, ["clear", "G", "0", "X"]).text, "G0 X")


class FromFile(unittest.TestCase):
    def test_copy_once_vs_always_use_file(self):
        rig = Rig()
        ed = Editor(rig.store)
        path = rig.write("boot.nc", ["%", "(dust boot down)", "M64 P2", "", "%"])
        self.assertIsNone(ed.set_job_gcode_file("start", path))
        self.assertEqual(ed.job_gcode_file("start"), path)
        self.assertEqual(ed.job_gcode("start"), ["(dust boot down)", "M64 P2"])
        with open(path, "w") as f:                  # the file changes: the next job sees it
            f.write("M64 P3\n")
        self.assertEqual(resolve_job_gcode(rig.store.get("job_gcode"))[0]["start"], ["M64 P3"])
        rig.run_panel.load(rig.write("j.nc", JOB))
        self.assertIsNone(rig.run_panel.start())
        rig.until(lambda: rig.run_panel.last_result == "complete")
        self.assertEqual(rig.fake.executed[0], "M64P3")
        # typed / copied lines replace the link
        self.assertIsNone(ed.set_job_gcode("start", ["M64 P3"]))
        self.assertIsNone(ed.job_gcode_file("start"))

    def test_bad_or_missing_file(self):
        rig = Rig()
        ed = Editor(rig.store)
        self.assertIn("M6", ed.set_job_gcode_file("start", rig.write("t.nc", ["T2 M6"])))
        path = rig.write("gone.nc", ["M64 P2"])
        self.assertIsNone(ed.set_job_gcode_file("end", path))
        os.remove(path)
        rig.run_panel.load(rig.write("j.nc", JOB))
        self.assertTrue(any("gone.nc" in str(e) for e in rig.run_panel.file.errors))
        self.assertIsNotNone(rig.run_panel.start())    # won't start without its job G-code


class MacroLines(unittest.TestCase):
    def test_typed_lines_and_linked_file(self):
        from ui.macros import Macros
        rig = Rig()
        m = Macros(rig.store, lambda: rig.machine, rig.jobs)
        self.assertIn("Not saved", m.save_typed(0, ["G41"]))
        self.assertIsNone(m.save_typed(0, ["G53 G0 Z0", "", "G53 G0 X0 Y0"]))
        self.assertEqual(m.lines(0), ["G53 G0 Z0", "G53 G0 X0 Y0"])
        path = rig.write("park.nc", ["G53 G0 Z0"])
        self.assertIsNone(m.link(1, path))
        self.assertEqual(m.all()[1][2], path)            # runs the file itself
        self.assertIsNone(m.run(1))
        rig.until(lambda: not rig.machine.busy)
        self.assertEqual(rig.fake.executed[-1], "G53G0Z0")
        self.assertIsNone(m.save_typed(1, []))           # emptied = cleared
        self.assertIsNone(m.all()[1][2])


if __name__ == "__main__":
    unittest.main()
