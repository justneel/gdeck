#!/usr/bin/env python3
"""ui/remote.py without a screen: the traffic tap, the socket round trip and the commands that
don't need GTK (python3 ui/tests/test_remote.py)."""
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from ui import remote as R                                  # noqa: E402
from comm.controllers import rtsce                          # noqa: E402
from comm.controllers.rtsce.fake import FakeRtsce           # noqa: E402
from comm.tests.test_grbl import Clock, run                 # noqa: E402


class _Conn:
    def __init__(self, machine):
        self.machine, self.error = machine, None


class _App:
    def __init__(self, machine):
        self.conn = _Conn(machine)


def server_with_machine():
    srv = R.Server(None, path=os.path.join(tempfile.mkdtemp(), "r.sock"))
    link = srv.wrap_link(FakeRtsce(gdeck_build=True), rtsce.trace_lines)
    clock = Clock()
    m = rtsce.machine_class()(link, clock=clock, on_event=lambda k, **i: srv.on_event(k, i))
    m.start()
    run(m, clock, 5)
    srv.app = _App(m)
    srv._main = lambda fn: fn()                  # no GTK thread here
    return srv, m, clock


class Remote(unittest.TestCase):
    def test_tap_keeps_traffic_without_status_polls(self):
        srv, m, clock = server_with_machine()
        texts = [e["text"] for e in srv.traffic.since(0, 0)]
        self.assertIn("$I", texts)
        self.assertIn("[PLUGIN:RTS-CE v1.0.0-gdeck1]", texts)
        self.assertFalse(any(t.startswith("<") for t in texts), texts[:20])

    def test_events_kept_and_numbered(self):
        srv, m, clock = server_with_machine()
        ev = srv.events.since(0, 0)
        self.assertTrue(ev)
        self.assertEqual([e["n"] for e in ev], sorted(e["n"] for e in ev))
        self.assertEqual(srv.events.since(ev[-1]["n"]), [])

    def test_socket_round_trip_and_errors(self):
        srv, m, clock = server_with_machine()
        srv.start()
        try:
            stop = threading.Event()

            def poll():
                while not stop.is_set():
                    m.poll()
                    clock.t += 0.05
                    stop.wait(0.005)
            t = threading.Thread(target=poll, daemon=True)
            t.start()
            reply = R.call({"cmd": "raw", "line": "$SDS", "wait": 0.3}, srv.path)
            self.assertTrue(reply["ok"], reply)
            self.assertIn("RX [MOTORFAULT:]", reply["result"])
            bad = R.call({"cmd": "nope"}, srv.path)
            self.assertFalse(bad["ok"])
            self.assertIn("unknown command", bad["error"])
            helped = R.call({"cmd": "help"}, srv.path)
            self.assertIn("raw", helped["result"])
            stop.set()
            t.join(1)
        finally:
            srv.stop()

    def test_socket_is_owner_only(self):
        srv, _m, _c = server_with_machine()
        srv.start()
        try:
            self.assertEqual(os.stat(srv.path).st_mode & 0o777, 0o600)
        finally:
            srv.stop()

    def test_off_without_flag(self):
        d = tempfile.mkdtemp()
        self.assertFalse(R.enabled(d))
        open(os.path.join(d, R.FLAG_NAME), "w").close()
        self.assertTrue(R.enabled(d))


if __name__ == "__main__":
    unittest.main()
