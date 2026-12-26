#!/usr/bin/env python3
"""Place stock (ui/run/placestock.py, placepanel.py)."""
import math
import os
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
_TMP = tempfile.mkdtemp(prefix="gdeck-place-")
os.environ["GDECK_JOB_DIR"] = os.path.join(_TMP, "gcode")
os.environ["GDECK_TRASH_DIR"] = os.path.join(_TMP, "trash")
os.environ["GDECK_USB_DIRS"] = os.path.join(_TMP, "usb")

from comm.gcode import stock as S                      # noqa: E402
from ui.run.placestock import stops                    # noqa: E402
from ui.tests.test_screens import Rig                  # noqa: E402

# 60 x 40 stock, zero at its front left corner
JOB = ["G21 G90 G17", "(STOCK/BLOCK, 60, 40, 5, 0, 0, 5)", "G0 Z5", "G0 X2 Y36", "G1 Z-1 F300",
       "G1 X58 F1000", "G0 Z5", "M30"]


class StopTests(unittest.TestCase):
    def at(self, offset, rotation=0.0, size=(60, 40, 5)):
        return stops(S.make(size, (0, 0, 5)).corners(rotation), offset, 6.0, [0, 0], [100, 100], 20)

    def test_half_a_bit_outside_the_edges(self):
        found, why = self.at((10, 10))
        self.assertIsNone(why)
        self.assertEqual([(s.name, round(s.x, 6), round(s.y, 6)) for s in found],
                         [("front left", 25, 7), ("front right", 55, 7), ("left", 7, 30)])

    def test_other_edge_when_out_of_reach(self):
        found, _ = self.at((1, 1))
        self.assertEqual([(s.name, round(s.x, 6), round(s.y, 6)) for s in found],
                         [("back left", 16, 44), ("back right", 46, 44), ("right", 64, 21)])

    def test_no_edge_in_reach(self):
        found, why = self.at((1, 10), size=(98, 40, 5))
        self.assertIsNone(found)
        self.assertIn("left and right", why)

    def test_turned_stock(self):
        found, _ = self.at((40, 20), rotation=10)
        c = S.make((60, 40, 5), (0, 0, 5)).corners(10)
        for s, (i, j) in zip(found, ((0, 1), (0, 1), (3, 0))):
            (x0, y0), (x1, y1) = [(x + 40, y + 20) for x, y in (c[i], c[j])]
            away = ((s.x - x0) * (y1 - y0) - (s.y - y0) * (x1 - x0)) / math.hypot(x1 - x0, y1 - y0)
            self.assertAlmostEqual(away, 3.0)             # outside, half a bit


