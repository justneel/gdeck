#!/usr/bin/env python3
"""rcnc custom UI: the program the launcher starts for "Custom UI" (rcnc/ui/run.sh).

    python3 -m ui.app            on the Pi (finds the controller on /dev/ttyACM*)
    python3 -m ui.app --fake     desktop: redline.fake.FakeController instead of a serial port

So far: the Machine screen (home: readiness, positions, jog; ui/machine/) and the Settings screen.
Exit (Machine screen top bar) offers Back to selector (exit code 0) and Reboot.
"""
import argparse
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

from redline import link as L  # noqa: E402
from redline.machine import Machine  # noqa: E402

from . import widgets as W  # noqa: E402
from .machine.logic import MachinePanel  # noqa: E402
from .machine.screen import MachineScreen  # noqa: E402
from .navbar import NavBar, blank_page  # noqa: E402
from .settings.editor import Editor  # noqa: E402
from .settings.screen import SettingsScreen  # noqa: E402
from .settings.store import Store  # noqa: E402

POLL_MS = 10
BLANK_PAGES = [  # screens not built yet: (page, title, what it will hold)
    ("run", "Run", "Not built yet. Will hold the job: preview, progress, Start / Hold / Abort, "
                   "overrides and the tool-change steps."),
    ("probe", "Probe", "Not built yet. Will hold Z plate, corner, center and tool setter probing."),
    ("files", "Files", "Not built yet. Will hold the job files on the touchscreen and USB stick."),
    ("tools", "Tools", "Not built yet. Will hold the tool list and tool lengths."),
]
REFRESH_MS = 100
RECONNECT_MS = 2000


class Connection:
    """Owns the Machine: finds the port, polls it, drops it when the port goes away."""

    def __init__(self, on_change, on_event, fake=False):
        self.on_change, self.on_event, self.fake = on_change, on_event, fake
        self.machine, self.link = None, None
        self.error = None

    def start(self):
        self.try_connect()
        GLib.timeout_add(POLL_MS, self._poll)
        GLib.timeout_add(RECONNECT_MS, self._reconnect)

    def try_connect(self):
        if self.machine:
            return
        try:
            if self.fake:
                from redline.fake import FakeController
                self.link = FakeController()
            else:
                port = L.find_port()
                if not port:
                    self.error = "no controller on USB"
                    return
                self.link = L.SerialLink(port)
            self.machine = Machine(self.link, on_event=self.on_event)
            self.machine.start()
            self.error = None
        except OSError as e:
            self.machine, self.error = None, str(e)
        self.on_change()

    def drop(self, why):
        if self.link and hasattr(self.link, "close"):
            try:
                self.link.close()
            except OSError:
                pass
        self.machine, self.link, self.error = None, None, why
        self.on_change()

    def _poll(self):
        if self.machine:
            try:
                self.machine.poll()
            except OSError as e:
                self.drop("connection lost: %s" % e)
        return True

    def _reconnect(self):
        if not self.machine:
            self.try_connect()
        return True


class App:
    def __init__(self, fake=False, store_dir=None, window=None, rtsx_conf=None):
        W.install_css()
        self.store = Store(store_dir, rtsx_conf=rtsx_conf)
        self.editor = Editor(self.store, None, units=self._units)
        self.conn = Connection(self._connection_changed, self._machine_event, fake=fake)
        self.exit_code = 0

        self.win = window or Gtk.Window(title="rcnc")
        self.win.set_decorated(False)
        self.win.fullscreen()
        self.win.connect("delete-event", lambda *_a: self.quit(0) or False)
        overlay = Gtk.Overlay()
        self.win.add(overlay)
        self.popups = W.Popups(overlay)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        overlay.add(root)
        self.stack = Gtk.Stack()
        root.pack_start(self.stack, True, True, 0)
        self.panel = MachinePanel(lambda: self.conn.machine, self.store)
        self.machine_screen = MachineScreen(self.panel, self.popups, on_system=self._system,
                                            on_setup=lambda: self.show("settings"))
        self.stack.add_named(self.machine_screen, "machine")
        self.settings = SettingsScreen(self.editor, self.popups)
        self.stack.add_named(self.settings, "settings")

        for name, title, what in BLANK_PAGES:
            self.stack.add_named(blank_page(title, what), name)

        self.nav = NavBar(self.show)
        root.pack_start(self.nav, False, False, 0)

    # ------------------------------------------------------------ pages

    def _system(self):
        """Exit menu: back to the startup selector, or reboot the touchscreen."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        v.pack_start(W.label("Exit", "title"), False, False, 0)
        v.pack_start(W.label("Back to the selector (Stock RTS-X / Custom UI), or reboot the "
                             "touchscreen.", wrap=True), False, False, 0)
        row = Gtk.Box(spacing=18, homogeneous=True)
        row.pack_start(W.button("Cancel", self.popups.close, "big"), True, True, 0)
        row.pack_start(W.button("Reboot", self._reboot, "big"), True, True, 0)
        row.pack_start(W.button("Back to selector", lambda: self.quit(0), "big", "value"),
                       True, True, 0)
        v.pack_start(row, False, False, 0)
        self.popups._show(v)

    def show(self, name):
        self.stack.set_visible_child_name(name)
        self.nav.select(name)
        if name == "settings":
            self.settings.refresh()
        if name != "machine":
            self.panel.stop()

    # ------------------------------------------------------------ machine

    def _units(self):
        m = self.conn.machine
        if m is not None:
            return m.modal.units
        return "in" if self.store.get("imperial_units") else "mm"

    def _connection_changed(self):
        m = self.conn.machine
        self.editor.machine = m
        self.settings.refresh()
        self.machine_screen.refresh()

    def _machine_event(self, kind, **info):
        self.panel.on_event(kind, **info)
        if kind == "error":
            self.popups.message("Controller error", info.get("text", "error"))
        if kind == "setting":
            self.editor.from_controller(info["key"], info["value"])
        elif kind == "ident":
            self._connection_changed()

    def _reboot(self):
        self.popups.confirm("Reboot", "Reboot the touchscreen now?",
                            lambda: subprocess.call(["sudo", "-n", "/sbin/reboot"]), yes="Reboot")

    # ------------------------------------------------------------ run

    def start(self):
        self.win.show_all()
        self.show("machine")
        self.conn.start()
        GLib.timeout_add(REFRESH_MS, self._refresh)
        if self.store.problems:
            self.popups.message("Settings", "Some settings couldn't be read and use defaults:\n"
                                + "\n".join(self.store.problems[:6]))

    def _refresh(self):
        if self.stack.get_visible_child_name() == "machine":
            self.machine_screen.refresh()
        return True

    def quit(self, code):
        self.exit_code = code
        Gtk.main_quit()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true", help="use the fake controller (desktop)")
    ap.add_argument("--settings-dir", help="instead of ~/.config/rcnc")
    a = ap.parse_args(argv)
    app = App(fake=a.fake, store_dir=a.settings_dir)
    app.start()
    Gtk.main()
    return app.exit_code


if __name__ == "__main__":
    sys.exit(main())
