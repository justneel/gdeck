#!/usr/bin/env python3
"""Headless tests for "turn off when not used" (ui/idle.py): python3 ui/tests/test_idle.py"""
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

from comm import protocol as P                                    # noqa: E402
from ui.idle import COUNTDOWN_S, IdleTimer, machine_busy, minutes_error  # noqa: E402
from ui.settings.store import Store                               # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def rig(minutes=30, on=True):
    store = Store(tempfile.mkdtemp(), rtsx_conf="/nonexistent")
    store.set("auto_power_off", on)
    store.set("auto_power_off_min", minutes)
    clock = Clock()
    return IdleTimer(store, clock), clock, store


def machine(state=P.MachState.IDLE, busy=False, spindle=False):
    return types.SimpleNamespace(busy=busy, status={"state": state, "spindle_on": spindle})


class Defaults(unittest.TestCase):
    def test_on_by_default_30_minutes(self):
        store = Store(tempfile.mkdtemp(), rtsx_conf="/nonexistent")
        self.assertTrue(store.get("auto_power_off"))
        self.assertEqual(store.get("auto_power_off_min"), 30)


class Timer(unittest.TestCase):
    def test_asks_after_the_time_then_shuts_down_after_30s(self):
        t, clock, _ = rig(30)
        clock.t += 30 * 60 - 1
        self.assertIsNone(t.tick(False))
        clock.t += 1
        self.assertEqual(t.tick(False), "ask")
        self.assertEqual(t.remaining(), COUNTDOWN_S)
        clock.t += 10.5
        self.assertIsNone(t.tick(False))
        self.assertEqual(t.remaining(), 20)
        clock.t += 19.5
        self.assertEqual(t.tick(False), "shutdown")
        self.assertFalse(t.counting)

    def test_cancel_starts_the_full_time_again(self):
        t, clock, _ = rig(5)
        clock.t += 5 * 60
        self.assertEqual(t.tick(False), "ask")
        t.cancel()
        clock.t += 5 * 60 - 1
        self.assertIsNone(t.tick(False))
        clock.t += 1
        self.assertEqual(t.tick(False), "ask")

    def test_taps_reset_the_clock_but_not_the_countdown(self):
        t, clock, _ = rig(1)
        clock.t += 50
        t.activity()
        clock.t += 50
        self.assertIsNone(t.tick(False))           # 50 s since the tap
        clock.t += 10
        self.assertEqual(t.tick(False), "ask")
        t.activity()                               # a tap on the dialog's shade: not Cancel
        self.assertTrue(t.counting)
        t.activity(cancels=True)                   # gamepad / upload
        self.assertFalse(t.counting)

    def test_busy_machine_holds_the_clock_and_cancels_the_countdown(self):
        t, clock, _ = rig(1)
        clock.t += 3600
        self.assertIsNone(t.tick(True))            # a long job: never asks
        clock.t += 59
        self.assertIsNone(t.tick(False))           # the minute starts when the job ends
        clock.t += 1
        self.assertEqual(t.tick(False), "ask")
        self.assertEqual(t.tick(True), "cancel")
        self.assertFalse(t.counting)

    def test_switched_off(self):
        t, clock, store = rig(1, on=False)
        clock.t += 3600
        self.assertIsNone(t.tick(False))
        store.set("auto_power_off", True)
        clock.t += 60
        self.assertEqual(t.tick(False), "ask")
        store.set("auto_power_off", False)
        self.assertEqual(t.tick(False), "cancel")

    def test_minutes_range(self):
        self.assertIsNone(minutes_error(30))
        self.assertIsNotNone(minutes_error(0))
        self.assertIsNotNone(minutes_error(2.5))
        self.assertIsNotNone(minutes_error(24 * 60 + 1))


class Busy(unittest.TestCase):
    def test_what_counts_as_busy(self):
        self.assertFalse(machine_busy(None))
        self.assertFalse(machine_busy(machine()))
        self.assertFalse(machine_busy(machine(P.MachState.ESTOP)))
        self.assertTrue(machine_busy(machine(busy=True)))            # job (also paused) / routine
        self.assertTrue(machine_busy(machine(P.MachState.CYCLE)))
        self.assertTrue(machine_busy(machine(P.MachState.SYSTEM_CTRL)))  # jogging
        self.assertTrue(machine_busy(machine(spindle=True)))         # manual spindle on


if __name__ == "__main__":
    unittest.main()