class PlaceTests(unittest.TestCase):
    """Work zero = machine X10 Y10, travel X / Y 0..100, Z -100..0."""

    def setUp(self):
        self.rig = Rig()
        self.rp, self.pl = self.rig.run_panel, self.rig.run_panel.place
        self.rp.tooling.save_tool(1, 6.0)
        self.rig.store.set("current_tool", 1)
        self.rp.load(self.rig.write("a.nc", JOB))
        self.sent = []
        mdi = self.rig.machine.mdi
        self.rig.machine.mdi = lambda line: (self.sent.append(line), mdi(line))[1]

    def arrive(self):
        self.rig.until(lambda: not self.pl.moving())
        self.rig.run(10)
        self.rp.tick()

    def test_the_whole_way(self):
        pl, fake = self.pl, self.rig.fake
        zero = list(fake.offset)
        self.assertIsNone(pl.begin())
        self.assertEqual(self.sent, [])                    # nothing moves before the first tap
        self.assertFalse(self.rp.can_start()[0])
        for i, (x, y) in enumerate(((25, 7), (55, 7), (7, 30))):
            self.assertEqual(pl.next_stop(), i)
            del self.sent[:]
            self.assertIsNone(pl.go(i))
            self.assertTrue(pl.moving())
            self.arrive()
            self.assertEqual(self.sent, ["G90 G53 G0 Z%.4f" % pl.top(),
                                         "G90 G53 G0 X%.4f Y%.4f" % (x, y)])      # up, then over
            self.assertTrue(pl.at_stop())
            self.assertAlmostEqual(fake.mpos[2], pl.top(), places=3)
            fake.mpos[2] = -60.0                           # stepped down by the user
            self.rig.run(10)
            self.rp.tick()
            self.assertTrue(pl.at_stop())
        self.assertIsNone(pl.next_stop())
        del self.sent[:]
        self.assertIsNone(pl.finish())
        self.arrive()
        self.assertEqual(self.sent, ["G90 G53 G0 Z%.4f" % pl.top()])
        self.assertFalse(pl.active())
        self.assertIn("Set Z0", pl.notice)
        self.assertEqual(list(fake.offset), zero)
        self.assertEqual(self.rp.jog_path.points, [])
        self.assertFalse(self.rp.jog_path.paused)
        self.assertTrue(self.rp.can_start()[0])

    def save(self, *zeros):
        self.rig.store.set("saved_zeros", [{"name": n, "pos": p} for n, p in zeros])
        from ui.saved_zeros import SavedZeros
        self.rp.zeros = SavedZeros(self.rig.panel)

    def test_fence_on_the_left(self):
        self.save(("Fence", {"X": 10.0}), ("Other", {"Y": 55.0}))
        fences = self.pl.fences_here()
        self.assertEqual(fences, {"X": ("Fence", "left")})
        self.assertIsNone(self.pl.begin(fences))
        self.assertEqual([(s.edge, s.x, s.y) for s in self.pl.stops], [("front", 40, 7)])
        self.pl.go(0)
        self.arrive()
        self.assertIn("keeping it against Fence (left edge)", self.pl.text())
        self.assertIsNone(self.pl.next_stop())

    def test_fence_at_the_front(self):
        self.save(("Bar", {"Y": 10.0}))
        self.assertIsNone(self.pl.begin(self.pl.fences_here()))
        self.assertEqual([(s.edge, s.x, s.y) for s in self.pl.stops], [("left", 7, 30)])

    def test_fences_on_both_need_no_bit(self):
        self.save(("Corner", {"X": 10.0, "Y": 10.0}))
        self.assertIn("isn't needed", self.pl.begin(self.pl.fences_here()))
        self.assertFalse(self.pl.active())

    def test_zero_away_from_the_edge_is_no_fence(self):
        self.save(("Fence", {"X": 10.0}))
        self.rp.load(self.rig.write("c.nc", [JOB[0], "(STOCK/BLOCK, 60, 40, 5, 30, 0, 5)"] + JOB[2:]))
        self.assertEqual(self.pl.fences_here(), {})
        self.rp.load(self.rig.write("d.nc", [JOB[0], "(STOCK/BLOCK, 60, 40, 5, 60, 0, 5)"] + JOB[2:]))
        self.assertEqual(self.pl.fences_here(), {"X": ("Fence", "right")})

    def test_never_lowers_the_bit(self):
        self.assertLess(self.pl.top(), 0.001)
        self.assertGreater(self.pl.top(), -20)

    def test_inches(self):
        self.rig.machine.mdi("G20")
        self.rig.run(10)
        self.pl.begin()
        self.assertIsNone(self.pl.go(0))
        self.arrive()
        self.assertIn("X0.9843 Y0.2756", self.sent[-1])

    def test_stopped_part_way(self):
        self.pl.begin()
        self.pl.go(0)
        self.pl.stop()
        self.rig.run(20)
        self.rp.tick()
        self.assertTrue(self.pl.active())
        self.assertEqual(len([s for s in self.sent if "X" in s]), 0)      # the rest isn't sent
        self.assertIsNone(self.rp.last_result)                            # not a job's abort
        self.assertEqual(self.pl.next_stop(), 0)
        self.assertTrue(self.rp.jog_path.paused)

    def test_stopped_while_lifting_stays_open(self):
        self.pl.begin()
        self.pl.go(0)
        self.arrive()
        self.pl.finish()
        self.pl.stop()
        self.rig.run(20)
        self.rp.tick()
        self.assertTrue(self.pl.active())

    def test_jogged_away_goes_back_to_the_same_stop(self):
        self.pl.begin()
        self.pl.go(0)
        self.arrive()
        self.rig.fake.mpos[0] += 1
        self.rig.run(10)
        self.assertFalse(self.pl.at_stop())
        self.assertEqual(self.pl.next_stop(), 0)
        self.assertIn("isn't at point 1", self.pl.text())

    def test_refused(self):
        pl = self.pl
        self.rig.machine.status["spindle_on"] = True
        self.assertIn("spindle off", pl.begin())
        self.rig.machine.status["spindle_on"] = False
        self.rp.move.begin()
        self.assertIn("Move job", pl.begin())
        self.rp.move.cancel()
        self.rig.store.set("current_tool", 0)
        self.assertIn("isn't known", pl.begin())
        self.rig.store.set("current_tool", 1)
        self.rp.load(self.rig.write("b.nc", JOB[:1] + JOB[2:]))
        self.assertIn("size", pl.begin())
        self.rp.load(self.rig.write("a.nc", JOB))
        self.assertIsNone(pl.begin())
        self.assertIn("Place stock", self.rp.move.begin())
        self.rig.machine.status["spindle_on"] = True
        self.assertIn("spindle off", pl.go(0))
        self.assertEqual(self.sent, [])
        rig = Rig(homed=False)
        rig.run_panel.tooling.save_tool(1, 6.0)
        rig.store.set("current_tool", 1)
        rig.run_panel.load(rig.write("a.nc", JOB))
        self.assertIn("Home", rig.run_panel.place.begin())

    def test_ends_when_the_zero_or_bit_changes(self):
        self.pl.begin()
        self.rig.panel.zero("X")
        self.rig.run(20)
        self.rp.tick()
        self.assertFalse(self.pl.active())
        self.assertIn("no longer fit", self.pl.notice)
        self.pl.begin()
        self.rp.tooling.save_tool(1, 3.0)
        self.rp.tick()
        self.assertFalse(self.pl.active())


class ScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import gi
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk
            from ui.app import App
            from ui.tests.render_settings import button_labelled, pump
        except (ImportError, ValueError):
            raise unittest.SkipTest("needs GTK")
        cls.pump, cls.find = staticmethod(pump), staticmethod(button_labelled)
        cls.win = Gtk.OffscreenWindow()
        cls.win.set_size_request(1080, 1920)
        cls.app = App(fake=True, store_dir=tempfile.mkdtemp(), window=cls.win, web=False)
        cls.app.store.set("tools", [{"number": 1, "diameter": 6.0, "name": ""}])
        cls.app.store.set("current_tool", 1)
        cls.app.start()
        cls.app.show("run")
        fake = cls.app.conn.link
        fake.homed = [True] * 4
        fake.offset = [10.0, 10.0, -50.0, 0.0]
        cls.path = os.path.join(_TMP, "job.nc")
        with open(cls.path, "w") as f:
            f.write("\n".join(JOB) + "\n")

    @classmethod
    def tearDownClass(cls):
        del cls.app, cls.win

    def settle(self, n=30):
        import time
        for _ in range(n):
            self.app.conn.machine.poll()
            time.sleep(0.002)
        self.app._refresh()
        self.pump()

    def test_fence_is_asked_about(self):
        app, rs = self.app, self.app.run_screen
        self.settle()
        self.assertIsNone(app.run.load(self.path))
        self.settle()
        app.store.set("saved_zeros", [{"name": "Fence", "pos": {"X": 10.0}}])
        for answer, n in (("Yes, use it", 1), ("No, use the bit", 3)):
            rs.place_btn.clicked()
            self.assertFalse(app.run.place.active())
            self.find(app.popups.current, answer).clicked()
            self.pump()
            self.assertEqual(len(app.run.place.stops), n)
            self.assertEqual([b.get_visible() for b in rs.place_panel.stop_btns].count(True), n)
            rs.place_panel.cancel_btn.clicked()
        app.store.set("saved_zeros", [])

    def test_through_the_screen(self):
        app, rs = self.app, self.app.run_screen
        self.settle()
        self.assertIsNone(app.run.load(self.path))
        self.settle()
        self.assertLessEqual(self.win.get_child().get_preferred_width()[0], 1080)
        view = (rs.view.yaw, rs.view.pitch)
        rs.place_btn.clicked()
        self.pump()
        pl, panel = app.run.place, rs.place_panel
        self.assertTrue(pl.active() and panel.get_visible())
        self.assertFalse(rs.controls.get_visible() or rs.move_panel.get_visible()
                         or rs.goto_btn.get_visible())
        self.assertLessEqual(self.win.get_child().get_preferred_width()[0], 1080)
        self.assertEqual(len(rs.view.stops), 3)
        self.assertFalse(panel.down.get_sensitive())       # not beside the stock yet
        for i in range(3):
            self.assertEqual(panel.next_btn.get_label(), "Go to point %d" % (i + 1))
            panel.next_btn.clicked()
            for _ in range(200):
                self.settle(5)
                if pl.at_stop() and panel.down.get_sensitive():
                    break
            self.assertTrue(pl.at_stop() and panel.down.get_sensitive(), pl.text())
        self.assertEqual(panel.next_btn.get_label(), "Lift and finish")
        panel.cancel_btn.clicked()
        self.pump()
        self.assertFalse(pl.active() or panel.get_visible())
        self.assertTrue(rs.controls.get_visible())
        self.assertIsNone(rs.view.stops)
        self.assertEqual((rs.view.yaw, rs.view.pitch), view)


if __name__ == "__main__":
    unittest.main()
