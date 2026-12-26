"""Setup screen (GTK 3): a category rail on the left, one scrolling page per category.

gDeck's own look: sections with a small header and hairline-separated rows (name and
hint on the left, value on the right), switches for on/off, segmented buttons or a list of
choices instead of radio buttons, the motor settings as one axis table (X/Y/Z columns). Settings
the controller holds are marked "Sent to controller" and need it connected.

All behaviour is in ui.settings.editor.Editor; this file only lays out widgets, opens the number pad,
keyboard or pickers, and shows the editor's messages. Not here yet (see docs/custom-ui.md): the tool
setter / RapidChange setup wizards (they move the machine).
"""
import os
import shutil
import time

from gi.repository import Gtk

from comm import controllers
from comm import params as PARAMS
from comm.state import SpindleMode, ToolChangeMode
from host.update.updater import Updater

from .. import widgets as W
from .. import controller as CTL
from .. import features
from .. import startup
from ..topbar import TopBar
from ..tooling import fmt_dia  # noqa: F401
from . import presets as PR
from .editor import MICROSTEPS
from .updates import UpdatesPage

AXES = "XYZA"
RAIL_WIDTH = 230
CATEGORIES = ("Machine", "Spindle", "Tools", "Probe", "Jogging", "I/O", "Network", "Preferences",
              "Parameters", "Backup", "Updates", "Debug")
GDECK_DIR = os.path.expanduser("~/rtcnc/gdeck")
USB_DIR = "/media/usb"


def num(text):
    """'15240.000 mm/min' -> '15240' (the table shows units in the row name)."""
    head = str(text).split(" ")[0]
    try:
        v = float(head)
    except ValueError:
        return str(text)
    out = ("%.3f" % v).rstrip("0").rstrip(".")
    return "0" if out == "-0" else out


def pretty(text):
    """'500.000 mm/min' -> '500 mm/min': trailing zeros off the leading number, unit kept."""
    head, _, rest = str(text).partition(" ")
    n = num(head)
    if n == head and not head.replace(".", "", 1).lstrip("-").isdigit():
        return str(text)
    return (n + " " + rest).strip()


