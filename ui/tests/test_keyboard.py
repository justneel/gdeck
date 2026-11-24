#!/usr/bin/env python3
"""Keyboard logic (ui.keyboard): python3 ui/tests/test_keyboard.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from ui.keyboard import KeyboardModel, PAGES   # noqa: E402


def typed(model, *keys):
    for k in keys:
        model.press(k)
    return model.text


class KeyboardTests(unittest.TestCase):
    def test_tool_name_with_fraction_and_inch_mark(self):
        """Owner: '/' and similar couldn't be typed. 1/4" downcut, the Android way."""
        m = KeyboardModel()
        typed(m, "1", "page:?123", "/", "4", '"', "page:abc", "space", *"downcut")
        self.assertEqual(m.text, '1/4" downcut')

    def test_shift_is_one_shot_and_double_tap_locks(self):
        m = KeyboardModel()
        typed(m, "shift", "v", "a")
        self.assertEqual(m.text, "Va")
        typed(m, "shift", "shift", "b", "c", "shift", "d")
        self.assertEqual(m.text, "VaBCd")

    def test_symbols_and_back(self):
        m = KeyboardModel("x")
        typed(m, "page:?123", "page:=\\<", "°", "×", "back", "page:?123", "#", "back", "back")
        self.assertEqual(m.text, "x")

    def test_max_len(self):
        m = KeyboardModel("abc", max_len=4)
        typed(m, "d", "e")
        self.assertEqual(m.text, "abcd")

    def test_every_page_has_a_way_back_and_backspace(self):
        for name, rows in PAGES.items():
            keys = [k for r in rows for k in r]
            self.assertIn("back", keys, name)
            self.assertTrue(any(k.startswith("page:") for k in keys), name)
            self.assertIn("space", keys, name)
        printable = "".join(k for r in PAGES["?123"] + PAGES["=\\<"] for k in r if len(k) == 1)
        for ch in "/\"'#&()-+.,%":
            self.assertIn(ch, printable + ",.-", ch)


class DiameterTests(unittest.TestCase):
    """The tool diameter picker's data (ui.tooling): standard sizes in in or mm, typed values."""

    def test_standard_lists(self):
        from ui import tooling as T
        inch = dict(T.standard_diameters(True))
        self.assertAlmostEqual(inch['1/4"'], 6.35)
        self.assertAlmostEqual(inch['1/8"'], 3.175)
        mm = dict(T.standard_diameters(False))
        self.assertEqual(mm["6 mm"], 6.0)
        self.assertTrue(all(0 < v <= T.MAX_DIAMETER for v in list(inch.values()) + list(mm.values())))

    def test_manual_entry_units_and_match(self):
        from ui import tooling as T
        self.assertAlmostEqual(T.manual_to_mm(0.25, True), 6.35)
        self.assertEqual(T.manual_to_mm(6.0, False), 6.0)
        self.assertTrue(T.same_diameter(6.35, 0.25 * 25.4))
        self.assertFalse(T.same_diameter(6.0, 6.35))


class HelpTests(unittest.TestCase):
    """Long-press help texts (ui/help.py)."""

    def test_lookup(self):
        from ui.help import GENERIC, help_for
        self.assertIn("Homes Z first", help_for("⌂  Home all"))
        self.assertIn("job", help_for("▶  Start"))
        self.assertIn("output", help_for("Dust: ON  (start-up)"))
        self.assertIn("new bit", help_for("Done: T3 is in"))
        self.assertIn("motor", help_for("Reset Z"))
        self.assertIn("Jogs", help_for("X+"))
        self.assertEqual(help_for("Something new"), GENERIC)


if __name__ == "__main__":
    unittest.main()
