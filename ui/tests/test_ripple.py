"""ui/ripple.py timing (no GTK)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from ui.ripple import ALPHA, EXPAND_S, FADE_S, QUICK_EXPAND_S, Ripple  # noqa: E402


class RippleTiming(unittest.TestCase):
    def test_grows_from_the_touch_to_the_farthest_corner(self):
        r = Ripple(10, 10, 200, 100, 0.0)
        self.assertAlmostEqual(r.full, (190 ** 2 + 90 ** 2) ** 0.5)
        self.assertEqual(r.state(0.0)[0], 0.0)
        mid = r.state(EXPAND_S / 2)[0]
        self.assertTrue(0 < mid < r.full)
        self.assertAlmostEqual(r.state(EXPAND_S)[0], r.full)

    def test_stays_while_held_then_fades(self):
        r = Ripple(50, 50, 100, 100, 0.0)
        self.assertEqual(r.state(5.0)[1], ALPHA)          # finger still down
        self.assertFalse(r.done(5.0))
        r.release(5.0)
        self.assertLess(r.state(5.0 + FADE_S / 2)[1], ALPHA)
        self.assertTrue(r.done(5.0 + FADE_S))

    def test_quick_tap_still_plays_the_whole_ripple(self):
        r = Ripple(50, 50, 100, 100, 0.0)
        r.release(0.03)                                    # a tap
        grown = 0.03 + (1 - 0.03 / EXPAND_S) * QUICK_EXPAND_S
        self.assertAlmostEqual(r.state(grown)[0], r.full)
        self.assertEqual(r.state(grown)[1], ALPHA)         # full size before it fades
        self.assertFalse(r.done(grown + FADE_S / 2))
        self.assertTrue(r.done(grown + FADE_S))


if __name__ == "__main__":
    unittest.main()
