#!/usr/bin/env python3
"""Touch input (ui/touch.py) and pinch maths (ui/run/preview.py): python3 ui/tests/test_touch.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from ui.touch import (ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_SLOT, ABS_MT_TRACKING_ID,  # noqa: E402
                      EV_ABS, EV_SYN, TouchState)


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


if __name__ == "__main__":
    unittest.main()
