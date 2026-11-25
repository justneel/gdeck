"""The Tools screen: current tool and length, tool setter, manual tool change, tool table,
spindle and outputs. GTK layout; behaviour is logic.py (ToolsPanel).
"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from comm.gcode.toolpath import fmt_duration  # noqa: E402
from .. import widgets as W  # noqa: E402
from ..prompt import PromptCover  # noqa: E402
from ..tooling import fmt_dia  # noqa: E402
from ..topbar import TopBar  # noqa: E402


def spindle_status(m):
    """(big text, hint) for the Tools screen's spindle status (no controls)."""
    if m is None:
        return "Unknown", "Not connected."
    rpm = int(m.spindle.get("rpm") or 0)
    conn = m.spindle.get("connected")
    if rpm:
        d = m.spindle.get("dir") or 0
        return ("On · %d rpm%s" % (abs(rpm), " reverse" if d < 0 or rpm < 0 else "")), \
            "Switched by the program (M3 / M4 / M5)."
    if conn is False:
        return "Off", "The VFD isn't answering."
    return "Off", "Switched by the program (M3 / M4 / M5)."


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
        sw = W.drag_scroll(Gtk.ScrolledWindow())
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
        self.table_title = W.label("Your tools", "colhead")
        head.pack_start(self.table_title, True, True, 0)
        head.pack_end(W.button("+ Add tool", lambda: self._edit_tool(None), "seg"), False, False, 0)
        v.pack_start(head, False, False, 0)
        self.table = W.vbox(8)
        v.pack_start(self.table, False, False, 0)
        self.table_section = W.section(v)
        self.table_section.set_no_show_all(True)       # only when something is tracked (refresh)
        body.pack_start(self.table_section, False, False, 0)

        # spindle
        v = W.vbox(10)
        v.pack_start(W.label("Spindle", "colhead"), False, False, 0)
        # Status only (owner, 2026-11-24): the spindle is switched by the program (M3 / M5).
        self.spin_state = W.label("", "title")
        v.pack_start(self.spin_state, False, False, 0)
        self.spin_info = W.label("", "hint", wrap=True)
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
        imperial = self._imperial()
        go = "The machine raises Z, goes to the tool change position and waits for you."
        if tl.mode() != "number":
            more = " Then tap which tool you put in." if tl.mode() == "pick" else ""
            self.popups.confirm("Change tool", go + more,
                                lambda: self._report(self.tools.change_tool()), yes="Change")
            return
        cur = tl.current_tool()
        options = [(tl.full_label(t["number"], imperial),
                    lambda n=t["number"]: self._report(self.tools.change_tool(n)))
                   for t in tl.table() if t["number"] != cur]
        options.append(("Other tool number…", self._change_number))
        self.popups.choose("Change tool", "Which tool goes in? " + go, options)

    def _change_number(self):
        self.popups.number("Change tool", "Number of the tool to put in (1-255).",
                           lambda n: self._report(self.tools.change_tool(int(n))), integer=True,
                           negative=False)

    def _set_current(self):
        """Tell gDeck which tool is in the spindle (nothing moves)."""
        tl = self.tools.tooling
        imperial = self._imperial()
        opts = [(tl.full_label(t["number"], imperial),
                 lambda n=t["number"]: self._report(self.tools.set_current_tool(n)))
                for t in tl.table()]
        if tl.tracks_number():
            opts.append(("Other tool number…", lambda: self.popups.number(
                "Tool number", "Which tool is in the spindle now?",
                lambda n: self._report(self.tools.set_current_tool(int(n))),
                initial=str(self.tools.current_tool()), integer=True, negative=False)))
        opts.append(("None / unknown", lambda: self._report(self.tools.set_current_tool(0))))
        self.popups.choose("Tool in the spindle", "Which tool is in the spindle now? (Nothing "
                           "moves; the tool length offset stays as it is.)", opts)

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

    def _toggle(self, i):
        self._report(self.tools.toggle_output(i))

    def _edit_tool(self, t):
        """Asks only for what is tracked: number -> name -> diameter (Setup > Tools)."""
        tl = self.tools.tooling
        new = t is None
        t = t or {"number": tl.next_id(), "diameter": 0.0, "name": ""}
        imperial = self._imperial()
        title = (lambda: "T%d" % t["number"]) if tl.tracks_number() else \
            (lambda: "New tool" if new else (t["name"] or "Tool"))

        def save():
            self._report(self.tools.save_tool(t["number"], t.get("diameter") or 0.0, t["name"],
                                              unit=t.get("unit")))
            self._table_key = None

        def ask_dia():
            if not tl.tracks_diameter():
                save()
                return

            def save_mm(mm, unit):
                t["diameter"], t["unit"] = mm, unit         # shown in the unit it was entered in
                save()
            unit = t.get("unit")
            self.popups.diameter("%s diameter" % title(), "Cutting diameter. Pick a standard "
                                 "size, or Other… to type it in.", save_mm,
                                 initial_mm=t.get("diameter") or 0.0,
                                 imperial=(unit == "in") if unit else imperial, with_unit=True)

        def ask_name():
            if not tl.tracks_name():
                ask_dia()
                return

            def got(name):
                t["name"] = name.strip()
                ask_dia()
            self.popups.text("%s name" % title(), "A name for this tool (e.g. 1/4 downcut)%s." %
                             (". Leave empty for T%d" % t["number"] if tl.tracks_number() else ""),
                             got, initial=t["name"], max_len=24)

        def got_number(n):
            old = t["number"]
            t["number"] = int(n)
            if old != t["number"] and self.tools.tool(old):
                self.tools.delete_tool(old)
            ask_name()
        if tl.tracks_number():
            self.popups.number("Tool number", "Tool number (1-255):", got_number,
                               initial=str(t["number"]), integer=True, negative=False)
        else:
            ask_name()

    def _reset_time(self, n):
        tl = self.tools.tooling
        self.popups.confirm("Reset run time", "Set %s's cutting time back to 0 (new or sharpened "
                            "bit)?" % tl.full_label(n, self._imperial()),
                            lambda: (tl.reset_run_time(n), self.refresh()), yes="Reset")

    def _delete_tool(self, n):
        tl = self.tools.tooling
        self.popups.confirm("Delete tool", "Remove %s from your tools?" %
                            tl.full_label(n, self._imperial()),
                            lambda: (self.tools.delete_tool(n), setattr(self, "_table_key", None)),
                            yes="Delete")

    def _press(self, ident):
        self.tools.press(ident)

    # ------------------------------------------------------------ refresh

    def _refresh_table(self, imperial):
        tl = self.tools.tooling
        rows = self.tools.table()
        tracked = (tl.tracks_number(), tl.tracks_name(), tl.tracks_diameter())
        key = (tuple((t["number"], t.get("diameter"), t.get("name"), int((t.get("run_s") or 0) // 60))
                     for t in rows), imperial,
               self.tools.current_tool(), tracked)
        if key == self._table_key:
            return
        self._table_key = key
        for c in self.table.get_children():
            self.table.remove(c)
        if not rows:
            what = [w for w, on in zip(("numbers", "names", "diameters (for probing)"), tracked) if on]
            self.table.pack_start(W.label("No tools yet. Add your bits to keep their %s." %
                                          " and ".join(what), "hint", wrap=True), False, False, 0)
        reorder = not tl.tracks_number() and len(rows) > 1     # numbers sort the list themselves
        for t in rows:
            row = Gtk.Box(spacing=12)
            if reorder:
                row.pack_start(self._drag_handle(row, t["number"]), False, False, 0)
            cur = "  (in the spindle)" if t["number"] == self.tools.current_tool() else ""
            run_s = t.get("run_s") or 0.0
            used = ("\nCut %s" % fmt_duration(run_s)) if run_s >= 60 else ""
            lbl = W.label(tl.full_label(t["number"], imperial) + cur + used, "small")
            lbl.set_hexpand(True)
            row.pack_start(lbl, True, True, 0)
            row.pack_end(W.button("Delete", lambda n=t["number"]: self._delete_tool(n), "seg"),
                         False, False, 0)
            if used:
                row.pack_end(W.button("Reset time", lambda n=t["number"]: self._reset_time(n), "seg"),
                             False, False, 0)
            row.pack_end(W.button("Edit", lambda t=dict(t): self._edit_tool(t), "seg"), False, False, 0)
            self.table.pack_start(row, False, False, 0)
        self.table.show_all()

    # ------------------------------------------------------------ drag to reorder (numbers off)

    def _drag_handle(self, row, n):
        """≡ on the left of a tool row: press, drag up or down, let go. The row moves with the
        finger; the new order is saved on release (tooling.move_tool)."""
        h = W.style(Gtk.EventBox(), "draghandle")
        h.no_drag_scroll = True                       # the page doesn't scroll from here
        h.add(W.label("≡", xalign=0.5))
        h.set_size_request(72, 64)
        g = Gtk.GestureDrag.new(h)

        def begin(gesture, x, y):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._drag_start(row, n)

        def update(_g, _dx, dy):
            ok, x0, y0 = g.get_start_point()
            _x, ty = h.translate_coordinates(self.table, int(x0), int(y0 + dy))
            self._drag_move(ty)
        g.connect("drag-begin", begin)
        g.connect("drag-update", update)
        g.connect("drag-end", lambda *_a: self._drag_end())
        h._gesture = g                                # keep it alive with the widget
        return h

    def _rows(self):
        return [c for c in self.table.get_children() if isinstance(c, Gtk.Box)]

    def _drag_start(self, row, n):
        self._drag = {"row": row, "n": n, "index": self._rows().index(row)}
        W.set_class(row, "dragging", True)

    def _drag_move(self, y):
        """y: finger position in the list's coordinates. Moves the row to where it would land."""
        d = getattr(self, "_drag", None)
        if not d:
            return
        others = [r for r in self._rows() if r is not d["row"]]
        idx = sum(1 for r in others
                  if r.get_allocation().y + r.get_allocation().height / 2 < y)
        if idx != d["index"]:
            self.table.reorder_child(d["row"], idx)
            d["index"] = idx

    def _drag_end(self):
        d, self._drag = getattr(self, "_drag", None), None
        if not d:
            return
        W.set_class(d["row"], "dragging", False)
        self._report(self.tools.move_tool(d["n"], d["index"]))
        self._table_key = None
        self.refresh()

    def refresh(self):
        v = self.panel.view()
        self.topbar.refresh(v, self.tool_text())
        tl = self.tools
        imperial = v.units == "in"
        tooling = tl.tooling
        tracked = tooling.tracks_any()
        n = tl.current_tool()
        bits = []
        if tracked:
            self.cur.set_text(tooling.label(n, imperial) if n else "No tool")
            full = tooling.full_label(n, imperial) if n else ""
            if n and full != tooling.label(n, imperial):
                bits.append(full)
        self.cur.set_visible(tracked)
        self.set_btn.set_label("Set tool…")
        self.set_btn.set_visible(tracked)
        if tracked != self.table_section.get_visible():
            if tracked:
                self.table_section.get_child().show_all()
            self.table_section.set_visible(tracked)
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
        m = tl.machine
        state, info = spindle_status(m)
        self.spin_state.set_text(state)
        self.spin_info.set_text(info)
        for i, label, on, start in tl.outputs():
            b = self.out_btns[i]
            b.set_label("%s: %s%s" % (label, "ON" if on else "off" if on is not None else "?",
                                      "  (start-up)" if start else ""))
            W.set_class(b, "selected", bool(on))
            b.set_sensitive(m is not None)
        # tool change from this screen: same card as in a job
        self.cover.show_prompt(tl.toolchange_prompt(imperial))
