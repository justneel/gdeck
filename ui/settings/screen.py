"""Settings screen: the same tabs and fields as RTS-X 1.6.3's Settings, for our UI (GTK 3).

All behaviour is in ui.settings.editor.Editor; this file only lays out widgets, opens the number pad
or keyboard, and shows the editor's messages. Not here yet (see docs/custom-ui.md): RTS-X's Network
and Joystick tabs, and the tool setter / RapidChange setup wizards (they move the machine).
"""
from gi.repository import Gtk

from comm.settings import SpindleMode, ToolChangeMode

from .. import widgets as W
from .. import features
from ..tooling import MODES as TOOL_MODES, fmt_dia
from . import presets as PR
from .editor import MICROSTEPS

AXES = "XYZA"


class SettingsScreen(Gtk.Box):
    def __init__(self, editor, popups, network=None, gamepad=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.network, self.gamepad = network, gamepad
        W.style(self, "screen")
        self.ed, self.pop, self.store = editor, popups, editor.store
        self._refreshers = []          # fn() that re-read the store into one widget
        self._busy = False             # set while refreshing: ignore toggled signals
        self.controller_only = []      # widgets needing a connected controller
        self.stepper_only = []         # rows shown only for stepper hardware (as RTS-X)

        self.banner = W.style(Gtk.Box(spacing=12), "banner")
        self.banner_text = W.label("", "small", wrap=True)
        self.banner.pack_start(self.banner_text, True, True, 0)
        self.pack_start(self.banner, False, False, 0)

        self.tabs = Gtk.Notebook()
        self.tabs.set_scrollable(True)
        for title, build in (("General", self._general), ("I/O", self._io), ("Tool", self._tool),
                             ("Spindle", self._spindle), ("Motor", self._motor),
                             ("Network", self._network), ("Joystick", self._joystick),
                             ("Defaults", self._defaults)):
            self.tabs.append_page(build(), W.label(title, xalign=0.5))
        self.pack_start(self.tabs, True, True, 0)
        self.store.listen(lambda *_a: self.refresh())
        self.refresh()

    # ================================================================ helpers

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
        if connected:
            hw = {1: "stepper drivers", 2: "external drivers"}.get(self.ed.hardware, "drivers unknown")
            self.banner_text.set_text("Controller connected (%s). Changes are sent as you make them." % hw)
            W.set_class(self.banner, "warn", False)
        else:
            self.banner_text.set_text("Controller not connected: motor, spindle, I/O inputs and tool "
                                      "change settings can't be changed until it is.")
            W.set_class(self.banner, "warn", True)

    def _report(self, msg, title="Settings"):
        if msg:
            self.pop.message(title, msg)
        self.refresh()

    def value_button(self, text_fn, title, prompt, apply, integer=False, negative=True,
                     controller=False, initial_fn=None):
        """Blue button showing text_fn(); tap -> number pad -> apply(value) -> message or None."""
        b = W.button("", None, "value")

        def tap():
            init = initial_fn() if initial_fn else ""
            text = prompt.replace("{unit}", self.ed.len_unit())
            self.pop.number(title, text, lambda v: self._report(apply(v), title),
                            initial=init, integer=integer, negative=negative)
        b.connect("clicked", lambda _b: tap())
        self._refreshers.append(lambda: b.set_label(text_fn()))
        if controller:
            self.controller_only.append(b)
        return b

    def check(self, text, get, apply, controller=False):
        c = Gtk.CheckButton(label=text)

        def toggled(_c):
            if not self._busy:
                self._report(apply(c.get_active()))
        c.connect("toggled", toggled)
        self._refreshers.append(lambda: c.set_active(bool(get())))
        if controller:
            self.controller_only.append(c)
        return c

    def radios(self, options, get, apply, controller=False):
        """options: [(label, value)]. Returns the radio buttons."""
        group, out = None, []
        for text, value in options:
            r = Gtk.RadioButton.new_with_label_from_widget(group, text)
            group = group or r

            def toggled(rb, value=value):
                if not self._busy and rb.get_active():
                    self._report(apply(value))
            r.connect("toggled", toggled)
            out.append((r, value))
            if controller:
                self.controller_only.append(r)

        def refresh():
            cur = get()
            for r, value in out:
                if value == cur:
                    r.set_active(True)
        self._refreshers.append(refresh)
        return [r for r, _ in out]

    @staticmethod
    def group(title, child):
        f = Gtk.Frame(label=title)
        child.set_margin_start(16)
        child.set_margin_end(16)
        child.set_margin_top(12)
        child.set_margin_bottom(16)
        f.add(child)
        return f

    @staticmethod
    def form(rows, label_width=380):
        """rows: [(label text or widget, widget)] -> grid."""
        g = Gtk.Grid(row_spacing=10, column_spacing=16)
        for i, (lbl, w) in enumerate(rows):
            lw = W.label(lbl) if isinstance(lbl, str) else lbl
            lw.set_size_request(label_width, -1)
            w.set_hexpand(True)
            g.attach(lw, 0, i, 1, 1)
            g.attach(w, 1, i, 1, 1)
        return g

    @staticmethod
    def page(*children):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=36)
        v.set_margin_start(24)
        v.set_margin_end(24)
        v.set_margin_top(32)
        v.set_margin_bottom(32)
        for c in children:
            v.pack_start(c, False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.add(v)
        return sw

    @staticmethod
    def subtabs(pages):
        nb = Gtk.Notebook()
        for title, w in pages:
            nb.append_page(w, W.label(title, xalign=0.5))
        return nb

    def _len_initial(self, mm):
        return lambda: "%.4g" % self.ed.from_mm(mm())

    # ================================================================ General

    def _general(self):
        ed, st = self.ed, self.store
        prefs = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for key, text in (("origin_prompt", "Confirm Prompt on Jog To Origin"),
                          ("wcs_zero_prompt", "Confirm Prompt on WCS Zero"),
                          ("delete_prompt", "Confirm Prompt on Delete")):
            prefs.pack_start(self.check(text, lambda k=key: st.get(k),
                                        lambda on, k=key: ed.set_flag(k, on)), False, False, 0)
        units = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for r in self.radios([("Metric", False), ("Imperial", True)], lambda: st.get("imperial_units"),
                             ed.set_powerup_imperial):
            units.pack_start(r, False, False, 0)
        prefs.pack_start(self.check('Show "Program complete" when a job ends',
                                    lambda: st.get("program_end_popup"),
                                    lambda on: st.set("program_end_popup", bool(on))), False, False, 0)
        trash = self.value_button(lambda: ("%d days" % st.get("trash_days")) if st.get("trash_days")
                                  else "Never", "Trash",
                                  "Empty the trash after how many days? 0 = never.",
                                  lambda v: self._trash_days(v), integer=True, negative=False,
                                  initial_fn=lambda: str(st.get("trash_days")))
        p_prefs = self.page(self.group("Preferences", prefs),
                            self.group("Deleted files", self.form([("Empty the trash after", trash)])),
                            self.group("Default Power Up Units", units))

        def probe_rows(rotary):
            rows = []
            for fine, text in ((False, "Probe Speed Coarse:"), (True, "Probe Speed Fine:")):
                key = "probe_%s%s" % ("rotary_" if rotary else "", "fine" if fine else "coarse")
                rows.append((text, self.value_button(
                    lambda k=key: ed.fmt_speed(st.get(k)), "Set probing speed",
                    "Enter %s%s probing speed ({unit}/min):" % ("rotary " if rotary else "",
                                                                "fine" if fine else "coarse"),
                    lambda v, f=fine: ed.set_probe_speed(f, rotary, v), negative=False,
                    initial_fn=self._len_initial(lambda k=key: st.get(k)))))
            key = "probe_rotary_offsets" if rotary else "probe_dimensions"
            for i, ax in enumerate("XYZ"):
                rows.append(("%s Dimension:" % ax, self.value_button(
                    lambda i=i: ed.fmt_len(st.get(key)[i]), "Set Dimension",
                    "Enter %sprobe block %s dimension:" % ("rotary " if rotary else "", ax),
                    lambda v, i=i: ed.set_probe_dimension(i, v, rotary=rotary), negative=False,
                    initial_fn=self._len_initial(lambda i=i: st.get(key)[i]))))
            return self.form(rows)
        spin = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        spin_check = self.check("Spin the bit in reverse for X/Y probing",
                                lambda: st.get("probe_reverse_spin"), ed.set_probe_reverse_spin)
        spin.pack_start(spin_check, False, False, 0)
        spin_rpm = self.value_button(
            lambda: "%d rpm" % st.get("probe_reverse_rpm"), "Reverse spin speed",
            "Spindle speed while probing X/Y (rpm):", ed.set_probe_reverse_rpm,
            integer=True, negative=False, initial_fn=lambda: str(st.get("probe_reverse_rpm")))
        spin.pack_start(self.form([("Speed:", spin_rpm)]), False, False, 0)
        spin.pack_start(W.label(
            "Only while the bit moves toward the block or workpiece on X and Y; the spindle "
            "stops the moment it touches. Never for Z. Needs a VFD spindle. The probe clip's "
            "lead must not wrap around a spinning bit.", "hint", wrap=True), False, False, 0)
        self._refreshers.append(lambda: spin_rpm.set_sensitive(bool(st.get("probe_reverse_spin"))))
        self._refreshers.append(lambda: spin_check.set_sensitive(
            ed.spindle_can_reverse() or bool(st.get("probe_reverse_spin"))))
        p_probe = self.page(self.group("Probing XYZ", probe_rows(False)),
                            self.group("Spin While Probing", spin),
                            *([self.group("Probing Rotary", probe_rows(True))] if features.ROTARY else []))

        speeds = []
        for i, name in enumerate(("Slow", "Medium", "Fast", "Ultra")):
            speeds.append((name + ":", self.value_button(
                lambda i=i: ed.fmt_speed(st.get("jog_speeds")[i]), "Set Speed",
                "New %s jog speed ({unit}/min):" % name.lower(),
                lambda v, i=i: ed.set_jog_speed(i, v), negative=False,
                initial_fn=self._len_initial(lambda i=i: st.get("jog_speeds")[i]))))
        dist = Gtk.Grid(row_spacing=10, column_spacing=16, column_homogeneous=True)
        dist.attach(W.label("Metric", xalign=0.5), 0, 0, 1, 1)
        dist.attach(W.label("Imperial", xalign=0.5), 1, 0, 1, 1)
        for i in range(4):
            dist.attach(self.value_button(
                lambda i=i: "%.1f mm" % st.get("jog_dist_metric")[i], "Set Distance",
                "New jog distance (mm):", lambda v, i=i: ed.set_jog_distance(False, i, v)), 0, i + 1, 1, 1)
            dist.attach(self.value_button(
                lambda i=i: '%.3f"' % st.get("jog_dist_imperial")[i], "Set Distance",
                "New jog distance (inches):", lambda v, i=i: ed.set_jog_distance(True, i, v)),
                1, i + 1, 1, 1)
        p_jog = self.page(self.group("Jog Speeds", self.form(speeds)),
                          self.group("Default Jog Distances", dist))
        return self.subtabs([("Preferences", p_prefs), ("Probe", p_probe), ("Jogging", p_jog)])

    # ================================================================ I/O

    def _io(self):
        ed, st = self.ed, self.store
        inputs = Gtk.Grid(row_spacing=4, column_spacing=24)
        for n in range(8):
            inputs.attach(W.label("Input %d" % n), 0, n, 1, 1)
            inputs.attach(self.check("Invert", lambda n=n: st.get("input_inverted") >> n & 1,
                                     lambda on, n=n: ed.set_input_inverted(n, on), controller=True),
                          1, n, 1, 1)
        rows = []
        for n, text in enumerate(("Output 0 [M3/M4/M5]", "Output 1 [M8/M9]", "Output 2", "Output 3")):
            b = W.button("", None, "value")

            def rename(n=n):
                self.pop.text("Rename", "Enter new name for Output %d:" % n,
                              lambda t, n=n: self._report(ed.set_output_label(n, t)),
                              initial=st.get("output_labels")[n], max_len=12)
            b.connect("clicked", lambda _b, f=rename: f())
            self._refreshers.append(lambda b=b, n=n: b.set_label(st.get("output_labels")[n]))
            rows.append((text, b))
        startup = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        startup.pack_start(W.label("Switched on every time this UI starts (connects to the "
                                   "controller), e.g. power for the VFD. The E-stop doesn't change "
                                   "outputs.", "hint", wrap=True), False, False, 0)
        for n in range(4):
            startup.pack_start(self.check("", lambda n=n: st.get("output_startup")[n],
                                          lambda on, n=n: st.set_item("output_startup", n, bool(on)),
                                          ), False, False, 0)
        self._startup_checks = [c for c in startup.get_children() if isinstance(c, Gtk.CheckButton)]
        for n, c in enumerate(self._startup_checks):
            self._refreshers.append(lambda c=c, n=n: c.set_label(
                "%s on at start-up" % st.get("output_labels")[n]))
        return self.page(self.group("Inputs", inputs), self.group("Output Labels", self.form(rows, 340)),
                         self.group("Outputs on at start-up", startup))

    def _trash_days(self, v):
        if v < 0 or v > 3650:
            return "0 to 3650 days."
        self.store.set("trash_days", int(v))
        return None

    # ================================================================ Network

    def _network(self):
        """Addresses, the web upload address, Wi-Fi (nmcli, as RTS-X's Network tab)."""
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.net_info = W.label("", wrap=True)
        info.pack_start(self.net_info, False, False, 0)
        info.pack_start(W.button("Refresh", self._net_refresh, "value"), False, False, 0)
        wifi = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.wifi_status = W.label("Tap Scan to list Wi-Fi networks.", "hint", wrap=True)
        wifi.pack_start(self.wifi_status, False, False, 0)
        wifi.pack_start(W.button("Scan", lambda: self._wifi_scan(True), "value"), False, False, 0)
        self.wifi_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        wifi.pack_start(self.wifi_list, False, False, 0)
        self._refreshers.append(self._net_refresh)
        share = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        share.pack_start(self.check("Share the job files as a network drive",
                                    lambda: self.store.get("file_share"),
                                    lambda on: self.store.set("file_share", bool(on)) and None),
                         False, False, 0)
        self.share_addr = W.label("", "title", wrap=True)
        self.share_addr.set_selectable(False)
        share.pack_start(self.share_addr, False, False, 0)
        self.share_info = W.label("", "hint", wrap=True)
        share.pack_start(self.share_info, False, False, 0)
        self._refreshers.append(self._share_refresh)
        return self.page(self.group("This touchscreen", info),
                         self.group("Network drive (Mac Finder)", share), self.group("Wi-Fi", wifi))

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
            b = W.button(text, lambda n=n: self._wifi_pick(n), "cell")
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

    # ================================================================ Joystick

    def _joystick(self):
        """Gamepad: device, live test, axis and button assignments."""
        from ..gamepad import ACTIONS, config
        st = self.store
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.pad_status = W.label("", wrap=True)
        box.pack_start(self.pad_status, False, False, 0)
        box.pack_start(self.check("Use the gamepad for jogging", lambda: config(st)["enabled"],
                                  lambda on: self._pad_set("enabled", bool(on))), False, False, 0)
        box.pack_start(W.button("Detect gamepad", self._pad_detect, "value"), False, False, 0)
        self.pad_live = W.label("", "hint", wrap=True)
        box.pack_start(self.pad_live, False, False, 0)
        axes = []
        pad_axes = [("x", "X axis"), ("y", "Y axis"), ("z", "Z axis")]
        if features.ROTARY:
            pad_axes.append(("a", "A axis"))
        for key, text in pad_axes:
            b = W.button("", lambda k=key: self._pad_learn("axis", k), "value")
            inv = self.check("reversed", lambda k=key: config(st)["invert"].get(k),
                             lambda on, k=key: self._pad_set_in("invert", k, bool(on)))
            row = Gtk.Box(spacing=12)
            row.pack_start(b, True, True, 0)
            row.pack_start(inv, False, False, 0)
            self._refreshers.append(lambda b=b, k=key: b.set_label(
                "stick axis %s" % config(st)["axes"].get(k) if config(st)["axes"].get(k) is not None
                else "not assigned"))
            axes.append((text, row))
        buttons = []
        for key, text in ACTIONS:
            b = W.button("", lambda k=key: self._pad_learn("button", k), "value")
            self._refreshers.append(lambda b=b, k=key: b.set_label(
                "button %s" % config(st)["buttons"].get(k) if config(st)["buttons"].get(k) is not None
                else "not assigned"))
            buttons.append((text, b))
        dz = self.value_button(lambda: "%d %%" % round(config(st)["deadzone"] * 100), "Dead zone",
                               "How far a stick must move before the machine moves (%, 0-50).",
                               lambda v: self._pad_deadzone(v), integer=True, negative=False)
        self._refreshers.append(self._pad_refresh)
        return self.page(self.group("Gamepad", box),
                         self.group("Sticks (tap, then push the stick)", self.form(axes + [
                             ("Dead zone", dz)], 260)),
                         self.group("Buttons (tap, then press the button)", self.form(buttons, 360)))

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

    # ================================================================ Tool

    def _tool(self):
        ed, st = self.ed, self.store
        mode = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        choices = [("Disabled (ignore M6 tool change commands)", ToolChangeMode.DISABLED),
                   ("Manual (move to manual tool change position on M6)", ToolChangeMode.MANUAL)]
        if features.ATC:
            choices.append(("Easy ATC by RapidChange", ToolChangeMode.RAPID_CHANGE))
        for r in self.radios(choices,
                             lambda: st.get("toolchange_mode"), ed.set_toolchange_mode, controller=True):
            r.get_child().set_line_wrap(True)
            mode.pack_start(r, False, False, 0)

        setter = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        setter.pack_start(self.check("Enable Tool Setter", lambda: st.get("toolset_enable"),
                                     ed.set_toolset_enable, controller=True), False, False, 0)
        rows = []
        for i, text in enumerate(("X Position:", "Y Position:", "Z Start Height:")):
            rows.append((text, self.value_button(
                lambda i=i: ed.fmt_len(st.get("toolset_location")[i]), "Set Location",
                "Enter tool setter %s coordinate (machine, {unit}):" % "XYZ"[i],
                lambda v, i=i: ed.set_toolset_location(i, v),
                initial_fn=self._len_initial(lambda i=i: st.get("toolset_location")[i]))))
        for fine, text in ((False, "Tool Set Speed Coarse:"), (True, "Tool Set Speed Fine:")):
            key = "toolset_fine" if fine else "toolset_coarse"
            rows.append((text, self.value_button(
                lambda k=key: ed.fmt_speed(st.get(k)), "Set tool set speed",
                "Enter %s tool set speed ({unit}/min):" % ("fine" if fine else "coarse"),
                lambda v, f=fine: ed.set_toolset_speed(f, v), negative=False)))
        setter.pack_start(self.form(rows), False, False, 0)
        setter.pack_start(W.label("RTS-X's setup wizard (SET) isn't here yet: it moves the machine.",
                                  "hint", wrap=True), False, False, 0)

        manual = self.form([(text, self.value_button(
            lambda i=i: ed.fmt_len(st.get("manual_toolchange_location")[i]), "Set Location",
            "Enter manual tool change %s coordinate (machine, {unit}):" % "XYZ"[i],
            lambda v, i=i: ed.set_manual_location(i, v),
            initial_fn=self._len_initial(lambda i=i: st.get("manual_toolchange_location")[i])))
            for i, text in enumerate(("X Position:", "Y Position:", "Z Position:"))])
        general = self.page(self.group("Tool Change Mode", mode),
                            self.group("Manual Tool Changes", self._tool_tracking()),
                            self.group("Tool Setter", setter),
                            self.group("Manual Change Position", manual))
        if not features.ATC:
            return general
        return self.subtabs([("General", general), ("Easy ATC", self._atc())])

    def _tool_tracking(self):
        """Ours: what a manual tool change asks for, and tool diameters (ui/tooling.py)."""
        ed, st = self.ed, self.store
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        v.pack_start(self.check("Track tool diameter", lambda: st.get("tool_track_diameter"),
                                ed.set_track_diameter), False, False, 0)
        probe = self.check("Use tool diameter for probing", lambda: st.get("tool_probe_diameter"),
                           ed.set_probe_with_diameter)
        probe.set_margin_start(40)
        v.pack_start(probe, False, False, 0)
        hint = W.label("X/Y probing uses the loaded tool's diameter; if it has none, the Probe "
                       "screen asks.", "hint", wrap=True)
        hint.set_margin_start(40)
        v.pack_start(hint, False, False, 0)
        self._refreshers.append(lambda: probe.set_sensitive(bool(st.get("tool_track_diameter"))))

        v.pack_start(W.label("When changing tools, ask for:"), False, False, 8)
        radios = self.radios(list((text, key) for key, text in TOOL_MODES),
                             lambda: st.get("tool_select"), ed.set_tool_select)
        for r in radios:
            r.get_child().set_line_wrap(True)
            v.pack_start(r, False, False, 0)
        dia_radio = radios[1]
        self._refreshers.append(lambda: dia_radio.set_sensitive(bool(st.get("tool_track_diameter"))))

        head = Gtk.Box(spacing=12)
        head.pack_start(W.label("Diameters to choose from:"), True, True, 0)
        add = W.button("+ Add", lambda: self.pop.number(
            "Add diameter", "Bit diameter (%s):" % ed.len_unit(),
            lambda val: self._report(ed.add_tool_diameter(val), "Diameters"), negative=False), "seg")
        head.pack_end(add, False, False, 0)
        dias = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.pack_start(head, False, False, 0)
        box.pack_start(dias, False, False, 0)
        box.set_margin_start(40)
        v.pack_start(box, False, False, 0)
        shown = [None]

        def refresh_dias():
            if st.get("tool_select") == "diameter" and st.get("tool_track_diameter"):
                head.show_all()
                dias.show_all()
                box.show()
            else:
                box.hide()
            key = (tuple(sorted(st.get("tool_diameters"))), ed.imperial())
            if key == shown[0]:
                return
            shown[0] = key
            for c in dias.get_children():
                dias.remove(c)
            if not key[0]:
                dias.pack_start(W.label("None yet: tool changes just ask you to tap Done.", "hint",
                                        wrap=True), False, False, 0)
            for i, mm in enumerate(key[0]):
                row = Gtk.Box(spacing=12)
                b = W.button(fmt_dia(mm, ed.imperial()), None, "value")
                b.connect("clicked", lambda _b, i=i, mm=mm: self.pop.number(
                    "Diameter", "Bit diameter (%s):" % ed.len_unit(),
                    lambda val, i=i: self._report(ed.set_tool_diameter(i, val), "Diameters"),
                    initial="%.4g" % ed.from_mm(mm), negative=False))
                b.set_hexpand(True)
                row.pack_start(b, True, True, 0)
                row.pack_end(W.button("Delete", lambda i=i: self._report(ed.delete_tool_diameter(i)),
                                      "seg"), False, False, 0)
                dias.pack_start(row, False, False, 0)
            dias.show_all()
        box.set_no_show_all(True)          # shown only in "diameter" mode (refresh_dias)
        self._refreshers.append(refresh_dias)
        return v

    def _atc(self):
        ed, st = self.ed, self.store
        self.atc_index = 1
        sel = Gtk.Box(spacing=16, homogeneous=True)
        atc_buttons = []
        for n in range(1, 5):
            b = W.button("ATC%d" % n, None, "value")
            b.connect("clicked", lambda _b, n=n: (setattr(self, "atc_index", n), self.refresh()))
            atc_buttons.append(b)
            sel.pack_start(b, True, True, 0)
        self._refreshers.append(lambda: [W.set_class(b, "selected", i + 1 == self.atc_index)
                                         for i, b in enumerate(atc_buttons)])
        atc = lambda: st.atc(self.atc_index)  # noqa: E731

        slots = Gtk.Grid(row_spacing=6, column_spacing=6, column_homogeneous=True)
        for s in range(4):
            slots.attach(W.label("Slot %d" % (s + 1), xalign=0.5), s * 2, 0, 2, 1)
            for a, ax in enumerate("XY"):
                slots.attach(W.label(ax, xalign=0.5), s * 2 + a, 1, 1, 1)
                b = self.value_button(
                    lambda s=s, a=a: "%.4g" % ed.from_mm(atc()["coordinates"][s][a]), "Set Coordinate",
                    "Enter %s coordinate for slot %d ({unit}):" % (ax, s + 1),
                    lambda v, s=s, a=a: ed.set_atc_slot(self.atc_index, s, a, v))
                W.style(b, "small")
                slots.attach(b, s * 2 + a, 2, 1, 1)

        rows = []
        for key, text in (("reference_height", "Reference Height:"), ("engage_height", "Engage Height:"),
                          ("load_height", "Upper Sensor:"), ("unload_height", "Lower Sensor:")):
            rows.append((text, self.value_button(
                lambda k=key: ed.fmt_len(atc()[k]), "Modify", "Enter new value ({unit}):",
                lambda v, k=key: ed.set_atc_value(self.atc_index, k, v))))
        rows.append(("Feed Rate:", self.value_button(
            lambda: ed.fmt_speed(atc()["feed_rate"]), "Modify", "Enter new value ({unit}/min):",
            lambda v: ed.set_atc_value(self.atc_index, "feed_rate", v), negative=False)))
        for key, text in (("load_rpm", "Load RPM:"), ("unload_rpm", "Unload RPM:")):
            rows.append((text, self.value_button(
                lambda k=key: "%d RPM" % atc()[k], "Modify", "Enter new value (RPM):",
                lambda v, k=key: ed.set_atc_value(self.atc_index, k, v), integer=True, negative=False)))
        combo = Gtk.ComboBoxText()
        for i in range(8):
            combo.append_text(str(i))

        def sensor_changed(c):
            if not self._busy and c.get_active() >= 0:
                self._report(ed.set_atc_value(self.atc_index, "sensor_input", c.get_active()))
        combo.connect("changed", sensor_changed)
        self._refreshers.append(lambda: combo.set_active(int(atc()["sensor_input"])))
        rows.append(("Sensor Input:", combo))
        third = self.check("Third Strike on Tool Load", lambda: atc()["third_strike"],
                           lambda on: ed.set_atc_value(self.atc_index, "third_strike", on))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        body.pack_start(self.form(rows, 300), False, False, 0)
        body.pack_start(third, False, False, 0)
        body.pack_start(W.label("RTS-X's ATC setup wizard isn't here yet: it moves the machine.",
                                "hint", wrap=True), False, False, 0)
        return self.page(self.group("ATC Location", sel), self.group("Slot Positions", slots),
                         self.group("ATC Settings", body))

    # ================================================================ Spindle

    def _spindle(self):
        ed, st = self.ed, self.store
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        radios = self.radios([("None (ignore spindle commands in G-code)", SpindleMode.IGNORE),
                              ("Manual (user on/off with prompt)", SpindleMode.MANUAL),
                              ("On/Off (Output 0)", SpindleMode.OUTPUT),
                              ("Redline VFD (RS-485)", SpindleMode.REDLINE),
                              ("Huanyang VFD (RS-485)", SpindleMode.HUANYANG),
                              ("PWM (Laser/Spindle)", SpindleMode.LASER_PWM)],
                             lambda: st.get("spindle_mode"), ed.set_spindle_mode, controller=True)
        for i, r in enumerate(radios):
            box.pack_start(r, False, False, 0)
            if i == 2:
                box.pack_start(self.form([("Delay:", self.value_button(
                    lambda: "%d sec" % st.get("spindle_delay"), "Set Delay",
                    "Enter new spindle delay in seconds:", ed.set_spindle_delay, integer=True,
                    negative=False, controller=True))], 200), False, False, 0)
        pwm = self.form([
            ("Frequency", self.value_button(lambda: "%d Hz" % st.get("pwm_frequency"), "Set Frequency",
                                            "Enter new PWM Frequency:", ed.set_pwm_frequency,
                                            integer=True, negative=False, controller=True)),
            ("Max Value", self.value_button(lambda: "S%d" % st.get("pwm_max"), "Set Max",
                                            "Enter new S value for max duty cycle:", ed.set_pwm_max,
                                            integer=True, negative=False, controller=True))], 260)
        return self.page(self.group("Spindle", box), self.group("PWM (Laser/Spindle)", pwm))

    # ================================================================ Motor

    def _motor(self):
        pages = [("%s Axis" % ax, self._axis_page(i)) for i, ax in enumerate(AXES)
                 if ax != "A" or features.ROTARY]
        nb = self.subtabs(pages)
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        v.pack_start(nb, True, True, 0)

        def toggle():
            self.ed.per_minute = not self.ed.per_minute
            self.refresh()
        t = W.button("Toggle Time Units", toggle, "value", "big")
        t.set_margin_start(24)
        t.set_margin_end(24)
        t.set_margin_bottom(16)
        v.pack_start(t, False, False, 0)
        return v

    def _axis_page(self, i):
        ed, st = self.ed, self.store
        ax = AXES[i]
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        if i == 3:
            top.pack_start(self.check("Rotary Axis Enabled", lambda: st.get("rotary_enable"),
                                      ed.set_rotary_enabled, controller=True), False, False, 0)
        top.pack_start(self.check("Axis Travel Reversed", lambda: st.get("axis_reversed")[i],
                                  lambda on: ed.set_reversed(i, on), controller=True), False, False, 0)

        unit = lambda: ed.axis_unit(i)  # noqa: E731
        rate_unit = lambda: "%s/%s" % (unit(), "min" if ed.per_minute else "s")  # noqa: E731

        def fmt_home(key):
            v = st.get(key)[i]
            v = v if i == 3 else ed.from_mm(v)
            return "%.0f %s" % (v if ed.per_minute else v / 60.0, rate_unit())

        combo = Gtk.ComboBoxText()
        for m in MICROSTEPS:
            combo.append_text(m)

        def micro_changed(c):
            if not self._busy and c.get_active() >= 0:
                self._report(ed.set_microsteps(i, c.get_active()))
        combo.connect("changed", micro_changed)
        self._refreshers.append(lambda: combo.set_active(min(st.get("axis_microsteps")[i], 6)))
        self.controller_only.append(combo)

        step_rate = W.label("", xalign=0.5)

        def upd_rate():
            text, danger = ed.step_rate(i)
            step_rate.set_text(text)
            W.set_class(step_rate, "danger", danger)
        self._refreshers.append(upd_rate)

        V = lambda *a, **k: self.value_button(*a, controller=True, **k)  # noqa: E731
        rows = [
            ("Microstepping", combo, True),
            ("Stepper Resolution:", V(lambda: ed.fmt_resolution(i), "Set Resolution",
                                      "Enter motor resolution for %s (steps per %s):" % (ax, "deg" if i == 3 else "{unit}"),
                                      lambda v: ed.set_resolution(i, v), negative=False), False),
            ("Max Velocity:", V(lambda: ed.fmt_velocity(i), "Set Velocity",
                                "Enter max velocity for %s:" % ax, lambda v: ed.set_max_velocity(i, v),
                                negative=False), False),
            ("Acceleration:", V(lambda: ed.fmt_accel(i), "Set Acceleration",
                                "Enter acceleration for %s:" % ax, lambda v: ed.set_acceleration(i, v),
                                negative=False), False),
            ("Max Step Rate:", step_rate, False),
            ("Min Travel:", V(lambda: ed.fmt_axis_len(i, st.get("axis_min_travel")[i]), "Set Travel",
                              "Enter minimum travel for %s (%s):" % (ax, "deg" if i == 3 else "{unit}"),
                              lambda v: ed.set_min_travel(i, v)), False),
            ("Max Travel:", V(lambda: ed.fmt_axis_len(i, st.get("axis_max_travel")[i]), "Set Travel",
                              "Enter maximum travel for %s (%s):" % (ax, "deg" if i == 3 else "{unit}"),
                              lambda v: ed.set_max_travel(i, v)), False),
            ("Coarse Homing Speed:", self.value_button(
                lambda: fmt_home("axis_home_coarse"), "Set Speed",
                "Enter coarse homing speed for %s (sign = direction):" % ax,
                lambda v: ed.set_home_speed(i, False, v)), False),
            ("Stall Threshold (Coarse):", self.value_button(
                lambda: str(st.get("stall_threshold_coarse")[i]), "Set Coarse Stall Threshold",
                "Enter stall threshold for %s (0-4095):" % ax,
                lambda v: ed.set_stall_threshold(i, True, v), integer=True, negative=False), True),
            ("Fine Homing Speed:", self.value_button(
                lambda: fmt_home("axis_home_fine"), "Set Speed",
                "Enter fine homing speed for %s (sign = direction):" % ax,
                lambda v: ed.set_home_speed(i, True, v)), False),
            ("Stall Threshold (Fine):", self.value_button(
                lambda: str(st.get("stall_threshold_fine")[i]), "Set Fine Stall Threshold",
                "Enter stall threshold for %s (0-4095):" % ax,
                lambda v: ed.set_stall_threshold(i, False, v), integer=True, negative=False), True),
            ("Home Position:", V(lambda: ed.fmt_axis_len(i, st.get("axis_home_position")[i]),
                                 "Set Home Position", "Enter home position for %s (%s):" % (ax, "deg" if i == 3 else "{unit}"),
                                 lambda v: ed.set_home_position(i, v)), False),
            ("Hold Current:", V(lambda: ed.fmt_current(st.get("hold_current")[i]), "Set Current",
                                "Enter hold current for %s (A):" % ax,
                                lambda v: ed.set_current(i, False, v), negative=False), True),
            ("Run Current:", V(lambda: ed.fmt_current(st.get("run_current")[i]), "Set Current",
                               "Enter run current for %s (A):" % ax,
                               lambda v: ed.set_current(i, True, v), negative=False), True),
        ]
        g = Gtk.Grid(row_spacing=10, column_spacing=16)
        for r, (text, w, stepper) in enumerate(rows):
            lw = W.label(text, xalign=1.0)
            lw.set_size_request(380, -1)
            w.set_hexpand(True)
            g.attach(lw, 0, r, 1, 1)
            g.attach(w, 1, r, 1, 1)
            if stepper:
                self.stepper_only.extend([lw, w])
        note = W.label("Changes to motion settings: air-cut test with the spindle unplugged before "
                       "real use.", "hint", wrap=True)
        return self.page(top, g, note)

    # ================================================================ Load Defaults

    def _defaults(self):
        groups = {}
        order = []
        for p in PR.available_presets(show_rotary=features.ROTARY):
            if p.group not in groups:
                groups[p.group] = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
                order.append(p.group)
            b = W.button(p.label, None, "value")
            b.set_sensitive(p.available)
            b.connect("clicked", lambda _b, p=p: self._load_preset(p))
            self.controller_only.append(b) if p.available else None
            groups[p.group].pack_start(b, False, False, 0)
        hint = W.label("Presets are RealTime's own files, read from the installed RTS-X (%s)."
                       % PR.presets_dir(), "hint", wrap=True)
        if not any(p.available for p in PR.available_presets()):
            hint.set_text("No presets found: RTS-X's files aren't at %s." % PR.presets_dir())
        return self.page(*[self.group(g, groups[g]) for g in order], hint)

    def _load_preset(self, preset):
        def go():
            msgs = self.ed.apply_preset(preset)
            if msgs:
                self.pop.message("Load Defaults", "\n".join(msgs))
            else:
                self.pop.message("Load Defaults", "Loaded %s. Home the machine and air-cut test "
                                 "with the spindle unplugged before real use." % preset.label)
            self.refresh()
        self.pop.confirm("Load Defaults",
                         "Replace motor settings (resolution, speeds, travel, homing) with the %s "
                         "preset? This is sent to the controller now." % preset.label, go,
                         yes="Load")
