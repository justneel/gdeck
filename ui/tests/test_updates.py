"""Setup > Updates in the real app, with the fake controller and a fake updater.

    python3 ui/tests/test_updates.py [out_dir]     (out_dir: also writes PNGs of the page)
"""
import os
import sys
import tempfile
import time
import unittest

_TMP = tempfile.mkdtemp(prefix="gdeck-updates-")
os.environ.setdefault("GDECK_JOB_DIR", os.path.join(_TMP, "gcode"))
os.environ.setdefault("GDECK_TRASH_DIR", os.path.join(_TMP, "trash"))
os.environ.setdefault("GDECK_USB_DIRS", "")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
OUT = sys.argv.pop(1) if __name__ == "__main__" and len(sys.argv) > 1 and \
    not sys.argv[1].startswith("-") and "." not in sys.argv[1] else None

import gi  # noqa: E402
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from host.update.releases import DEVELOPMENT, STABLE, UpdateError  # noqa: E402
from ui.app import App  # noqa: E402

NOTES = "Changes since v1.0.0:\n- Place stock: use the bit as a stop\n- Saved zeros"


class Rel:
    def __init__(self, version, age, notes=NOTES):
        self.version, self.age, self.notes, self.size = version, age, notes, 1000


class FakeUpdater:
    def __init__(self):
        self.here, self.prev, self.why, self.saved = "v1.0.0", "", None, None
        self.answer, self.error, self.calls = Rel("v1.1.0", "newer"), None, []

    def version(self): return self.here
    def previous(self): return self.prev
    def unavailable(self): return self.why
    def compare(self, rel): return rel.age
    def saved_settings(self, _v): return self.saved
    def discard(self): self.calls.append("discard")
    def install(self, settings): self.calls.append(("install", settings))
    def prepare_previous(self): self.calls.append("previous")

    def check(self, channel):
        self.calls.append(channel)
        if self.error:
            raise self.error
        return self.answer

    def prepare(self, rel, progress):
        self.calls.append(("prepare", rel.version))
        progress(500)


def pump(n=5):
    for _ in range(n):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def buttons(root, text, out=None):
    out = [] if out is None else out
    if isinstance(root, Gtk.Button) and root.get_label() == text:
        out.append(root)
    if isinstance(root, Gtk.Container):
        for c in root.get_children():
            buttons(c, text, out)
    return out


