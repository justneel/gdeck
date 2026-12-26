#!/usr/bin/env python3
"""The poll thread and the machine lock (ui/mainlock.py): python3 ui/tests/test_mainlock.py

2026-12-03: the G-code stream ran on the GTK main loop, and a busy screen starved the controller
(the machine paused every few seconds). Fake controller only: nothing here is the real machine.
"""
import os
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from ui import mainlock  # noqa: E402


def in_thread(fn):
    t = threading.Thread(target=fn, daemon=True)
    t.start()
    return t


class MachineLockTests(unittest.TestCase):
    """No GTK: the main thread plays the GTK thread."""

    def setUp(self):
        self.lock = mainlock.MachineLock()        # made (and held) by this thread
        self.main = threading.get_ident()

    def tearDown(self):
        if self.lock.owned():
            self.lock.release()

    def test_held_by_its_thread_from_the_start(self):
        self.assertTrue(self.lock.owned())
        got = []
        t = in_thread(lambda: (self.lock.acquire(), got.append(1), self.lock.release()))
        time.sleep(0.05)
        self.assertEqual(got, [])                 # the other thread waits
        self.lock.release()
        t.join(1)
        self.assertEqual(got, [1])

    def test_delivered_event_runs_on_the_main_thread_while_the_poller_waits(self):
        self.lock.release()
        order = []

        def poller():
            self.lock.acquire()
            order.append("poll start")
            self.lock.deliver(lambda: order.append(("handler", threading.get_ident())))
            order.append("poll end")
            self.lock.release()
        t = in_thread(poller)
        end = time.monotonic() + 2
        while t.is_alive() and time.monotonic() < end:
            self.lock.idle(0.01)
        t.join(1)
        self.assertEqual(order, ["poll start", ("handler", self.main), "poll end"])

    def test_main_thread_waiting_for_the_lock_still_runs_handed_over_events(self):
        self.lock.release()
        ran, inside = [], threading.Event()

        def poller():
            self.lock.acquire()
            inside.set()
            self.lock.deliver(lambda: ran.append(threading.get_ident()))
            time.sleep(0.05)
            self.lock.release()
        t = in_thread(poller)
        inside.wait(1)
        self.lock.acquire()                       # would deadlock if it didn't run the handler
        self.assertEqual(ran, [self.main])
        t.join(1)

    def test_posted_events_keep_their_order_and_dont_wait(self):
        self.lock.release()
        seen = []

        def poller():
            self.lock.acquire()
            for k in range(3):
                self.lock.post(lambda k=k: seen.append(k))
            self.lock.deliver(lambda: seen.append("sync"))
            self.lock.release()
        t = in_thread(poller)
        end = time.monotonic() + 2
        while t.is_alive() and time.monotonic() < end:
            self.lock.idle(0.01)
        self.assertEqual(seen, [0, 1, 2, "sync"])

    def test_from_the_main_thread_events_run_at_once(self):
        seen = []
        self.lock.deliver(lambda: seen.append(1))
        self.lock.post(lambda: seen.append(2))
        self.assertEqual(seen, [1, 2])

    def test_released_lets_the_poller_run_and_takes_the_lock_back(self):
        mainlock.LOCK = self.lock
        polled = []
        stop = threading.Event()

        def poller():
            while not stop.is_set():
                self.lock.acquire()
                polled.append(1)
                self.lock.release()
                time.sleep(0.002)
        in_thread(poller)
        time.sleep(0.05)
        self.assertEqual(polled, [])
        with mainlock.released():
            time.sleep(0.1)                       # the slow drawing
        self.assertTrue(self.lock.owned())
        n = len(polled)
        self.assertGreater(n, 5)
        time.sleep(0.05)
        self.assertEqual(len(polled), n)          # held again: no polls
        stop.set()
        mainlock.LOCK = None

    def test_released_is_a_no_op_without_a_lock(self):
        mainlock.LOCK = None
        with mainlock.released():
            pass

    def test_a_handler_error_does_not_hang_the_poller(self):
        self.lock.release()
        done = []

        def poller():
            self.lock.acquire()
            self.lock.deliver(lambda: 1 / 0)
            done.append(1)
            self.lock.release()
        t = in_thread(poller)
        end = time.monotonic() + 2
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            while t.is_alive() and time.monotonic() < end:
                self.lock.idle(0.01)
        self.assertEqual(done, [1])


class FlakyMachine:
    def __init__(self):
        self.polls = 0

    def poll(self):
        self.polls += 1
        if self.polls == 3:
            raise OSError("unplugged")


class PollThreadTests(unittest.TestCase):
    def test_port_error_is_reported_on_the_main_thread_and_not_polled_again(self):
        lock = mainlock.MachineLock()
        m = FlakyMachine()
        errors = []
        p = mainlock.PollThread(lock, lambda: m, lambda e: errors.append((str(e), threading.get_ident())))
        p.start()
        lock.release()
        end = time.monotonic() + 2
        while not errors and time.monotonic() < end:
            lock.idle(0.01)
        time.sleep(0.05)
        lock.acquire()
        p.stop()
        lock.release()
        self.assertEqual(errors, [("unplugged", threading.get_ident())])
        self.assertEqual(m.polls, 3)


class CountingMachine:
    def __init__(self):
        self.polls = 0

    def poll(self):
        self.polls += 1


