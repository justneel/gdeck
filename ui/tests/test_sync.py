"""Controller set-up on connect (ui.settings.sync): RTS-X.conf refresh, which tool offset wins,
and motion blocked when settings never came from RTS-X. No GTK.

    python3 ui/tests/test_sync.py
"""
import os
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from comm.controllers.rts import protocol as P  # noqa: E402
from ui.settings import sync  # noqa: E402
from ui.settings.store import Store  # noqa: E402

CONF = """[General]
axis_resolution=125, 200, 200, 38.889
axis_velocity=15240, 9525, 7620, 21600
axis_max_travel=816, 816, -160, 720
axis_reversed=false, true, true, false
probe_dimensions=54, 54, 15
"""
TRACKER = """[General]
current_tool=0
spindle_offset=158.04
tool_offset=35.29
"""


def write(path, text, mtime=None):
    with open(path, "w") as f:
        f.write(text)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


class Sync(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.conf = os.path.join(self.dir, "RTS-X.conf")
        self.tracker = os.path.join(self.dir, "RTS-StateTracker.conf")
        write(self.conf, CONF, mtime=1000)
        self.store = Store(os.path.join(self.dir, "gdeck"), rtsx_conf=self.conf)

    def frames82(self, frames):
        return [f[4:-1] for f in frames if f[3] == 0x82]

    def test_plan_pushes_imported_settings(self):
        frames, block, note = sync.plan(self.store, self.tracker)
        self.assertIsNone(block)
        body = self.frames82(frames)
        self.assertEqual(len(body), 39)
        self.assertIn(bytes([11, 1]) + struct.pack("<f", 200.0), body)       # Y steps from RTS-X.conf
        self.assertIn(bytes([10, 2]) + struct.pack("<f", -160.0), body)
        self.assertIn(bytes([3, 1]) + struct.pack("<i", 1), body)              # Y reversed
        self.assertEqual(frames[-2][3], 0x52)                                  # then tool offset
        self.assertEqual(frames[-1][3], 0x77)                                  # and spindle reference
        self.assertIn("39 settings", note)

    def test_not_imported_blocks_motion_and_pushes_nothing(self):
        store = Store(os.path.join(self.dir, "other"), rtsx_conf=os.path.join(self.dir, "missing.conf"))
        frames, block, _ = sync.plan(store, self.tracker)
        self.assertIsNone(frames)
        self.assertIn("never loaded from RTS-X", block)

    def test_rtsx_tracker_wins_when_rtsx_ran_last(self):
        self.store.set("tool_offset", 42.24)
        self.store.set("offsets_time", 2000.0)
        write(self.tracker, TRACKER, mtime=3000)      # RTS-X used the machine after us
        tool, ref, source = sync.offsets(self.store, self.tracker, now=lambda: 4000.0)
        self.assertEqual((tool, ref, source), (35.29, 158.04, "RTS-X"))
        self.assertEqual(self.store.get("tool_offset"), 35.29)                 # adopted
        self.assertEqual(self.store.get("offsets_time"), 4000.0)
        # Next connect: our (adopted) values are now the newest.
        self.assertEqual(sync.offsets(self.store, self.tracker)[2], "gdeck")

    def test_ours_win_when_we_ran_last(self):
        write(self.tracker, TRACKER, mtime=3000)
        self.store.set("tool_offset", 42.24)
        self.store.set("spindle_reference", 158.04)
        self.store.set("offsets_time", 5000.0)
        self.assertEqual(sync.offsets(self.store, self.tracker), (42.24, 158.04, "gdeck"))
        frames, _, _ = sync.plan(self.store, self.tracker)
        self.assertEqual(frames[-2], P.set_tool_offset(42.24))

    def test_rtsx_conf_change_is_copied(self):
        self.assertEqual(sync.refresh_from_rtsx(self.store, self.conf), [])  # unchanged since import
        write(self.conf, CONF.replace("816, 816, -160", "800, 816, -160"), mtime=2000)
        changed = sync.refresh_from_rtsx(self.store, self.conf)
        self.assertEqual(changed, ["axis_max_travel"])
        self.assertEqual(self.store.get("axis_max_travel")[0], 800.0)
        self.assertEqual(sync.refresh_from_rtsx(self.store, self.conf), [])  # remembered

    def test_store_keeps_import_time_across_restarts(self):
        again = Store(os.path.join(self.dir, "gdeck"), rtsx_conf=self.conf)
        self.assertEqual(again.imported_mtime, 1000.0)
        self.assertEqual(sync.refresh_from_rtsx(again, self.conf), [])


if __name__ == "__main__":
    unittest.main()
