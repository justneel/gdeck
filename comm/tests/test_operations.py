#!/usr/bin/env python3
"""Operation labels from CAM comments, and the Run panel's current operation:
python3 comm/tests/test_operations.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.gcode.operations import operation_at, operations    # noqa: E402

FUSION = [
    "%",
    "(1001)",
    "(T1 D=6.35 CR=0 - ZMIN=-12 - flat end mill)",
    "(T2 D=3.175 CR=0 - ZMIN=-3 - flat end mill)",
    "G90 G94",
    "G17",
    "G21",
    "",
    "(2D Adaptive1)",
    "T1 M6",
    "S18000 M3",
    "G0 X0 Y0",
    "G1 Z-1 F300",
    "(2D Contour1)",
    "G1 X10",
    "(Bore1)",
    "T2 M6",
    "G1 Y10",
    "M30",
]


class OperationsTests(unittest.TestCase):
    def test_fusion_sections_not_header(self):
        self.assertEqual(operations(FUSION),
                         [(9, "2D Adaptive1"), (14, "2D Contour1"), (16, "Bore1")])

    def test_prefixed_labels_anywhere_and_semicolons(self):
        lines = ["( Toolpath: Pocket 1 )", "G21", "G1 X1 ; Operation: Profile 2", "; note"]
        self.assertEqual(operations(lines), [(1, "Pocket 1"), (3, "Profile 2"), (4, "note")])

    def test_inline_comment_on_code_is_not_a_label(self):
        self.assertEqual(operations(["G21", "G1 X1 (fast)", "T3 M6 (T3 D=2)"]), [])

    def test_long_names_are_shortened(self):
        name = operations(["G21", "(" + "x" * 100 + ")"])[0][1]
        self.assertEqual(len(name), 40)
        self.assertTrue(name.endswith("…"))

    def test_operation_at(self):
        ops = operations(FUSION)
        self.assertIsNone(operation_at(ops, 0))
        self.assertIsNone(operation_at(ops, 8))
        self.assertEqual(operation_at(ops, 9), "2D Adaptive1")
        self.assertEqual(operation_at(ops, 15), "2D Contour1")
        self.assertEqual(operation_at(ops, 19), "Bore1")
        self.assertIsNone(operation_at([], 5))


class RunPanelTests(unittest.TestCase):
    def test_current_operation_while_running(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "ui", "tests"))
        from test_screens import Rig                            # noqa: E402
        rig = Rig()
        job = ["G21 G90", "(Rough)", "G0 Z5", "G0 X0 Y0", "G1 Z-1 F300",
               "(Finish)", "G1 X50 F1000", "G1 Y30", "G0 Z5", "M30"]
        rig.run_panel.load(rig.write("ops.nc", job))
        self.assertIsNone(rig.run_panel.operation())             # not running yet
        self.assertIsNone(rig.run_panel.start())
        seen = set()
        rig.until(lambda: (seen.add(rig.run_panel.operation()),
                           rig.run_panel.last_result == "complete")[1])
        self.assertTrue({"Rough", "Finish"} <= seen, seen)
        self.assertIsNone(rig.run_panel.operation())             # finished


if __name__ == "__main__":
    unittest.main()
