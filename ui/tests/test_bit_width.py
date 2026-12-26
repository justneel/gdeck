"""Bit sizes for the preview's "Bit width" (RunPanel.bit_widths), without GTK."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from ui.run.logic import RunPanel  # noqa: E402
from ui.settings.store import Store  # noqa: E402


class FakeMachine:
    program_running = False


class BitWidthTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(self.dir)
        for key, value in (("tool_track_number", True), ("tool_track_diameter", True),
                           ("current_tool", 1),
                           ("tools", [{"number": 1, "diameter": 6.35, "name": ""},
                                      {"number": 2, "diameter": 3.175, "name": ""}])):
            self.store.set(key, value)
        self.machine = None
        self.run_panel = RunPanel(lambda: self.machine, self.store)

    def load(self, *lines, name="a.nc"):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n")
        self.assertIsNone(self.run_panel.load(path))

    JOB = ("G21 G90", "G0 X0 Y0 Z1", "G1 X10 F500", "T2 M6", "G1 X20", "T3 M6", "G1 X30", "T4 M6",
           "G0 X0")

    def test_sizes_come_from_the_tool_list(self):
        self.load(*self.JOB)
        rp = self.run_panel
        self.assertEqual(rp.bit_widths(), {-1: 6.35, 2: 3.175})
        self.assertEqual(rp.unknown_bits(), [3])          # T4 never cuts: not asked for

    def test_typed_size_is_for_this_file_only(self):
        self.load(*self.JOB)
        rp = self.run_panel
        rp.set_preview_bit(3, 0.0)                         # skipped
        self.assertEqual(rp.unknown_bits(), [3])
        rp.set_preview_bit(3, 12.7)
        self.assertEqual(rp.bit_widths()[3], 12.7)
        self.assertEqual(len(self.store.get("tools")), 2)
        self.load(*self.JOB)                               # the same file again keeps it
        self.assertEqual(rp.unknown_bits(), [])
        self.load(*self.JOB, name="b.nc")
        self.assertEqual(rp.unknown_bits(), [3])

    def test_tool_change_in_the_job_keeps_the_first_bits_size(self):
        self.load(*self.JOB)
        rp = self.run_panel
        rp.bit_widths()
        self.machine = FakeMachine()
        self.machine.program_running = True
        self.store.set("current_tool", 2)
        self.assertEqual(rp.bit_widths()[-1], 6.35)
        self.machine.program_running = False
        self.assertEqual(rp.bit_widths()[-1], 3.175)       # what the next run starts with

    def test_nothing_loaded(self):
        self.assertEqual(self.run_panel.bit_widths(), {})
        self.assertEqual(self.run_panel.unknown_bits(), [])


if __name__ == "__main__":
    unittest.main()
