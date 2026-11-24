#!/usr/bin/env python3
"""gDeck: the program the launcher starts for "gDeck" (gdeck/ui/run.sh).

    python3 -m ui.app            on the Pi (finds the controller on /dev/ttyACM*)
    python3 -m ui.app --fake     desktop: comm.fake.FakeController instead of a serial port

Screens (bottom tabs): Machine (home), Run, Probe, Files, Tools, Setup. A web upload page runs on
port 80 (ui/web/), and, if switched on in Setup > Network, the job files are shared with a
Mac's Finder from the same server (ui/web/dav.py). Exit (Machine screen top bar) offers Back to selector (exit code 0) and Reboot.

The machine state drives the screen: when a running job needs the user (M6 tool change, manual
spindle, an error) the UI switches to Run, where a full-screen card says what to do.
"""
import os
import argparse
import time
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

from comm import link as L  # noqa: E402
from comm.machine import Machine  # noqa: E402

from . import features  # noqa: E402
from . import widgets as W  # noqa: E402
from .files import logic as F  # noqa: E402
from .files.screen import FilesScreen, pick_file  # noqa: E402
from .gamepad import Gamepad  # noqa: E402
from .machine.logic import MachinePanel, motor_error_rows  # noqa: E402
from .machine.screen import MachineScreen  # noqa: E402
from .macros import Macros  # noqa: E402
from .navbar import NavBar  # noqa: E402
from .probe.logic import ProbePanel  # noqa: E402
from .probe.screen import ProbeScreen  # noqa: E402
from .run.logic import RunPanel  # noqa: E402
from .run.screen import RunScreen  # noqa: E402
from .settings.editor import Editor  # noqa: E402
from .settings.network import Network  # noqa: E402
from .settings.screen import SettingsScreen  # noqa: E402
from .settings import sync  # noqa: E402
from .settings.store import Store  # noqa: E402
from .tools.logic import ToolsPanel, startup_outputs  # noqa: E402
from .tools.screen import ToolsScreen  # noqa: E402
from .web.dav import Share  # noqa: E402
from .web.server import Bridge, UploadServer  # noqa: E402

POLL_MS = 10
REFRESH_MS = 100
RECONNECT_MS = 2000
TRASH_CHECK_MS = 3600 * 1000


