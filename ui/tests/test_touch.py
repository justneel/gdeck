#!/usr/bin/env python3
"""Touch input (ui/touch.py) and pinch maths (ui/run/preview.py): python3 ui/tests/test_touch.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
os.environ["GDECK_HOST"] = "redline-pi"      # the panel and matrix these tests use (host/redline_pi.py)

from ui.touch import (ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_SLOT, ABS_MT_TRACKING_ID,  # noqa: E402
                      EV_ABS, EV_SYN, RotationWatchdog, Touchscreen, TouchState, panel_ids,
                      parse_matrix)

XINPUT_LIST = """\
⎡ Virtual core pointer                    	id=2	[master pointer  (3)]
⎥   ↳ Virtual core XTEST pointer              	id=4	[slave  pointer  (2)]
⎥   ↳ wch.cn TouchScreen                      	id=11	[slave  pointer  (2)]
⎣ Virtual core keyboard                   	id=3	[master keyboard (2)]
    ↳ wch.cn TouchScreen                      	id=12	[slave  keyboard (3)]
"""
IDENTITY_PROPS = "\tCoordinate Transformation Matrix (184):\t1.000000, 0.000000, 0.000000, 0.000000, " \
                 "1.000000, 0.000000, 0.000000, 0.000000, 1.000000\n"
ROTATED_PROPS = "\tCoordinate Transformation Matrix (184):\t0.000000, -1.000000, 1.000000, 1.000000, " \
                "0.000000, 0.000000, 0.000000, 0.000000, 1.000000\n"


class FakeXinput:
    """xinput with one panel (id 11) whose matrix starts as `props`."""
    def __init__(self, props):
        self.props, self.calls = props, []

    def __call__(self, *args):
        self.calls.append(args)
        if args[0] == "--list":
            return XINPUT_LIST
        if args[0] == "list-props":
            return self.props
        if args[0] == "set-prop":
            self.props = ROTATED_PROPS
        return ""


def frame(st, *events):
    out = None
    for code, value in events:
        st.feed(EV_ABS, code, value)
    out = st.feed(EV_SYN, 0, 0)
    return out


class TouchStateTests(unittest.TestCase):
    def test_two_fingers_down_move_up(self):
        st = TouchState(xmax=16383, ymax=9599, width=1080, height=1920)
        t = frame(st, (ABS_MT_SLOT, 0), (ABS_MT_TRACKING_ID, 10), (ABS_MT_POSITION_X, 0),
                  (ABS_MT_POSITION_Y, 9599))
        self.assertEqual(t, {10: (0.0, 0.0)})                 # panel corner -> screen top left
        t = frame(st, (ABS_MT_SLOT, 1), (ABS_MT_TRACKING_ID, 11), (ABS_MT_POSITION_X, 16383),
                  (ABS_MT_POSITION_Y, 0))
        self.assertEqual(t[11], (1080.0, 1920.0))             # opposite corner -> bottom right
        self.assertEqual(len(t), 2)
        t = frame(st, (ABS_MT_SLOT, 0), (ABS_MT_TRACKING_ID, -1))
        self.assertEqual(list(t), [11])                       # first finger lifted


class PinchTests(unittest.TestCase):
    def test_spread_zooms_about_the_midpoint(self):
        try:
            from ui.run.preview import pinch_view
        except ImportError:                                   # no GTK here
            self.skipTest("needs GTK")
        mid = (500.0, 300.0)
        scale, pan = pinch_view(2.0, [0.0, 0.0], (600.0, 300.0), 100.0, (600.0, 300.0), 200.0, mid)
        self.assertEqual(scale, 4.0)
        # the model point under (600, 300) stays there: screen = mid + pan + scale * m
        m = (600.0 - mid[0] - 0.0) / 2.0
        self.assertAlmostEqual(mid[0] + pan[0] + scale * m, 600.0)
        scale, pan = pinch_view(2.0, [0.0, 0.0], (600.0, 300.0), 100.0, (650.0, 320.0), 100.0, mid)
        self.assertEqual((scale, pan), (2.0, [50.0, 20.0]))   # same spread: pans with the fingers


class RotationTests(unittest.TestCase):
    """RTS-X known bug 2: after the panel reconnects, X has it unrotated until something re-rotates."""

    def test_finds_only_the_panel_pointer(self):
        self.assertEqual(panel_ids(XINPUT_LIST), ["11"])

    def test_parses_the_matrix(self):
        self.assertEqual(parse_matrix(IDENTITY_PROPS)[0], 1.0)
        self.assertEqual(parse_matrix(ROTATED_PROPS)[:3], [0.0, -1.0, 1.0])
        self.assertIsNone(parse_matrix("Device Enabled (183):\t1\n"))

    def test_reconnected_panel_is_rotated_again(self):
        x = FakeXinput(IDENTITY_PROPS)
        logs = []
        self.assertEqual(RotationWatchdog(run=x, log=logs.append).check_once(), ["11"])
        self.assertIn(("set-prop", "11", "--type=float", "Coordinate Transformation Matrix",
                       "0", "-1", "1", "1", "0", "0", "0", "0", "1"), x.calls)
        self.assertIn("(ok)", logs[0])

    def test_rotated_panel_is_left_alone(self):
        x = FakeXinput(ROTATED_PROPS)
        self.assertEqual(RotationWatchdog(run=x, log=lambda m: None).check_once(), [])
        self.assertFalse(any(c[0] == "set-prop" for c in x.calls))


class ReconnectTests(unittest.TestCase):
    def test_hangup_closes_and_clears_fingers(self):
        r, w = os.pipe()
        ts = Touchscreen.__new__(Touchscreen)            # without GLib
        ts.listeners, ts.fd, ts.state = [], r, TouchState()
        seen = []
        ts.add_listener(seen.append)
        os.close(w)                                      # device gone: read returns nothing
        self.assertFalse(ts._readable(r, 0))
        self.assertIsNone(ts.fd)
        self.assertEqual(seen, [{}])                     # the preview drops its pinch
        found = []
        ts._open = lambda: found.append(1) or True
        self.assertTrue(ts._reopen())                    # retried by the timer
        self.assertEqual(found, [1])



class HostProfiles(unittest.TestCase):
    def test_generic_computer_has_nothing_to_rotate(self):
        import importlib
        g = importlib.import_module("host.generic")
        self.assertEqual((g.TOUCH_PANELS, g.TOUCH_MATRIX, g.TOUCH_ROTATION), ((), None, None))
        self.assertEqual(TouchState(100, 100, 1080, 1920, rotation=None).to_screen(50, 25),
                         (540.0, 480.0))

    def test_unknown_profile_is_generic(self):
        import host
        old = os.environ.get("GDECK_HOST")
        os.environ["GDECK_HOST"] = "nope"
        try:
            self.assertEqual(host.current().NAME, "generic")
        finally:
            os.environ["GDECK_HOST"] = old

if __name__ == "__main__":
    unittest.main()