class Updates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.win = Gtk.OffscreenWindow()
        cls.win.set_size_request(1080, 1920)
        cls.app = App(fake=True, store_dir=tempfile.mkdtemp(), window=cls.win, web=False)
        cls.app.start()
        cls.app.show("settings")
        cls.app.settings.show_page("Updates")
        pump()

    def setUp(self):
        self.page = self.app.settings.updates
        self.up = self.page.updater = FakeUpdater()
        self.restarts, self.is_busy, self.held = [], False, []
        self.page.restart = lambda: self.restarts.append(1)
        self.page.busy = lambda: self.is_busy
        self.page.run = self.run_now
        self.page.release, self.page.working = None, False
        self.app.store.set("update_channel", STABLE)
        self.app.store.frozen = False
        self.app.popups.close()
        self.page._say("Not checked yet.")
        self.page.refresh()

    @staticmethod
    def run_now(work, done):
        try:
            out = (work(), None)
        except UpdateError as e:
            out = (None, e)
        done(*out)

    def tap(self, text):
        hits = buttons(self.app.popups.current, text)
        self.assertEqual(len(hits), 1, text)
        hits[0].clicked()

    def snap(self, name):
        if OUT:
            pump(30)
            self.win.get_pixbuf().savev(os.path.join(OUT, name + ".png"), "png", [], [])

    def test_check_and_install(self):
        self.assertFalse(self.page.install_btn.get_sensitive())
        self.page.check_btn.clicked()
        self.assertEqual(self.page.status.get_text(), "v1.1.0 is newer than the installed version.")
        self.assertIn("Saved zeros", self.page.notes.get_text())
        self.assertTrue(self.page.install_btn.get_sensitive())
        self.up.prev = "v0.9.0"
        self.page.refresh()
        self.snap("updates_available")
        self.page.install_btn.clicked()
        self.assertEqual(self.up.calls, [STABLE])               # nothing before the answer
        self.tap("Install")
        self.assertEqual(self.up.calls[1:], [("prepare", "v1.1.0"), ("install", None)])
        self.assertEqual(self.restarts, [1])
        self.assertTrue(self.app.store.frozen)

    def test_up_to_date(self):
        self.up.answer = Rel("v1.0.0", "same")
        self.page.check()
        self.assertIn("up to date", self.page.status.get_text())
        self.assertFalse(self.page.install_btn.get_sensitive())

    def test_error(self):
        self.up.error = UpdateError("Couldn't reach GitHub.")
        self.page.check()
        self.assertEqual(self.page.status.get_text(), "Couldn't reach GitHub.")
        self.assertTrue(self.page.check_btn.get_sensitive())

    def test_channel(self):
        self.page.check()
        self.page.channel.buttons[1][0].clicked()
        self.assertEqual(self.app.store.get("update_channel"), DEVELOPMENT)
        self.assertFalse(self.page.install_btn.get_sensitive())     # the stable answer is gone
        self.page.check()
        self.assertEqual(self.up.calls, [STABLE, DEVELOPMENT])

    def test_busy(self):
        self.page.check()
        self.is_busy = True
        self.page.install()
        self.assertFalse(buttons(self.app.popups.current, "Install"))
        self.app.popups.close()
        self.is_busy = False                                    # gets busy during the download
        self.page.run = lambda work, done: self.held.append((work, done))
        self.page.install()
        self.tap("Install")
        self.is_busy = True
        self.run_now(*self.held.pop())
        self.assertEqual(self.up.calls[-1], "discard")
        self.assertEqual(self.restarts, [])
        self.assertTrue(self.page.install_btn.get_sensitive())

    def test_cancel_during_the_download(self):
        self.page.check()
        self.page.run = lambda work, done: self.held.append((work, done))
        self.page.install()
        self.tap("Install")
        self.snap("updates_download")
        self.tap("Cancel")
        self.run_now(*self.held.pop())
        self.assertEqual((self.up.calls[-1], self.restarts), ("discard", []))
        self.assertIsNone(self.app.popups.current)

    def test_older_version_offers_its_settings(self):
        self.up.answer, self.up.saved = Rel("v0.9.0", "older"), ("/x/v0.9.0.json", "2026-12-20")
        self.page.check()
        self.page.install()
        self.snap("updates_older")
        self.tap("Install")
        self.assertEqual(self.up.calls[-1], ("install", "/x/v0.9.0.json"))

    def test_failed_install_unfreezes_the_settings(self):
        def fail(_s):
            raise UpdateError("disk full")
        self.up.install = fail
        self.page.check()
        self.page.install()
        self.tap("Install")
        self.assertEqual((self.app.store.frozen, self.restarts), (False, []))

    def test_go_back(self):
        self.assertFalse(self.page.back_btn.get_sensitive())
        self.up.prev = "v0.9.0"
        self.page.refresh()
        self.page.back_btn.clicked()
        self.tap("Go back")
        self.assertEqual(self.up.calls, ["previous", ("install", None)])

    def test_unavailable(self):
        self.up.why = "Update it with git."
        self.page.refresh()
        self.assertEqual(self.page.status.get_text(), "Update it with git.")
        self.assertFalse(self.page.check_btn.get_sensitive())

    def test_a_job_or_motion_blocks_it(self):
        self.assertFalse(self.app._update_blocked())
        m = self.app.conn.machine
        type(m).program_running, old = property(lambda _m: True), type(m).__dict__.get("program_running")
        try:
            self.assertTrue(self.app._update_blocked())
        finally:
            if old is None:
                del type(m).program_running
            else:
                type(m).program_running = old

    def test_in_background(self):
        from ui.settings.updates import in_background
        got = []

        def bad():
            raise UpdateError("no")
        in_background(lambda: 5, lambda *a: got.append(a))
        in_background(bad, lambda _r, e: got.append(str(e)))
        for _ in range(100):
            pump(1)
            if len(got) == 2:
                break
        self.assertCountEqual(got, [(5, None), "no"])


if __name__ == "__main__":
    unittest.main()
