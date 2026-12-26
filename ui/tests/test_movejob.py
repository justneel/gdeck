#!/usr/bin/env python3
"""Move job (ui/run/movejob.py, movepanel.py and the preview's sliding)."""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
_TMP = tempfile.mkdtemp(prefix="gdeck-move-")
os.environ["GDECK_JOB_DIR"] = os.path.join(_TMP, "gcode")
os.environ["GDECK_TRASH_DIR"] = os.path.join(_TMP, "trash")
os.environ["GDECK_USB_DIRS"] = os.path.join(_TMP, "usb")

from ui.tests.test_screens import Rig                  # noqa: E402

# 60 x 40 stock, zero at its front left corner; cut along its back edge
JOB = ["G21 G90 G17", "(STOCK/BLOCK, 60, 40, 5, 0, 0, 5)", "G0 Z5", "G0 X2 Y36", "G1 Z-1 F300",
       "G1 X58 F1000", "G0 Z5", "M30"]
HOLES = {"defaults": {"hole_d": 6, "head_d": 13, "head_h": 3},
         "grids": [{"origin": [30, 20], "pitch": 20, "cols": 4, "rows": 4}]}


def holes_in(directory):
    with open(os.path.join(directory, "holes.json"), "w") as f:
        json.dump(HOLES, f)


