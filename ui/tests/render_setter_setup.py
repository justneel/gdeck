"""
Render the tool setter setup wizard offscreen at 1080x1920 with the fake controller, one PNG per
step, entered from Setup > Tools. Needs GTK 3 (macOS: Homebrew python3.14).

    python3.14 ui/tests/render_setter_setup.py <out_dir>
"""
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

import gi  # noqa: E402
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from ui.app import App  # noqa: E402
import ui.tests.render_machine as RM  # noqa: E402
from ui.tests.render_settings import button_labelled, pump  # noqa: E402


def settle(app, n=8):
    for _ in range(n):
        app.conn.machine.poll()
        pump(2)
    app._refresh()
    pump(2)


def main():
    RM.OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
    os.makedirs(RM.OUT, exist_ok=True)
    win = Gtk.OffscreenWindow()
    win.set_size_request(1080, 1920)
    app = App(fake=True, store_dir=tempfile.mkdtemp(), window=win, rtsx_conf="/nonexistent",
              web=False)
    app.start()
    pump()
    fake = app.conn.link
    fake.homed = [True] * 4
    settle(app)
    app.show("settings")
    app.settings.show_page("Tools")
    settle(app)
    RM.snap(win, "setter_0_settings")
    button_labelled(app.settings, "Set up…").clicked()
    settle(app)
    assert app.stack.get_visible_child_name() == "setter_setup", app.stack.get_visible_child_name()
    scr = app.setter_screen
    RM.snap(win, "setter_1_intro")
    for name, pos in (("setter_2_xy", (700.0, 20.0, -5.0)), ("setter_3_z", (701.0, 21.0, -12.0)),
                      ("setter_4_center", (702.0, 22.0, -60.0))):
        scr.next_btn.clicked()
        fake.mpos = list(pos) + [0.0]
        settle(app)
        RM.snap(win, name)
    scr.next_btn.clicked()
    settle(app)
    RM.snap(win, "setter_5_done")
    print("saved", app.store.get("toolset_location"))
    scr.next_btn.clicked()
    settle(app)
    assert app.stack.get_visible_child_name() == "settings"
    if RM.TOO_TALL:
        print("TOO TALL:", RM.TOO_TALL)


if __name__ == "__main__":
    main()
