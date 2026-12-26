#!/usr/bin/env python3
"""The Run screen never asks for more than the Pi screen's 1080 px width, whatever the progress
line says. Pausing a job on the Pi (2026-12-03) added "· HOLD", the line asked for 1068 px + margins,
the window grew to 1100 px and the whole screen zoomed. Needs GTK 3 (macOS: Homebrew python3.14):

    python3.14 ui/tests/test_run_width.py
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
_TMP = tempfile.mkdtemp(prefix="gdeck-width-")
os.environ["GDECK_JOB_DIR"] = os.path.join(_TMP, "gcode")
os.environ["GDECK_TRASH_DIR"] = os.path.join(_TMP, "trash")
os.environ["GDECK_USB_DIRS"] = os.path.join(_TMP, "usb")

import gi  # noqa: E402
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from ui.app import App  # noqa: E402
from ui.tests.render_settings import pump  # noqa: E402

SCREEN_W = 1080


class RunScreenWidthTests(unittest.TestCase):
    def test_long_progress_line_does_not_widen_the_window(self):
        win = Gtk.OffscreenWindow()
        win.set_size_request(SCREEN_W, 1920)
        app = App(fake=True, store_dir=tempfile.mkdtemp(), window=win,
                  web=False)
        app.start()
        app.show("run")
        pump()
        app.run_screen.refresh = lambda *a: None       # keep our text (the 100 ms refresh)
        text = app.run_screen.prog_text
        text.set_text("Line 12345 / 12380 · 100 % · " + "2D ADAPTIVE ROUGHING1 " * 6
                      + "· 1 h 23 min elapsed · about 2 h 10 min left · HOLD")
        pump()
        self.assertLessEqual(text.get_preferred_width()[0], SCREEN_W)
        self.assertEqual(win.get_allocated_width(), SCREEN_W)

        # one screen that's too wide stretches them all (they share a Gtk.Stack)
        for name, screen in app.screens.items():
            self.assertLessEqual(screen.get_preferred_width()[0], SCREEN_W, name)
        self.assertLessEqual(win.get_child().get_preferred_width()[0], SCREEN_W)

        # the buttons over the preview fit too, with the bed holes one showing
        app.run_screen.holes_btn.show()
        pump()
        bars = app.run_screen.width_btn.get_parent().get_parent()
        self.assertLess(bars.get_preferred_width()[0], app.run_screen.view.get_allocated_width())


if __name__ == "__main__":
    unittest.main()
