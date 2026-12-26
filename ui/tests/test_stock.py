#!/usr/bin/env python3
"""The loaded file's stock on the Run screen (ui/stock.py, RunPanel), and its box in the preview."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
_TMP = tempfile.mkdtemp(prefix="gdeck-stock-")
os.environ["GDECK_JOB_DIR"] = os.path.join(_TMP, "gcode")
os.environ["GDECK_TRASH_DIR"] = os.path.join(_TMP, "trash")
os.environ["GDECK_USB_DIRS"] = os.path.join(_TMP, "usb")

from comm import params as PARAMS                      # noqa: E402
from comm.gcode import stock as S                      # noqa: E402
from comm.gcode.bedholes import Hole                   # noqa: E402
from ui.run.logic import RunPanel                      # noqa: E402
from ui.settings.store import Store                    # noqa: E402
from ui.stock import KEEP, StockEntries, StockForm     # noqa: E402

JOB = ["G21 G90 G17", "(STOCK/BLOCK, 100, 60, 18, 0, 0, 18)", "G0 Z5", "G0 X10 Y10", "G1 Z-19.5 F300",
       "G1 X90 F1000", "G1 Y50", "G0 Z5", "M30"]


class RunPanelTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(self.dir)
        self.run_panel = RunPanel(lambda: None, self.store)

    def load(self, lines, name="a.nc"):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n")
        self.assertIsNone(self.run_panel.load(path))

    def test_from_the_file(self):
        self.load(JOB)
        rp = self.run_panel
        self.assertEqual(rp.stock(), S.make((100, 60, 18), (0, 0, 18)))
        self.assertIn("Stock 100 × 60 × 18 mm (from the file)", rp.info())

    def test_unknown_stock_checks_nothing(self):
        self.load(JOB[:1] + JOB[2:])
        rp = self.run_panel
        self.assertIsNone(rp.stock())
        self.assertIsNone(rp.overcut_problem())
        self.assertFalse([t for t in rp.info() if "Stock" in t])

    def test_entered_wins_is_per_file_and_survives_a_restart(self):
        self.load(JOB)
        mine = S.make((120, 60, 19), (60, 30, 19))
        self.run_panel.set_stock(mine)
        self.run_panel = RunPanel(lambda: None, Store(self.dir))
        self.load(JOB)
        rp = self.run_panel
        self.assertEqual((rp.stock(), rp.stock_source()), (mine, "entered"))
        self.load(JOB, "b.nc")
        self.assertEqual(rp.stock_source(), "from the file")
        self.load(JOB)
        rp.set_stock(None)
        self.assertEqual((rp.stock().size, rp.stock_source()), ((100, 60, 18), "from the file"))

    def test_overcut_warns_past_the_parameter(self):
        self.load(JOB)                                      # 1.5 mm below
        rp = self.run_panel
        text = rp.overcut_problem()
        self.assertEqual(text, "Cuts 1.50 mm below the stock (line 5, the bit in the spindle). "
                               "Your limit is 1 mm.")
        self.assertIn(text, rp.start_warnings())
        self.store.set(PARAMS.STORE_KEY, {"stock.overcut": 2.0})
        self.assertIsNone(rp.overcut_problem())

    def test_screw_heads_sit_on_the_stock(self):
        self.store.set("bedholes_z0", "bed")
        self.store.set("bedholes_stock_thickness", 12.0)
        rp = self.run_panel
        self.load(JOB[:1] + JOB[2:])
        self.assertEqual(rp.bedholes.base_z(), 12.0)        # not known: Setup's
        rp.set_stock(S.make((100, 60, 18), (0, 0, 0)))
        self.assertEqual(rp.bedholes.base_z(), 18.0)

    def test_deeper_pass_keeps_the_stock(self):
        rp = self.run_panel
        self.load(JOB[:1] + JOB[2:])
        mine = S.make((100, 60, 18), (0, 0, 18))
        rp.set_stock(mine)
        path, why = rp.make_final_pass(0.5)
        self.assertIsNone(why)
        self.assertEqual(rp.stock(), mine)

    def test_hole_job_carries_the_stock(self):
        from ui.tests.test_screens import Rig
        rig = Rig()
        rp = rig.run_panel
        rp.load(rig.write("job.nc", JOB))
        _path, kind, why = rp.hole_job(Hole(40, 30, 6, "M6", 13, 3), 6.0, 20.0, 6.0)
        self.assertEqual((kind, why), ("drill", None))
        self.assertEqual((rp.stock().size, rp.stock_source()), ((100, 60, 18), "from the file"))
        self.assertIn("Cuts 2.00 mm below", rp.overcut_problem())

    def test_entries_are_limited(self):
        e = StockEntries(self.store)
        for i in range(KEEP + 5):
            e.set("f%d" % i, S.make((1, 1, 1), (0, 0, 0)))
        self.assertEqual(len(self.store.get("stock_entries")), KEEP)
        self.assertIsNone(e.get("f0"))
        self.assertIsNotNone(e.get("f%d" % (KEEP + 4)))


class FormTests(unittest.TestCase):
    def test_nothing_is_filled_in(self):
        f = StockForm(None, "mm")
        self.assertEqual({f.text(k) for k in f.KEYS}, {"Tap to set"})
        for key, v in (("sx", 100), ("sy", 50), ("sz", 18)):
            self.assertTrue(f.problem())
            f.set(key, v)
        self.assertIn("X0 Y0", f.problem())
        f.pick(0, 0.5), f.pick(1, 0.0)
        self.assertIn("Z0", f.problem())
        f.pick(2, 1.0)
        self.assertEqual(f.stock(), S.make((100, 50, 18), (50, 0, 18)))

    def test_a_picked_point_follows_the_size_and_a_typed_one_stays(self):
        f = StockForm(S.make((100, 50, 18), (50, 7, 18)), "mm")
        self.assertEqual(f.spot, [0.5, None, 1.0])
        f.set("sx", 200), f.set("sy", 80), f.set("sz", 12)
        self.assertEqual(f.origin, [100, 7, 12])
        f.pick(1, 1.0)
        self.assertEqual(f.origin[1], 80)

    def test_point_before_the_size(self):
        f = StockForm(None, "mm")
        f.pick(0, 1.0)
        f.set("sx", 30)
        self.assertEqual(f.origin[0], 30)

    def test_inches_and_refusals(self):
        f = StockForm(None, "in")
        f.set("sx", 4)
        self.assertAlmostEqual(f.size[0], 101.6)
        self.assertEqual(f.text("sx"), "4 in")
        self.assertIn("more than 0", f.set("sx", 0))
        self.assertAlmostEqual(f.size[0], 101.6)
        self.assertIsNone(f.set("ox", -0.5))                # zero beside the stock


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
        cls.app.start()
        cls.app.show("run")
        cls.path = os.path.join(_TMP, "job.nc")

    @classmethod
    def tearDownClass(cls):
        del cls.app, cls.win                                # freed now, not while Python exits

    def load(self, lines):
        with open(self.path, "w") as f:
            f.write("\n".join(lines) + "\n")
        self.assertIsNone(self.app.run.load(self.path))
        self.app.run_screen.refresh()
        self.pump()

    def click(self, root, label):
        b = self.find(root, label)
        self.assertIsNotNone(b, label)
        b.clicked()
        self.pump()

    def test_box_from_the_file_hide_and_fit(self):
        self.load(JOB)
        rs = self.app.run_screen
        corners, z0, z1 = rs.view.stock
        self.assertEqual((corners[0], corners[2], z0, z1), ((0, 0), (100, 60), -18, 0))
        self.assertTrue(rs.stock_show_btn.get_visible())
        rs.view.set_view("top")
        a, b, c, d, e, kx, ky = rs.view._projector()
        for x, y in corners:                                # all of it on screen
            self.assertTrue(0 < a * x + b * y + kx < rs.view.get_allocated_width())
            self.assertTrue(0 < c * x + d * y + ky < rs.view.get_allocated_height())
        rs.stock_show_btn.clicked()
        self.assertIsNone(rs.view.stock)
        rs.stock_show_btn.clicked()
        self.assertIsNotNone(rs.view.stock)
        self.assertIn("below the stock", rs.problems.get_text())
        self.load(JOB[:1] + JOB[2:])                        # no comment: nothing drawn
        self.assertIsNone(rs.view.stock)
        self.assertFalse(rs.stock_show_btn.get_visible())

    def test_turned_with_the_stock_rotation(self):
        self.load(JOB)
        rs = self.app.run_screen
        self.app.run.file.rotation = 90.0
        rs._show_stock()
        self.assertAlmostEqual(rs.view.stock[0][1][1], 100)
        self.assertAlmostEqual(rs.view.stock[0][1][0], 0)

    def test_enter_it_on_the_card(self):
        self.load(JOB[:1] + JOB[2:])
        rs, pop = self.app.run_screen, self.app.popups
        form = self.app.run.stock_form()
        rs._stock_form(form, self.path)
        self.click(pop.current, "Use")                      # nothing set yet: says what's missing
        self.click(pop.current, "OK")
        for k, v in (("sx", 100), ("sy", 60), ("sz", 18)):
            form.set(k, v)
        self.click(pop.current, "Center")
        self.click(pop.current, "Top")
        self.click(pop.current, "Use")
        self.assertEqual(self.app.run.stock(), S.make((100, 60, 18), (50, 30, 18)))
        self.assertEqual(rs.view.stock[0][0], (-50, -30))
        self.assertIn("(entered)", rs.info.get_text())
        rs.stock_btn.clicked()
        self.click(pop.current, "Remove")
        self.assertIsNone(self.app.run.stock())
        self.assertIsNone(rs.view.stock)

    def test_use_without_a_change_keeps_the_files(self):
        self.load(JOB)
        self.app.run_screen.stock_btn.clicked()
        self.click(self.app.popups.current, "Use")
        self.assertEqual(self.app.run.stock_source(), "from the file")

    def test_draws_from_every_side(self):
        import cairo
        self.load(JOB)
        v = self.app.run_screen.view
        for yaw, pitch in ((0, 0), (0, 90), (90, 90), (-35, 55), (200, 89.9)):
            v.yaw, v.pitch = yaw, pitch
            v.fit()
            v._draw(v, cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, 600, 600)))

    def test_buttons_fit_the_screen(self):
        self.load(JOB)
        rs = self.app.run_screen
        rs.holes_btn.show()
        self.pump()
        self.assertLessEqual(self.win.get_child().get_preferred_width()[0], 1080)
        bars = rs.width_btn.get_parent().get_parent()
        self.assertLess(bars.get_preferred_width()[0], rs.view.get_allocated_width())


if __name__ == "__main__":
    unittest.main()
