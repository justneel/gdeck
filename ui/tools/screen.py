"""The Tools screen: current tool and length, tool setter, manual tool change, tool table,
spindle and outputs. GTK layout; behaviour is logic.py (ToolsPanel).
"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

from comm.gcode.toolpath import fmt_duration  # noqa: E402
from .. import widgets as W  # noqa: E402
from ..prompt import PromptCover  # noqa: E402
from ..tooling import fmt_dia  # noqa: E402
from ..topbar import TopBar  # noqa: E402
from .logic import gap_index  # noqa: E402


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


def root_y(gesture):
    """The finger's y in screen (root window) coordinates, from the gesture's latest event."""
    ev = gesture.get_last_event(gesture.get_current_sequence())
    if ev is None:
        return None
    ok, _x, y = ev.get_root_coords()
    return y if ok else None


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
        self._sw = sw
        self._drag = None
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
        b = W.button("Change tool…", self._change, "cell", help=(
            "Manual tool change: the machine raises Z and goes to the change position, waits for "
            "you to swap the bit, then measures it on the tool setter."))
        self.btns.append(b)
        row.pack_start(b, True, True, 0)
        self.set_btn = W.button("", self._set_current, "cell", help=(
            "Tell gDeck which tool is in the spindle now, without moving anything."))   # label/visibility per mode
        self.set_btn.set_no_show_all(True)
        self.btns.append(self.set_btn)
        row.pack_start(self.set_btn, True, True, 0)
        v.pack_start(row, False, False, 0)
        body.pack_start(W.section(v), False, False, 0)

        # tool setter
        v = W.vbox(10)
        v.pack_start(W.label("Tool setter", "colhead"), False, False, 0)
        row = Gtk.Box(spacing=12, homogeneous=True)
        for text, fn, hlp in (
                ("Measure tool", self._measure,
                 "Measures the bit in the spindle on the tool setter and sets the tool length "
                 "offset. The machine moves."),
                ("Spindle reference", self._reference,
                 "Measures the spindle nose on the tool setter with NO bit in. Tool lengths are "
                 "measured from it. Do this once, or after moving the setter."),
                ("Reset offset", self._reset, "Sets the tool length offset to 0.")):
            b = W.button(text, fn, "cell", help=hlp)
            self.btns.append(b)
            row.pack_start(b, True, True, 0)
        v.pack_start(row, False, False, 0)
        self.setter_info = W.label("", "hint", wrap=True)
        v.pack_start(self.setter_info, False, False, 0)
        self.status = W.label("", "small", wrap=True)
        v.pack_start(self.status, False, False, 0)
        self.stop_btn = W.button("Stop", tools.stop, "abort", help=(
            "Stops the current tool movement or measuring now."))
        v.pack_start(self.stop_btn, False, False, 0)
        body.pack_start(W.section(v), False, False, 0)

        # tool table
        v = W.vbox(10)
        head = Gtk.Box(spacing=12)
        self.table_title = W.label("Your tools", "colhead")
        head.pack_start(self.table_title, True, True, 0)
        head.pack_end(W.button("+ Add tool", lambda: self._edit_tool(None), "seg",
                                help="Adds a tool to your list (number, name and diameter, as tracked in Setup)."), False, False, 0)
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
        options.append(("Other tool number…", self._change_number,
                        "Type the number of a tool that isn't in the list."))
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
        opts.append(("No tool", lambda: self._report(self.tools.set_current_tool(0))))
        if tl.tracks_any():
            opts.append(("Unknown tool", self._set_unknown))
        self.popups.choose("Tool in the spindle", "Which tool is in the spindle now? (Nothing "
                           "moves; the tool length offset stays as it is.)", opts)

    def _set_unknown(self):
        """A tool that isn't in the list is in the spindle (its diameter is optional)."""
        tl = self.tools.tooling
        if not tl.tracks_diameter():
            tl.set_unknown()
            self.refresh()
            return
        self.popups.diameter("Unknown tool", "Diameter of the bit in the spindle. You can skip this.",
                             lambda mm, unit: (tl.set_unknown(mm, unit), self.refresh()),
                             imperial=self._imperial(), allow_none=True, with_unit=True,
                             none_label="Skip")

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
        tl = self.tools.tooling
        if tl.asks_unknown_diameter(ident):
            self.popups.diameter("New tool's diameter", "Diameter of the bit you put in. You can skip "
                                 "this.", lambda mm, unit: self.tools.press(ident, mm, unit),
                                 imperial=self._imperial(), allow_none=True, with_unit=True,
                                 none_label="Skip")
            return
        self.tools.press(ident)

    # ------------------------------------------------------------ refresh

    def _refresh_table(self, imperial):
        tl = self.tools.tooling
        rows = self.tools.table()
        tracked = (tl.tracks_number(), tl.tracks_name(), tl.tracks_diameter())
        key = (tuple((t["number"], t.get("diameter"), t.get("name"), int((t.get("run_s") or 0) // 60))
                     for t in rows), imperial,
               self.tools.current_tool(), tl.is_unknown(), tracked)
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
            row = self._row_content(t, imperial, reorder, buttons=True)
            if reorder:
                eb = Gtk.EventBox()                   # gestures need a widget with its own window
                eb.add(row)
                self._reorderable(eb, t)
                row = eb
            self.table.pack_start(row, False, False, 0)
        self.table.show_all()

    def _row_content(self, t, imperial, reorder, buttons):
        """One tool row: ≡ (when reordering), label, and (buttons=True) Edit / Reset time / Delete."""
        tl = self.tools.tooling
        row = Gtk.Box(spacing=12)
        if reorder:
            h = W.style(Gtk.EventBox(), "draghandle")
            h.add(W.label("≡", xalign=0.5))
            h.set_size_request(72, 64)
            row.handle = h
            row.pack_start(h, False, False, 0)
        cur = "  (in the spindle)" if t["number"] == self.tools.current_tool() else ""
        run_s = t.get("run_s") or 0.0
        used = ("\nCut %s" % fmt_duration(run_s)) if run_s >= 60 else ""
        lbl = W.label(tl.full_label(t["number"], imperial) + cur + used, "small")
        lbl.set_hexpand(True)
        row.pack_start(lbl, True, True, 0)
        if buttons:
            row.pack_end(W.button("Delete", lambda n=t["number"]: self._delete_tool(n), "seg",
                                    help="Removes this tool from your list. You're asked first."),
                         False, False, 0)
            if used:
                row.pack_end(W.button("Reset time", lambda n=t["number"]: self._reset_time(n), "seg",
                                        help="Sets this tool's cutting time back to zero."),
                             False, False, 0)
            row.pack_end(W.button("Edit", lambda t=dict(t): self._edit_tool(t), "seg",
                                    help="Changes this tool's number, name or diameter."), False, False, 0)
        return row

    # ------------------------------------------------------------ drag to reorder (numbers off)
    # Android-style (owner, 2026-11-26): long-press a row (or drag its ≡ straight away) and it lifts
    # out and follows the finger; its place stays open as a gap; while it moves the other rows shift
    # and the gap moves to where it would land; near the top / bottom edge the page scrolls; let go
    # and it drops into the gap. The real row widget stays in the list as the gap (moving it into
    # the floating layer would cancel the touch), a copy floats in this screen's overlay.

    EDGE_PX = 110          # finger this close to the page's top / bottom edge: scroll
    EDGE_STEP = 18         # px per 40 ms tick

    def _reorderable(self, eb, t):
        n = t["number"]
        lp = Gtk.GestureLongPress.new(eb)
        dg = Gtk.GestureDrag.new(eb)

        def pressed(_g, x, y):
            _x, fy = eb.translate_coordinates(self, int(x), int(y))
            self._lift(eb, t, fy, dg)

        def update(gesture, _dx, _dy):
            d = self._drag
            if d and d["row"] is eb:
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)   # not a page scroll any more
                self._move_screen(root_y(gesture))

        def end(*_a):
            if self._drag and self._drag["row"] is eb:
                self._drop()
        lp.connect("pressed", pressed)
        dg.connect("drag-update", update)
        dg.connect("drag-end", end)
        dg.connect("cancel", end)
        h = eb.get_child().handle                      # ≡: lifts at once, no long press
        h.no_drag_scroll = True
        hg = Gtk.GestureDrag.new(h)

        def h_begin(gesture, x, y):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            _x, fy = h.translate_coordinates(self, int(x), int(y))
            self._lift(eb, t, fy, hg)

        def h_update(gesture, _dx, _dy):
            d = self._drag
            if d and d["row"] is eb:
                self._move_screen(root_y(gesture))
        hg.connect("drag-begin", h_begin)
        hg.connect("drag-update", h_update)
        hg.connect("drag-end", end)
        hg.connect("cancel", end)
        eb._gestures = (lp, dg, hg)                    # PyGObject: keep them alive with the row

    def _rows(self):
        return [c for c in self.table.get_children() if isinstance(c, Gtk.EventBox)]

    def _lift(self, eb, t, fy, gesture=None):
        """fy: finger y in this screen's coordinates."""
        if self._drag:
            return
        alloc = eb.get_allocation()
        x, y = eb.translate_coordinates(self, 0, 0)
        imperial = self.panel.units() == "in"
        float_row = W.style(self._row_content(t, imperial, True, buttons=False), "lifted")
        float_row.set_halign(Gtk.Align.START)
        float_row.set_valign(Gtk.Align.START)
        float_row.set_margin_start(x)
        float_row.set_margin_top(y)
        float_row.set_size_request(alloc.width, alloc.height)
        self.add_overlay(float_row)
        self.set_overlay_pass_through(float_row, True)
        float_row.show_all()
        eb.get_child().set_opacity(0.0)                # the row's place stays open: the gap
        W.set_class(eb, "dropgap", True)
        self._sw.drag_scroll_paused = True
        rows = self._rows()
        # The layout as it is now, in the list's coordinates: the gap is placed from this, never
        # from live allocations (GTK updates those only at its next layout pass, so reading them
        # right after moving the gap put it in the wrong slot: owner's recording, 2026-11-26).
        _lx, top = rows[0].translate_coordinates(self.table, 0, 0)
        others = [r for r in rows if r is not eb]
        self._drag = {"row": eb, "n": t["number"], "float": float_row, "grab": fy - y,
                      "base": fy, "base_root": root_y(gesture) if gesture is not None else None,
                      "finger": fy,
                      "index": rows.index(eb), "top": top, "h": alloc.height,
                      "heights": [r.get_allocated_height() for r in others],
                      "spacing": self.table.get_spacing()}
        self._drag["timer"] = GLib.timeout_add(40, self._edge_scroll)

    def _move_screen(self, ry):
        """A finger update in screen (root) coordinates: those don't move when the gap (the row
        widget the gesture belongs to) moves. Offsets in the row's own coordinates did, by a row
        height every time the gap moved, so the gap flipped between two places every frame
        (owner's drag log, 2026-11-26)."""
        d = self._drag
        if d is None or ry is None or d.get("base_root") is None:
            return
        self._move(d["base"] + (ry - d["base_root"]))

    def _move(self, fy):
        """Finger at fy (this screen's coordinates). Touch events come faster than the screen
        redraws, and each update re-lays out the screen: only remember the newest position here
        and apply it once per drawn frame (frame clock tick), as Android does."""
        d = self._drag
        if not d:
            return
        d["finger"] = fy
        if not d.get("tick"):
            d["tick"] = self.add_tick_callback(self._frame)

    def _frame(self, _widget, _clock):
        d = self._drag
        if not d:
            return False
        d["tick"] = None
        self._apply_move()
        return False

    def _apply_move(self):
        d = self._drag
        fy = d["finger"]
        _x, top = self._sw.translate_coordinates(self, 0, 0)
        h = self._sw.get_allocated_height()
        y = min(max(fy - d["grab"], top), top + h - d["row"].get_allocated_height())
        d["float"].set_margin_top(int(y))
        self._place_gap()

    def _place_gap(self):
        """Open the gap at the slot under the floating row's centre (what the owner sees), using
        the layout recorded at lift."""
        d = self._drag
        _x, fy = self.translate_coordinates(self.table, 0, int(d["finger"]))
        idx = gap_index(fy - d["grab"] + d["h"] / 2, d["top"], d["heights"], d["spacing"])
        if idx != d["index"]:
            self.table.reorder_child(d["row"], idx)
            d["index"] = idx

    def _edge_scroll(self):
        d = self._drag
        if not d:
            return False
        _x, top = self._sw.translate_coordinates(self, 0, 0)
        h = self._sw.get_allocated_height()
        step = -self.EDGE_STEP if d["finger"] < top + self.EDGE_PX else \
            self.EDGE_STEP if d["finger"] > top + h - self.EDGE_PX else 0
        if step:
            adj = self._sw.get_vadjustment()
            hi = max(adj.get_lower(), adj.get_upper() - adj.get_page_size())
            adj.set_value(min(max(adj.get_value() + step, adj.get_lower()), hi))
            self._place_gap()
        return True

    def _drop(self):
        d, self._drag = self._drag, None
        if not d:
            return
        if d.get("tick"):
            self.remove_tick_callback(d["tick"])
        GLib.source_remove(d["timer"])
        self._sw.drag_scroll_paused = False
        self.remove(d["float"])
        d["float"].destroy()
        d["row"].get_child().set_opacity(1.0)
        W.set_class(d["row"], "dropgap", False)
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
            W.set_help(b, "Switches the output \"%s\" on or off.%s" % (label, (
                " \"Start-up\" means it's switched on whenever gDeck connects (Setup › I/O)."
                if start else "")))
            b.set_label("%s: %s%s" % (label, "ON" if on else "off" if on is not None else "?",
                                      "  (start-up)" if start else ""))
            W.set_class(b, "selected", bool(on))
            b.set_sensitive(m is not None)
        # tool change from this screen: same card as in a job
        self.cover.show_prompt(tl.toolchange_prompt(imperial))
