#!/usr/bin/env python3
"""gDeck: the program the launcher starts for "gDeck" (gdeck/ui/run.sh).

    python3 -m ui.app            finds the selected controller on USB (comm/controllers/<name>)
    python3 -m ui.app --fake     desktop: the selected controller's fake instead of a serial port

Screens (bottom tabs): Machine (home), Run, Probe, Files, Tools, Setup. A web upload page runs on
port 80 (ui/web/), and, if switched on in Setup > Network, the job files are shared with a
Mac's Finder from the same server (ui/web/dav.py). Exit (top bar of every screen) asks Cancel / Shut down (no Reboot: owner, 2026-12-03),
with a remembered "Park near home first" checkbox (MachinePanel.park_near_home).
After a while with nobody using it (Setup > Preferences > Power, on by default: 30 min) a 30 s
countdown shows, then it shuts down unless Cancel is tapped (ui/idle.py; never parks).
After a parked shutdown, if Setup > Preferences > Power says so, the next power-on homes by itself
(slow pass only) after a 7 s countdown that Cancel stops (ui/autohome.py).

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
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from comm import params as PARAMS  # noqa: E402
from comm import link as L  # noqa: E402
from comm import state as P  # noqa: E402
import host  # noqa: E402
from host.update import updater as U  # noqa: E402
from .motor_alarm import MotorAlarmSettle  # noqa: E402
from comm import controllers  # noqa: E402

from . import features  # noqa: E402
from . import startup  # noqa: E402
from . import widgets as W
from .help import COMMON  # noqa: E402
from .files import logic as F  # noqa: E402
from .files.screen import FilesScreen, pick_file  # noqa: E402
from .gamepad import Gamepad  # noqa: E402
from .autohome import AutoHome  # noqa: E402
from .idle import IdleTimer, machine_busy  # noqa: E402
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
from .settings import connect  # noqa: E402
from .settings.store import Store  # noqa: E402
from .topbar import TopBar  # noqa: E402
from .tools.logic import ToolsPanel, startup_outputs  # noqa: E402
from .tools.screen import ToolsScreen  # noqa: E402
from .tools.setter_screen import SetterSetupScreen  # noqa: E402
from .tools.setter_setup import SetterSetup  # noqa: E402
from .web.dav import Share  # noqa: E402
from .web.server import Bridge, UploadServer  # noqa: E402
from .web.api import WebApi  # noqa: E402

POLL_MS = 10
REFRESH_MS = 100
RECONNECT_MS = 2000
TRASH_CHECK_MS = 3600 * 1000
POWER_OFF_NOTE_MS = 3000       # "Parking failed" note shown this long before shutting down anyway


class Connection:
    """Owns the Machine: finds the port, polls it, drops it when the port goes away.

    threaded: poll on gDeck's own thread (ui/mainlock.py), so a busy screen can't hold up the
    G-code stream; the app's main loop must then be mainlock.run_main_loop. Otherwise (tests) a
    GLib timer polls every POLL_MS on the GTK thread, as before."""

    def __init__(self, on_change, on_event, fake=False, setup=None, trace=None, firmware=None,
                 threaded=False, tap=None):
        self.on_change, self.on_event, self.fake = on_change, on_event, fake
        self.tap = tap                  # ui.remote.Server: keeps the traffic for remote control
        self.threaded = threaded
        self.lock = None                # mainlock.MachineLock when threaded
        self.poller = None
        self.firmware = firmware or (lambda: controllers.DEFAULT)   # Setup > Preferences > Controller firmware
        self.trace = trace              # fn() -> bool: Setup > Debug > Log controller traffic
        self.setup = setup              # (controller package) -> (frames, block reason, note): ui.settings.connect.plan
        self.machine, self.link = None, None
        self.error = None

    def start(self):
        if self.threaded:
            from . import mainlock
            self.lock = mainlock.LOCK = mainlock.MachineLock()
            self.poller = mainlock.PollThread(self.lock, lambda: self.machine,
                                              lambda e: self.drop("connection lost: %s" % e))
        self.try_connect()
        if self.poller is not None:
            self.poller.start()
        else:
            GLib.timeout_add(POLL_MS, self._poll)
        GLib.timeout_add(RECONNECT_MS, self._reconnect)

    def stop(self):
        if self.poller is not None:
            self.poller.stop()

    def _event(self, kind, **info):
        """Machine events: screen code, so on the GTK thread (mainlock.MachineLock.deliver)."""
        if self.lock is None:
            self.on_event(kind, **info)
            return
        from .mainlock import ASYNC_EVENTS
        run = (lambda: self.on_event(kind, **info))
        (self.lock.post if kind in ASYNC_EVENTS else self.lock.deliver)(run)

    def try_connect(self):
        if self.machine:
            return
        try:
            name = self.firmware()
            ctl = controllers.get(name)
            if self.fake:
                self.link = ctl.fake_link()
            else:
                port = ctl.find_port()
                if not port:
                    self.error = "no controller on USB"
                    return
                self.link = L.SerialLink(port)
                if self.trace is not None:
                    self.link = L.TraceLink(self.link, self.trace, ctl.trace_lines)
            if self.tap is not None:
                self.link = self.tap.wrap_link(self.link, ctl.trace_lines)
            self.machine = ctl.machine_class()(self.link, on_event=self._event)
            if self.setup is not None:
                frames, block, note = self.setup(ctl)
                if frames is not None:
                    self.machine.set_up_on_connect(frames)
                # The desktop fake moves nothing: don't block it for settings not set up.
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
    def __init__(self, fake=False, store_dir=None, window=None, web=True,
                 threaded=False, remote=False):
        W.install_css()
        from . import ripple
        ripple.install()                 # tap feedback on every button
        self.store = Store(store_dir)
        self.remote = None               # ui/remote.py: control over SSH for test sessions
        self._motor_settle = MotorAlarmSettle()     # when the motor error dialog may change
        self._motor_timer = None
        if remote:
            from . import remote as R
            self.remote = R.Server(self, R.sock_path(self.store.dir))
        # Setup > Parameters: the process-wide copy for code with no store (G-code layer, web)
        PARAMS.configure(self.store.get("params"))
        self.store.listen(lambda key, _v: key in ("params", None)
                          and PARAMS.configure(self.store.get("params")))
        self.editor = Editor(self.store, None, units=self._units)
        self.conn = Connection(self._connection_changed, self._machine_event, fake=fake,
                               setup=self._controller_setup,
                               trace=lambda: self.store.get("debug_trace"),
                               firmware=lambda: self.store.get("controller_firmware"),
                               threaded=threaded, tap=self.remote)
        self.exit_code = 0
        self.quitting = False            # threaded main loop: ends when this turns True
        self.fake = fake
        self.idle = IdleTimer(self.store)
        self._idle_popup = None          # the countdown dialog's shade while it is up
        self._idle_label = None
        self._powering_off = False       # a shutdown / reboot is under way (parking first)
        self._outputs_done_for = None
        os.makedirs(F.job_dir(), exist_ok=True)
        self.trash = F.Trash()

        self.win = window or Gtk.Window(title="gDeck")
        from . import desktop_scale
        if desktop_scale.FACTOR != 1.0:          # desktop preview: a window of the Pi screen's shape
            self.win.set_default_size(*desktop_scale.window_size())
            self.win.set_resizable(False)
        else:
            self.win.set_decorated(False)
            self.win.fullscreen()
        self.win.connect("delete-event", lambda *_a: self.quit(0) or False)
        # Any tap or key counts as use (ui/idle.py): seen here before GTK hands the event to a
        # widget (a button that takes the press would hide it from the window), then passed on.
        Gdk.event_handler_set(self._gdk_event, None)
        overlay = Gtk.Overlay()
        self.win.add(overlay)
        self.popups = W.Popups(overlay)
        W.set_help_popups(self.popups)    # long-press help on every button (ui/help.py)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        overlay.add(root)
        self.stack = Gtk.Stack()
        root.pack_start(self.stack, True, True, 0)
        TopBar.default_exit = self._system      # Exit on every screen's top bar
        machine = lambda: self.conn.machine          # noqa: E731
        self.panel = MachinePanel(machine, self.store)
        self.autohome = AutoHome(self.panel, self.store)
        self._autohome_popup = None      # the auto-home countdown dialog while it is up
        self._autohome_label = None
        self.run = RunPanel(machine, self.store, self.trash, panel=self.panel)
        self.tools = ToolsPanel(machine, self.store)
        self.probe = ProbePanel(machine, self.store, self.tools, rotation=self.panel.rotation)
        self.macros = Macros(self.store, machine, F.job_dir())

        tool_text = self._tool_text
        self.machine_screen = MachineScreen(
            self.panel, self.popups, on_system=self._system, on_setup=lambda: self.show("settings"),
            macros=self.macros, tool_text=tool_text,
            pick_file=lambda title, fn: pick_file(self.popups, title, fn))
        self.machine_screen.on_motor_error = self._motor_errors_popup
        # Tapping a "Not homed" pill (any screen's top bar) asks to Home all, like the Machine
        # screen's Home all button (owner, 2026-12-02).
        TopBar.on_pill = lambda v: (self.machine_screen.ask_home("all")
                                    if v.state == "Not homed" else None)
        TopBar.rotation_text = self.panel.rotation.chip_text
        self.run_screen = RunScreen(self.run, self.panel, self.popups,
                                    on_files=self._files_from_run, tool_text=tool_text)
        self.probe_screen = ProbeScreen(self.probe, self.panel, self.popups, tool_text=tool_text)
        self.files_screen = FilesScreen(self.store, self.popups, self.panel, self.trash,
                                        on_load=self._load_file, tool_text=tool_text,
                                        busy=self._share_busy, share_urls=self._share_urls)
        self.tools_screen = ToolsScreen(self.tools, self.panel, self.popups, tool_text=tool_text)
        self.gamepad = Gamepad(self.panel, self.store)
        self._pad_watch = None
        self.network = Network()
        self.network.web_port = None
        self.updater = U.Updater(self.store.dir)
        self.settings = SettingsScreen(self.editor, self.popups, network=self.network,
                                       gamepad=self.gamepad, on_restart=lambda: self.quit(0),
                                       pick_file=lambda title, fn: pick_file(self.popups, title, fn),
                                       on_setter_setup=self._setter_setup,
                                       updater=self.updater, busy=self._update_blocked)
        self.setter_wizard = SetterSetup(self.panel, self.store)
        self.setter_screen = SetterSetupScreen(self.setter_wizard, self.panel, self.popups,
                                               on_close=self._setter_closed, tool_text=tool_text)
        self.screens = {"machine": self.machine_screen, "run": self.run_screen,
                        "probe": self.probe_screen, "files": self.files_screen,
                        "tools": self.tools_screen, "settings": self.settings,
                        "setter_setup": self.setter_screen}
        for name, scr in self.screens.items():
            self.stack.add_named(scr, name)

        self.nav = NavBar(self.show)
        root.pack_start(self.nav, False, False, 0)
        self.web = None
        self.web_api = None
        if web:
            bridge = Bridge(F.job_dir, self._web_status, self._web_upload, in_main=GLib.idle_add)
            self.web_api = WebApi(lambda: self.conn.machine, self.run, self.panel, self.store,
                                  self.trash, job_dir=F.job_dir,
                                  busy_paths=lambda: bridge.share.busy_paths() if bridge.share else ())
            bridge.api = self.web_api
            self.web = UploadServer(bridge)
        self.store.listen(lambda key, _v: key == "file_share" and self._apply_share())
        # Machine settings just confirmed: reconnect, so they're pushed and motion is allowed.
        self.store.listen(lambda key, v: key == "machine_set_up" and v and self.conn.machine
                          is not None and self.conn.drop("machine settings confirmed"))

    # ------------------------------------------------------------ pages

    def _system(self):
        """Exit: Cancel or Shut down (green, right); the card is the confirmation. No Reboot
        (owner, 2026-12-03: rare, and power-cycling does it)."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        v.pack_start(W.label("Shut down", "title"), False, False, 0)
        v.pack_start(W.label("Shut the touchscreen down now? Wait until the screen goes dark "
                             "before switching the machine off.", wrap=True), False, False, 0)
        why = self.panel.park_unavailable()
        park = Gtk.CheckButton(label="Park near home first")
        park.set_active(bool(self.store.get("park_before_power_off")) and not why)
        park.set_sensitive(not why)     # the saved choice stays as it was while greyed out
        park.connect("toggled", lambda b: self.store.set("park_before_power_off", b.get_active()))
        v.pack_start(park, False, False, 0)
        hint = ("Moves to %g mm from each X, Y and Z home end (Z lifts first). The next homing "
                "then starts with its slow pass right there, and homes at full speed if the "
                "machine was moved." % self.panel.park_clearance())
        if self.store.get("auto_home_after_park") and self.autohome.supported():
            hint += (" At the next power-on it homes by itself (slow speed only) after a %d s "
                     "countdown." % self.autohome.countdown_s())
        if why:
            hint = "Only available once the machine is homed%s. " % (
                "" if why == "Home first" else " and idle (now: %s)" % why) + hint
        v.pack_start(W.label(hint, "hint", wrap=True), False, False, 0)
        # Launcher turned off in Setup: show it once at the next start (default off, not kept).
        once = None
        if startup.offer_once(self.store):
            once = Gtk.CheckButton(label="Show the launcher at the next start")
            v.pack_start(once, False, False, 0)
            v.pack_start(W.label("To choose other software at power-on, this time only.", "hint",
                                 wrap=True), False, False, 0)
        v.pack_start(self.popups._buttons(
            ("Cancel", self.popups.close, (), COMMON["cancel"]),
            ("Shut down", lambda: self._shutdown(bool(once and once.get_active())), ("yes",),
             "Shuts the touchscreen computer down safely (parking first if ticked). Wait until "
             "the screen goes dark before switching the machine off.")), False, False, 0)
        self.popups._show(v)

    def _setter_setup(self):
        """Setup > Tools > Set up tool setter…: the wizard on its own screen (no nav tab)."""
        why = self.setter_wizard.start()
        if why:
            return why
        self.show("setter_setup")
        return None

    def _setter_closed(self):
        self.show("settings")
        self.settings.show_page("Tools")

    def _files_from_run(self):
        """Run's "Load file": Files with a Cancel back to Run (the loaded file stays)."""
        self.show("files")
        self.files_screen.set_return(lambda: self.show("run"))

    def show(self, name):
        if name != "files" and hasattr(self, "files_screen"):
            self.files_screen.set_return(None)
        if self.stack.get_visible_child_name() == "setter_setup" and name != "setter_setup":
            self.setter_wizard.cancel()  # left by a nav tab: stop jogging, save nothing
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

    def _load_file(self, path, rapids=None):
        msg = self.run.load(path, rapids=rapids)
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

    def _share_urls(self):
        """Finder addresses while the share is actually serving, else []."""
        web = getattr(self, "web", None)
        if web is None or web.bridge.share is None or not getattr(self, "network", None):
            return []
        return self.network.share_urls()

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

    def _controller_setup(self, ctl):
        """On every (re)connect: gDeck's settings for the controller (ui.settings.connect)."""
        return connect.plan(self.store, ctl)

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
        if self.remote is not None:
            self.remote.on_event(kind, info)
        in_job = self.run.running()
        self.panel.on_event(kind, **info)
        self.run.on_event(kind, **info)
        if self.web_api is not None:
            self.web_api.on_event(kind, **info)
        self.tools.on_event(kind, **info)
        self.probe.on_event(kind, **info)
        m = self.conn.machine
        # In a job the Run card shows it; during a routine the routine's own failure message does
        # (the machine stops the routine right after this event, with the reason).
        # A manual jog the controller refuses (travel exceeded at the end of travel): no popup, the
        # axis just stays at the end (owner's choice, 2026-11-23).
        quiet_jog = kind == "error" and info.get("jog") and info.get("code") == 4
        if self._powering_off:
            pass         # the Parking card / "Parking failed" note says what happened
        elif kind == "error" and not in_job and not quiet_jog and \
                not (m is not None and m.routine is not None):
            line = info.get("line")
            self.popups.message("Controller error", info.get("text", "error") +
                                (" (line %s)" % line if line else ""))
        if kind == "motor_errors" and not self._powering_off and \
                (any(info["errors"]) or info.get("unknown") or self._motor_popup_open()):
            self._motor_settle.changed(info.get("unknown"))
            if self._motor_timer is None:
                self._motor_timer = GLib.timeout_add(300, self._motor_check)
        if kind == "routine_done" and not info.get("ok") and info.get("name") == "homing":
            self.popups.message("Homing failed", info.get("message", ""))
        if kind == "setting" and isinstance(info.get("key"), str):
            # A store key the controller reported; grblHAL's numbered $N replies aren't store
            # values (2026-12-14: the $395 read at connect crashed here).
            self.editor.from_controller(info["key"], info["value"])
        elif kind in ("tool_offset", "spindle_offset"):
            # Keep what the controller has, so the next connect pushes it back (ui.settings.connect).
            self.store.set("tool_offset" if kind == "tool_offset" else "spindle_reference",
                           info["mm"])
        elif kind == "ident":
            self._connection_changed()
        elif kind == "state" and m is not None and self._outputs_done_for is not m:
            # First status from this controller: switch on the "on at start-up" outputs once.
            self._outputs_done_for = m
            startup_outputs(m, self.store)
        if kind in ("toolchange_request", "m0_pause", "state", "done", "error") and \
                self.run.current_prompt() is not None and \
                self.stack.get_visible_child_name() != "run":
            self.show("run")             # the job needs the user: show its card

    # ------------------------------------------------------------ motor errors

    def _motor_check(self):
        """Build the motor error dialog once the alarm mask has settled (ui/motor_alarm.py)."""
        if not self._motor_settle.due():
            return True
        self._motor_timer = None
        unknown = self._motor_settle.done()
        m = self.conn.machine
        errs = getattr(m, "motor_errors", None) or ()
        in_error = m is not None and m.status.get("state") == P.MachState.MOTOR_ERROR
        if not self._powering_off and (any(errs) or unknown or in_error or self._motor_popup_open()):
            self._motor_errors_popup(errs)
        return False

    def _motor_popup_open(self):
        return getattr(self, "_motor_popup", None) is not None and \
            self.popups.current is self._motor_popup

    @staticmethod
    def _motors_ready_text(m):
        """After the errors clear: say what the controller really did with the home position (a
        reset makes it forget; an alarm that cleared by itself leaves it)."""
        if m is not None and m.homed is not None and all(m.homed[:3]):
            return ("All motors are ready. The controller kept its home position, but if an axis "
                    "jumped or lost steps while the alarm was on, home again before you cut.")
        return ("All motors are ready. Home all axes again before you cut: the controller forgot "
                "its home position.")

    def _motor_errors_popup(self, errors, reset_sent=False):
        """Which motor is in error, a Reset per motor, Reset all, Dismiss. Rebuilt on every change,
        so it turns into "cleared" once the controller reports all motors ready; rebuilt with a
        note when a reset is tapped (the list itself may not change: a driver still faulted comes
        straight back, 2026-12-14)."""
        m = self.conn.machine
        rows = motor_error_rows(errors, features.ROTARY)
        bad = any(err for _n, _i, err in rows)
        # In motor error, but no driver named (its alarm line cleared before the controller was
        # asked, 2026-12-14): Reset all for every motor, no per-motor rows.
        unknown = not bad and m is not None and m.status.get("state") == P.MachState.MOTOR_ERROR
        if unknown:
            rows = [(n, i, True) for n, i, _e in rows]
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        v.pack_start(W.label("Motor error" if bad or unknown else "Motor errors cleared", "title"),
                     False, False, 0)
        v.pack_start(W.label(
            "A servo driver reported an alarm (a stall or a crash), but none still says which "
            "motor: its alarm can clear by itself. Make sure the axes are free, then tap Reset all."
            if unknown else
            "A closed-loop motor stalled or its driver faulted (for example a crash into an end "
            "stop). Make sure the axis is free, then tap Reset all (or Reset for one motor)."
            if bad else self._motors_ready_text(m), wrap=True), False, False, 0)
        for name, i, err in ([] if unknown else rows):
            row = Gtk.Box(spacing=18)
            row.pack_start(W.label("%s axis: %s" % (name, "Error" if err else "Ready"),
                                   "title" if err else ""), True, True, 0)
            if err and m is not None:
                row.pack_start(W.button("Reset %s" % name, lambda i=i: reset([i]), "big",
                                        "value", help=(
                                            "Clears this motor's error (closed-loop drive) so it "
                                            "can move again. Check the axis is free first. You'll "
                                            "need to home again.")), False, False, 0)
            v.pack_start(row, False, False, 0)
        if reset_sent and (bad or unknown):
            v.pack_start(W.label(
                "Reset sent at %s. A motor still shown in error a few seconds later has a "
                "driver that still reports a fault: check the axis is free and not blocked."
                % time.strftime("%H:%M:%S"), wrap=True), False, False, 0)

        def reset(drivers):
            m.reset_motors(drivers) if len(drivers) > 1 else m.reset_motor(drivers[0])
            self._motor_settle.reset_sent()
            self._motor_errors_popup(m.motor_errors, reset_sent=True)
        dismiss = ("Dismiss", self.popups.close, (),
                   "Closes this. Anything still in error stays in error.")
        failed = [i for _n, i, err in rows if err]
        if failed and m is not None:
            v.pack_start(self.popups._buttons(dismiss, (
                "Reset all", lambda: reset(failed), ("yes",),
                "Clears every motor's error at once. Check the axes are free first. You'll need "
                "to home again.")), False, False, 0)
        else:
            v.pack_start(self.popups._buttons(dismiss), False, False, 0)
        self.popups._show(v)
        self._motor_popup = self.popups.current

    def _will_park(self):
        return bool(self.store.get("park_before_power_off")) and not self.panel.park_unavailable()

    def _shutdown(self, launcher_once=False):
        """Exit > Shut down: the computer's power-off command (host profile's SHUTDOWN), parking
        near home first when the Exit checkbox is on and the machine is
        homed. A park that fails still shuts down (after a short note); it isn't remembered as
        parked, so the next homing is the normal one. Stop on the Parking card stops the move and
        shuts nothing down. launcher_once: Exit's "Show the launcher at the next start" (asked for
        only when the shutdown really runs)."""
        self.popups.close()
        verb = "Shut down"
        cmd = list(host.current().SHUTDOWN)

        def run():
            self.updater.confirm()           # shut down by the user: a new version works
            if launcher_once and not startup.request_once(self.store.dir):
                print("%s gdeck: could not ask for the launcher at the next start"
                      % time.strftime("%F %T"), flush=True)
            if self.fake:
                print("(fake controller: not running %s)" % " ".join(cmd), flush=True)
            else:
                subprocess.call(cmd)
        if not self._will_park():
            return run()
        stopped = []

        def done(ok, message):
            self._powering_off = not stopped
            self.popups.close()
            if ok:
                run()
                return
            print("%s gdeck: park before %s failed: %s" % (time.strftime("%F %T"), verb.lower(),
                                                          message), flush=True)
            if stopped:
                return
            v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
            v.pack_start(W.label("Parking failed", "title"), False, False, 0)
            v.pack_start(W.label("%s. %s anyway; the next homing will be the normal one." % (
                message, "Shutting down"), wrap=True),
                False, False, 0)
            self.popups._show(v)
            GLib.timeout_add(POWER_OFF_NOTE_MS, lambda: run() and False)

        def stop():
            stopped.append(True)
            self.panel.cancel_park()
        if self.panel.park_near_home(done):          # became unavailable just now: don't park
            return run()
        self._powering_off = True
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        v.pack_start(W.label("Parking", "title"), False, False, 0)
        v.pack_start(W.label("Moving to %g mm from home, then: %s." % (self.panel.park_clearance(),
                                                                     verb.lower()), wrap=True),
                     False, False, 0)
        v.pack_start(W.button("Stop (don't %s)" % verb.lower(), stop, "big",
                              help="Stops the parking move and doesn't %s." % verb.lower()), False, False, 0)
        self.popups._show(v)

    # ------------------------------------------------------------ run

    def start(self):
        self.win.show_all()
        if self.win.get_window() is not None and not isinstance(self.win, Gtk.OffscreenWindow):
            from . import desktop_scale
            if not desktop_scale.desktop():
                W.hide_cursor(self.win)       # touchscreen only; a Mac / desktop run keeps the pointer
            from .touch import RotationWatchdog
            RotationWatchdog.start()      # re-rotates touch input if the panel reconnects
        self.show("machine")
        if self.remote is not None:
            self.remote.start()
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

        if self.updater.on_trial():          # the first start after an update (ui/run.sh)
            GLib.timeout_add(U.CONFIRM_S * 1000, lambda: self.updater.confirm() and False)
        went_back = self.updater.take_result()
        if went_back:
            print("%s gdeck: %s" % (time.strftime("%F %T"), went_back), flush=True)
            self.popups.message("Updates", went_back)

    def _update_blocked(self):
        """Setup > Updates: no install while the machine does anything or a job is on, held too."""
        return machine_busy(self.conn.machine) or self.run.running()

    def _check_gamepad(self):
        """Hot-plug: open a gamepad when one appears; reads go through a GLib fd watch."""
        gp = self.gamepad
        if gp.fd is None and gp.open():
            self._pad_watch = GLib.io_add_watch(gp.fd, GLib.PRIORITY_DEFAULT,
                                                GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                                                self._pad_input)
        return True

    def _pad_input(self, *_a):
        gp = self.gamepad
        ok = gp.read()
        if not ok:
            self._pad_watch = None
        elif any(gp.buttons.values()) or any(gp.deflection()):
            self.idle.activity(cancels=True)       # sticks inside the dead zone don't count
        return ok

    def _web_upload(self, *a, **k):
        self.idle.activity(cancels=True)
        return self.run.upload(*a, **k)

    # ------------------------------------------------------------ turn off when not used

    USE_EVENTS = (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.KEY_PRESS,
                  Gdk.EventType.SCROLL)

    def _gdk_event(self, event, _data=None):
        try:
            if event.get_event_type() in self.USE_EVENTS:
                self.idle.activity()
        except Exception as e:           # never lose an event over this
            print("idle: %s" % e, file=sys.stderr)
        Gtk.main_do_event(event)

    def _idle_tick(self):
        what = self.idle.tick(machine_busy(self.conn.machine) or self._powering_off)
        if what == "ask":
            self._idle_ask()
        elif self._idle_popup is not None and self.popups.current is not self._idle_popup:
            self.idle.cancel()           # another popup (an error) replaced the countdown
            self._idle_popup = None
        elif what == "cancel":
            self._idle_close()
        elif what == "shutdown":
            self._idle_close()
            print("%s gdeck: not used for %d min: shutting down" % (
                time.strftime("%F %T"), self.idle.timeout_s() // 60), flush=True)
            cmd = list(host.current().SHUTDOWN)
            if self.fake:
                print("(fake controller: not running %s)" % " ".join(cmd), flush=True)
            else:
                subprocess.call(cmd)
        elif self._idle_label is not None:
            self._idle_label.set_text(self._idle_text())

    def _idle_text(self):
        n = self.idle.remaining()
        return "Not used for %d minutes. Shutting down in %d second%s." % (
            self.idle.timeout_s() // 60, n, "" if n == 1 else "s")

    def _idle_ask(self):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        v.pack_start(W.label("Turning off", "title"), False, False, 0)
        self._idle_label = W.label(self._idle_text(), wrap=True)
        v.pack_start(self._idle_label, False, False, 0)
        v.pack_start(W.label("Wait until the screen goes dark before switching the machine off. "
                             "Setup > Preferences > Power changes the time or turns this off.",
                             "hint", wrap=True), False, False, 0)

        def cancel():
            self.idle.cancel()
            self._idle_close()
        v.pack_start(self.popups._buttons(("Cancel", cancel, (),
                                                      "Keeps the machine on and restarts the idle timer.")), False, False, 0)
        self.popups._show(v)
        self._idle_popup = self.popups.current

    def _idle_close(self):
        if self._idle_popup is not None and self.popups.current is self._idle_popup:
            self.popups.close()
        self._idle_popup, self._idle_label = None, None

    def _empty_trash(self):
        try:
            self.trash.auto_empty(self.store.get("trash_days"))
        except OSError:
            pass
        return True

    # ------------------------------------------------------------ home by itself after a park

    def _autohome_tick(self):
        if self._autohome_popup is not None and self.popups.current is not self._autohome_popup:
            self.autohome.cancel()       # another popup (an error) replaced the countdown
            self._autohome_popup = self._autohome_label = None
            return
        what = self.autohome.tick(can_ask=self.popups.current is None)
        if what == "ask":
            self._autohome_ask()
        elif what in ("close", "stop"):
            self._autohome_close()
        elif what == "home":
            self._autohome_close()
            self._autohome_now()
        elif self._autohome_label is not None:
            self._autohome_label.set_text(self._autohome_text())

    def _autohome_text(self):
        n = self.autohome.remaining()
        return "The machine was parked near home at shutdown. Homing in %d second%s." % (
            n, "" if n == 1 else "s")

    def _autohome_now(self):
        self._autohome_close()
        print("%s gdeck: homing by itself after a parked shutdown (slow pass only)" %
              time.strftime("%F %T"), flush=True)
        why = self.autohome.home()
        if why:
            self.popups.message("Homing", why)

    def _autohome_ask(self):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        v.pack_start(W.label("Homing", "title"), False, False, 0)
        self._autohome_label = W.label(self._autohome_text(), wrap=True)
        v.pack_start(self._autohome_label, False, False, 0)
        v.pack_start(W.label(self.autohome.limit_text(self._units()) +
                             " If an axis isn't where it was parked, homing stops; use Home all "
                             "on the Machine screen. Setup > Preferences > Power turns this off.",
                             "hint", wrap=True), False, False, 0)

        def cancel():
            self.autohome.cancel()
            self._autohome_close()
        v.pack_start(self.popups._buttons(
            ("Cancel", cancel, (), "Doesn't home. Home from the Machine screen when you're "
             "ready (it still starts with the slow pass)."),
            ("Home now", self._autohome_now, ("yes",), "Starts the slow-pass homing without waiting.")),
            False, False, 0)
        self.popups._show(v)
        self._autohome_popup = self.popups.current

    def _autohome_close(self):
        if self._autohome_popup is not None and self.popups.current is self._autohome_popup:
            self.popups.close()
        self._autohome_popup, self._autohome_label = None, None

    def _refresh(self):
        # a new X / Y work offset (any way it was set) ends the stock rotation
        if self.panel.rotation.check(self.conn.machine):
            self._rotation_cleared()
        self.panel.jog_path.sample(self.conn.machine)   # the way back to the work (Go to start)
        self.run.tick()                  # tool run time, whatever screen is shown
        self.machine_screen.tick()       # a saved zero that was set: confirmed by the controller?
        self._idle_tick()
        self._autohome_tick()
        if self.web_api is not None:
            self.web_api.tick()          # web page "needs you" alerts
        name = self.stack.get_visible_child_name()
        scr = self.screens.get(name)
        if scr is not None and name != "settings":
            scr.refresh()
        elif name == "settings":
            self.settings._pad_refresh()
            self.settings.tick()
        # a job card can be needed while another screen is shown
        if name != "run" and self.run.current_prompt() is not None and \
                self.run.current_prompt().kind in ("toolchange", "load", "reload"):
            self.show("run")
        return True

    def _rotation_cleared(self):
        """The stock rotation ended because the X / Y work offset changed: say so once."""
        rot = self.panel.rotation
        if self.autohome.counting or (self.autohome.wanted() and self.autohome.ready()):
            return                       # auto-home first: the notice waits (owner, 2026-12-18)
        if rot.last_cleared and self.popups.current is None:
            self.popups.message("Stock rotation cleared", rot.last_cleared + " The stock rotation "
                                "belongs to the old zero, so jobs run as in the file again. "
                                "Measure it again in Probe → Stock rotation if you need it.")
            rot.last_cleared = ""

    def quit(self, code):
        self.exit_code = code
        if self.web is not None:
            self.web.stop()
        if self.remote is not None:
            self.remote.stop()
        self.quitting = True
        self.conn.stop()
        if not self.conn.threaded:
            Gtk.main_quit()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true", help="use the fake controller (desktop)")
    ap.add_argument("--settings-dir", help="instead of ~/.config/gdeck")
    ap.add_argument("--no-web", action="store_true", help="don't start the upload page")
    ap.add_argument("--remote", action="store_true",
                    help="remote control on a Unix socket (ui/remote.py); also on when "
                         "~/.config/gdeck/remote_control exists")
    ap.add_argument("--scale", type=float, default=1.0,
                    help="desktop preview: shrink the 1080x1920 layout (e.g. 0.4 on a laptop)")
    a = ap.parse_args(argv)
    if a.scale != 1.0:
        from . import desktop_scale
        desktop_scale.apply(a.scale)
    from . import remote
    app = App(fake=a.fake, store_dir=a.settings_dir, web=not a.no_web, threaded=True,
              remote=a.remote or remote.enabled(a.settings_dir))
    app.start()
    from . import mainlock
    mainlock.run_main_loop(app.conn.lock, lambda: app.quitting)   # Gtk.main(), with the machine lock
    return app.exit_code


if __name__ == "__main__":
    sys.exit(main())