class NeverIdleTests(unittest.TestCase):
    """2026-12-17, owner's machine: the screen redrew without a break, GTK never ran out of work,
    the poll thread never got the lock and step jogs stayed "queued" with no error."""

    def setUp(self):
        try:
            from gi.repository import GLib
        except ImportError:
            self.skipTest("needs GLib")
        self.GLib = GLib

    def test_the_poll_thread_runs_while_gtk_always_has_work(self):
        GLib = self.GLib
        lock = mainlock.MachineLock()
        m = CountingMachine()
        p = mainlock.PollThread(lock, lambda: m, lambda e: None)
        p.start()
        busy = GLib.idle_add(lambda: (time.sleep(0.005), True)[1])     # always pending
        end = time.monotonic() + 0.5
        mainlock.run_main_loop(lock, lambda: time.monotonic() > end)
        GLib.source_remove(busy)
        lock.acquire()
        p.stop()
        lock.release()
        self.assertGreater(m.polls, 20)

    def test_gtk_thread_lets_a_waiting_thread_go_first(self):
        lock = mainlock.MachineLock()
        order = []

        def other():
            lock.acquire()
            order.append("other")
            lock.release()
        t = in_thread(other)
        while not lock.others_waiting():
            time.sleep(0.001)
        lock.release()
        lock.acquire()                    # a GTK-thread reacquire waits for the waiting thread
        order.append("main")
        lock.release()
        t.join(1)
        self.assertEqual(order, ["other", "main"])


class ThreadedAppTests(unittest.TestCase):
    """The real App on the fake controller with the poll thread and run_main_loop."""

    def setUp(self):
        try:
            import gi
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk
        except (ImportError, ValueError):
            self.skipTest("needs GTK")
        tmp = tempfile.mkdtemp(prefix="gdeck-thread-")
        os.environ["GDECK_JOB_DIR"] = os.path.join(tmp, "gcode")
        os.environ["GDECK_TRASH_DIR"] = os.path.join(tmp, "trash")
        os.environ["GDECK_USB_DIRS"] = os.path.join(tmp, "usb")
        os.makedirs(os.environ["GDECK_JOB_DIR"])
        from ui.app import App
        self.Gtk = Gtk
        self.win = Gtk.OffscreenWindow()
        self.win.set_size_request(1080, 1920)
        self.app = App(fake=True, store_dir=tempfile.mkdtemp(), window=self.win,
                       web=False, threaded=True)
        self.events = []
        orig = self.app._machine_event

        def spy(kind, **info):
            self.events.append((kind, threading.get_ident(), dict(info)))
            orig(kind, **info)
        self.app.conn.on_event = spy
        self.app.start()
        self.lock = self.app.conn.lock
        self.loop(lambda: False, 1.0)
        fake = self.app.conn.link
        fake.homed = [True] * 4
        fake.mpos = [300.0, 200.0, -10.0, 0.0]
        fake.offset = [250.0, 180.0, -40.0, 0.0]
        self.fake = fake
        # the machine hears it with a later status poll, however busy this computer is
        self.assertTrue(self.loop(lambda: all((self.app.conn.machine.homed or [False])[:3]), 10))
        self.path = os.path.join(os.environ["GDECK_JOB_DIR"], "square.nc")
        with open(self.path, "w") as f:
            f.write("G21 G90\nG0 Z5\nG1 Z-1 F300\n" +
                    "".join("G1 X%d Y%d F1500\n" % (k % 50, (k * 7) % 50) for k in range(400)) +
                    "G0 Z5\nM30\n")

    def tearDown(self):
        if hasattr(self, "app"):
            self.app.quit(0)
            self.loop(lambda: False, 0.05)
            mainlock.LOCK = None
            # (no win.destroy(): GTK warns about the App's own handlers at teardown)

    def loop(self, cond, seconds):
        end = time.monotonic() + seconds
        mainlock.run_main_loop(self.lock, lambda: cond() or time.monotonic() > end)
        self.lock.acquire()                       # back to "GTK thread holds it" between steps
        return cond()

    def test_job_runs_and_events_are_handled_on_the_gtk_thread(self):
        main = threading.get_ident()
        self.app.run.load(self.path)
        self.loop(lambda: False, 0.3)
        self.assertIsNone(self.app.run.start())
        ok = self.loop(lambda: self.app.run.last_result == "complete", 60)
        self.assertTrue(ok, self.app.run.last_result)
        self.assertTrue(self.events)
        self.assertEqual({t for _k, t, _i in self.events}, {main})
        self.assertIn("program_end", [k for k, _t, _i in self.events])
        self.assertNotEqual(self.app.conn.poller.thread.ident, main)

    def test_stream_keeps_going_while_the_screen_is_busy(self):
        """A 0.8 s drawing (mainlock.released, as the preview does) on the GTK thread: lines keep
        going out and the controller doesn't run dry."""
        fake = self.fake
        fake.capacity, fake.lines_per_poll = 4, 1      # a small buffer that empties in 0.4 s
        self.app.run.load(self.path)
        self.loop(lambda: False, 0.3)
        self.assertIsNone(self.app.run.start())
        self.assertTrue(self.loop(lambda: (self.app.conn.machine.current_line or 0) > 20, 20))
        before = len(fake.executed)
        starved = []
        self.app.conn.machine.add_listener(
            lambda kind, **i: kind == "state" and i.get("state") == 5 and starved.append(1))
        with mainlock.released():
            time.sleep(0.8)
        self.assertGreater(len(fake.executed) - before, 4)   # more than the buffer held
        self.assertEqual(starved, [])
        self.app.run.abort() if hasattr(self.app.run, "abort") else None


if __name__ == "__main__":
    unittest.main()
