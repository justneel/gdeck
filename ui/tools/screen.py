"""The Tools screen: current tool and length, tool setter, manual tool change, tool table,
spindle and outputs. GTK layout; behaviour is logic.py (ToolsPanel).
"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from .. import widgets as W  # noqa: E402
from ..prompt import PromptCover  # noqa: E402
from ..tooling import fmt_dia  # noqa: E402
from ..topbar import TopBar  # noqa: E402


class ToolsScreen(Gtk.Overlay):
    def __init__(self, tools, panel, popups, tool_text=None):
        super().__init__()
        self.tools, self.panel, self.popups = tools, panel, popups
        self.tool_text = tool_text or (lambda: "")
        self._table_key = None
        root = W.style(W.vbox(12), "screen")
        self.add(root)
        self.topbar = TopBar("Tools")
        root.pack_start(self.topbar, False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        body = W.margins(W.vbox(14))
        body.set_margin_bottom(12)
        sw.add(body)
        root.pack_start(sw, True, True, 0)

        # current tool
        v = W.vbox(10)
        v.pack_start(W.label("Tool in the spindle", "colhead"), False, False, 0)
        self.cur = W.label("", "big-num")
        self.cur.set_no_show_all(True)
        v.pack_start(self.cur, False, False, 0)
        self.cur_info = W.label("", "small", wrap=True)
        v.pack_start(self.cur_info, False, False, 0)
        row = Gtk.Box(spacing=12, homogeneous=True)
        self.btns = []
        b = W.button("Change tool…", self._change, "cell")
        self.btns.append(b)
        row.pack_start(b, True, True, 0)
        self.set_btn = W.button("", self._set_current, "cell")   # label/visibility per mode
        self.set_btn.set_no_show_all(True)
        self.btns.append(self.set_btn)
        row.pack_start(self.set_btn, True, True, 0)
        v.pack_start(row, False, False, 0)
        body.pack_start(W.section(v), False, False, 0)

        # tool setter
        v = W.vbox(10)
        v.pack_start(W.label("Tool setter", "colhead"), False, False, 0)
        row = Gtk.Box(spacing=12, homogeneous=True)
        for text, fn in (("Measure tool", self._measure),
                         ("Spindle reference", self._reference),
                         ("Reset offset", self._reset)):
            b = W.button(text, fn, "cell")
            self.btns.append(b)
            row.pack_start(b, True, True, 0)
        v.pack_start(row, False, False, 0)
        self.setter_info = W.label("", "hint", wrap=True)
        v.pack_start(self.setter_info, False, False, 0)
        self.status = W.label("", "small", wrap=True)
        v.pack_start(self.status, False, False, 0)
        self.stop_btn = W.button("Stop", tools.stop, "abort")
        v.pack_start(self.stop_btn, False, False, 0)
        body.pack_start(W.section(v), False, False, 0)

        # tool table
        v = W.vbox(10)
        head = Gtk.Box(spacing=12)
        head.pack_start(W.label("Tool table", "colhead"), True, True, 0)
        head.pack_end(W.button("+ Add tool", lambda: self._edit_tool(None), "seg"), False, False, 0)
        v.pack_start(head, False, False, 0)
        self.table = W.vbox(8)
        v.pack_start(self.table, False, False, 0)
        self.table_section = W.section(v)
        self.table_section.set_no_show_all(True)       # table mode only (refresh)
        body.pack_start(self.table_section, False, False, 0)

        # spindle
        v = W.vbox(10)
        v.pack_start(W.label("Spindle", "colhead"), False, False, 0)
        row = Gtk.Box(spacing=12, homogeneous=True)
        self.rpm_btn = W.button("", self._rpm, "cell")
        row.pack_start(self.rpm_btn, True, True, 0)
        self.spin_on = W.button("Spindle on", self._spindle_on, "cell")
        row.pack_start(self.spin_on, True, True, 0)
        row.pack_start(W.button("Spindle off", tools.spindle_off, "cell"), True, True, 0)
        v.pack_start(row, False, False, 0)
        self.spin_info = W.label("", "hint")
        v.pack_start(self.spin_info, False, False, 0)
        body.pack_start(W.section(v), False, False, 0)

        # outputs
        v = W.vbox(10)
        v.pack_start(W.label("Outputs", "colhead"), False, False, 0)
        grid = Gtk.Grid(row_spacing=10, column_spacing=10, column_homogeneous=True)
        self.out_btns = []
        for i in range(4):
            b = W.button("", lambda i=i: self._toggle(i), "cell")
            b.set_size_request(-1, 90)
            grid.attach(b, i % 2, i // 2, 1, 1)
            self.out_btns.append(b)
        v.pack_start(grid, False, False, 0)
        v.pack_start(W.label("Names and \"on at start-up\": Setup > I/O. The E-stop doesn't change "
                             "the outputs.", "hint", wrap=True), False, False, 0)
        body.pack_start(W.section(v), False, False, 0)

        self.cover = PromptCover(self._press)
        self.add_overlay(self.cover)

    # ------------------------------------------------------------ actions

    def _report(self, msg, title="Can't do that"):
        if msg:
            self.popups.message(title, msg)

    def _imperial(self):
        return self.panel.units() == "in"

    def _change(self):
        tl = self.tools.tooling
        go = "The machine raises Z, goes to the tool change position and waits for you."
        if tl.mode() != "table":
            more = (" Then tap the new bit's diameter." if tl.mode() == "diameter" and tl.diameters()
                    else "")
            self.popups.confirm("Change tool", go + more,
                                lambda: self._report(self.tools.change_tool()), yes="Change")
            return
        cur = tl.current_tool()
        options = [(tl.label(t["number"]) if not t.get("name") else
                    "%s (T%d)" % (t["name"], t["number"]),
                    lambda n=t["number"]: self._report(self.tools.change_tool(n)))
                   for t in tl.table() if t["number"] != cur]
        options.append(("Other tool number…", self._change_number))
        self.popups.choose("Change tool", "Which tool goes in? " + go, options)

    def _change_number(self):
        self.popups.number("Change tool", "Number of the tool to put in (1-255).",
                           lambda n: self._report(self.tools.change_tool(int(n))), integer=True,
                           negative=False)

    def _set_current(self):
        tl = self.tools.tooling
        if tl.mode() == "diameter":
            imperial = self._imperial()
            opts = [(fmt_dia(d, imperial), lambda d=d: self._report(self.tools.set_current_diameter(d)))
                    for d in tl.diameters()]
            opts.append(("Unknown", lambda: self._report(self.tools.set_current_diameter(0))))
            self.popups.choose("Diameter in the spindle", "Which diameter is in the spindle now? "
                               "(Nothing moves.)", opts)
            return
        self.popups.number("Tool number", "Which tool is in the spindle now? 0 = none. (Nothing "
                           "moves; the tool length offset stays as it is.)",
                           lambda n: self._report(self.tools.set_current_tool(int(n))),
                           initial=str(self.tools.current_tool()), integer=True, negative=False)

    def _measure(self):
        self.popups.confirm("Measure tool", "The machine moves to the tool setter and measures "
                            "the tool in the spindle. Keep clear.",
                            lambda: self._report(self.tools.measure_tool()), yes="Measure")

    def _reference(self):
        self.popups.confirm("Spindle reference", "Take the tool OUT of the spindle first. The "
                            "machine measures the spindle nose on the tool setter; tool lengths are "
                            "measured from it. Work Z stays where it is.",
                            lambda: self._report(self.tools.measure_reference()), yes="Measure")

    def _reset(self):
        self.popups.confirm("Reset offset", "Set the tool length offset to 0?",
                            lambda: self._report(self.tools.reset_offset()), yes="Reset")

    def _rpm(self):
        self.popups.number("Spindle speed", "RPM for Spindle on:",
                           lambda n: self.tools.store.set("spindle_rpm", int(n)),
                           initial=str(self.tools.store.get("spindle_rpm")), integer=True,
                           negative=False)

    def _spindle_on(self):
        self.popups.confirm("Spindle on", "Start the spindle at %d rpm?" %
                            self.tools.store.get("spindle_rpm"),
                            lambda: self._report(self.tools.spindle_on()), yes="Start")

    def _toggle(self, i):
        self._report(self.tools.toggle_output(i))

    def _edit_tool(self, t):
        """Number -> name (optional) -> diameter (when tracking diameters; 0 = not set)."""
        t = t or {"number": max([x["number"] for x in self.tools.table()] + [0]) + 1,
                  "diameter": 0.0, "name": ""}
        imperial = self._imperial()
        k = 25.4 if imperial else 1.0
        track = self.tools.tooling.tracks_diameter()

        def save():
            self._report(self.tools.save_tool(t["number"], t.get("diameter") or 0.0, t["name"]))
            self._table_key = None

        def save_dia(d):
            t["diameter"] = d * k
            save()

        def ask_dia(name):
            t["name"] = name.strip()
            if not track:
                save()
                return
            self.popups.number("T%d diameter" % t["number"], "Cutting diameter (%s). 0 = not set."
                               % ("in" if imperial else "mm"), save_dia,
                               initial=("%g" % round(t["diameter"] / k, 4)) if t.get("diameter") else "0",
                               negative=False)

        def ask_name(n):
            old = t["number"]
            t["number"] = int(n)
            if old != t["number"] and self.tools.tool(old):
                self.tools.delete_tool(old)
            self.popups.text("T%d name" % t["number"], "Name shown instead of T%d (e.g. 1/4 downcut). "
                             "Leave empty for T%d." % (t["number"], t["number"]),
                             ask_dia, initial=t["name"], max_len=24)
        self.popups.number("Tool number", "Tool number (1-255):", ask_name,
                           initial=str(t["number"]), integer=True, negative=False)

    def _delete_tool(self, n):
        self.popups.confirm("Delete tool", "Remove T%d from the tool table?" % n,
                            lambda: (self.tools.delete_tool(n), setattr(self, "_table_key", None)),
                            yes="Delete")

    def _press(self, ident):
        self.tools.press(ident)

    # ------------------------------------------------------------ refresh

    def _refresh_table(self, imperial):
        rows = self.tools.table()
        track = self.tools.tooling.tracks_diameter()
        key = (tuple((t["number"], t.get("diameter"), t.get("name")) for t in rows), imperial,
               self.tools.current_tool(), track)
        if key == self._table_key:
            return
        self._table_key = key
        for c in self.table.get_children():
            self.table.remove(c)
        if not rows:
            self.table.pack_start(W.label("No tools yet. Add your bits to give them names%s." %
                                          (" and diameters (for probing)" if track else ""),
                                          "hint", wrap=True), False, False, 0)
        for t in rows:
            row = Gtk.Box(spacing=12)
            cur = " (in the spindle)" if t["number"] == self.tools.current_tool() else ""
            bits = ["T%d" % t["number"]]
            if t.get("name"):
                bits.append(t["name"])
            if track:
                d = t.get("diameter") or 0.0
                bits.append(fmt_dia(d, imperial) if d else "no diameter")
            lbl = W.label("  ·  ".join(bits) + cur, "small")
            lbl.set_hexpand(True)
            row.pack_start(lbl, True, True, 0)
            row.pack_end(W.button("Delete", lambda n=t["number"]: self._delete_tool(n), "seg"),
                         False, False, 0)
            row.pack_end(W.button("Edit", lambda t=dict(t): self._edit_tool(t), "seg"), False, False, 0)
            self.table.pack_start(row, False, False, 0)
        self.table.show_all()

    def refresh(self):
        v = self.panel.view()
        self.topbar.refresh(v, self.tool_text())
        tl = self.tools
        imperial = v.units == "in"
        tooling = tl.tooling
        mode = tooling.mode()
        n = tl.current_tool()
        d = tooling.current_diameter()
        bits = []
        if mode == "table":
            self.cur.set_text(tooling.label(n) if n else "No tool")
            if n and tooling.tool(n) and tooling.tool(n).get("name"):
                bits.append("T%d" % n)
            if n and tooling.tracks_diameter():
                bits.append(fmt_dia(d, imperial) if d else "no diameter")
        elif mode == "diameter":
            self.cur.set_text("⌀" + fmt_dia(d, imperial) if d else "Diameter unknown")
        self.cur.set_visible(mode != "none")
        self.set_btn.set_label("Set diameter…" if mode == "diameter" else "Set tool number…")
        self.set_btn.set_visible(mode != "none")
        if (mode == "table") != self.table_section.get_visible():
            if mode == "table":
                self.table_section.get_child().show_all()
            self.table_section.set_visible(mode == "table")
        off = tl.tool_offset()
        if off is not None:
            bits.append("length offset " + (("%.4f in" % (off / 25.4)) if imperial else ("%.3f mm" % off)))
        self.cur_info.set_text(" · ".join(b for b in bits if b) or " ")
        ref = tl.store.get("spindle_reference")
        setter = tl.store.get("toolset_enable")
        self.setter_info.set_text(
            ("Spindle reference %.3f mm. " % ref if ref else "Spindle reference not measured yet. ")
            + ("" if setter else "The tool setter is off (Setup > Tool).")
            + ("" if tl.store.get("toolset_location") != [0.0, 0.0, 0.0] else
               " Set the tool setter position in Setup > Tool first."))
        running = tl.running()
        for b in self.btns:
            b.set_sensitive(not running and v.can_move)
        self.stop_btn.set_visible(running)
        self.status.set_text(tl.status())
        res = tl.result
        W.set_class(self.status, "danger", bool(res and not res[0]) and not running)
        self._refresh_table(imperial)
        self.rpm_btn.set_label("%d rpm" % tl.store.get("spindle_rpm"))
        m = tl.machine
        self.spin_on.set_sensitive(m is not None and not (m.program_running or m.routine))
        if m is not None:
            rpm = m.spindle.get("rpm") or 0
            conn = m.spindle.get("connected")
            self.spin_info.set_text(("Running at %d rpm" % rpm if rpm else "Stopped") +
                                    ("" if conn is not False else " · VFD not answering"))
        for i, label, on, start in tl.outputs():
            b = self.out_btns[i]
            b.set_label("%s: %s%s" % (label, "ON" if on else "off" if on is not None else "?",
                                      "  (start-up)" if start else ""))
            W.set_class(b, "selected", bool(on))
            b.set_sensitive(m is not None)
        # tool change from this screen: same card as in a job
        self.cover.show_prompt(tl.toolchange_prompt(imperial))
