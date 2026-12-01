#!/usr/bin/env python3
"""Headless tests for the Machine screen's MDI (ui/mdi.py): python3 ui/tests/test_mdi.py

Runs MdiModel against comm.controllers.rts.fake.FakeController and checks what goes on the wire.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_machine import Rig                          # noqa: E402

from ui.mdi import HISTORY_MAX, MdiModel                 # noqa: E402


def mdi(rig):
    return MdiModel(rig.panel, rig.store)


def typed(model, keys):
    for k in keys:
        model.press(k)
    return model


class Editing(unittest.TestCase):
    def test_letters_start_words_and_edit_keys(self):
        m = typed(mdi(Rig(homed=True)), ["G", "0", "X", "1", "0", ".", "5", "Y", "-", "3"])
        self.assertEqual(m.text, "G0 X10.5 Y-3")
        m.press("back")
        self.assertEqual(m.text, "G0 X10.5 Y-")
        m.press("space")
        m.press("space")
        self.assertEqual(m.text, "G0 X10.5 Y- ")
        m.press("clear")
        self.assertEqual(m.text, "")

    def test_full_keyboard_text_and_choice_remembered(self):
        rig = Rig(homed=True)
        m = mdi(rig)
        self.assertEqual(m.keyboard(), "gcode")
        m.set_keyboard("full")
        self.assertEqual(mdi(rig).keyboard(), "full")
        m.set_keyboard("nonsense")
        self.assertEqual(m.keyboard(), "gcode")
        m.set_text("g0 x10")
        self.assertEqual(m.text, "G0 X10")
        self.assertIsNone(m.send())
        self.assertEqual(m.history(), ["G0 X10"])


class Sending(unittest.TestCase):
    def test_send_runs_line_and_remembers_it(self):
        rig = Rig(homed=True)
        m = typed(mdi(rig), ["G", "0", "X", "1", "0"])
        self.assertIsNone(m.send())
        self.assertEqual(m.text, "")
        self.assertEqual(m.history(), ["G0 X10"])
        rig.run()
        self.assertIn(">G0X10", [p.decode() for p in rig.sent(0x40)])
        self.assertFalse(m.running())

    def test_bad_line_sends_nothing_and_keeps_text(self):
        rig = Rig(homed=True)
        m = typed(mdi(rig), ["G", "3", "8", ".", "2"])     # probing isn't G-code here
        err = m.send()
        self.assertTrue(err)
        self.assertEqual(m.text, "G38.2")
        self.assertEqual(m.status(), err)
        self.assertEqual(m.history(), [])
        rig.run()
        self.assertEqual(rig.sent(0x40), [])
        m.press("back")
        self.assertEqual(m.error, "")              # editing clears the error

    def test_refused_until_homed_and_connected(self):
        rig = Rig(homed=False)
        m = typed(mdi(rig), ["G", "0", "X", "5"])
        self.assertEqual(m.send(), "Home first")
        self.assertEqual(rig.sent(0x40), [])
        self.assertEqual(mdi(Rig(connected=False)).unavailable(), "Not connected")

    def test_history_dedupes_newest_first_and_caps(self):
        rig = Rig(homed=True)
        m = mdi(rig)
        for i in range(HISTORY_MAX + 3):
            m.recall("G0 X%d" % i)
            self.assertIsNone(m.send())
            rig.run()
        m.recall("G0 X5")
        m.send()
        h = m.history()
        self.assertEqual(len(h), HISTORY_MAX)
        self.assertEqual(h[0], "G0 X5")
        self.assertEqual(h.count("G0 X5"), 1)
        self.assertEqual(h[1], "G0 X%d" % (HISTORY_MAX + 2))
        # remembered in the store (a new model sees it)
        self.assertEqual(mdi(rig).history(), h)

    def test_stop_aborts(self):
        rig = Rig(homed=True)
        m = typed(mdi(rig), ["G", "1", "X", "5", "0", "F", "1", "0", "0"])
        m.send()
        m.stop()
        self.assertTrue(rig.sent(0x03))


if __name__ == "__main__":
    unittest.main()
