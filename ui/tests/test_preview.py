"""Preview line width: passes close together on screen get thinner lines (owner, 2026-11-24)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.gcode.toolpath import build  # noqa: E402


def stepdowns(gap_mm, layers=20):
    """A 100 mm wall cut in `layers` passes gap_mm apart in Z."""
    lines = ["G21 G90", "G0 X0 Y0 Z1"]
    for k in range(1, layers + 1):
        lines += ["G1 Z%.3f F300" % (-k * gap_mm), "G1 X100 F1500", "G0 Z1", "G0 X0"]
    return build(lines)


class LineWidthTests(unittest.TestCase):
    def setUp(self):
        try:
            from ui.run import preview
        except ImportError:                                   # no GTK here
            self.skipTest("needs GTK")
        self.p = preview

    def front(self, scale):
        """Front view (looking along +Y): screen x = X, screen y = -Z, scale px per mm."""
        return (scale, 0.0, 0.0, 0.0, -scale)

    def test_close_stepdowns_get_thin_lines(self):
        p = self.p
        tp = stepdowns(0.5)                       # 0.5 mm apart = 2 px at 4 px/mm: would merge
        w = p.line_width(tp, *self.front(4.0))
        self.assertLess(w, 2.0)
        self.assertGreaterEqual(w, p.WIDTH_MIN)

    def test_zooming_in_widens_them_again(self):
        p = self.p
        tp = stepdowns(0.5)
        self.assertEqual(p.line_width(tp, *self.front(40.0)), p.WIDTH_MAX)
        self.assertLess(p.line_width(tp, *self.front(4.0)), p.line_width(tp, *self.front(8.0)))

    def test_sparse_and_empty_jobs_keep_full_width(self):
        p = self.p
        self.assertEqual(p.line_width(stepdowns(10.0, 3), *self.front(4.0)), p.WIDTH_MAX)
        self.assertEqual(p.line_width(build(["G0 X10"]), *self.front(4.0)), p.WIDTH_MAX)

    def test_sampling_big_files_gives_about_the_same_width(self):
        p = self.p
        tp = stepdowns(0.3, layers=60)
        lines = ["G21 G90", "G0 X0 Y0 Z1"]                 # same wall in 0.1 mm segments
        for k in range(1, 61):
            lines += ["G1 Z%.3f F300" % (-k * 0.3)]
            lines += ["G1 X%.1f F1500" % (i / 10) for i in range(1, 1001)]
            lines += ["G0 Z1", "G0 X0"]
        fine = build(lines)
        self.assertGreater(len(fine), 4 * p.WIDTH_SAMPLES)
        self.assertAlmostEqual(p.line_width(fine, *self.front(5.0)),
                               p.line_width(tp, *self.front(5.0)), delta=0.3)


class DepthShadeTests(unittest.TestCase):
    def setUp(self):
        try:
            from ui.run import preview
        except ImportError:                                   # no GTK here
            self.skipTest("needs GTK")
        self.p = preview

    def test_layers_go_deepest_first_and_get_brighter(self):
        p = self.p
        tp = stepdowns(1.0, layers=16)            # Z -1 .. -16
        cuts = [i for i in range(len(tp)) if tp.kind[i]]
        levels = p.depth_levels(tp, cuts)
        self.assertEqual(sum(len(lv) for lv in levels), len(cuts))
        z = [[(tp.pts[6 * i + 2] + tp.pts[6 * i + 5]) / 2 for i in lv] for lv in levels if lv]
        self.assertLess(max(z[0]), min(z[-1]))    # deepest level first
        rgb = (0.25, 0.5, 1.0)
        self.assertEqual(p.depth_shade(rgb, p.DEPTH_LEVELS - 1), rgb)
        self.assertAlmostEqual(p.depth_shade(rgb, 0)[2], p.DEPTH_DIM)
        self.assertLess(p.depth_shade(rgb, 3)[2], p.depth_shade(rgb, 4)[2])

    def test_flat_job_is_all_full_brightness(self):
        p = self.p
        tp = build(["G21 G90", "G0 X0 Y0 Z-1", "G1 X50 F300", "G1 Y50"])
        cuts = [i for i in range(len(tp)) if tp.kind[i]]
        self.assertEqual(p.depth_levels(tp, cuts)[-1], cuts)


def spiral_pocket(layers=6):
    """Rings at several depths: a few thousand short segments, with passes that overlap on screen."""
    import math
    lines = ["G21 G90", "G0 X0 Y0 Z1"]
    for k in range(1, layers + 1):
        lines.append("G1 Z%.2f F300" % (-k))
        for i in range(0, 721, 4):
            a = math.radians(i)
            r = 5 + i / 30
            lines.append("G1 X%.3f Y%.3f F1200" % (r * math.cos(a), r * math.sin(a)))
        lines.append("G0 Z1")
    return lines


class ProgressDrawingTests(unittest.TestCase):
    """While a job runs, progress is drawn onto the cached drawing (not the whole job again) and
    redraws at most once a second (2026-12-03: full redraws 10x a second starved the controller)."""

    def setUp(self):
        try:
            import gi
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk
            import cairo
            from ui.run import preview
        except (ImportError, ValueError):
            self.skipTest("needs GTK")
        self.Gtk, self.cairo, self.p = Gtk, cairo, preview
        self.win = Gtk.OffscreenWindow()
        self.view = preview.Preview()
        self.view.set_size_request(600, 500)
        self.win.add(self.view)
        self.win.show_all()
        self.pump()
        self.tp = build(spiral_pocket())
        self.view.set_toolpath(self.tp)

    def tearDown(self):
        if hasattr(self, "win"):
            self.win.destroy()

    def pump(self):
        while self.Gtk.events_pending():
            self.Gtk.main_iteration()

    def draw(self):
        v = self.view
        surf = self.cairo.ImageSurface(self.cairo.FORMAT_RGB24, v.get_allocated_width(),
                                       v.get_allocated_height())
        v._draw(v, self.cairo.Context(surf))
        surf.flush()
        return bytes(surf.get_data())

    def renders(self):
        calls = []
        orig = self.view._render
        self.view._render = lambda *a: (calls.append(1), orig(*a))
        return calls

    def test_progress_is_drawn_onto_the_cached_drawing(self):
        v = self.view
        lines = sorted(set(self.tp.line))
        v.set_progress(lines[len(lines) // 4], (0.0, 0.0, 0.0))
        self.draw()
        calls = self.renders()
        for k in range(10):                          # the job moves on: no full drawing
            v.set_progress(lines[len(lines) // 4 + 40 * (k + 1)], (k * 1.0, 0.0, -1.0))
            step = self.draw()
        self.assertEqual(calls, [])
        v._cache = None                              # the same progress drawn from scratch
        full = self.draw()
        self.assertEqual(len(calls), 1)
        differ = sum(1 for i in range(0, len(full), 4) if abs(full[i] - step[i]) > 40
                     or abs(full[i + 1] - step[i + 1]) > 40 or abs(full[i + 2] - step[i + 2]) > 40)
        self.assertLess(differ / (len(full) / 4), 0.01)   # same picture (anti-aliased edges aside)

    def pixel(self, x, y, img):
        """(r, g, b) drawn at work position x, y (Z 0), top view."""
        a, b, c, d, _e, kx, ky = self.view._projector()
        w = self.view.get_allocated_width()
        px, py = int(a * x + b * y + kx), int(c * x + d * y + ky)
        i = self.cairo.ImageSurface.format_stride_for_width(self.cairo.FORMAT_RGB24, w) * py + 4 * px
        return img[i + 2], img[i + 1], img[i]

    def test_bit_width_is_to_scale(self):
        v = self.view
        v.set_toolpath(build(["G21 G90", "G0 X0 Y0 Z0", "G1 X100 F1000", "G0 X50 Y30", "G1 Z-1 F1000"]))
        v.set_view("top")
        v.set_bits({-1: 10.0})
        empty = self.pixel(30, 4, self.draw())       # off: thin line, nothing 4 mm beside it
        v.set_show_width(True)
        img = self.draw()
        for x, y in ((30, 4), (30, -4), (-4, 0), (104, 0), (50, 26), (54, 30)):
            self.assertNotEqual(self.pixel(x, y, img), empty, (x, y))   # incl. the plunge's circle
        for x, y in ((30, 6), (30, -6), (-6, 0), (56, 30)):
            self.assertEqual(self.pixel(x, y, img), empty, (x, y))

    def test_bit_width_leaves_unknown_bits_and_travel_thin(self):
        v = self.view
        v.set_toolpath(build(["G21 G90", "G0 X0 Y0 Z0", "G1 X100 F1000", "G1 Y50 F5000", "T2 M6",
                              "G1 X0 F1000"]))
        v.set_view("top")
        v.set_bits({-1: 10.0}, "T2")
        v.set_show_width(True)
        img = self.draw()
        empty = self.pixel(50, 25, img)
        self.assertNotEqual(self.pixel(50, 4, img), empty)
        self.assertEqual(self.pixel(96, 25, img), empty)     # fast G1
        self.assertEqual(self.pixel(50, 46, img), empty)     # T2: size not known

    def test_bit_width_draws_from_every_side(self):
        v = self.view
        v.set_bits({-1: 6.0})
        v.set_show_width(True)
        for yaw, pitch in ((0, 0), (0, 90), (90, 90), (-35, 55), (200, 89.9)):
            v.yaw, v.pitch = yaw, pitch
            v.fit()
            self.draw()

    def test_bit_width_progress_is_drawn_onto_the_cached_drawing(self):
        v = self.view
        v.set_bits({-1: 3.0})
        v.set_show_width(True)
        lines = sorted(set(self.tp.line))
        v.set_progress(lines[100])
        self.draw()
        calls = self.renders()
        for k in range(10):
            v.set_progress(lines[100 + 60 * (k + 1)])
            step = self.draw()
        self.assertEqual(calls, [])
        v._cache = None
        full = self.draw()
        differ = sum(1 for i in range(0, len(full), 4)
                     if any(abs(full[i + c] - step[i + c]) > 40 for c in range(3)))
        self.assertLess(differ / (len(full) / 4), 0.01)

    def test_new_run_starts_from_a_fresh_drawing(self):
        v = self.view
        lines = sorted(set(self.tp.line))
        v.set_progress(lines[-1])
        self.draw()
        calls = self.renders()
        v.set_progress(0)                            # next run: nothing done yet
        self.draw()
        self.assertEqual(len(calls), 1)

    def test_while_running_progress_redraws_at_most_once_a_second(self):
        v, p = self.view, self.p
        t = [100.0]
        v.clock = lambda: t[0]
        draws = []
        v.queue_draw = lambda: draws.append(t[0])
        v.set_progress(10, (0.0, 0.0, 0.0), live=True)
        self.assertEqual(draws, [100.0])              # the first one at once
        for k in range(9):                            # 10 status updates in the next second
            t[0] += 0.1
            v.set_progress(11 + k, (k * 1.0, 0.0, 0.0), live=True)
        self.assertEqual(len(draws), 1)
        self.assertIsNotNone(v._live_id)              # one redraw due, at the 1 s mark
        self.p.GLib.source_remove(v._live_id)
        t[0] = 101.0
        v._live_due()
        self.assertEqual(draws, [100.0, 101.0])
        self.assertEqual(v.done_line, 19)             # it shows the latest progress
        t[0] += 0.2
        v.set_progress(30, live=True)
        self.assertEqual(len(draws), 2)
        self.p.GLib.source_remove(v._live_id)
        v._live_id = None
        self.assertEqual(p.LIVE_REDRAW_S, 1.0)

    def test_not_running_redraws_at_once(self):
        v = self.view
        draws = []
        v.queue_draw = lambda: draws.append(1)
        for k in range(5):                            # jogging: the tool marker follows at once
            v.set_progress(0, (k * 1.0, 0.0, 0.0))
        self.assertEqual(len(draws), 5)
        self.assertIsNone(v._live_id)


if __name__ == "__main__":
    unittest.main()