class MoveJobTests(unittest.TestCase):
    """Work zero = machine X10 Y10, travel 0..100."""

    def setUp(self):
        self.rig = Rig()
        holes_in(self.rig.store.dir)
        self.rp, self.mv = self.rig.run_panel, self.rig.run_panel.move
        self.rp.tooling.save_tool(1, 6.0)
        self.rig.store.set("current_tool", 1)
        self.rp.load(self.rig.write("a.nc", JOB))

    def ticks(self, n=20):
        for _ in range(n):
            self.rig.run(1)
            self.rp.tick()

    def test_save_sets_xy_only_and_moves_nothing(self):
        fake, mv = self.rig.fake, self.mv
        fake.mpos[:3] = [70.0, 33.0, -20.0]
        self.ticks()
        before, z = list(fake.mpos), fake.offset[2]
        self.assertIsNone(mv.begin())
        mv.set_moved(12.5, 5)
        mv.step(0, -1)
        self.assertEqual((fake.offset[0], fake.offset[1]), (10, 10))      # nothing sent yet
        self.assertIsNone(mv.save())
        self.assertTrue(mv.saving())
        self.ticks()
        self.assertFalse(mv.active())
        self.assertEqual(mv.notice, "")
        self.assertAlmostEqual(fake.offset[0], 22.5, places=3)
        self.assertAlmostEqual(fake.offset[1], 14.0, places=3)
        self.assertEqual((fake.offset[2], list(fake.mpos)), (z, before))
        self.assertTrue(self.rp.can_start()[0])

    def test_save_in_inches(self):
        self.rig.machine.mdi("G20")
        self.ticks()
        self.assertEqual(self.rp._units(), "in")
        self.mv.begin()
        self.mv.set_moved(7, 3)
        self.assertIsNone(self.mv.save())
        self.ticks()
        self.assertFalse(self.mv.active())
        self.assertEqual(self.mv.notice, "")
        self.assertAlmostEqual(self.rig.fake.offset[0], 17, places=2)

    def test_cancel_puts_the_screws_back(self):
        bh = self.rp.bedholes
        a, b = bh.map().by_id["30,20"], bh.map().by_id["50,20"]
        bh.set_screw(a, True)
        self.mv.begin()
        self.mv.toggle_screw(a), self.mv.toggle_screw(b)
        self.assertEqual(bh.screwed_ids(), [b.id])
        self.mv.cancel()
        self.assertEqual(bh.screwed_ids(), [a.id])
        self.assertEqual(self.mv.moved(), (0, 0))

    def test_saved_zero_holds_its_axis(self):
        mv = self.mv
        mv.begin()
        mv.hold("Fence", {"X": 25.0})
        self.assertEqual(mv.pos, (25, 10))
        mv.set_moved(3, 4)
        mv.step(1, 1)
        self.assertEqual(mv.pos, (25, 15))
        mv.release("X")
        mv.step(1, 0)
        self.assertEqual(mv.pos, (26, 15))
        mv.hold("Corner", {"X": 25.0, "Y": 12.0})
        self.assertIsNone(mv.save())
        self.ticks()
        self.assertFalse(mv.active() or mv.held)
        self.assertAlmostEqual(self.rig.fake.offset[0], 25, places=3)
        self.assertAlmostEqual(self.rig.fake.offset[1], 12, places=3)

    def test_usable_holes_follow_the_job(self):
        self.mv.begin()
        # stock covers machine 10..70 x 10..50, cut at Y46; keep-out 6.5 + 3 + 2 below it: Y34.5
        self.assertEqual(self.mv.usable(), (frozenset({"30,20", "50,20"}), ""))
        self.mv.set_moved(0, 10)                          # cut at Y56, stock 20..60
        self.assertEqual(self.mv.usable()[0], frozenset({"30,40", "50,40"}))
        self.mv.dragging = True
        self.assertEqual(self.mv.usable()[0], frozenset())

    def test_no_guess_without_stock_or_bit_size(self):
        self.rp.load(self.rig.write("b.nc", JOB[:1] + JOB[2:]))
        self.mv.begin()
        ids, why = self.mv.usable()
        self.assertFalse(ids)
        self.assertIn("stock's size", why)
        self.rp.load(self.rig.write("a.nc", JOB))
        self.assertFalse(self.mv.active())                # loading a file ends it
        self.rig.store.set("current_tool", 0)
        self.mv.begin()
        ids, why = self.mv.usable()
        self.assertFalse(ids)
        self.assertIn("isn't known", why)

    def test_warnings_are_for_the_planned_place(self):
        bh = self.rp.bedholes
        bh.set_screw(bh.map().by_id["50,60"], True)
        self.assertIsNone(self.rp.screw_problem())
        self.mv.begin()
        self.mv.set_moved(0, 10)
        self.assertIn("X50.0 Y60.0", self.rp.screw_problem())
        self.assertIsNone(self.rp.travel_problem())
        self.mv.set_moved(50, 0)
        self.assertIn("past the + end", self.rp.travel_problem())
        self.assertIsNone(self.rp.screw_problem())
        self.assertEqual(self.rp.can_start(), (False, "Finish or cancel Move job first."))
        self.mv.cancel()
        self.assertIsNone(self.rp.travel_problem())

    def test_zero_changed_elsewhere_ends_it(self):
        self.mv.begin()
        self.assertIsNone(self.rig.panel.zero(["X"]))
        self.ticks()
        self.assertFalse(self.mv.active())
        self.assertIn("changed somewhere else", self.mv.notice)

    def test_no_confirmation_is_reported(self):
        self.mv.begin()
        self.mv.set_moved(5, 5)
        self.rig.machine.mdi = lambda line: None           # never reaches the controller
        self.assertIsNone(self.mv.save())
        self.mv.cancel()                                   # not while saving
        self.assertTrue(self.mv.active())
        self.rig.clock.t += 6
        self.mv.tick()
        self.assertFalse(self.mv.active())
        self.assertIn("didn't confirm", self.mv.notice)

    def test_refused(self):
        self.rp.rotation.set(2.0, "front", 50, self.rig.machine.work_offset)
        self.assertIn("rotation", self.mv.begin())
        rig = Rig(homed=False)
        rig.run_panel.load(rig.write("a.nc", JOB))
        self.assertIn("Home", rig.run_panel.move.begin())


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
        store = tempfile.mkdtemp()
        holes_in(store)
        cls.app = App(fake=True, store_dir=store, window=cls.win, web=False)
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
        for _ in range(n):
            self.app.conn.machine.poll()
        self.app._refresh()
        self.pump()

    def setUp(self):
        self.app.run.move.cancel()
        self.settle()
        self.assertIsNone(self.app.run.load(self.path))
        self.settle()
        self.rs = self.app.run_screen
        self.rs.move_btn.clicked()
        self.pump()
        self.assertTrue(self.app.run.move.active())

    def draw(self):
        import cairo
        v = self.rs.view
        w, h = v.get_allocated_width(), v.get_allocated_height()
        s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
        v._draw(v, cairo.Context(s))
        return bytes(s.get_data())

    def test_controls_swap_and_come_back(self):
        rs = self.rs
        self.assertTrue(rs.move_panel.get_visible())
        self.assertFalse(rs.controls.get_visible() or rs.file_section.get_visible()
                         or rs.move_btn.get_visible())
        self.assertLessEqual(self.win.get_child().get_preferred_width()[0], 1080)
        self.find(rs.move_panel, "Cancel").clicked()
        self.pump()
        self.assertFalse(rs.move_panel.get_visible())
        self.assertTrue(rs.controls.get_visible() and rs.file_section.get_visible()
                        and rs.move_btn.get_visible())
        self.assertIsNone(rs.view.move)

    def test_slide_then_use(self):
        v, mv = self.rs.view, self.app.run.move
        v._drag_begin(None, 0, 0)
        v._drag_update(None, 20 * v.scale, -5 * v.scale)     # right and up on screen = +X +Y
        self.assertAlmostEqual(mv.moved()[0], 20)
        self.assertAlmostEqual(mv.moved()[1], 5)
        self.assertTrue(mv.dragging)
        self.app._refresh()
        v._gesture_end()
        self.assertFalse(mv.dragging)
        self.assertIn("+20.00 mm", self.rs.move_panel.values[0].get_label())
        self.find(self.rs.move_panel, "Use this position").clicked()
        for _ in range(4):
            self.settle()
        self.assertFalse(mv.active())
        self.assertAlmostEqual(self.app.conn.machine.work_offset[0], 30, places=2)
        self.assertFalse(self.rs.move_panel.get_visible())
        self.app.conn.link.offset[:2] = [10.0, 10.0]
        self.settle()

    def test_saved_zero_from_the_panel(self):
        rs, mv = self.rs, self.app.run.move
        p = rs.move_panel
        self.app.store.set("saved_zeros", [])
        p.zeros_btn.clicked()
        self.find(self.app.popups.current, "OK").clicked()
        self.app.store.set("saved_zeros", [{"name": "Fence", "pos": {"X": 22.0}}])
        p.zeros_btn.clicked()
        self.find(self.app.popups.current, "Fence · X").clicked()
        self.pump()
        self.assertEqual(mv.pos, (22, 10))
        self.assertIn("X stays at Fence.", p.where.get_text())
        self.assertFalse(p.nudges["X"][0].get_sensitive())
        self.assertTrue(p.nudges["Y"][0].get_sensitive())
        self.assertLessEqual(self.win.get_child().get_preferred_width()[0], 1080)
        v = rs.view
        v._drag_begin(None, 0, 0)
        v._drag_update(None, 20 * v.scale, -5 * v.scale)
        self.assertAlmostEqual(v.move[0], 12)                # only Y follows the finger
        self.assertAlmostEqual(v.move[1], 5)
        v._gesture_end()
        p.zeros_btn.clicked()
        self.find(self.app.popups.current, "Release X (Fence)").clicked()
        self.assertEqual(mv.held, {})

    def test_second_finger_undoes_the_slide(self):
        v, mv = self.rs.view, self.app.run.move
        v._drag_begin(None, 0, 0)
        v._drag_update(None, 60, 0)
        v._slide_undo()
        self.assertEqual(mv.moved(), (0, 0))
        self.assertFalse(mv.dragging)
        v._gesture_end()

    def test_tap_marks_a_screw(self):
        v, bh = self.rs.view, self.app.run.bedholes
        v.on_hole(bh.map().by_id["30,20"])
        self.assertEqual(bh.screwed_ids(), ["30,20"])
        self.assertIsNone(self.app.popups.current)

    def test_shifted_layer_looks_like_a_fresh_drawing(self):
        v, mv = self.rs.view, self.app.run.move
        self.draw()
        mv.set_moved(round(10 * v.scale) / v.scale, 0)       # whole pixels: no rounding
        self.rs.refresh()
        layer = v._layer
        self.assertTrue(layer[4])
        shifted = self.draw()
        self.assertIs(v._layer, layer)
        v._layer = None
        fresh = self.draw()
        far = sum(abs(a - b) > 40 for a, b in zip(shifted, fresh))
        self.assertLess(far, len(fresh) // 2000)

    def test_zoomed_in_draws_again_when_the_finger_lifts(self):
        v = self.rs.view
        v.scale *= 6
        self.draw()
        layer = v._layer
        self.assertFalse(layer[4])
        v._drag_begin(None, 0, 0)
        v._drag_update(None, 80, 0)
        self.draw()
        self.assertIs(v._layer, layer)
        v._gesture_end()
        self.draw()
        self.assertIsNot(v._layer, layer)

    def test_rotation_asks_first(self):
        self.app.run.move.cancel()
        rot = self.app.run.rotation
        rot.set(3.0, "front", 50, self.app.conn.machine.work_offset)
        self.settle()
        self.rs.move_btn.clicked()
        self.assertFalse(self.app.run.move.active())
        self.find(self.app.popups.current, "Clear and move").clicked()
        self.pump()
        self.assertTrue(self.app.run.move.active())
        self.assertFalse(rot.active())
        self.assertEqual(self.app.run.file.rotation, 0)


if __name__ == "__main__":
    unittest.main()
