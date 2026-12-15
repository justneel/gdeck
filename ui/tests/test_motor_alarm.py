#!/usr/bin/env python3
"""When the motor error dialog may change (ui/motor_alarm.py): python3 ui/tests/test_motor_alarm.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from ui.motor_alarm import (AFTER_RESET_S, MAX_WAIT_S, QUIET_S, MotorAlarmSettle)   # noqa: E402


class SettleTests(unittest.TestCase):
    def setUp(self):
        self.t = [100.0]
        self.s = MotorAlarmSettle(lambda: self.t[0])

    def test_nothing_pending_is_never_due(self):
        self.assertFalse(self.s.pending() or self.s.due())

    def test_a_flicker_is_waited_out_as_one_event(self):
        # X, Y, Z pulsing within a second after a reset (2026-12-14): one dialog at the end.
        for _ in range(5):
            self.s.changed()
            self.t[0] += 0.3
            self.assertFalse(self.s.due())
        self.t[0] += QUIET_S
        self.assertTrue(self.s.due())
        self.s.done()
        self.assertFalse(self.s.pending())

    def test_waits_longer_just_after_a_reset(self):
        self.s.reset_sent()
        self.t[0] += 2.0
        self.s.changed()
        self.t[0] += QUIET_S + 0.1
        self.assertFalse(self.s.due())
        self.t[0] += AFTER_RESET_S
        self.assertTrue(self.s.due())

    def test_endless_flicker_still_shows(self):
        end = self.t[0] + MAX_WAIT_S + 1
        while self.t[0] < end:
            self.s.changed()
            self.t[0] += 0.2
        self.assertTrue(self.s.due())

    def test_unknown_is_remembered_until_done(self):
        self.s.changed()
        self.s.changed(unknown=True)
        self.s.changed()
        self.t[0] += QUIET_S
        self.assertTrue(self.s.due())
        self.assertTrue(self.s.done())
        self.assertFalse(self.s.unknown)


if __name__ == "__main__":
    unittest.main()
