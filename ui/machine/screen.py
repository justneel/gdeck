"""The Machine (home) screen: GTK layout only; behaviour is in logic.py (MachinePanel).

Portrait 1080x1920 on the Redline's 15" screen. refresh() redraws from MachinePanel.view(); the app
calls it every ~100 ms and on machine events. The jog area is ui/jogpad.JogPad (shared with the
Probe and tool-change screens); macros are ui/macros.Macros; the MDI popup is ui/mdi.MdiModel.
"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from comm import protocol as P  # noqa: E402

from .. import widgets as W  # noqa: E402
from ..jogpad import JogPad  # noqa: E402
from ..mdi import DIGITS, KEYBOARDS, LETTERS, MdiModel  # noqa: E402
from ..topbar import TopBar  # noqa: E402
from .logic import MachinePanel  # noqa: E402

MACRO_BUTTONS = 4              # macros shown on the screen; the rest behind "All macros"
section = W.section


class MachineScreen(Gtk.Box):
    def __init__(self, panel: MachinePanel, popups, on_system=None, on_setup=None, macros=None,
                 tool_text=None, pick_file=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        W.style(self, "screen")
        self.panel, self.popups = panel, popups
        self.on_setup = on_setup
        self.macros = macros
        self.tool_text = tool_text or (lambda: "")
        self.pick_file = pick_file           # pick_file(title, on_path): job file chooser
        self._last_ready = None
        self._macro_names = None
        self.mdi = MdiModel(panel, panel.store)
        self._mdi_ui = None                  # widgets of the open MDI popup

        self.topbar = TopBar(on_exit=on_system)
        self.pack_start(self.topbar, False, False, 0)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("start", "end"):
            getattr(body, "set_margin_" + m)(16)
        self.pack_start(body, True, True, 0)
        self.ready_box = self._readiness()
        body.pack_start(self.ready_box, False, False, 0)
        body.pack_start(self._positions(), False, False, 0)
        self.jogpad = JogPad(panel, popups)
        body.pack_start(self.jogpad, True, True, 0)
        body.pack_start(self._macros_section(), False, False, 0)

    # ------------------------------------------------------------ building

    def _readiness(self):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.ready_title = W.label("", "title")
        W.set_class(self.ready_title, "check-bad", True)
        v.pack_start(self.ready_title, False, False, 0)
        self.check_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        v.pack_start(self.check_box, False, False, 0)
        row = Gtk.Box(spacing=12)
        self.home_all_big = W.button("⌂  Home all", lambda: self._home("all"), "home-all")
        row.pack_start(self.home_all_big, True, True, 0)
        self.setup_btn = W.button("Spindle settings", self.on_setup, "seg")
        row.pack_start(self.setup_btn, False, False, 0)
        v.pack_start(row, False, False, 0)
        return section(v, "attention")

    def _positions(self):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        g = Gtk.Grid(column_spacing=12, row_spacing=8)
        for c, text in enumerate(("", "Work", "Machine", "", "", "")):
            g.attach(W.label(text, "colhead", xalign=1.0 if c in (1, 2) else 0.0), c, 0, 1, 1)
        self.rows = {}
        for r, axis in enumerate("XYZA", start=1):
            name = W.label(axis, "axis")
            work = W.label("", "pos", xalign=1.0)
            work.set_hexpand(True)
            mach = W.label("", "mpos", xalign=1.0)
            mach.set_size_request(200, -1)
            zero = W.button("Zero", lambda a=axis: self._act("zero", a), "cell")
            go = W.button("Go 0", lambda a=axis: self._act("go_zero", a), "cell")
            home = W.button("Home", lambda a=axis: self._home(a), "cell")
            for b in (zero, go, home):
                b.set_size_request(150, -1)
            for c, wdg in enumerate((name, work, mach, zero, go, home)):
                g.attach(wdg, c, r, 1, 1)
            self.rows[axis] = (name, work, mach, zero, go, home)
        v.pack_start(g, False, False, 0)
        row = Gtk.Box(spacing=10, homogeneous=True)
        self.move_buttons = []
        for text, fn in (("Zero XY", lambda: self._act("zero", "XY")),
                         ("Zero all", lambda: self._act("zero", self.panel.axes())),
                         ("Go to XY 0", lambda: self._act("go_zero", "XY")),
                         ("Park", lambda: self._act("park")),
                         ("Home all", lambda: self._home("all"))):
            b = W.button(text, fn, "cell")
            row.pack_start(b, True, True, 0)
            self.move_buttons.append((text, b))
        v.pack_start(row, False, False, 0)
        self.move_reason = W.label("", "hint")
        v.pack_start(self.move_reason, False, False, 0)
        return section(v)

    # ------------------------------------------------------------ actions

    def _report(self, msg):
        if msg:
            self.popups.message("Can't do that", msg)

    def _act(self, action, axes=""):
        def go():
            fn = getattr(self.panel, action)
            self._report(fn(axes) if axes else fn())
        text = self.panel.confirm_text(action, axes)
        if text:
            # Zeroing doesn't move anything: "Yes". Go to 0 / Park move: "Go".
            self.popups.confirm("Confirm", text, go, yes="Yes" if action == "zero" else "Go")
        else:
            go()

    def _macros_section(self):
        """Under the jog area: MDI, the first assigned macros, and All macros (run / edit)."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        v.pack_start(W.label("MDI and macros", "colhead"), False, False, 0)
        self.macro_row = Gtk.Box(spacing=10, homogeneous=True)
        v.pack_start(self.macro_row, False, False, 0)
        box = section(v)
        for m in ("top", "bottom"):
            getattr(v, "set_margin_" + m)(4)
        return box

    def _refresh_macros(self):
        if self.macros is None:
            return
        shown = [(i, name) for i, name, _p, _ok in self.macros.assigned()][:MACRO_BUTTONS]
        if shown == self._macro_names:
            return
        self._macro_names = shown
        for c in self.macro_row.get_children():
            self.macro_row.remove(c)
        self.macro_row.pack_start(W.button("MDI", self._open_mdi, "cell"), True, True, 0)
        for i, name in shown:
            self.macro_row.pack_start(W.button(name, lambda i=i: self._run_macro(i), "cell"),
                                      True, True, 0)
        self.macro_row.pack_start(W.button("All macros" if shown else "+ Add macro",
                                           self._macro_list, "cell"), True, True, 0)
        self.macro_row.show_all()

    def _run_macro(self, i):
        name = self.macros.all()[i][1]
        self.popups.confirm("Run macro", "Run %s now? It may move the machine." % name,
                            lambda: self._report(self.macros.run(i)), yes="Run")

    def _macro_list(self):
        """All 12 slots: tap to run, Edit to rename / choose a file / clear."""
        v = W.vbox(14)
        v.pack_start(W.label("Macros", "title"), False, False, 0)
        grid = Gtk.Grid(row_spacing=10, column_spacing=10, column_homogeneous=True)
        for i, name, path, ok in self.macros.all():
            cell = W.vbox(4)
            run = W.button(name, (lambda i=i: (self.popups.close(), self._run_macro(i))), "cell")
            run.set_sensitive(ok)
            cell.pack_start(run, False, False, 0)
            cell.pack_start(W.button("Edit", lambda i=i: self._edit_macro(i), "seg"), False, False, 0)
            grid.attach(cell, i % 3, i // 3, 1, 1)
        v.pack_start(grid, False, False, 0)
        v.pack_start(W.button("Close", self.popups.close, "big"), False, False, 0)
        self.popups._show(v)

    def _edit_macro(self, i):
        _i, name, path, ok = self.macros.all()[i]
        v = W.vbox(16)
        v.pack_start(W.label("Edit %s" % name, "title"), False, False, 0)
        v.pack_start(W.label("File: %s" % (path or "none"), "hint", wrap=True), False, False, 0)

        def rename():
            self.popups.text("Rename", "Name for this macro:",
                             lambda t: (self._report(self.macros.rename(i, t)), self._edit_macro(i)),
                             initial=name, max_len=20)

        def choose():
            if self.pick_file:
                self.pick_file("Macro file", lambda p: (self.macros.assign(i, p), self._edit_macro(i)))

        def write():
            self.popups.text("New macro G-code", "G-code lines, separated by |  (e.g. G53 G0 Z0 | "
                             "G53 G0 X0 Y0)",
                             lambda t: (self.macros.write(i, name, [x.strip() for x in t.split("|")
                                                                     if x.strip()]),
                                        self._edit_macro(i)))

        def clear():
            self.macros.clear(i)
            self._edit_macro(i)
        for text, fn in (("Rename", rename), ("Choose G-code file", choose),
                         ("Type G-code", write), ("Clear", clear), ("Back", self._macro_list)):
            v.pack_start(W.button(text, fn, "big"), False, False, 0)
        self.popups._show(v)
        self._macro_names = None

    # ------------------------------------------------------------ MDI

    def _open_mdi(self):
        """Type one G-code line and run it: keypad, Send / Stop, and the recent lines."""
        v = W.vbox(14)
        head = Gtk.Box(spacing=12)
        head.pack_start(W.label("MDI", "title"), True, True, 0)
        for kind, text in KEYBOARDS:
            b = W.button(text, lambda kind=kind: self._mdi_keyboard(kind), "seg")
            W.set_class(b, "selected", self.mdi.keyboard() == kind)
            head.pack_start(b, False, False, 0)
        head.pack_start(W.button("Close", self._close_mdi, "seg"), False, False, 0)
        v.pack_start(head, False, False, 0)
        display = W.label(" ", xalign=0.0)
        frame = W.style(Gtk.EventBox(), "display")
        frame.add(display)
        v.pack_start(frame, False, False, 0)
        status = W.label("", "hint", wrap=True)
        v.pack_start(status, False, False, 0)

        kb = None
        if self.mdi.keyboard() == "full":
            from ..mdi import MAX_LEN
            kb = W.Keyboard(self.mdi.text, max_len=MAX_LEN, display=False, caps=True,
                            on_change=self._mdi_typed)
            v.pack_start(kb, False, False, 0)
            edit = Gtk.Box(spacing=8, homogeneous=True)
            edit.pack_start(W.button("Clear", lambda: self._mdi_key("clear"), "key"), True, True, 0)
            v.pack_start(edit, False, False, 0)
        else:
            keys = Gtk.Box(spacing=24)
            for rows in (LETTERS, DIGITS):
                g = Gtk.Grid(row_spacing=8, column_spacing=8, column_homogeneous=True)
                for r, row in enumerate(rows):
                    for c, k in enumerate(row):
                        b = W.button(k, lambda k=k: self._mdi_key(k), "key")
                        if k == "A" and "A" not in self.panel.axes():
                            b.set_sensitive(False)
                        g.attach(b, c, r, 1, 1)
                keys.pack_start(g, True, True, 0)
            v.pack_start(keys, False, False, 0)
            edit = Gtk.Box(spacing=8, homogeneous=True)
            for text, k in (("Space", "space"), ("⌫", "back"), ("Clear", "clear")):
                edit.pack_start(W.button(text, lambda k=k: self._mdi_key(k), "key"), True, True, 0)
            v.pack_start(edit, False, False, 0)

        row = Gtk.Box(spacing=18, homogeneous=True)
        stop = W.button("Stop", self.mdi.stop, "big", "abort")
        send = W.button("Send", self._mdi_send, "big", "value")
        row.pack_start(stop, True, True, 0)
        row.pack_start(send, True, True, 0)
        v.pack_start(row, False, False, 0)

        v.pack_start(W.label("Recent", "colhead"), False, False, 0)
        hist = W.vbox(8)
        sw = W.drag_scroll(Gtk.ScrolledWindow())
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_size_request(-1, 330)
        sw.add(hist)
        v.pack_start(sw, False, False, 0)
        v.pack_start(W.label("Runs now, like a one-line program. Needs the machine idle and homed. "
                             "Test moves with the spindle unplugged first.", "small", wrap=True),
                     False, False, 0)

        shade = self.popups._show(v).get_parent()
        self._mdi_ui = dict(shade=shade, display=display, status=status, send=send, stop=stop,
                            hist=hist, hist_lines=None, kb=kb)
        self._refresh_mdi()

    def _close_mdi(self):
        self._mdi_ui = None
        self.popups.close()

    def _mdi_keyboard(self, kind):
        """Switch between the G-code keypad and the full keyboard (remembered); the line stays."""
        self.mdi.set_keyboard(kind)
        self._open_mdi()

    def _mdi_typed(self, text):
        self.mdi.set_text(text)
        self._refresh_mdi()

    def _mdi_key(self, k):
        self.mdi.press(k)
        self._refresh_mdi()

    def _mdi_send(self):
        self.mdi.send()
        self._refresh_mdi()

    def _mdi_recall(self, line):
        self.mdi.recall(line)
        self._refresh_mdi()

    def _refresh_mdi(self):
        ui = self._mdi_ui
        if ui is None:
            return
        if self.popups.current is not ui["shade"]:       # replaced by another popup
            self._mdi_ui = None
            return
        ui["display"].set_text(self.mdi.text or " ")
        if ui["kb"] is not None and ui["kb"].model.text != self.mdi.text:
            ui["kb"].model.text = self.mdi.text        # cleared after Send, or a recent line tapped
        ui["status"].set_text(self.mdi.status())
        W.set_class(ui["status"], "danger", bool(self.mdi.error))
        running = self.mdi.running()
        ui["send"].set_sensitive(bool(self.mdi.line()) and not running
                                 and not self.mdi.unavailable())
        ui["stop"].set_sensitive(running)
        lines = self.mdi.history()
        if lines != ui["hist_lines"]:
            ui["hist_lines"] = lines
            for c in ui["hist"].get_children():
                ui["hist"].remove(c)
            for line in lines:
                b = W.button(line, lambda line=line: self._mdi_recall(line), "cell")
                b.get_child().set_xalign(0.0)
                ui["hist"].pack_start(b, False, False, 0)
            if not lines:
                ui["hist"].pack_start(W.label("Lines you send show here.", "hint"), False, False, 0)
            ui["hist"].show_all()

    on_motor_error = None     # set by the app: shows the motor error popup (reset buttons)

    def _home(self, axis):
        what = "all axes" if axis == "all" else axis
        m = self.panel.machine
        if m is not None and m.status.get("state") == P.MachState.MOTOR_ERROR and self.on_motor_error:
            self.on_motor_error(m.motor_errors)
            return
        if self.panel.spindle_error():
            # The controller refuses to home while it reports a spindle error: it answers 0xA2 249
            # "homing error" (owner's machine, 2026-11-23). Stock RTS-X homes only once the VFD is up.
            text = ("The controller won't home while the spindle VFD isn't answering. Turn the VFD "
                    "on and wait a few seconds, then home. Running without a VFD? Set Spindle mode "
                    "to None in Setup.")
            if self.on_setup is not None:
                self.popups.confirm("Spindle not answering", text, self.on_setup,
                                    yes="Spindle settings", no="OK")
            else:
                self.popups.message("Spindle not answering", text)
            return
        keep = Gtk.CheckButton(label="Keep previous work zero")
        keep.set_active(False)
        self.popups.confirm(
            "Home", "Home %s now? The machine will move to its home switches. Keep clear.\n\n"
            "Afterwards the work zero of %s is cleared (work = machine position), unless you keep "
            "it below." % (what, "/".join(self.panel.homed_axes(axis))),
            lambda: self._report(self.panel.home(axis, keep_work=keep.get_active())),
            yes="Home", extra=keep)

    # ------------------------------------------------------------ refresh

    def refresh(self):
        v = self.panel.view()
        self.topbar.refresh(v, self.tool_text())

        if v.ready != self._last_ready or not v.ready:
            self._refresh_checks(v)
        self._last_ready = v.ready

        shown = {r.axis for r in v.rows}
        for axis, (name, work, mach, zero, go, home) in self.rows.items():
            vis = axis in shown
            for w in (name, work, mach, zero, go, home):
                w.set_visible(vis)
        for r in v.rows:
            name, work, mach, zero, go, home = self.rows[r.axis]
            work.set_text(r.work)
            mach.set_text(r.machine)
            zero.set_sensitive(v.can_move)
            go.set_sensitive(v.can_move)
        for text, b in self.move_buttons:
            b.set_sensitive(v.can_move or text == "Home all")
        self.move_reason.set_text(v.routine if v.routine else
                                  "" if v.can_move else "Zero, Go and Park: " + v.move_reason)

        self.jogpad.refresh(v)
        self._refresh_macros()
        self._refresh_mdi()

    def _refresh_checks(self, v):
        for c in self.check_box.get_children():
            self.check_box.remove(c)
        left = sum(1 for c in v.checks if not c.ok)
        self.ready_title.set_text("Before you can cut: %d left" % left)
        spindle_bad = False
        passed = [c.title for c in v.checks if c.ok]
        if passed:     # passed checks share one line so the screen fits 1920 px
            row = Gtk.Box(spacing=12)
            row.pack_start(W.label("✓", "check-ok"), False, False, 0)
            row.pack_start(W.label(" · ".join(passed), "small", wrap=True), True, True, 0)
            self.check_box.pack_start(row, False, False, 0)
        for c in v.checks:
            if c.ok:
                continue
            row = Gtk.Box(spacing=12)
            row.pack_start(W.label("!", "check-bad"), False, False, 0)
            row.pack_start(W.label("%s: %s" % (c.title, c.fix), "small", wrap=True), True, True, 0)
            self.check_box.pack_start(row, False, False, 0)
            if c.title == "Spindle answering":
                spindle_bad = True
        self.check_box.show_all()
        self.ready_box.set_visible(not v.ready)
        self.setup_btn.set_visible(spindle_bad and self.on_setup is not None)
        homed = all(c.ok for c in v.checks if c.title == "Machine homed")
        self.home_all_big.set_visible(not homed and len(v.checks) > 1)