class Connection:
    """Owns the Machine: finds the port, polls it, drops it when the port goes away."""

    def __init__(self, on_change, on_event, fake=False, setup=None, trace=None):
        self.on_change, self.on_event, self.fake = on_change, on_event, fake
        self.trace = trace              # fn() -> bool: Setup > Debug > Log controller traffic
        self.setup = setup              # -> (frames, block reason, note): ui.settings.sync.plan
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
                from comm.fake import FakeController
                self.link = FakeController()
            else:
                port = L.find_port()
                if not port:
                    self.error = "no controller on USB"
                    return
                self.link = L.SerialLink(port)
                if self.trace is not None:
                    self.link = L.TraceLink(self.link, self.trace)
            self.machine = Machine(self.link, on_event=self.on_event)
            if self.setup is not None:
                frames, block, note = self.setup()
                if frames is not None:
                    self.machine.set_up_on_connect(frames)
                # The desktop fake moves nothing: don't block it for a missing RTS-X.conf.
                self.machine.motion_block = None if self.fake else block
                if note:
                    print(note, file=sys.stderr)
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
    def __init__(self, fake=False, store_dir=None, window=None, rtsx_conf=None, web=True):
        W.install_css()
        self.store = Store(store_dir, rtsx_conf=rtsx_conf)
        self.editor = Editor(self.store, None, units=self._units)
        self.conn = Connection(self._connection_changed, self._machine_event, fake=fake,
                               setup=self._controller_setup,
                               trace=lambda: self.store.get("debug_trace"))
        self.exit_code = 0
        self._outputs_done_for = None
        os.makedirs(F.job_dir(), exist_ok=True)
        self.trash = F.Trash()

        self.win = window or Gtk.Window(title="gDeck")
        self.win.set_decorated(False)
        self.win.fullscreen()
        self.win.connect("delete-event", lambda *_a: self.quit(0) or False)
        overlay = Gtk.Overlay()
        self.win.add(overlay)
        self.popups = W.Popups(overlay)
        W.set_help_popups(self.popups)    # long-press help on every button (ui/help.py)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        overlay.add(root)
        self.stack = Gtk.Stack()
        root.pack_start(self.stack, True, True, 0)
        machine = lambda: self.conn.machine          # noqa: E731
        self.panel = MachinePanel(machine, self.store)
        self.run = RunPanel(machine, self.store, self.trash, panel=self.panel)
        self.tools = ToolsPanel(machine, self.store)
        self.probe = ProbePanel(machine, self.store, self.tools)
        self.macros = Macros(self.store, machine, F.job_dir())

        tool_text = self._tool_text
        self.machine_screen = MachineScreen(
            self.panel, self.popups, on_system=self._system, on_setup=lambda: self.show("settings"),
            macros=self.macros, tool_text=tool_text,
            pick_file=lambda title, fn: pick_file(self.popups, title, fn))
        self.machine_screen.on_motor_error = self._motor_errors_popup
        self.run_screen = RunScreen(self.run, self.panel, self.popups,
                                    on_files=self._files_from_run, tool_text=tool_text)
        self.probe_screen = ProbeScreen(self.probe, self.panel, self.popups, tool_text=tool_text)
        self.files_screen = FilesScreen(self.store, self.popups, self.panel, self.trash,
                                        on_load=self._load_file, tool_text=tool_text,
                                        busy=self._share_busy)
        self.tools_screen = ToolsScreen(self.tools, self.panel, self.popups, tool_text=tool_text)
        self.gamepad = Gamepad(self.panel, self.store)
        self._pad_watch = None
        self.network = Network()
        self.network.web_port = None
        self.settings = SettingsScreen(self.editor, self.popups, network=self.network,
                                       gamepad=self.gamepad, on_restart=lambda: self.quit(0))
        self.screens = {"machine": self.machine_screen, "run": self.run_screen,
                        "probe": self.probe_screen, "files": self.files_screen,
                        "tools": self.tools_screen, "settings": self.settings}
        for name, scr in self.screens.items():
            self.stack.add_named(scr, name)

        self.nav = NavBar(self.show)
        root.pack_start(self.nav, False, False, 0)
        self.web = None
        if web:
            self.web = UploadServer(Bridge(F.job_dir, self._web_status, self.run.upload,
                                           in_main=GLib.idle_add))
        self.store.listen(lambda key, _v: key == "file_share" and self._apply_share())

    # ------------------------------------------------------------ pages

    def _system(self):
        """Exit menu: back to the startup selector, shut down or reboot the touchscreen."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        v.pack_start(W.label("Exit", "title"), False, False, 0)
        v.pack_start(W.label("Back to the selector (Stock RTS-X / gDeck), shut the touchscreen "
                             "down, or reboot it.", wrap=True), False, False, 0)
        row = Gtk.Box(spacing=18, homogeneous=True)
        row.pack_start(W.button("Shut down", self._shutdown, "big"), True, True, 0)
        row.pack_start(W.button("Reboot", self._reboot, "big"), True, True, 0)
        v.pack_start(row, False, False, 0)
        row = Gtk.Box(spacing=18, homogeneous=True)
        row.pack_start(W.button("Cancel", self.popups.close, "big"), True, True, 0)
        row.pack_start(W.button("Back to selector", lambda: self.quit(0), "big", "value"),
                       True, True, 0)
        v.pack_start(row, False, False, 0)
        self.popups._show(v)

    def _files_from_run(self):
        """Run's "Change file": Files with a Cancel back to Run (the loaded file stays)."""
        self.show("files")
        self.files_screen.set_return(lambda: self.show("run"))

    def show(self, name):
        if name != "files" and hasattr(self, "files_screen"):
            self.files_screen.set_return(None)
        if self.stack.get_visible_child_name() in ("machine", "probe") and name != \
                self.stack.get_visible_child_name():
            self.panel.stop()            # never leave a jog running behind another screen
        self.stack.set_visible_child_name(name)
        self.nav.select(name)
        if name == "settings":
            self.settings.refresh()
        elif name == "files":
            self.files_screen.reload()
        self._refresh()

    def _load_file(self, path):
        msg = self.run.load(path)
        if msg is None:
            self.show("run")
        return msg

    def _tool_text(self):
        return self.tools.tooling.current_text(self._units() == "in")

    def _apply_share(self):
        """Setup > Network > Share the job files: on/off at once, no restart (ui/web/dav.py)."""
        if self.web is None:
            return
        b = self.web.bridge
        if self.store.get("file_share") and self.web.httpd is not None:
            if b.share is None:
                b.share = Share(F.job_dir, F.share_meta_dir(),
                                trash_put=lambda p: b.call(lambda: self.trash.put(p)))
        else:
            b.share = None

    def _share_busy(self):
        web = getattr(self, "web", None)            # the Files screen asks before it exists
        share = web.bridge.share if web is not None else None
        return share.busy_paths() if share is not None else set()

    def _web_status(self):
        v = self.panel.view()
        return {"state": v.state, "file": self.run.file.name if self.run.file else None,
                "running": self.run.running()}

    # ------------------------------------------------------------ machine

    def _units(self):
        m = self.conn.machine
        if m is not None:
            return m.modal.units
        return "in" if self.store.get("imperial_units") else "mm"

    def _controller_setup(self):
        """On every (re)connect: what RTS-X pushes when it connects (ui.settings.sync)."""
        changed = sync.refresh_from_rtsx(self.store)
        if changed:
            self.popups.message("Settings", "Machine settings were changed in stock RTS-X and have "
                                "been copied: " + ", ".join(changed[:8]))
        return sync.plan(self.store)

    def _connection_changed(self):
        m = self.conn.machine
        self.editor.machine = m
        if m is None:
            self._outputs_done_for = None
        self.settings.refresh()
        self.machine_screen.refresh()

    LOGGED_EVENTS = ("error", "state", "motor_errors", "routine_start", "routine_done", "estop",
                     "recovered", "ident", "controller_setup")

    def _machine_event(self, kind, **info):
        if kind in self.LOGGED_EVENTS:
            # stdout goes to gdeck/launcher.log: what happened, even before the USB capture starts.
            print("%s gdeck: %s %s" % (time.strftime("%F %T"), kind,
                                       " ".join("%s=%s" % kv for kv in sorted(info.items()))),
                  flush=True)
        in_job = self.run.running()
        self.panel.on_event(kind, **info)
        self.run.on_event(kind, **info)
        self.tools.on_event(kind, **info)
        self.probe.on_event(kind, **info)
        m = self.conn.machine
        # In a job the Run card shows it; during a routine the routine's own failure message does
        # (the machine stops the routine right after this event, with the reason).
        # A manual jog the controller refuses (travel exceeded at the end of travel): no popup, the
        # axis just stays at the end (owner's choice, 2026-11-23).
        quiet_jog = kind == "error" and info.get("jog") and info.get("code") == 4
        if kind == "error" and not in_job and not quiet_jog and \
                not (m is not None and m.routine is not None):
            line = info.get("line")
            self.popups.message("Controller error", info.get("text", "error") +
                                (" (line %s)" % line if line else ""))
        if kind == "motor_errors" and (any(info["errors"]) or self._motor_popup_open()):
            self._motor_errors_popup(info["errors"])
        if kind == "routine_done" and not info.get("ok") and info.get("name") == "homing":
            self.popups.message("Homing failed", info.get("message", ""))
        if kind == "setting":
            self.editor.from_controller(info["key"], info["value"])
        elif kind in ("tool_offset", "spindle_offset"):
            # Keep what the controller has, so the next connect pushes it back (ui.settings.sync).
            self.store.set("tool_offset" if kind == "tool_offset" else "spindle_reference",
                           info["mm"], save=False)
            self.store.set("offsets_time", time.time())
        elif kind == "ident":
            self._connection_changed()
        elif kind == "state" and m is not None and self._outputs_done_for is not m:
            # First status from this controller: switch on the "on at start-up" outputs once.
            self._outputs_done_for = m
            startup_outputs(m, self.store)
        if kind in ("toolchange_request", "state", "done", "error") and \
                self.run.current_prompt() is not None and \
                self.stack.get_visible_child_name() != "run":
            self.show("run")             # the job needs the user: show its card

    # ------------------------------------------------------------ motor errors (RTS-X MessageMotorError)

    def _motor_popup_open(self):
        return getattr(self, "_motor_popup", None) is not None and \
            self.popups.current is self._motor_popup

    def _motor_errors_popup(self, errors):
        """Which motor is in error, a Reset per motor (0x07), Dismiss. Rebuilt on every change, so
        it turns into "cleared" once the controller reports all motors ready."""
        m = self.conn.machine
        rows = motor_error_rows(errors, features.ROTARY)
        bad = any(err for _n, _i, err in rows)
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        v.pack_start(W.label("Motor error" if bad else "Motor errors cleared", "title"), False, False, 0)
        v.pack_start(W.label(
            "A closed-loop motor stalled or its driver faulted (for example a crash into an end "
            "stop). Make sure the axis is free, then tap Reset for each motor in error."
            if bad else "All motors are ready. Home all axes again before you cut: the controller "
            "forgot its home position.", wrap=True), False, False, 0)
        for name, i, err in rows:
            row = Gtk.Box(spacing=18)
            row.pack_start(W.label("%s axis: %s" % (name, "Error" if err else "Ready"),
                                   "title" if err else ""), True, True, 0)
            if err and m is not None:
                row.pack_start(W.button("Reset %s" % name, lambda i=i: m.reset_motor(i), "big",
                                        "value"), False, False, 0)
            v.pack_start(row, False, False, 0)
        v.pack_start(self.popups._buttons(("Dismiss", self.popups.close, ())), False, False, 0)
        self.popups._show(v)
        self._motor_popup = self.popups.current

    def _shutdown(self):
        """Same command as RTS-X's Shutdown (sudo nohup shutdown -h now, seen in the journal)."""
        self.popups.confirm("Shut down", "Shut the touchscreen down now? Wait until the screen "
                            "goes dark before switching the machine off.",
                            lambda: subprocess.call(["sudo", "-n", "/usr/bin/nohup", "/sbin/shutdown",
                                                     "-h", "now"]), yes="Shut down")

    def _reboot(self):
        self.popups.confirm("Reboot", "Reboot the touchscreen now?",
                            lambda: subprocess.call(["sudo", "-n", "/sbin/reboot"]), yes="Reboot")

    # ------------------------------------------------------------ run

    def start(self):
        self.win.show_all()
        if self.win.get_window() is not None and not isinstance(self.win, Gtk.OffscreenWindow):
            W.hide_cursor(self.win)
        self.show("machine")
        self.conn.start()
        GLib.timeout_add(REFRESH_MS, self._refresh)
        self._empty_trash()
        GLib.timeout_add(TRASH_CHECK_MS, self._empty_trash)
        self._check_gamepad()
        GLib.timeout_add(2000, self._check_gamepad)
        if self.web is not None:
            if self.web.start():
                self.network.web_port = self.web.public_port
            self._apply_share()
            if self.web.error:
                print("web upload page: %s" % self.web.error, file=sys.stderr)
        if self.store.problems:
            self.popups.message("Settings", "Some settings couldn't be read and use defaults:\n"
                                + "\n".join(self.store.problems[:6]))

    def _check_gamepad(self):
        """Hot-plug: open a gamepad when one appears; reads go through a GLib fd watch."""
        gp = self.gamepad
        if gp.fd is None and gp.open():
            self._pad_watch = GLib.io_add_watch(gp.fd, GLib.PRIORITY_DEFAULT,
                                                GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                                                self._pad_input)
        return True

    def _pad_input(self, *_a):
        ok = self.gamepad.read()
        if not ok:
            self._pad_watch = None
        return ok

    def _empty_trash(self):
        try:
            self.trash.auto_empty(self.store.get("trash_days"))
        except OSError:
            pass
        return True

    def _refresh(self):
        name = self.stack.get_visible_child_name()
        scr = self.screens.get(name)
        if scr is not None and name != "settings":
            scr.refresh()
        elif name == "settings":
            self.settings._pad_refresh()
            self.settings.tick()
        # a job card can be needed while another screen is shown
        if name != "run" and self.run.current_prompt() is not None and \
                self.run.current_prompt().kind == "toolchange":
            self.show("run")
        return True

    def quit(self, code):
        self.exit_code = code
        if self.web is not None:
            self.web.stop()
        Gtk.main_quit()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true", help="use the fake controller (desktop)")
    ap.add_argument("--settings-dir", help="instead of ~/.config/gdeck")
    ap.add_argument("--no-web", action="store_true", help="don't start the upload page")
    a = ap.parse_args(argv)
    app = App(fake=a.fake, store_dir=a.settings_dir, web=not a.no_web)
    app.start()
    Gtk.main()
    return app.exit_code


if __name__ == "__main__":
    sys.exit(main())
