#!/usr/bin/env python3
"""Headless tests for the tool-change animation timeline: python3 ui/tests/test_toolanim.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

from ui.toolanim import LOOP_S, pose  # noqa: E402


class PoseTest(unittest.TestCase):
    def test_starts_with_old_bit_seated_and_new_one_hidden(self):
        p = pose(0.0)
        self.assertEqual(p["old"], (0.0, 0.0, 1.0))
        self.assertEqual(p["new"][2], 0.0)

    def test_old_bit_drops_then_leaves_and_new_one_rises_in(self):
        self.assertEqual(pose(1.7)["old"][1], 1.0)            # fully out
        self.assertEqual(pose(2.7)["old"][2], 0.0)            # gone
        self.assertEqual(pose(2.7)["new"], (0.0, 1.0, 1.0))   # under the spindle, not yet in
        self.assertEqual(pose(4.0)["new"], (0.0, 0.0, 1.0))   # seated

    def test_loops(self):
        self.assertEqual(pose(LOOP_S + 1.0), pose(1.0))


if __name__ == "__main__":
    unittest.main()