class SettingsScreen(Gtk.Box):
    def __init__(self, editor, popups, network=None, gamepad=None, on_restart=None,
                 pick_file=None, on_setter_setup=None, updater=None, busy=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.network, self.gamepad, self.on_restart = network, gamepad, on_restart
        W.style(self, "screen")
        self.ed, self.pop, self.store = editor, popups, editor.store
        self.pick_file = pick_file           # pick_file(title, on_path): job file chooser
        self.on_setter_setup = on_setter_setup   # fn() -> error string or None: opens the wizard
        self.updates = UpdatesPage(self, updater or Updater(self.store.dir), busy or (lambda: False),
                                   on_restart or (lambda: None))
        self._refreshers = []          # fn() that re-read the store into one widget
        self._busy = False             # set while refreshing: ignore toggled signals
        self.controller_only = []      # widgets needing a connected controller
        self.stepper_only = []         # rows shown only for stepper hardware

        self.pack_start(TopBar("Setup"), False, False, 0)
        self.banner = W.style(Gtk.Box(spacing=12), "banner", "warn")
        self.banner_text = W.label("", "small", wrap=True)
        self.banner.pack_start(self.banner_text, True, True, 0)
        self.banner.set_no_show_all(True)
        self.banner_text.show()
        self.pack_start(self.banner, False, False, 0)

        body = Gtk.Box()
        rail = W.style(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "rail")
        rail.set_size_request(RAIL_WIDTH, -1)
        self.stack = Gtk.Stack()
        self.rail_buttons = {}
        builders = {"Machine": self._machine, "Spindle": self._spindle, "Tools": self._tool,
                    "Probe": self._probe, "Jogging": self._jogging, "I/O": self._io,
                    "Network": self._network, "Preferences": self._preferences,
                    "Parameters": self._parameters,
                    "Backup": self._backup, "Updates": self.updates.build,
                    "Debug": self._debug}
        for name in CATEGORIES:
            self.stack.add_named(builders[name](), name)
            b = W.button(name, lambda n=name: self.show_page(n), "railitem",
                         help="Opens the %s settings." % name)
            b.get_child().set_xalign(0.0)
            self.rail_buttons[name] = b
            rail.pack_start(b, False, False, 0)
        body.pack_start(rail, False, False, 0)
        body.pack_start(self.stack, True, True, 0)
        self.pack_start(body, True, True, 0)
        self.show_page("Machine")
        self.store.listen(lambda *_a: self.refresh())
        self.refresh()

    # ================================================================ navigation / refresh

    def show_page(self, name):
        self.stack.set_visible_child_name(name)
        for n, b in self.rail_buttons.items():
            W.set_class(b, "selected", n == name)

    @property
    def page_name(self):
        return self.stack.get_visible_child_name()

    def refresh(self):
        self._busy = True
        try:
            for fn in self._refreshers:
                fn()
        finally:
            self._busy = False
        connected = self.ed.connected
        for w in self.controller_only:
            w.set_sensitive(connected)
        for w in self.stepper_only:
            w.set_visible(self.ed.stepper_drivers())
        self.banner_text.set_text("Controller not connected: settings marked \"Sent to "
                                  "controller\" can't be changed until it is.")
        self.banner.set_visible(not connected)

    def _report(self, msg, title="Setup"):
        """msg: an error/notice string from the editor, or None. Anything else (a store setter's
        True/False) is not a message: showing it popped up "True" (owner, 2026-11-24)."""
        if isinstance(msg, str) and msg:
            self.pop.message(title, msg)
        self.refresh()

    # ================================================================ building blocks

    def value_button(self, text_fn, title, prompt, apply, integer=False, negative=True,
                     controller=False, initial_fn=None, cell=False):
        """Value in a grey button (text_fn()); tap -> number pad -> apply(value) -> message or None.
        prompt: text ({unit} = the length unit), or fn() -> text."""
        def prompt_text():
            return (prompt() if callable(prompt) else prompt).replace("{unit}", self.ed.len_unit())
        b = W.button("", None, "setval", *(["cellval"] if cell else []),
                     help="Changes \"%s\": tap, then type the new value. %s" % (
                         title, prompt_text().replace("%AX", "")))

        def tap():
            init = initial_fn() if initial_fn else ""
            text = prompt_text()
            self.pop.number(title, text, lambda v: self._report(apply(v), title),
                            initial=init, integer=integer, negative=negative)
        b.connect("clicked", lambda _b: tap())
        self._refreshers.append(lambda: b.set_label(pretty(text_fn())))
        if controller:
            self.controller_only.append(b)
        return b

    def switch(self, get, apply, controller=False):
        sw = Gtk.Switch()
        sw.set_valign(Gtk.Align.CENTER)

        def changed(s, _p):
            if not self._busy:
                self._report(apply(s.get_active()))
        sw.connect("notify::active", changed)
        self._refreshers.append(lambda: sw.set_active(bool(get())))
        if controller:
            self.controller_only.append(sw)
        return sw

    def row(self, title, widget=None, hint=None):
        """One setting: name (and a hint under it) on the left, the control on the right."""
        r = W.style(Gtk.Box(spacing=16), "setrow")
        r.set_margin_top(4)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        left.set_valign(Gtk.Align.CENTER)
        r.title = W.label(title, wrap=True)
        left.pack_start(r.title, False, False, 0)
        if hint:
            r.hint = W.label(hint, "hint", wrap=True)
            left.pack_start(r.hint, False, False, 0)
        left.set_margin_top(14)
        left.set_margin_bottom(14)
        r.pack_start(left, True, True, 0)
        if widget is not None:
            widget.set_valign(Gtk.Align.CENTER)
            r.pack_end(widget, False, False, 0)
        r.control = widget
        if widget is not None:
            self._row_help(widget, title)
        return r

    def _row_help(self, widget, title):
        """A control inside a setting's row that was given no help of its own: say which setting
        it changes (and, in a choice, what it sets it to)."""
        if isinstance(widget, Gtk.Button):
            if getattr(widget, "help_text", None) is None:
                W.set_help(widget, 'Changes "%s".' % title)
            return
        for b, _v in getattr(widget, "buttons", ()):
            if getattr(b, "help_text", None) is None:
                W.set_help(b, 'Sets "%s" to "%s".' % (title, b.get_label()))
        if isinstance(widget, Gtk.Container):
            for c in widget.get_children():
                self._row_help(c, title)

    def check(self, text, get, apply, controller=False, hint=None):
        """An on/off setting: a row with a switch."""
        r = self.row(text, self.switch(get, apply, controller=controller), hint)
        r.switch = r.control
        return r

    def choice(self, options, get, apply, controller=False, segmented=None):
        """options: [(label, value)]. Short ones: a segmented control; long ones: a list of
        selectable rows. The chosen one is green. Returns the container (.buttons)."""
        if segmented is None:
            segmented = len(options) <= 4 and all(len(t) <= 14 for t, _ in options)
        box = Gtk.Box(spacing=0) if segmented else \
            Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        if segmented:
            box.set_homogeneous(True)
        box.buttons = []
        for text, value in options:
            b = W.button(text, None, "seg" if segmented else "choice")
            if not segmented:
                b.get_child().set_xalign(0.0)
                b.get_child().set_line_wrap(True)
            b.connect("clicked", lambda _b, v=value: None if self._busy else self._report(apply(v)))
            box.pack_start(b, True, True, 0)
            box.buttons.append((b, value))
            if controller:
                self.controller_only.append(b)

        def refresh():
            cur = get()
            for b, value in box.buttons:
                W.set_class(b, "selected", value == cur)
        self._refreshers.append(refresh)
        return box

    def section(self, title, *children, badge=None, head=None):
        """A small grey header (optional badge / control on the right), then rows."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        h = Gtk.Box(spacing=12)
        h.pack_start(W.label(title, "sechead"), False, False, 0)
        if badge:
            h.pack_end(W.label(badge, "badge"), False, False, 0)
        if head is not None:
            h.pack_end(head, False, False, 0)
        v.pack_start(h, False, False, 6)
        for c in children:
            v.pack_start(c, False, False, 0)
        return v

    @staticmethod
    def page(*children):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=28)
        v.set_margin_start(24)
        v.set_margin_end(24)
        v.set_margin_top(20)
        v.set_margin_bottom(32)
        for c in children:
            v.pack_start(c, False, False, 0)
        sw = W.drag_scroll(Gtk.ScrolledWindow())
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.add(v)
        return sw

    def hint(self, text):
        h = W.label(text, "hint", wrap=True)
        h.set_margin_top(8)
        return h

    def _len_initial(self, mm):
        return lambda: "%.4g" % self.ed.from_mm(mm())

    # ================================================================ Machine (axis table)

    def _machine(self):
        ed, st = self.ed, self.store
        axes = [i for i, ax in enumerate(AXES) if ax != "A" or features.ROTARY]
        times = self.choice([("min", True), ("s", False)], lambda: ed.per_minute,
                            self._set_per_minute, segmented=True)

        unit = lambda: ed.len_unit()  # noqa: E731
        rate = lambda: "%s/%s" % (unit(), "min" if ed.per_minute else "s")  # noqa: E731

        def fmt_home(i, key):
            v = st.get(key)[i]
            v = v if i == 3 else ed.from_mm(v)
            return num("%.3f" % (v if ed.per_minute else v / 60.0))

        def V(i, text_fn, title, prompt, apply, controller=True, **k):
            return self.value_button(text_fn, title, prompt.replace("%AX", AXES[i]), apply,
                                     controller=controller, cell=True, **k)

        def direction(i):
            b = W.button("", lambda: self._report(ed.set_reversed(i, not st.get("axis_reversed")[i])),
                         "setval", "cellval", help=(
                             "Flips which way %s moves for a positive move. Tap to switch "
                             "between Normal and Reversed." % AXES[i]))
            self._refreshers.append(lambda: b.set_label(
                "Reversed" if st.get("axis_reversed")[i] else "Normal"))
            self.controller_only.append(b)
            return b

        def microsteps(i):
            b = W.button("", None, "setval", "cellval", help=(
                "Microstepping of the %s motor driver: tap to choose." % AXES[i]))
            b.connect("clicked", lambda _b: self.pop.choose(
                "Microstepping", "%s axis" % AXES[i],
                [(m, (lambda n=n: self._report(ed.set_microsteps(i, n)))) for n, m in
                 enumerate(MICROSTEPS)]))
            self._refreshers.append(lambda: b.set_label(MICROSTEPS[min(st.get("axis_microsteps")[i], 6)]))
            self.controller_only.append(b)
            return b

        def step_rate(i):
            lab = W.label("", xalign=0.5)

            def upd():
                text, danger = ed.step_rate(i)
                lab.set_text(text)
                W.set_class(lab, "danger", danger)
            self._refreshers.append(upd)
            return lab

        # (name fn, cell builder, stepper only)
        rows = [
            (lambda: "Direction", direction, False),
            (lambda: "Steps per %s" % unit(), lambda i: V(
                i, lambda: num(ed.fmt_resolution(i)), "Steps per unit",
                "Motor resolution for %AX (steps per {unit}):" if i != 3 else
                "Motor resolution for A (steps per deg):", lambda v: ed.set_resolution(i, v),
                negative=False), False),
            (lambda: "Microstepping", microsteps, True),
            (lambda: "Max speed (%s)" % rate(), lambda i: V(
                i, lambda: num(ed.fmt_velocity(i)), "Max speed", "Max velocity for %AX:",
                lambda v: ed.set_max_velocity(i, v), negative=False), False),
            (lambda: "Acceleration (%s²)" % rate(), lambda i: V(
                i, lambda: num(ed.fmt_accel(i)), "Acceleration", "Acceleration for %AX:",
                lambda v: ed.set_acceleration(i, v), negative=False), False),
            (lambda: "Max step rate", step_rate, False),
            (lambda: "Hold current (A)", lambda i: V(
                i, lambda: num(ed.fmt_current(st.get("hold_current")[i])), "Hold current",
                "Hold current for %AX (A):", lambda v: ed.set_current(i, False, v),
                negative=False), True),
            (lambda: "Run current (A)", lambda i: V(
                i, lambda: num(ed.fmt_current(st.get("run_current")[i])), "Run current",
                "Run current for %AX (A):", lambda v: ed.set_current(i, True, v),
                negative=False), True),
        ]
        travel = [
            (lambda: "Min travel (%s)" % unit(), lambda i: V(
                i, lambda: num(ed.fmt_axis_len(i, st.get("axis_min_travel")[i])), "Min travel",
                "Minimum travel for %AX ({unit}):", lambda v: ed.set_min_travel(i, v)), False),
            (lambda: "Max travel (%s)" % unit(), lambda i: V(
                i, lambda: num(ed.fmt_axis_len(i, st.get("axis_max_travel")[i])), "Max travel",
                "Maximum travel for %AX ({unit}):", lambda v: ed.set_max_travel(i, v)), False),
            (lambda: "Home fast (%s)" % rate(), lambda i: V(
                i, lambda: fmt_home(i, "axis_home_coarse"), "Homing speed",
                "Fast homing speed for %AX (sign = direction):",
                lambda v: ed.set_home_speed(i, False, v), controller=False), False),
            (lambda: "Home slow (%s)" % rate(), lambda i: V(
                i, lambda: fmt_home(i, "axis_home_fine"), "Homing speed",
                "Slow homing speed for %AX (sign = direction):",
                lambda v: ed.set_home_speed(i, True, v), controller=False), False),
            (lambda: "Stall threshold, fast", lambda i: V(
                i, lambda: str(st.get("stall_threshold_coarse")[i]), "Stall threshold",
                "Fast homing stall threshold for %AX (0-4095):",
                lambda v: ed.set_stall_threshold(i, True, v), controller=False, integer=True,
                negative=False), True),
            (lambda: "Stall threshold, slow", lambda i: V(
                i, lambda: str(st.get("stall_threshold_fine")[i]), "Stall threshold",
                "Slow homing stall threshold for %AX (0-4095):",
                lambda v: ed.set_stall_threshold(i, False, v), controller=False, integer=True,
                negative=False), True),
            (lambda: "Home position (%s)" % unit(), lambda i: V(
                i, lambda: num(ed.fmt_axis_len(i, st.get("axis_home_position")[i])),
                "Home position", "Home position for %AX ({unit}):",
                lambda v: ed.set_home_position(i, v)), False),
        ]

        # Both tables share column widths, so X / Y / Z line up from one table to the next.
        col_groups = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in range(len(axes) + 1)]

        def table(spec):
            g = Gtk.Grid(row_spacing=8, column_spacing=10)
            g.set_column_homogeneous(False)
            g.attach(W.label("", "colhead"), 0, 0, 1, 1)
            for c, i in enumerate(axes):
                h = W.label(AXES[i], "colhead", xalign=0.5)
                h.set_hexpand(True)
                g.attach(h, c + 1, 0, 1, 1)
            for r, (name_fn, build, stepper) in enumerate(spec, start=1):
                lab = W.label("", wrap=True)
                lab.set_size_request(250, -1)
                self._refreshers.append(lambda lab=lab, f=name_fn: lab.set_text(f()))
                g.attach(lab, 0, r, 1, 1)
                col_groups[0].add_widget(lab)
                cells = [lab]
                for c, i in enumerate(axes):
                    w = build(i)
                    w.set_hexpand(True)
                    g.attach(w, c + 1, r, 1, 1)
                    col_groups[c + 1].add_widget(w)
                    cells.append(w)
                if stepper:
                    self.stepper_only.extend(cells)
            return g

        hw = W.label("", "hint", wrap=True)
        self._refreshers.append(lambda: hw.set_text(
            "" if not ed.connected else
            "Stepper drivers: stall homing, microstepping and currents apply." if ed.stepper_drivers()
            else "External drivers with homing switches: stall, microstepping and current "
                 "settings don't apply, so they're hidden."))
        children = [self._confirm_section(),
                    self.section("Axes", table(rows), badge="Sent to controller", head=times),
                    self.section("Travel and homing", table(travel), badge="Sent to controller"),
                    hw,
                    self.section("Homing (gDeck)", self.check(
                        "Re-homing: X and Y travel home together", lambda: st.get("home_xy_together"),
                        lambda on: st.set("home_xy_together", bool(on)) and None,
                        hint="Home all on a machine that is still homed: after Z, X and Y move "
                             "together to 20 mm from their home ends, then each homes as usual. "
                             "Saves the long one-axis-at-a-time trip. The first homing after "
                             "power-on is unchanged (the position isn't known yet).")),
                    self.hint("Changes to motion settings: home again and air-cut test with the "
                              "spindle unplugged before real use.")]
        if features.ROTARY:
            children.insert(0, self.section("Rotary", self.check(
                "Rotary axis (A) enabled", lambda: st.get("rotary_enable"), ed.set_rotary_enabled,
                controller=True)))
        return self.page(*children)

    def _confirm_section(self):
        """Shown until the machine settings are confirmed as this machine's (store machine_set_up;
        ui/settings/connect.py): nothing moves before that."""
        ok = W.button("Settings are right", self._confirm_settings, "yes", help=(
            "Confirms that the motor, travel, spindle and I/O settings in Setup are this machine's. "
            "gDeck then sends them to the controller and allows motion."))
        sec = self.section("Machine settings not confirmed", self.hint(
            "Motion is off until these settings are this machine's. Load your machine's preset "
            "(Setup > Backup) or check Machine, Spindle and I/O, then confirm."), ok)
        sec.show_all()
        sec.set_no_show_all(True)          # shown / hidden by the refresher only
        self._refreshers.append(lambda: sec.set_visible(not self.store.get("machine_set_up")))
        return sec

    def _confirm_settings(self):
        self.pop.confirm("Confirm machine settings",
                         "Use these settings for this machine and send them to the controller?",
                         lambda: self._report(self.ed.confirm_machine_settings()))

    def _set_per_minute(self, on):
        self.ed.per_minute = bool(on)
        return None

    # ================================================================ Spindle

    def _spindle(self):
        ed, st = self.ed, self.store
        mode = self.choice([(label, SpindleMode(v)) for label, v in CTL.package(st).SPINDLE_MODES],
                           lambda: st.get("spindle_mode"), ed.set_spindle_mode, controller=True)
        delay = self.row("Spin-up delay", self.value_button(
            lambda: "%d s" % st.get("spindle_delay"), "Spin-up delay",
            "Seconds to wait after switching the spindle on:", ed.set_spindle_delay, integer=True,
            negative=False, controller=True), "Wait after M3 / M4 before cutting.")
        pwm = [self.row("Frequency", self.value_button(
                   lambda: "%d Hz" % st.get("pwm_frequency"), "PWM frequency",
                   "PWM frequency (Hz):", ed.set_pwm_frequency, integer=True, negative=False,
                   controller=True)),
               self.row("S value for full power", self.value_button(
                   lambda: "S%d" % st.get("pwm_max"), "PWM maximum",
                   "S value for 100 % duty cycle:", ed.set_pwm_max, integer=True, negative=False,
                   controller=True))]
        type_rows = [mode]
        if "spindle_max_rpm" in getattr(CTL.package(st), "CONNECT_KEYS", ()):
            type_rows.append(self.row("Maximum RPM", self.value_button(
                lambda: "%d RPM" % st.get("spindle_max_rpm"), "Maximum spindle RPM",
                "Spindle RPM at the VFD's maximum frequency (PWM: at full power):",
                ed.set_spindle_max_rpm, integer=True, negative=False, controller=True),
                "S values are scaled to this."))
        return self.page(self.section("Spindle type", *type_rows, badge="Sent to controller"),
                         self.section("Timing", delay, badge="Sent to controller"),
                         self.section("PWM", *pwm, badge="Sent to controller"),
                         self._load_section())

    def _load_section(self):
        """Pause on high spindle load (ours, 2026-11-25). Pi-side settings."""
        st, ed = self.store, self.ed
        pause = self.check("Pause the job on high spindle load", lambda: st.get("load_pause"),
                           lambda on: st.set("load_pause", bool(on)) and None,
                           hint="When the load (the % on the Run screen) stays at or above the "
                                "limit for half a second. Not while the spindle is speeding up. "
                                "Needs a VFD spindle that reports its load.")
        limit = self.row("Load limit", self.value_button(
            lambda: "%d %%" % st.get("load_pause_pct"), "Load limit",
            "Pause when the spindle load reaches (%, 10 to 100):",
            ed.set_load_pause_pct, integer=True, negative=False,
            initial_fn=lambda: str(st.get("load_pause_pct"))))
        retract = self.check("Raise the bit when it pauses", lambda: st.get("load_retract"),
                             lambda on: st.set("load_retract", bool(on)) and None,
                             hint="Z goes straight up and the spindle stops. Resume starts the "
                                  "spindle, lowers the bit back into the cut (the last 5 mm "
                                  "slowly) and carries on. Air-cut test this first.")

        def shown():
            on = bool(st.get("load_pause"))
            limit.set_sensitive(on)
            retract.set_sensitive(on)
        self._refreshers.append(shown)
        return self.section("Spindle load (gDeck)", pause, limit, retract)

    # ================================================================ Tools

    def _tool(self):
        ed, st = self.ed, self.store
        choices = [("Off: ignore M6 tool changes", ToolChangeMode.DISABLED),
                   ("Manual: move to the change position on M6", ToolChangeMode.MANUAL)]
        if features.ATC:
            choices.append(("Easy ATC by RapidChange", ToolChangeMode.RAPID_CHANGE))
        mode = self.choice(choices, lambda: st.get("toolchange_mode"), ed.set_toolchange_mode,
                           controller=True)

        setter = [self.check("Tool setter installed", lambda: st.get("toolset_enable"),
                             ed.set_toolset_enable, controller=True)]
        if self.on_setter_setup:
            setter.append(self.row("Position", W.button(
                "Set up…", lambda: self._report(self.on_setter_setup(), "Tool setter"),
                "cell", help="Jog to the tool setter step by step to set its X, Y and start "
                             "height. Needs the machine homed."),
                hint="Or type the numbers below."))
        for i, text in enumerate(("X position", "Y position", "Z start height")):
            setter.append(self.row(text, self.value_button(
                lambda i=i: ed.fmt_len(st.get("toolset_location")[i]), "Tool setter",
                "Tool setter %s (machine coordinate, {unit}):" % "XYZ"[i],
                lambda v, i=i: ed.set_toolset_location(i, v),
                initial_fn=self._len_initial(lambda i=i: st.get("toolset_location")[i]))))
        for fine, text in ((False, "Search speed, fast"), (True, "Search speed, slow")):
            key = "toolset_fine" if fine else "toolset_coarse"
            setter.append(self.row(text, self.value_button(
                lambda k=key: ed.fmt_speed(st.get(k)), "Tool setter speed",
                "%s ({unit}/min):" % text, lambda v, f=fine: ed.set_toolset_speed(f, v),
                negative=False)))
        manual = [self.row(text, self.value_button(
            lambda i=i: ed.fmt_len(st.get("manual_toolchange_location")[i]), "Change position",
            "Manual tool change %s (machine coordinate, {unit}):" % "XYZ"[i],
            lambda v, i=i: ed.set_manual_location(i, v),
            initial_fn=self._len_initial(lambda i=i: st.get("manual_toolchange_location")[i])))
            for i, text in enumerate(("X position", "Y position", "Z position"))]
        children = [self.section("Tool changes (M6)", mode, badge="Sent to controller"),
                    self._tool_tracking(),
                    self.section("Change position", *manual),
                    self.section("Tool setter", *setter)]
        if features.ATC:
            children.append(self._atc())
        return self.page(*children)

    def _tool_tracking(self):
        """Ours: which tool facts gDeck keeps (ui/tooling.py). Any combination; all off = none."""
        ed, st = self.ed, self.store
        number = self.check("Track tool number", lambda: st.get("tool_track_number"),
                            lambda on: ed.set_track("number", on),
                            hint="The program's T number says which tool goes in; a tool change "
                                 "for the tool already in is skipped.")
        name = self.check("Track tool name", lambda: st.get("tool_track_name"),
                          lambda on: ed.set_track("name", on),
                          hint="Each tool has a name (1/4 downcut), shown instead of T3.")
        dia = self.check("Track tool diameter", lambda: st.get("tool_track_diameter"),
                         lambda on: ed.set_track("diameter", on),
                         hint="Each tool has a diameter.")
        probe = self.check("Use the diameter for probing", lambda: st.get("tool_probe_diameter"),
                           ed.set_probe_with_diameter,
                           hint="X/Y probing uses the loaded tool's diameter; if it has none, the "
                                "Probe screen asks.")
        probe.set_margin_start(40)
        self._refreshers.append(lambda: probe.set_sensitive(bool(st.get("tool_track_diameter"))))
        summary = self.hint("")

        def upd():
            n, nm, d = (bool(st.get(k)) for k in ("tool_track_number", "tool_track_name",
                                                   "tool_track_diameter"))
            if n:
                text = "At a tool change: the program's tool, then Done."
            elif nm or d:
                text = ("At a tool change: every M6 stops and asks which tool from your list you "
                        "put in (the program's T number isn't used).")
            else:
                text = "Nothing is tracked: tool changes just move, wait for Done, and measure."
            summary.set_text(text + " Your tools are listed on the Tools screen."
                             if (n or nm or d) else text)
        self._refreshers.append(upd)
        return self.section("Tool tracking", number, name, dia, probe, summary)

    def _atc(self):
        ed, st = self.ed, self.store
        self.atc_index = 1
        sel = Gtk.Box(spacing=0, homogeneous=True)
        atc_buttons = []
        for n in range(1, 5):
            b = W.button("ATC%d" % n, None, "seg",
                         help="Shows the settings of ATC rack %d." % n)
            b.connect("clicked", lambda _b, n=n: (setattr(self, "atc_index", n), self.refresh()))
            atc_buttons.append(b)
            sel.pack_start(b, True, True, 0)
        self._refreshers.append(lambda: [W.set_class(b, "selected", i + 1 == self.atc_index)
                                         for i, b in enumerate(atc_buttons)])
        atc = lambda: st.atc(self.atc_index)  # noqa: E731
        slots = Gtk.Grid(row_spacing=6, column_spacing=6, column_homogeneous=True)
        for s in range(4):
            slots.attach(W.label("Slot %d" % (s + 1), "colhead", xalign=0.5), s * 2, 0, 2, 1)
            for a, ax in enumerate("XY"):
                slots.attach(W.label(ax, "colhead", xalign=0.5), s * 2 + a, 1, 1, 1)
                slots.attach(self.value_button(
                    lambda s=s, a=a: "%.4g" % ed.from_mm(atc()["coordinates"][s][a]), "Slot",
                    "%s coordinate for slot %d ({unit}):" % (ax, s + 1),
                    lambda v, s=s, a=a: ed.set_atc_slot(self.atc_index, s, a, v), cell=True),
                    s * 2 + a, 2, 1, 1)
        rows = []
        for key, text in (("reference_height", "Reference height"), ("engage_height", "Engage height"),
                          ("load_height", "Upper sensor"), ("unload_height", "Lower sensor")):
            rows.append(self.row(text, self.value_button(
                lambda k=key: ed.fmt_len(atc()[k]), text, "New value ({unit}):",
                lambda v, k=key: ed.set_atc_value(self.atc_index, k, v))))
        rows.append(self.row("Feed rate", self.value_button(
            lambda: ed.fmt_speed(atc()["feed_rate"]), "Feed rate", "New value ({unit}/min):",
            lambda v: ed.set_atc_value(self.atc_index, "feed_rate", v), negative=False)))
        for key, text in (("load_rpm", "Load rpm"), ("unload_rpm", "Unload rpm")):
            rows.append(self.row(text, self.value_button(
                lambda k=key: "%d rpm" % atc()[k], text, "New value (rpm):",
                lambda v, k=key: ed.set_atc_value(self.atc_index, k, v), integer=True,
                negative=False)))
        rows.append(self.row("Sensor input", self.value_button(
            lambda: "Input %d" % int(atc()["sensor_input"]), "Sensor input", "Input number (0-7):",
            lambda v: ed.set_atc_value(self.atc_index, "sensor_input", int(v)), integer=True,
            negative=False)))
        rows.append(self.check("Third strike on tool load", lambda: atc()["third_strike"],
                               lambda on: ed.set_atc_value(self.atc_index, "third_strike", on)))
        return self.section("Easy ATC", sel, slots, *rows,
                            self.hint("The ATC setup wizard isn't here yet: it moves the machine."))

    # ================================================================ Probe

    def _probe(self):
        ed, st = self.ed, self.store

        def probe_rows(rotary):
            rows = []
            for fine, text in ((False, "Search speed, fast"), (True, "Search speed, slow")):
                key = "probe_%s%s" % ("rotary_" if rotary else "", "fine" if fine else "coarse")
                rows.append(self.row(text, self.value_button(
                    lambda k=key: ed.fmt_speed(st.get(k)), "Probing speed",
                    "%s%s ({unit}/min):" % ("Rotary " if rotary else "", text.lower()),
                    lambda v, f=fine: ed.set_probe_speed(f, rotary, v), negative=False,
                    initial_fn=self._len_initial(lambda k=key: st.get(k)))))
            key = "probe_rotary_offsets" if rotary else "probe_dimensions"
            for i, ax in enumerate("XYZ"):
                rows.append(self.row("Block %s" % ("thickness (Z)" if ax == "Z" else "width (%s)" % ax),
                                     self.value_button(
                    lambda i=i: ed.fmt_len(st.get(key)[i]), "Probe block",
                    "%sprobe block %s size ({unit}):" % ("Rotary " if rotary else "", ax),
                    lambda v, i=i: ed.set_probe_dimension(i, v, rotary=rotary), negative=False,
                    initial_fn=self._len_initial(lambda i=i: st.get(key)[i]))))
            return rows
        spin = self.check("Spin the bit in reverse for X/Y probing", lambda: st.get("probe_reverse_spin"),
                          ed.set_probe_reverse_spin,
                          hint="Only while the bit moves toward the block or workpiece on X and Y; "
                               "it stops the moment it touches. Never for Z. Needs a VFD spindle. "
                               "Keep the probe clip's lead clear of the spinning bit.")
        rpm = self.row("Reverse speed", self.value_button(
            lambda: "%d rpm" % st.get("probe_reverse_rpm"), "Reverse spin speed",
            "Spindle speed while probing X/Y (rpm):", ed.set_probe_reverse_rpm, integer=True,
            negative=False, initial_fn=lambda: str(st.get("probe_reverse_rpm"))))
        self._refreshers.append(lambda: rpm.set_sensitive(bool(st.get("probe_reverse_spin"))))
        self._refreshers.append(lambda: spin.set_sensitive(
            ed.spindle_can_reverse() or bool(st.get("probe_reverse_spin"))))
        stock = self.check("Stock rotation", lambda: st.get("stock_rotation_enabled"),
                           lambda on: st.set("stock_rotation_enabled", bool(on)),
                           hint="Probe → Stock rotation: measure how far the stock is turned on "
                                "the bed (two touches along one edge) and turn jobs to match. "
                                "Off: hidden, and jobs run as in the file.")
        children = [self.section("Probe block and speeds", *probe_rows(False)),
                    self.section("Stock rotation", stock)]
        if features.PROBE_SPIN:
            children.append(self.section("Spin while probing", spin, rpm))
        if features.ROTARY:
            children.append(self.section("Rotary probing", *probe_rows(True)))
        return self.page(*children)

    # ================================================================ Jogging (and gamepad)

    def _jogging(self):
        ed, st = self.ed, self.store
        speeds = []
        for i, name in enumerate(("Slow", "Medium", "Fast", "Ultra")):
            speeds.append(self.row(name, self.value_button(
                lambda i=i: ed.fmt_speed(st.get("jog_speeds")[i]), "Jog speed",
                "%s jog speed ({unit}/min):" % name,
                lambda v, i=i: ed.set_jog_speed(i, v), negative=False,
                initial_fn=self._len_initial(lambda i=i: st.get("jog_speeds")[i]))))
        dist = Gtk.Grid(row_spacing=8, column_spacing=10, column_homogeneous=True)
        dist.attach(W.label("Metric", "colhead", xalign=0.5), 0, 0, 1, 1)
        dist.attach(W.label("Imperial", "colhead", xalign=0.5), 1, 0, 1, 1)
        for i in range(4):
            dist.attach(self.value_button(
                lambda i=i: "%g mm" % st.get("jog_dist_metric")[i], "Step size",
                "Step size (mm):", lambda v, i=i: ed.set_jog_distance(False, i, v), cell=True),
                0, i + 1, 1, 1)
            dist.attach(self.value_button(
                lambda i=i: '%g"' % st.get("jog_dist_imperial")[i], "Step size",
                "Step size (inches):", lambda v, i=i: ed.set_jog_distance(True, i, v), cell=True),
                1, i + 1, 1, 1)
        return self.page(self.section("Joystick speeds", *speeds),
                         self.section("Step sizes", dist),
                         *self._gamepad())

    def _gamepad(self):
        """Gamepad: device, live test, axis and button assignments ."""
        from ..gamepad import ACTIONS, config
        st = self.store
        self.pad_status = W.label("", wrap=True)
        self.pad_live = W.label("", "hint", wrap=True)
        status = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        status.pack_start(self.pad_status, False, False, 0)
        status.pack_start(self.pad_live, False, False, 0)
        status.set_margin_top(10)
        status.set_margin_bottom(10)
        use = self.check("Jog with a gamepad", lambda: config(st)["enabled"],
                         lambda on: self._pad_set("enabled", bool(on)))
        detect = W.button("Detect", self._pad_detect, "seg",
                          help="Looks for a plugged-in gamepad.")
        sticks = []
        pad_axes = [("x", "X axis"), ("y", "Y axis"), ("z", "Z axis")]
        if features.ROTARY:
            pad_axes.append(("a", "A axis"))
        for key, text in pad_axes:
            b = W.button("", lambda k=key: self._pad_learn("axis", k), "setval",
                         help="Tap, then push the stick all the way in the direction that "
                              "should move %s." % text)
            inv = Gtk.Switch()
            inv.set_valign(Gtk.Align.CENTER)
            inv.connect("notify::active", lambda s, _p, k=key: None if self._busy else
                        self._pad_set_in("invert", k, bool(s.get_active())))
            self._refreshers.append(lambda s=inv, k=key: s.set_active(bool(config(st)["invert"].get(k))))
            ctl = Gtk.Box(spacing=12)
            ctl.pack_start(W.label("reversed", "hint"), False, False, 0)
            ctl.pack_start(inv, False, False, 0)
            ctl.pack_start(b, False, False, 0)
            self._refreshers.append(lambda b=b, k=key: b.set_label(
                "stick %s" % config(st)["axes"].get(k) if config(st)["axes"].get(k) is not None
                else "not set"))
            sticks.append(self.row(text, ctl))
        sticks.append(self.row("Dead zone", self.value_button(
            lambda: "%d %%" % round(config(st)["deadzone"] * 100), "Dead zone",
            "How far a stick must move before the machine moves (%, 0-50).",
            lambda v: self._pad_deadzone(v), integer=True, negative=False),
            "Tap a stick's button, then push that stick all the way."))
        buttons = []
        for key, text in ACTIONS:
            b = W.button("", lambda k=key: self._pad_learn("button", k), "setval",
                         help="Tap, then press the gamepad button that should do: %s." % text)
            self._refreshers.append(lambda b=b, k=key: b.set_label(
                "button %s" % config(st)["buttons"].get(k) if config(st)["buttons"].get(k) is not None
                else "not set"))
            buttons.append(self.row(text, b))
        self._refreshers.append(self._pad_refresh)
        return [self.section("Gamepad", use, status, head=detect),
                self.section("Gamepad sticks", *sticks),
                self.section("Gamepad buttons (tap, then press the button)", *buttons)]

    def _pad_set(self, key, value):
        cfg = dict(self.store.get("pad_config") or {})
        cfg[key] = value
        self.store.set("pad_config", cfg)

    def _pad_set_in(self, group, key, value):
        cfg = dict(self.store.get("pad_config") or {})
        g = dict(cfg.get(group) or {})
        g[key] = value
        cfg[group] = g
        self.store.set("pad_config", cfg)

    def _pad_deadzone(self, v):
        if v < 0 or v > 50:
            return "0 to 50 %."
        self._pad_set("deadzone", v / 100.0)
        return None

    def _pad_detect(self):
        gp = self.gamepad
        if gp is None:
            return
        gp.close()
        if not gp.open():
            self._report("No gamepad found. Plug it in (USB or its USB receiver) and tap Detect "
                         "again.", "Gamepad")
        self._pad_refresh()

    def _pad_learn(self, kind, key):
        gp = self.gamepad
        if gp is None or gp.fd is None:
            self._report("Connect a gamepad first (Detect).", "Gamepad")
            return
        gp.learn = (kind, key)
        self._pad_learning = True
        self.pop.message("Gamepad", ("Push the stick you want for %s all the way." if kind == "axis"
                                     else "Press the button for: %s.") % key.replace("_", " "),
                         on_close=lambda: setattr(gp, "learn", None))

    def _pad_refresh(self):
        gp = self.gamepad
        if gp is None or gp.fd is None:
            self.pad_status.set_text("No gamepad connected.")
            self.pad_live.set_text("")
            return
        self.pad_status.set_text("Connected: %s" % gp.name())
        ax = "  ".join("%d:%+.2f" % (n, v) for n, v in sorted(gp.axes.items()))
        bt = " ".join(str(n) for n, on in sorted(gp.buttons.items()) if on) or "none"
        self.pad_live.set_text("Sticks %s\nButtons pressed: %s" % (ax, bt))
        if getattr(self, "_pad_learning", False) and gp.learn is None:
            self._pad_learning = False          # assigned: close the "press a button" popup
            self.pop.close()
            self.refresh()

    # ================================================================ I/O

    def _io(self):
        ed, st = self.ed, self.store
        inputs = [self.check("Input %d inverted" % n, lambda n=n: st.get("input_inverted") >> n & 1,
                             lambda on, n=n: ed.set_input_inverted(n, on), controller=True)
                  for n in range(8)]
        outputs = []
        for n, text in enumerate(("Output 0 (M3 / M4 / M5)", "Output 1 (M8 / M9)", "Output 2",
                                  "Output 3")):
            b = W.button("", None, "setval", help=(
                "Renames this output (shown on the Tools screen and in Setup › I/O)."))

            def rename(n=n):
                self.pop.text("Rename", "Name for output %d:" % n,
                              lambda t, n=n: self._report(ed.set_output_label(n, t)),
                              initial=st.get("output_labels")[n], max_len=12)
            b.connect("clicked", lambda _b, f=rename: f())
            self._refreshers.append(lambda b=b, n=n: b.set_label(st.get("output_labels")[n]))
            outputs.append(self.row(text, b))
        startup = []
        for n in range(4):
            r = self.check("", lambda n=n: st.get("output_startup")[n],
                           lambda on, n=n: st.set_item("output_startup", n, bool(on)) and None)
            self._refreshers.append(lambda r=r, n=n: r.title.set_text(
                "%s on at start-up" % st.get("output_labels")[n]))
            startup.append(r)
        self._startup_checks = [r.switch for r in startup]
        return self.page(self.section("Output names", *outputs),
                         self.section("Outputs on at start-up", *startup,
                                      self.hint("Switched on every time gDeck connects to the "
                                                "controller, e.g. power for the VFD. The E-stop "
                                                "doesn't change outputs.")),
                         self.section("Inputs", *inputs, badge="Sent to controller"))

    def _power_off_minutes(self, v):
        from ..idle import minutes_error
        err = minutes_error(v)
        if err is None:
            self.store.set("auto_power_off_min", int(v))
        return err

    def _trash_days(self, v):
        if v < 0 or v > 3650:
            return "0 to 3650 days."
        self.store.set("trash_days", int(v))
        return None

    # ================================================================ Network

    def _network(self):
        """Addresses, the web upload address, the file share, Wi-Fi (nmcli)."""
        self.net_info = W.label("", wrap=True)
        self.net_info.set_margin_top(10)
        self.net_info.set_margin_bottom(10)
        self.wifi_status = W.label("Tap Scan to list Wi-Fi networks.", "hint", wrap=True)
        self.wifi_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._refreshers.append(self._net_refresh)
        share = self.check("Share the job files as a network drive",
                           lambda: self.store.get("file_share"),
                           lambda on: self.store.set("file_share", bool(on)) and None)
        self.share_addr = W.label("", "title", wrap=True)
        self.share_addr.set_selectable(False)
        self.share_info = W.label("", "hint", wrap=True)
        self._refreshers.append(self._share_refresh)
        return self.page(
            self.section("This touchscreen", self.net_info,
                         head=W.button("Refresh", self._net_refresh, "seg",
                                          help="Reads the network addresses again.")),
            self.section("Network drive (Mac Finder)", share, self.share_addr, self.share_info),
            self.section("Wi-Fi", self.wifi_status, self.wifi_list,
                         head=W.button("Scan", lambda: self._wifi_scan(True), "seg",
                                       help="Lists the Wi-Fi networks in range.")))

    def _share_refresh(self):
        """What the share toggle says: address and how to connect, or why it isn't there."""
        on = self.store.get("file_share")
        urls = self.network.share_urls() if self.network is not None else []
        if not on:
            self.share_addr.set_text("")
            self.share_addr.set_visible(False)
            self.share_info.set_text(
                "Off. Turn it on to open the job files from a Mac (Finder > Go > Connect to "
                "Server) and drag carve files straight into them.")
            return
        self.share_addr.set_visible(True)
        if self.network is None or not self.network.web_port:
            self.share_addr.set_text("Not available")
            self.share_info.set_text("The touchscreen's web server isn't running, so the share "
                                     "can't be reached. Restart this UI.")
            return
        if not urls:
            self.share_addr.set_text("Not connected to a network")
            self.share_info.set_text("Connect to Wi-Fi or Ethernet first.")
            return
        self.share_addr.set_text("\n".join(urls))
        self.share_info.set_text(
            "On the Mac: Finder > Go > Connect to Server (⌘K), type the address above, then "
            "Connect. No user name or password: anyone on this network can add, rename and "
            "delete job files while this is on. Files deleted from the Mac go to the Trash on "
            "the Files screen. New files show up in Files when the copy has finished.")

    def _net_refresh(self):
        if self.network is None:
            self.net_info.set_text("Network tools not available.")
            return
        addrs = self.network.addresses()
        lines = ["Name: %s" % self.network.hostname()]
        lines += ["%s: %s" % (iface, ip) for iface, ip in addrs] or ["Not connected to a network."]
        urls = self.network.upload_urls()
        if urls:
            lines.append("Upload files from a laptop or phone: " + "  ".join(urls))
        self.net_info.set_text("\n".join(lines))

    def _wifi_scan(self, rescan=False):
        for c in self.wifi_list.get_children():
            self.wifi_list.remove(c)
        try:
            nets = self.network.wifi_list(rescan)
        except OSError as e:
            self.wifi_status.set_text("Wi-Fi: %s" % e)
            return
        self.wifi_status.set_text("%d networks. Tap one to connect." % len(nets) if nets else
                                  "No Wi-Fi networks found.")
        for n in nets[:20]:
            text = "%s%s   %d%%%s" % ("✓ " if n["active"] else "", n["ssid"], n["signal"],
                                      "  (locked)" if n["secure"] else "")
            b = W.button(text, lambda n=n: self._wifi_pick(n), "choice",
                         help="Connects to this Wi-Fi network (asks for the password if it is locked).")
            b.get_child().set_xalign(0.0)
            b.set_size_request(-1, 96)                  # big rows: one finger, one network
            self.wifi_list.pack_start(b, False, False, 0)
        self.wifi_list.show_all()

    def _wifi_pick(self, n):
        def connect(pw=None):
            err = self.network.connect(n["ssid"], pw)
            self._report(err, "Wi-Fi")
            self._net_refresh()
            self._wifi_scan()
        if n["active"]:
            self.pop.confirm("Wi-Fi", "Forget %s? (disconnects)" % n["ssid"],
                             lambda: (self._report(self.network.forget(n["ssid"]), "Wi-Fi"),
                                      self._wifi_scan()), yes="Forget")
        elif n["secure"]:
            self.pop.text("Wi-Fi password", "Password for %s:" % n["ssid"], connect)
        else:
            self.pop.confirm("Wi-Fi", "Connect to %s (open network)?" % n["ssid"], connect,
                             yes="Connect")

    # ================================================================ Preferences

    def _preferences(self):
        ed, st = self.ed, self.store
        confirm = [self.check(text, lambda k=key: st.get(k), lambda on, k=key: ed.set_flag(k, on),
                              hint=hint)
                   for key, text, hint in (
                       ("origin_prompt", "Before going to work zero", "Go 0, Go to XY 0, Park"),
                       ("wcs_zero_prompt", "Before setting work zero", "Zero, Zero XY, Zero all"),
                       ("delete_prompt", "Before deleting files", None),
                       ("start_prompt", "Before starting a job", "Start on the Run screen; "
                        "a job with warnings still asks"))]
        confirm.append(self.check('"Program complete" popup', lambda: st.get("program_end_popup"),
                                  lambda on: st.set("program_end_popup", bool(on)) and None,
                                  hint="When a job ends"))
        confirm.append(self.check('"Deeper final pass" button', lambda: st.get("final_pass_enabled"),
                                  lambda on: st.set("final_pass_enabled", bool(on)) and None,
                                  hint="Run screen: makes a file that repeats the lowest pass deeper"))
        confirm.append(self.check('"Restore rapid moves" box', lambda: st.get("rapids_enabled"),
                                  lambda on: st.set("rapids_enabled", bool(on)) and None,
                                  hint="Files: turns feed moves that can't cut back into rapids"))
        confirm.append(self.check('Go to start: back along the jog path',
                                  lambda: st.get("jog_path_return"),
                                  lambda on: st.set("jog_path_return", bool(on)) and None,
                                  hint="After a job, a probe or a new X / Y zero, Go to start first "
                                  "retraces how you jogged away (around clamps, after a tool change)"))
        units = self.row("Units at power up", self.choice(
            [("mm", False), ("in", True)], lambda: bool(st.get("imperial_units")),
            ed.set_powerup_imperial, segmented=True))
        trash = self.row("Empty the trash after", self.value_button(
            lambda: ("%d days" % st.get("trash_days")) if st.get("trash_days") else "Never",
            "Trash", "Empty the trash after how many days? 0 = never.",
            lambda v: self._trash_days(v), integer=True, negative=False,
            initial_fn=lambda: str(st.get("trash_days"))), "Deleted job files")
        power = self.check("Turn off when not used", lambda: st.get("auto_power_off"),
                           lambda on: st.set("auto_power_off", bool(on)) and None,
                           hint="Shuts the touchscreen down; a 30 s countdown lets you cancel")
        power_after = self.row("Turn off after", self.value_button(
            lambda: "%d min" % st.get("auto_power_off_min"), "Turn off after",
            "Turn off after how many minutes without use?", self._power_off_minutes,
            integer=True, negative=False, initial_fn=lambda: str(st.get("auto_power_off_min"))),
            "No taps, gamepad or uploads, and the machine still (never during a job)")
        self._refreshers.append(lambda: power_after.set_sensitive(bool(st.get("auto_power_off"))))
        auto_home = self.check(
            "Home by itself after a parked shutdown", lambda: st.get("auto_home_after_park"),
            lambda on: st.set("auto_home_after_park", bool(on)) and None,
            hint="Exit > Park near home first, then at power-on once the VFD answers: a %d s "
                 "countdown, then homing at the slow speed only (%s)"
                 % (int(PARAMS.value("home.auto_countdown_s", st)),
                    getattr(CTL.package(st), "SLOW_HOME_NOTE", "not available")))
        power_items = [power, power_after, auto_home]
        if startup.present():
            power_items.insert(0, self.check(
                "Show the launcher at power-on", lambda: st.get(startup.SETTING),
                lambda on: st.set(startup.SETTING, bool(on)) and None,
                hint="Choose which software starts (the last one after a short countdown). Off: gDeck "
                     "starts straight away; Exit then has a box to show it once"))
        firmware = self.row("Controller firmware", self.choice(
            [(controllers.get(n).LABEL, n) for n in controllers.CONTROLLERS],
            lambda: st.get("controller_firmware"),
            lambda v: st.set("controller_firmware", v) and None, segmented=True),
            " ".join(controllers.get(n).LABEL + ": " + controllers.get(n).HINT
                     for n in controllers.CONTROLLERS) +
            " Takes effect at the next connect (restart gDeck).")
        jobs = []
        for key, title, hint in (
                ("start", "At the start", "Before the file's first line"),
                ("tool_before", "Before each tool change", "Right before every M6 (e.g. dust boot up)"),
                ("tool_after", "After each tool change", "Right after every M6 (e.g. dust boot down)"),
                ("end", "At the end", "Before M2 / M30, or after the last line"),
                ("abort", "After an abort", "Runs once the machine has stopped (default M9: dust off)")):
            jobs.append(self.row(title, self._job_gcode_button(key, title), hint))
        job_hint = self.hint(
            "Runs in every job, whatever made the file (like Buildbotics' program start / tool "
            "change / end boxes): type the lines (Enter for each new one) or load a G-code file. "
            "Units and modes it "
            "changes (G20/G21, G90/G91, work offset, F) are put back after it. Moves move the "
            "machine: air-cut test a job first.")
        return self.page(self.section("Confirmations", *confirm),
                         self.section("Units and files", units, trash),
                         self.section("Bed holes", *self._bed_holes()),
                         self.section("Power", *power_items),
                         self.section("Controller", firmware),
                         self.section("G-code added to every job", *jobs), job_hint)

    def _bed_holes(self):
        """Bed holes (ui/bedholes.py): the hole file, where Z0 is, the stock thickness."""
        from ..bedholes import BedHoles
        from ..files.logic import job_dir, usb_dirs
        from ..tooling import Tooling
        st = self.store
        bh = BedHoles(st, Tooling(st))
        status = W.label("", "hint", wrap=True)
        self._refreshers.append(lambda: status.set_text(bh.summary()))

        def installed(src):
            why = bh.install(src)
            if why:
                self.pop.message("Hole file", why)
            self.refresh()

        def pick():
            files = BedHoles.candidates([job_dir()] + usb_dirs())
            if not files:
                self.pop.message("Hole file", "No .json files in the job folder or on a USB stick. "
                                 "Copy the hole file there (USB stick or the network share) and "
                                 "try again.")
                return
            self.pop.choose("Load hole file", "Pick the hole file. It's checked, then copied in "
                            "(the file you pick stays as it is).",
                            [(os.path.basename(p), lambda p=p: installed(p)) for p in files[:20]])

        def remove():
            self.pop.confirm("Remove hole file", "Stop using the hole file? The marked screws are "
                             "cleared too.", lambda: (bh.remove(), self.refresh()), yes="Remove")
        load = self.row("Hole file", W.button("Load…", pick, "seg", help=(
            "Picks a hole file (.json) from the job folder or a USB stick and uses it.")),
            "Holes in the bed for hold-down screws, in machine coordinates. Shown on the Run "
            "screen; tap one there to mark a screw or drill it.")
        rm = self.row("Remove the hole file", W.button("Remove", remove, "seg", help=(
            "Stops using the hole file (asks first).")))
        self._refreshers.append(lambda: rm.set_sensitive(bh.map() is not None or bool(bh.error)))
        z0 = self.row("Z0 is on", self.choice(
            [("Stock top", "stock"), ("Bed", "bed")], lambda: st.get("bedholes_z0"),
            lambda v: st.set("bedholes_z0", v) and None, segmented=True),
            "Screw heads sit on the workpiece. With Z0 on the bed, gDeck needs the stock "
            "thickness to know where they are.")
        thick = self.row("Stock thickness", self.value_button(
            lambda: self.ed.fmt_len(st.get("bedholes_stock_thickness")),
            "Stock thickness", "Thickness of the workpiece ({unit}), used when Z0 is on the bed.",
            lambda v: st.set("bedholes_stock_thickness", self.ed.to_mm(float(v))) and None,
            negative=False), "Only when Z0 is on the bed")
        self._refreshers.append(lambda: thick.set_sensitive(st.get("bedholes_z0") == "bed"))
        return [load, status, rm, z0, thick]

    def _parameters(self):
        """The parameter table (comm/params.py): numbers that were fixed in the code, one row each,
        grouped. Tap a value to change it; the hint says the default and turns into "changed"
        when it differs. Reset per group or all."""
        ed = self.ed
        sections = [self.hint(
            "Distances, speeds and time limits gDeck's routines use (probing, homing, tool setter, "
            "load pause, drill cycles, ...). The defaults are what gDeck has always used; change "
            "them only if you know why. Lengths are in the machine's units.")]
        for group in PARAMS.GROUPS:
            rows = []
            for p in (q for q in PARAMS.PARAMS if q.group == group):
                b = self.value_button(
                    lambda k=p.key: ed.param_text(k), p.label,
                    lambda k=p.key: "%s. Default %s." % (
                        (PARAMS.BY_KEY[k].hint or PARAMS.BY_KEY[k].label).rstrip("."),
                        ed.param_default_text(k)),
                    lambda v, k=p.key: ed.set_param(k, v), integer=p.integer, negative=False,
                    initial_fn=lambda k=p.key: ed.param_initial(k))
                r = self.row(p.label, b, p.hint or " ")
                self._param_row(r, p.key)
                rows.append(r)
            reset = W.button("Reset", lambda g=group: self.pop.confirm(
                "Reset %s" % g, "Put every %s parameter back to its default?" % g.lower(),
                lambda: self._report(ed.reset_params(g)), yes="Reset"), "seg",
                help="Puts this group's parameters back to their defaults.")
            sections.append(self.section(group, *rows, head=reset))
        reset_all = W.button("Reset all parameters", lambda: self.pop.confirm(
            "Reset parameters", "Put every parameter back to its default?",
            lambda: self._report(ed.reset_params()), yes="Reset"), "seg",
            help="Puts every parameter on this page back to its default.")
        sections.append(self.section("All", self.row("Back to the defaults", reset_all)))
        return self.page(*sections)

    def _param_row(self, r, key):
        """Keep a parameter row's hint ("default 2 mm", "changed") and number pad prompt current."""
        ed, p = self.ed, PARAMS.BY_KEY[key]

        def upd():
            note = ("Changed (default %s)" if ed.param_changed(key) else "Default %s") % \
                ed.param_default_text(key)
            r.hint.set_text("%s. %s" % (p.hint.rstrip("."), note) if p.hint else note)
            W.set_class(r.title, "changed", ed.param_changed(key))
        self._refreshers.append(upd)

    def _job_gcode_button(self, key, title):
        ed = self.ed

        def text():
            path = ed.job_gcode_file(key)
            if path:
                name = os.path.basename(path)
                return "File: " + (name if len(name) <= 16 else name[:15] + "…")
            lines = ed.job_gcode(key)
            if not lines:
                return "None"
            first = lines[0] if len(lines[0]) <= 16 else lines[0][:15] + "…"
            return first if len(lines) == 1 else "%s (+%d)" % (first, len(lines) - 1)

        b = W.button("", None, "setval", help=(
            "Opens the G-code run %s: type lines or use a G-code file." % title.lower()))
        b.connect("clicked", lambda _b: self._open_job_gcode(key, title))
        self._refreshers.append(lambda: b.set_label(text()))
        return b

    def _open_job_gcode(self, key, title):
        """The block's lines, typed with the MDI keys or loaded from a file (once / always)."""
        from ..gcode_keys import LinesEditor
        ed = self.ed
        self._job_editor = LinesEditor(
            self.pop, self.store, title, ed.job_gcode(key),
            on_save=lambda lines: ed.set_job_gcode(key, lines),
            on_link=lambda path: ed.set_job_gcode_file(key, path),
            linked=ed.job_gcode_file(key), on_close=self.refresh, pick_file=self.pick_file,
            axes="XYZA" if features.ROTARY else "XYZ")

    # ================================================================ Backup (presets)

    def _backup(self):
        groups, order = {}, []
        for p in PR.available_presets(show_rotary=features.ROTARY):
            if not p.available:
                continue                   # only the machines whose files are installed
            if p.group not in groups:
                groups[p.group] = []
                order.append(p.group)
            b = W.button("Load", None, "seg", help=(
                "Loads the \"%s\" preset: replaces the motor, travel and homing settings." % p.label))
            b.set_sensitive(p.available)
            b.connect("clicked", lambda _b, p=p: self._load_preset(p))
            if p.available:
                self.controller_only.append(b)
            groups[p.group].append(self.row(p.label, b))
        hint = self.hint("Presets are read from %s. Loading one replaces the motor, travel and "
                         "homing settings." % PR.presets_dir())
        if not groups:
            hint.set_text("No machine presets installed (%s)." % PR.presets_dir())
        return self.page(*[self.section(g, *groups[g], badge="Sent to controller") for g in order],
                         hint)

    def _load_preset(self, preset):
        def go():
            msgs = self.ed.apply_preset(preset)
            if msgs:
                self.pop.message("Load preset", "\n".join(msgs))
            else:
                self.pop.message("Load preset", "Loaded %s. Home the machine and air-cut test "
                                 "with the spindle unplugged before real use." % preset.label)
            self.refresh()
        self.pop.confirm("Load preset",
                         "Replace the motor settings (resolution, speeds, travel, homing) with the "
                         "%s preset? This is sent to the controller now." % preset.label, go,
                         yes="Load")

    # ================================================================ Debug

    def _debug(self):
        """Testing aids (owner, 2026-11-24). The switches turn off again when gDeck restarts."""
        st = self.store
        nospin = self.check("Keep the spindle off during runs", lambda: st.get("debug_no_spindle"),
                            lambda on: st.set("debug_no_spindle", bool(on)) and None,
                            hint="M3 / M4 are left out of the program, so a job runs with the "
                                 "spindle stopped. Air cut only: cutting material with a still "
                                 "bit breaks it.")
        nocool = self.check("Ignore M8 / M9", lambda: st.get("debug_no_coolant"),
                            lambda on: st.set("debug_no_coolant", bool(on)) and None,
                            hint="Coolant / dust output commands are left out of the program.")
        trace = self.check("Log controller traffic", lambda: st.get("debug_trace"),
                           lambda on: st.set("debug_trace", bool(on)) and None,
                           hint="Every command and reply (except the status polls) goes to "
                                "gdeck/launcher.log. Takes effect on the next connect.")
        self.debug_state = W.label("", "small", wrap=True)
        self.debug_state.set_selectable(False)
        self.debug_state.set_margin_top(8)
        self.debug_state.set_margin_bottom(8)
        self.debug_info = W.label("", "hint", wrap=True)
        export = W.button("Copy to USB stick", self._export_logs, "seg", help=(
            "Copies gDeck's log and settings to the USB stick, in a gdeck-logs-<date> folder, to "
            "send for troubleshooting."))
        restart = W.button("Restart gDeck", lambda: self.pop.confirm(
            "Restart gDeck", "Close gDeck and start it again (the selector shows for 5 s)? Nothing "
            "moves.", self.on_restart, yes="Restart") if self.on_restart else None, "seg",
            help="Closes gDeck and starts it again (through the selector). Nothing moves.")
        return self.page(
            self.section("Job testing", nospin, nocool,
                         self.hint("These switch off again every time gDeck starts. While one is on, "
                                   "Start warns about it.")),
            self.section("Controller (live)", self.debug_state, trace),
            self.section("Logs", self.debug_info, head=export),
            self.section("gDeck", self.row("Restart gDeck", restart)))

    def tick(self):
        """Called about once a second while Setup is shown: the Debug page's live readout."""
        if self.page_name != "Debug" or not hasattr(self, "debug_state"):
            return
        m = self.ed.machine
        if m is None:
            self.debug_state.set_text("Not connected.")
        else:
            st = m.status
            state = st.get("state")
            mode = st.get("sysmode")

            def name(v):
                return "%s (%d)" % (v.name, int(v)) if hasattr(v, "name") else str(v)

            def bits(v, names):
                return " ".join(n for n, on in zip(names, v or ()) if on) or "none"
            lines = [
                "State: %s · mode %s" % (name(state), name(mode)),
                "Machine position: %s" % "  ".join("%.3f" % x for x in st.get("mpos") or ()),
                "Homed: %s · home switches: %s" % (bits(m.homed, "XYZA"),
                                                   bits(m.home_switches, ("X", "Y1", "Y2", "Z", "A"))),
                "Motor errors: %s · outputs on: %s" % (bits(m.motor_errors, ("X", "Y1", "Y2", "Z", "A")),
                                                       bits(m.outputs, "0123")),
                "Spindle: %s · VFD %s" % (("%d rpm" % m.spindle.get("rpm")) if m.spindle.get("rpm")
                                          else "stopped",
                                          {True: "answering", False: "not answering"}.get(
                                              m.spindle.get("connected"), "?")),
                "Tool offset: %s mm · spindle reference: %s mm" % (
                    "%.3f" % m.tool_offset if m.tool_offset is not None else "?",
                    "%.3f" % m.spindle_offset if m.spindle_offset is not None else "?"),
                "Hardware type: %s · IDENT text: %s" % (m.hardware, m.ident or "-"),
            ]
            self.debug_state.set_text("\n".join(lines))
        log = os.path.join(GDECK_DIR, "launcher.log")
        try:
            size = os.path.getsize(log)
            self.debug_info.set_text("gdeck/launcher.log: %d kB. The USB copy also takes gDeck's "
                                     "settings." % (size // 1024))
        except OSError:
            self.debug_info.set_text("No log file here (%s)." % log)

    def _export_logs(self):
        """launcher.log and settings.json to <USB>/gdeck-logs-<date>/."""
        if not os.path.isdir(USB_DIR) or not os.listdir(USB_DIR):
            self._report("No USB stick found. Plug one in and try again.", "Logs")
            return
        dest = os.path.join(USB_DIR, "gdeck-logs-" + time.strftime("%Y%m%d-%H%M%S"))
        try:
            os.makedirs(dest)
            for src in (os.path.join(GDECK_DIR, "launcher.log"), self.store.path):
                if os.path.exists(src):
                    shutil.copy2(src, dest)
            os.sync()
        except OSError as e:
            self._report("Couldn't copy: %s" % e, "Logs")
            return
        self._report("Copied to the USB stick: %s" % os.path.basename(dest), "Logs")
