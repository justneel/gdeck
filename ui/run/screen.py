"""The Run screen: GTK layout only; behaviour is in logic.py (RunPanel).

Top to bottom: file card (name, size / time / tools, Load file, Delete after run, Start from
line), the 3D preview (Go to start at its bottom right until the job starts), progress, live feed / spindle with overrides, and Start / Hold / Abort in
a fixed row at the bottom. When the job needs the user (M6, manual spindle, the end, an error) a
full-screen card covers the screen (ui/prompt.py).
"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from comm.gcode import m0_message  # noqa: E402
from comm.gcode.final_pass import FinalPassError, lowest_z  # noqa: E402
from comm.gcode.toolpath import fmt_duration  # noqa: E402

from .. import widgets as W  # noqa: E402
from ..prompt import PromptCover  # noqa: E402
from ..stock import text as stock_text  # noqa: E402
from ..topbar import TopBar  # noqa: E402
from .movepanel import MovePanel  # noqa: E402
from .placepanel import PlacePanel  # noqa: E402
from .preview import Preview  # noqa: E402

MM_PER_IN = 25.4


START_HELP = {
    False: "Starts the loaded job from the beginning, after a last check. The machine moves and "
           "the spindle starts: keep clear.",
    True: "Carries on with the paused job from where it stopped. The machine moves again: keep "
          "clear.",
}
VIEW_HELP = {
    "top": "Look straight down on the toolpath.",
    "iso": "Isometric view: the toolpath seen at an angle, in 3D.",
    "fit": "Zooms to fit the job.",
}
GOTO_HELP = ("Moves the bit to where the job's first cut starts, so you can check it lines up "
             "with the workpiece. Z moves first when that lifts the bit, last when it lowers it. "
             "Tap Stop to stop the move. Gone once the job starts.\n\n"
             "\"via jog path\": you jogged away since the last job, probe or X / Y zero (to get "
             "clear of clamps, change a tool). It first goes back that way, Z first where that "
             "lifts the bit, with the new tool's length, then to the start (Setup > Preferences "
             "turns this off).")


class RunScreen(Gtk.Overlay):
    def __init__(self, run, panel, popups, on_files=None, tool_text=None):
        super().__init__()
        self.run, self.panel, self.popups = run, panel, popups
        self.on_files = on_files
        self.tool_text = tool_text or (lambda: "")
        self._file_key = None
        root = W.style(W.vbox(12), "screen")
        self.add(root)
        self.topbar = TopBar("Run")
        root.pack_start(self.topbar, False, False, 0)
        body = W.margins(W.vbox(12))
        root.pack_start(body, True, True, 0)
        self.file_section = self._file_card()
        body.pack_start(self.file_section, False, False, 0)
        body.pack_start(self._preview(), True, True, 0)
        self.progress_box, self.live_section = self._progress(), self._live()
        self.controls = self._controls()
        for w in (self.progress_box, self.live_section, self.controls):
            body.pack_start(w, False, False, 0)
        # Move job and Place stock (movejob.py, placestock.py): the controls of the one that's on
        # replace the ones above
        self.move_panel = MovePanel(run, panel, popups, self.refresh, self._stock_card)
        self.place_panel = PlacePanel(run, panel, popups, self.refresh)
        for w in (self.move_panel, self.place_panel):
            w.show_all()
            w.hide()
            w.set_no_show_all(True)
            body.pack_start(w, False, False, 0)
        self._hidden = None                  # the widgets hidden for it, None = neither is on
        self.cover = PromptCover(self._press)
        self.add_overlay(self.cover)
        run.on_change = self._file_changed

    # ------------------------------------------------------------ building

    def _file_card(self):
        v = W.vbox(8)
        head = Gtk.Box(spacing=12)
        self.name = W.label("No file loaded", "title")
        self.name.set_ellipsize(3)            # end
        self.name.set_hexpand(True)
        head.pack_start(self.name, True, True, 0)
        head.pack_end(W.button("Load file", self._files, "seg", help=(
            "Pick another job file (Files screen). Cancel there brings you back with the current "
            "file kept.")), False, False, 0)
        v.pack_start(head, False, False, 0)
        self.info = W.label("Load a file from Files (or upload one from a laptop).", "hint",
                            wrap=True)
        v.pack_start(self.info, False, False, 0)
        self.problems = W.label("", "danger", wrap=True)
        self.problems.set_no_show_all(True)
        v.pack_start(self.problems, False, False, 0)
        # Probe > Stock rotation in use: always shown while set (owner, 2026-12-16)
        rot = Gtk.Box(spacing=12)
        W.style(rot, "rot-banner")
        self.rot_text = W.label("", "small")
        self.rot_text.set_hexpand(True)
        rot.pack_start(self.rot_text, True, True, 0)
        self.rot_clear = W.button("Clear", self._ask_clear_rotation, "seg", help=(
            "Stop turning jobs by the measured stock rotation (asks first). Measure it again in "
            "Probe → Stock rotation."))
        rot.pack_end(self.rot_clear, False, False, 0)
        self.rot_banner = rot
        rot.show_all()
        rot.set_no_show_all(True)
        v.pack_start(rot, False, False, 0)
        row = Gtk.Box(spacing=16)
        self.delete_box = Gtk.CheckButton(label="Delete file after it runs")
        self.delete_box.set_active(self.run.delete_after_run)
        self.delete_box.connect("toggled", lambda b: self.run.set_delete_after_run(b.get_active()))
        row.pack_start(self.delete_box, False, False, 0)
        self.deeper_btn = W.button("Deeper final pass…", self._deeper, "seg", help=(
            "Makes a new file that cuts only the lowest pass of this one again, a little deeper: "
            "same tool, spindle, speeds, lead-in and retracts. Use it when a cutout didn't quite "
            "go through. You see it in the preview before you start it."))
        row.pack_end(self.deeper_btn, False, False, 0)
        # The stock's size and zero (ui/stock.py, owner 2026-12-26)
        self.stock_btn = W.button("Stock…", self._stock_card, "seg", help=(
            "The size of your piece of material and where the job's zero is on it. It's read from "
            "the file when your CAM software writes it; enter or change it here. The preview shows "
            "it, and gDeck warns when the job cuts too far below it."))
        row.pack_end(self.stock_btn, False, False, 0)
        # "Start from line…" removed for now (owner, 2026-11-24); _start_from stays for later.
        self.from_line_btn = W.button("Start from line…", self._start_from, "seg",
                                       help="Starts the job from a line you choose.")
        v.pack_start(row, False, False, 0)
        return W.section(v)

    def _preview(self):
        ov = Gtk.Overlay()
        self.view = Preview()
        ov.add(self.view)
        self.view.on_hole = self._hole_tapped
        self.view.on_move = self._slid
        # Two rows, views above and what to show below: one row is wider than the screen
        bars = W.vbox(8)
        bars.set_halign(Gtk.Align.END)
        bars.set_valign(Gtk.Align.START)
        bars.set_margin_top(10)
        bars.set_margin_end(10)
        bar, show = Gtk.Box(spacing=8), Gtk.Box(spacing=8)
        for row in (bar, show):
            row.set_halign(Gtk.Align.END)
            bars.pack_start(row, False, False, 0)
        self.view_btns = {}
        for name, text in (("top", "Top"), ("iso", "Isometric"), ("fit", "Fit")):
            b = W.button(text, lambda n=name: self.view.set_view(n), "seg", help=VIEW_HELP[name])
            self.view_btns[name] = b
            bar.pack_start(b, False, False, 0)
        # Spindle load history: the cuts already run take the colour of the load (grey to red)
        self.load_btn = W.button("Spindle load", self._toggle_load, "seg", help=(
            "Colours the part already cut by how hard the spindle worked there: green for 10 % "
            "load or less, through yellow to red for 90 % or more (grey: no reading). Tap again "
            "for the normal colours. The data stays until you load another file or start the next "
            "run."))
        show.pack_start(self.load_btn, False, False, 0)
        # Bit width: the cuts as wide as the bit (owner, 2026-12-26)
        self.width_btn = W.button("Bit width", self._toggle_width, "seg", help=(
            "Shows each cut as wide as the bit, so you see the material it removes. Deeper cuts "
            "are darker. Sizes come from Tools; if one isn't known, you're asked. V-bits and ball "
            "noses are drawn at their full diameter, so shallow cuts look wider than they are. "
            "Tap again for thin lines."))
        show.pack_start(self.width_btn, False, False, 0)
        self.stock_show_btn = W.button("Hide stock", self._toggle_stock, "seg", help=(
            "Shows or hides the stock (your piece of material) in the preview. Set its size with "
            "Stock…, above."))
        show.pack_start(self.stock_show_btn, False, False, 0)
        # Bed holes (ui/bedholes.py): show / hide them; tap one for its card
        self.holes_btn = W.button("Hide holes", self._toggle_holes, "seg", help=(
            "Shows or hides the bed holes from the hole file (Setup > Preferences > Bed holes). "
            "Tap a hole to mark a screw in it (the job is checked against marked screws) or to "
            "make a job that drills or bores it."))
        show.pack_start(self.holes_btn, False, False, 0)
        # Expand: the preview takes the file card's and Feed / Spindle's room (readability).
        self.expand_btn = W.button("Expand", self._toggle_expand, "seg", help=(
            "Makes the preview bigger by hiding the file card and the feed / spindle overrides. "
            "Tap again (Shrink) to bring them back."))
        bar.pack_start(self.expand_btn, False, False, 0)
        ov.add_overlay(bars)
        # Go to start (owner, 2026-12-14): bottom right of the preview, only before a job runs.
        self.goto_btn = W.button("Go to start", self._go_to_start, "seg", help=GOTO_HELP)
        self.goto_btn.set_no_show_all(True)
        self.move_btn = W.button("Move job", self._move_job, "seg", help=(
            "Slide the job and its stock over the bed holes on screen, to find a place where "
            "screws can hold the stock. Then use that place as the new X and Y zero. The machine "
            "doesn't move."))
        self.move_btn.set_no_show_all(True)
        self.place_btn = W.button("Place stock", self._place_stock, "seg", help=(
            "Helps you put the real stock where the preview shows it. The bit goes to three places "
            "at the stock's edges, one tap at a time, and you slide the stock against it. The "
            "machine moves; the spindle must be off."))
        self.place_btn.set_no_show_all(True)
        corner = Gtk.Box(spacing=8)
        corner.set_halign(Gtk.Align.END)
        corner.set_valign(Gtk.Align.END)
        corner.set_margin_bottom(10)
        corner.set_margin_end(10)
        corner.pack_start(self.move_btn, False, False, 0)
        corner.pack_start(self.place_btn, False, False, 0)
        corner.pack_start(self.goto_btn, False, False, 0)
        ov.add_overlay(corner)
        return ov

    def _progress(self):
        v = W.vbox(6)
        self.bar = Gtk.ProgressBar()
        v.pack_start(self.bar, False, False, 0)
        self.prog_text = W.label("", "small")
        # Shortened in the middle (operation name) rather than widening the window: on the Pi's
        # fonts "... · HOLD" asked for 1100 px and the whole screen zoomed (owner, 2026-12-03).
        self.prog_text.set_ellipsize(2)       # middle: keeps "Line …" and "HOLD"
        v.pack_start(self.prog_text, False, False, 0)
        return v

    def _live(self):
        g = Gtk.Grid(column_spacing=14, row_spacing=14)
        self.feed_lbl = W.label("", "small")
        self.spindle_lbl = W.label("", "small")
        self.feed_ov = W.label("100 %", "title", xalign=0.5)
        self.spin_ov = W.label("100 %", "title", xalign=0.5)
        for r, (name, lbl, ov, fn) in enumerate((("Feed", self.feed_lbl, self.feed_ov, self.run.feed),
                                                  ("Spindle", self.spindle_lbl, self.spin_ov,
                                                   self.run.spindle))):
            g.attach(W.label(name, "colhead"), 0, r, 1, 1)
            lbl.set_hexpand(True)
            g.attach(lbl, 1, r, 1, 1)
            g.attach(W.button("−", lambda f=fn: f(-1), "ovr",
                                help="Lowers the %s override by 10 %%." % name.lower()), 2, r, 1, 1)
            ov.set_size_request(150, -1)
            g.attach(ov, 3, r, 1, 1)
            g.attach(W.button("+", lambda f=fn: f(1), "ovr",
                                help="Raises the %s override by 10 %%." % name.lower()), 4, r, 1, 1)
        g.attach(W.button("Reset", lambda: self.run.feed(0), "cell", help=(
            "Sets the feed and spindle overrides back to 100 %.")), 5, 0, 1, 2)
        return W.section(g)

    def _controls(self):
        row = Gtk.Box(spacing=14, homogeneous=True)
        self.start_btn = W.button("▶  Start", self._start, "go", help=START_HELP[False])
        self.hold_btn = W.button("❚❚  Hold", self.run.hold, "hold", help=(
            "Pauses the job: the machine decelerates and stops on the path. Start resumes it."))
        self.abort_btn = W.button("■  Abort", self._abort, "abort", help=(
            "Stops the job now. It can't be resumed; start again from the beginning."))
        for b in (self.abort_btn, self.hold_btn, self.start_btn):    # positive on the right (owner, 2026-12-03)
            row.pack_start(b, True, True, 0)
        self.why = W.label("", "hint", xalign=0.5, wrap=True)   # out-of-travel reasons are long
        self.why.set_justify(Gtk.Justification.CENTER)
        v = W.vbox(6)
        v.pack_start(row, False, False, 0)
        v.pack_start(self.why, False, False, 0)
        v.set_margin_bottom(8)
        return v

    # ------------------------------------------------------------ actions

    def _toggle_expand(self):
        big = self.file_section.get_visible()
        self.file_section.set_visible(not big)
        self.live_section.set_visible(not big)
        self.expand_btn.set_label("Shrink" if big else "Expand")
        W.set_class(self.expand_btn, "selected", big)
        self.view._auto_fit = True
        self.view.fit()

    def _toggle_load(self):
        on = not self.view.show_load
        self.view.set_show_load(on)
        W.set_class(self.load_btn, "selected", on)

    def _toggle_width(self):
        on = not self.view.show_width
        self._show_bits()
        self.view.set_show_width(on)
        W.set_class(self.width_btn, "selected", on)
        if on:
            self._ask_bits(self.run.unknown_bits())

    def _show_bits(self):
        run = self.run
        self.view.set_bits(run.bit_widths(), ", ".join(run.bit_name(t) for t in run.unknown_bits()))

    def _ask_bits(self, tools):
        """Ask for the sizes not known, one after the other; skipped ones stay thin lines."""
        if not tools:
            return
        tool, rest = tools[0], tools[1:]

        def got(mm):
            self.run.set_preview_bit(tool, mm)
            self._show_bits()
            self._ask_bits(rest)
        name = self.run.bit_name(tool)
        self.popups.diameter("Bit width", "Diameter of %s? It's only used to draw this file. To keep "
                             "it, set it in Tools." % name, got,
                             imperial=self.panel.units() == "in", none_label="Skip")

    def _files(self):
        if self.on_files:
            self.on_files()

    def _report(self, msg):
        if msg:
            self.popups.message("Can't start", msg)

    def _start(self, from_line=1):
        if self.run.paused():
            self._report(self.run.resume())
            return
        ok, why = self.run.can_start()
        if not ok:
            self._report(why)
            return
        warn = self.run.start_warnings()
        if not warn and not self.run.store.get("start_prompt"):
            self._report(self.run.start(from_line))       # Setup > Preferences: no question
            return
        text = "\n\n".join(warn + ["Start %s%s? Check the bit is clear and the spindle is ready."
                                   % (self.run.file.name, "" if from_line == 1 else
                                      " from line %d" % from_line)])
        self.popups.confirm("Start job", text, lambda: self._report(self.run.start(from_line)),
                            yes="Start")

    def _go_to_start(self):
        run = self.run
        if run.going_to_start():
            run.stop_go_to_start()
            return
        ok, why = run.can_go_to_start()
        if not ok:
            self.popups.message("Go to start", why)
            return
        text = run.go_to_start_text()
        go = lambda: self._goto_report(run.go_to_start())      # noqa: E731
        if text:
            self.popups.confirm("Go to start", text, go, yes="Move")
        else:
            go()

    def _goto_report(self, msg):
        if msg:
            self.popups.message("Go to start", msg)

    def _start_from(self):
        if self.run.file is None:
            return
        n = len(self.run.file.lines)
        self.popups.number("Start from line", "Line 1 to %d. Earlier lines are skipped; units, "
                           "work offset and spindle are NOT replayed, so check them." % n,
                           lambda v: self._start(max(1, min(int(v), n))), integer=True,
                           negative=False)

    def _deeper(self):
        """Deeper final pass: pick mm or in, ask how much, show what it will make, write the file
        and load it."""
        run = self.run
        if not run.can_final_pass():
            return
        try:
            low = lowest_z(run.file.lines)
        except FinalPassError as e:
            self.popups.message("Deeper final pass", str(e))
            return
        if low is None:
            self.popups.message("Deeper final pass", "No cutting moves found in this file.")
            return
        units = [("Millimetres", "mm"), ("Inches", "in")]
        if run._units() == "in":
            units.reverse()                        # the units on screen come first
        self.popups.choose(
            "Deeper final pass",
            "Lowest cut in this file: Z %.3f mm (%.4f in). Cuts only the lowest pass again, "
            "deeper by the amount you enter. Enter it in:" % (low, low / MM_PER_IN),
            [(name, lambda u=u: self._deeper_ask(low, u)) for name, u in units])

    def _deeper_ask(self, low, u):
        run = self.run
        k = MM_PER_IN if u == "in" else 1.0
        d = 4 if u == "in" else 3

        def asked(v):
            mm = v * k
            plan, why = run.final_pass_plan(mm)
            if plan is None:
                self.popups.message("Can't make a deeper pass", why)
                return
            text = ("Repeats the lowest pass%s %.*f %s deeper: Z %.*f to %.*f %s.\n\nSame tool, "
                    "spindle, speeds, lead-in and retracts; the earlier passes are left out. "
                    "A new file is made next to this one and loaded; this file stays as it is."
                    % (" of " + plan.op if plan.op else "", d, v, u, d, plan.old_z / k, d,
                       plan.new_z / k, u))
            self.popups.confirm("Deeper final pass", "\n\n".join([text] + plan.warnings),
                                lambda: self._deeper_make(mm), yes="Make file")

        self.popups.number("Deeper final pass", "How much deeper (%s) should the extra pass go? "
                           "Lowest cut now: Z %.*f %s." % (u, d, low / k, u), asked,
                           negative=False, positive=True)

    def _deeper_make(self, mm):
        path, why = self.run.make_final_pass(mm)
        if why:
            self.popups.message("Can't make a deeper pass", why)

    # ------------------------------------------------------------ stock

    def _toggle_stock(self):
        st = self.run.store
        st.set("stock_show", not st.get("stock_show"))
        self.refresh()

    def _show_stock(self):
        run = self.run
        stock = run.stock()
        self.stock_btn.set_sensitive(run.file is not None and not run.running())
        self.stock_show_btn.set_visible(stock is not None and not run.place.active())
        on = run.store.get("stock_show") or run.place.active()
        self.stock_show_btn.set_label("Hide stock" if on else "Show stock")
        if stock is None or not on:
            self.view.set_stock(None)
        else:
            self.view.set_stock(stock.corners(run.file.rotation), stock.lo[2], stock.hi[2])

    def _stock_card(self):
        if self.run.file is not None and not self.run.running():
            self._stock_form(self.run.stock_form(), self.run.file.path)

    def _stock_form(self, form, path):
        """Stock card for the file at `path`: mm / in, the size, then where the zero is (nine points
        seen from above and top / bottom, or typed)."""
        run = self.run
        again = lambda: self._stock_form(form, path)       # noqa: E731
        v = W.vbox(12)

        def line(text, *widgets):
            r = Gtk.Box(spacing=16)
            r.pack_start(W.label(text, wrap=True), True, True, 0)
            for w in reversed(widgets):
                r.pack_end(w, False, False, 0)
            v.pack_start(r, False, False, 0)

        def pick(text, on, fn, help):
            b = W.button(text, lambda: (fn(), again()), "seg", help=help)
            W.set_class(b, "selected", on)
            return b

        def units(u):
            form.set_units(u)
            run.store.set("stock_units", u)

        def value(key):
            line(form.LABEL[key], W.button(form.text(key), lambda: self._stock_field(form, key, again),
                                           "setval", help="Change it."))
        line("Units", *[pick(u, form.units == u, lambda u=u: units(u), "Shows and types everything in %s."
                             % name) for u, name in (("mm", "millimetres"), ("in", "inches"))])
        for key in form.KEYS[:3]:
            value(key)
        v.pack_start(W.label("Where the job's X0 Y0 is, seen from above (front at the bottom):", wrap=True),
                     False, False, 0)
        grid = Gtk.Grid(row_spacing=8, column_spacing=8, column_homogeneous=True)
        grid.set_halign(Gtk.Align.CENTER)
        rows = ((1.0, "Back"), (0.5, "Middle"), (0.0, "Front"))
        for r, (fy, yname) in enumerate(rows):
            for c, (fx, xname) in enumerate(((0.0, "left"), (0.5, "center"), (1.0, "right"))):
                name = "%s %s" % (yname, xname) if (fx, fy) != (0.5, 0.5) else "Center"
                grid.attach(pick(name, form.spot[0] == fx and form.spot[1] == fy,
                                 lambda fx=fx, fy=fy: (form.pick(0, fx), form.pick(1, fy)),
                                 "The job's X0 Y0 is at this point of the stock."), c, r, 1, 1)
        v.pack_start(grid, False, False, 0)
        value("ox")
        value("oy")
        line("Z0 is on the stock's", *[pick(name, form.spot[2] == f, lambda f=f: form.pick(2, f),
                                            "The job's Z0 is at this height.")
                                       for name, f in (("Top", 1.0), ("Bottom", 0.0))])
        value("oz")
        own = run.file.file_stock if run.file else None
        if run.stock_source() == "entered":
            def forget():
                self.popups.close()
                if run.file is not None and run.file.path == path:
                    run.set_stock(None)
                self.refresh()
            line("The file says %s." % stock_text(own, form.units == "in") if own else
                 "Entered here; the file doesn't say.",
                 W.button("Use the file's" if own else "Remove", forget, "seg", help=(
                     "Forgets what was entered here.")))
        else:
            v.pack_start(W.label("Read from the file. A change here is kept for this file and used "
                                 "instead." if own else "The file doesn't say what stock it's for. What "
                                 "you enter is kept for this file.", "hint", wrap=True), False, False, 0)

        def use():
            why = form.problem()
            if why:
                self.popups.message("Stock", why, on_close=again)
                return
            if run.file is not None and run.file.path == path and form.stock() != run.stock():
                run.set_stock(form.stock())
            self.refresh()
        self.popups.card("Stock", v, use, yes="Use", no="Cancel",
                         yes_help="Shows this stock in the preview and checks the job against it.")

    def _stock_field(self, form, key, back):
        def got(val):
            why = form.set(key, val)
            if why:
                self.popups.message("Stock", why, on_close=back)
            else:
                back()
        self.popups.number("Stock", "%s (%s):" % (form.LABEL[key], form.units), got,
                           initial=form.number(key), negative=key in ("ox", "oy", "oz"), on_cancel=back)

    # ------------------------------------------------------------ bed holes

    def _toggle_holes(self):
        st = self.run.store
        st.set("bedholes_show", not st.get("bedholes_show"))
        self.refresh()

    # ------------------------------------------------------------ move job (movejob.py)

    def _move_job(self):
        mv, rot = self.run.move, self.run.rotation
        ok, why = mv.can_begin()
        if not ok:
            self.popups.message("Move job", why)
            return

        def begin():
            err = mv.begin()
            if err:
                self.popups.message("Move job", err)
            self.refresh()

        def clear():
            rot.clear()
            self.run._watch_rotation()        # the job as it will run: not turned
            begin()
        if rot.active():
            self.popups.confirm(
                "Clear stock rotation?", "A new X and Y zero clears the stock rotation (%s), so "
                "jobs run as in the file again. Cancel in Move job doesn't bring it back: you'd "
                "have to measure it again." % rot.fmt(rot.angle()), clear,
                yes="Clear and move", no="Keep it")
        else:
            begin()

    def _slid(self, x, y, done):
        mv = self.run.move
        if not mv.active():
            return                            # it ended while the finger was down
        mv.dragging = not done
        mv.set_moved(x, y)
        self.view.set_move(mv.moved())        # an axis held at a saved zero stays put
        if done:
            self.refresh()
        else:
            self.move_panel.refresh()

    def _hole_tapped(self, hole):
        if self.run.move.active():
            self.run.move.toggle_screw(hole)
            self.refresh()
        else:
            self._hole_card(hole)

    def _place_stock(self):
        self.place_panel.begin()

    def _show_guides(self):
        """Swap the screen's controls when Move job or Place stock begins or ends, and keep the
        preview on it."""
        mv, pl = self.run.move, self.run.place
        on = mv.active() or pl.active()
        if on and self._hidden is None:
            self._hidden = [w for w in (
                self.file_section, self.progress_box, self.live_section, self.controls,
                self.view_btns["top"], self.view_btns["iso"], self.expand_btn, self.load_btn)
                if w.get_visible()]
            for w in self._hidden:
                w.hide()
        elif not on and self._hidden is not None:
            for w in self._hidden:
                w.show()
            self._hidden = None
        self.move_panel.set_visible(mv.active())
        self.place_panel.set_visible(pl.active())
        self.view.set_usable(mv.usable()[0])
        self.view.set_move(mv.moved() if mv.active() else None)
        self.view.set_stops([(s.x - pl.offset[0], s.y - pl.offset[1], i == pl.i, s.edge)
                             for i, s in enumerate(pl.stops)] if pl.active() else None, pl.bit_d)
        self.move_panel.refresh()
        self.place_panel.refresh()
        for title, guide in (("Move job", mv), ("Place stock", pl)):
            if guide.notice and self.popups.current is None:
                self.popups.message(title, guide.notice)
                guide.notice = ""

    def _hole_card(self, hole):
        bh = self.run.bedholes
        screwed = bh.has_screw(hole)
        imperial = self.panel.units() == "in"
        k, u, d = (MM_PER_IN, "in", 3) if imperial else (1.0, "mm", 2)
        text = "Machine X%.*f Y%.*f %s · hole ⌀%.*f %s%s%s" % (
            d, hole.x / k, d, hole.y / k, u, d, hole.hole_d / k, u,
            (" (%s)" % hole.thread) if hole.thread else "",
            (" · head ⌀%.*f × %.*f %s" % (d, hole.head_d / k, d, hole.head_h / k, u))
            if hole.head_d else "")
        opts = [("Remove screw" if screwed else "Screw in",
                 lambda: (bh.set_screw(hole, not screwed), self.refresh()),
                 "Unmarks this hole." if screwed else
                 "Marks a screw in this hole: the job is checked so the bit keeps clear of its head.")]
        if not self.run.running():
            opts.append(("Drill / bore…", lambda: self._hole_bit(hole),
                         "Makes a small job that drills or bores this hole from the current work "
                         "zero (Z0 = top of the material) and loads it."))
        if bh.screwed_ids():
            opts.append(("Remove all screws", lambda: self.popups.confirm(
                "Remove all screws", "Unmark every screw (%d)?" % len(bh.screwed_ids()),
                lambda: (bh.clear_screws(), self.refresh()), yes="Remove all"),
                "Unmarks every hole."))
        self.popups.choose("Bed hole", text, opts)

    def _hole_bit(self, hole):
        form = self.run.bedholes.job_form(hole, self.run.tooling.current_diameter(),
                                          self.panel.units() == "in")
        self._hole_form(form)

    def _hole_form(self, form):
        """Drill / bore card: mm / in switch on top, then every value (tap to change it in that
        unit), what it will do, Make job."""
        hole = form.hole
        v = W.vbox(10)
        v.pack_start(W.label("Hole at machine X%g Y%g, from the current work zero (Z0 = top of "
                             "the material)." % (hole.x, hole.y), wrap=True), False, False, 0)
        units = Gtk.Box(spacing=0, homogeneous=True)
        for text, u in (("mm", "mm"), ("in", "in")):
            b = W.button(text, lambda u=u: (form.set_units(u), self._hole_form(form)), "seg",
                         help="Shows and types every size, feed and height in %s." %
                         ("millimetres" if u == "mm" else "inches"))
            W.set_class(b, "selected", form.units == u)
            units.pack_start(b, True, True, 0)
        row = Gtk.Box(spacing=16)
        row.pack_start(W.label("Units"), True, True, 0)
        row.pack_end(units, False, False, 0)
        v.pack_start(row, False, False, 0)
        for key, label, kind, param in form.FIELDS:
            r = Gtk.Box(spacing=16)
            r.pack_start(W.label(label + ("" if param is None else "  ·  saved"), wrap=True),
                         True, True, 0)
            r.pack_end(W.button(form.text(key), lambda k=key: self._hole_field(form, k), "setval",
                                help="Change %s." % label.lower()), False, False, 0)
            v.pack_start(r, False, False, 0)
        v.pack_start(W.label("\"saved\": also kept in Setup > Parameters > Bed holes for the next "
                             "hole.", "hint", wrap=True), False, False, 0)
        why = form.problem()
        v.pack_start(W.label(form.summary(), "danger" if why else "hint", wrap=True),
                     False, False, 0)
        kind = form.kind()

        def make():
            if form.problem():
                self.popups.message("Drill / bore", form.problem(),
                                    on_close=lambda: self._hole_form(form))
                return
            _path, _kind, err = self.run.hole_job(hole, form.mm("hole_d"), form.mm("depth"),
                                                  form.mm("bit_d"))
            if err:
                self.popups.message("Can't make the job", err)
            self.refresh()
        self.popups.card("Drill" if kind == "drill" else "Bore" if kind == "bore" else "Drill / bore",
                         v, make, yes="Make job", no="Cancel",
                         yes_help="Writes the job to the job folder and loads it here: check the "
                                  "preview, then Start.")

    def _hole_field(self, form, key):
        back = lambda: self._hole_form(form)            # noqa: E731

        def got(val):
            why = form.set(key, val)
            if why:
                self.popups.message(form.LABEL[key], why, on_close=back)
            else:
                back()
        self.popups.number(form.LABEL[key], "%s (%s):" % (form.LABEL[key], form.unit(key)), got,
                           initial=form.number(key), integer=form.KIND[key] == "rpm",
                           negative=False, on_cancel=back)

    def _abort(self):
        if not self.run.running():
            return
        self.popups.confirm("Abort", "Stop the job now? It can't be resumed.", self.run.abort,
                            yes="Abort")

    def _press(self, ident):
        if ident == "abort":
            self.popups.confirm("Abort", "Stop the job now?", self.run.abort, yes="Abort")
            return
        tl = self.run.tooling
        if tl.asks_unknown_diameter(ident):
            self.popups.diameter("New tool's diameter", "Diameter of the bit you put in. You can skip "
                                 "this.", lambda mm, unit: (self.run.press(ident, mm, unit),
                                                            self.refresh()),
                                 imperial=self.panel.units() == "in", allow_none=True,
                                 with_unit=True, none_label="Skip")
            return
        self.run.press(ident)
        self.refresh()

    def _file_changed(self):
        f = self.run.file
        self.view.set_toolpath(f.toolpath if f else None)
        self._file_key = None

    # ------------------------------------------------------------ refresh

    def _envelope(self):
        return self.run.envelope()

    def _show_problems(self, f):
        """Red text in the file card: lines the controller can't run, and (checked on every
        refresh, so it follows the work zero and tool offset) moves outside the machine's travel."""
        parts = []
        if f and f.errors:
            first = "\n".join(str(e) for e in f.errors[:4])
            more = "" if len(f.errors) <= 4 else "\n… and %d more" % (len(f.errors) - 4)
            parts.append("Can't run this file:\n" + first + more)
        travel = None if self.run.running() else self.run.travel_problem()
        if travel:
            parts.append(travel)
        screws = None if self.run.running() else self.run.screw_problem()
        if screws:
            parts.append(screws)
        deep = None if self.run.running() else self.run.overcut_problem()
        if deep:
            parts.append(deep)
        text = "\n\n".join(parts)
        if text != self.problems.get_text() or bool(text) != self.problems.get_visible():
            self.problems.set_text(text)
            self.problems.set_visible(bool(text))

    def _show_holes(self, m):
        bh = self.run.bedholes
        hm = bh.map()
        off = getattr(m, "work_offset", None) if m is not None else None
        self.holes_btn.set_visible(hm is not None)
        self.holes_btn.set_label("Hide holes" if bh.show() else "Show holes")
        if hm is None or off is None or not bh.show():
            self.view.set_holes([])
            return
        screwed = set(bh.screwed_ids())
        hit = set() if self.run.running() else {c.hole.id for c in self.run.screw_clashes()[0]}
        self.view.set_holes([(h, h.x - off[0], h.y - off[1], h.id in screwed, h.id in hit)
                             for h in hm.holes], bh.base_z())

    def _ask_clear_rotation(self):
        rot = self.run.rotation
        self.popups.confirm(
            "Clear stock rotation?",
            "Jobs will run as in the file again, not turned by %s. To get it back you'll have "
            "to measure it again." % rot.fmt(rot.angle()),
            lambda: (rot.clear(), self.refresh()), yes="Clear rotation", no="Keep it")

    def refresh(self):
        v = self.panel.view()
        self.topbar.refresh(v, self.tool_text())
        run, f = self.run, self.run.file
        rot = run.rotation
        self.rot_banner.set_visible(rot.active())
        if rot.active():
            self.rot_text.set_text(rot.banner_text())
            self.rot_clear.set_sensitive(not run.running())
        key = (f.path if f else None, id(f), run.stock(), run.stock_source())
        if key != self._file_key:
            self._file_key = key
            self.name.set_text(f.name if f else "No file loaded")
            self.info.set_text(" · ".join(run.info()) if f else
                               "Load a file from Files (or upload one from a laptop).")
            if self.view.tp is not (f.toolpath if f else None):
                self.view.set_toolpath(f.toolpath if f else None)
        self._show_problems(f)
        m_now = run.machine
        line, total, frac, elapsed, left = run.progress()
        self.bar.set_fraction(frac)
        parts = []
        if total:
            parts.append("Line %d / %d" % (line, total))
            parts.append("%d %%" % round(frac * 100))
            op = m0_message(run.operation() or "")      # "(MSG, text)" comments read as text
            if op:
                parts.append(op)
        if elapsed and run.last_result == "complete":
            parts.append("finished in %s" % fmt_duration(elapsed))   # stays until the next start
        elif elapsed:
            parts.append("%s elapsed" % fmt_duration(elapsed))
        if left is not None:
            parts.append("about %s left" % fmt_duration(left))
        if run.paused():
            parts.append("PAUSED (M0)" if getattr(m_now, "m0_pause", None) else "HOLD")
        self.prog_text.set_text(" · ".join(parts) or " ")
        m = run.machine
        tool_pos = None
        if m is not None and m.work_offset is not None and f is not None:
            tlo = getattr(m, "tool_offset", None) or 0.0   # work Z also subtracts the tool offset
            tool_pos = tuple(m.status["mpos"][i] - m.work_offset[i] - (tlo if i == 2 else 0.0)
                             for i in range(3))
        self._show_bits()
        self.view.set_load(run.load_by_line, run.load_version)
        self.load_btn.set_sensitive(bool(run.load_by_line) or self.view.show_load)
        self.view.set_progress(line if (run.running() or run.last_result) else 0, tool_pos,
                               live=run.running())   # at most one redraw a second while running
        self.view.set_envelope(*self._envelope())
        self._show_stock()
        self._show_holes(m)
        self._show_guides()
        imperial = v.units == "in"
        if m is not None:
            k = MM_PER_IN if imperial else 1.0
            rpm = m.spindle.get("rpm") or 0
            on = m.status.get("spindle_on") or rpm
            load = m.spindle.get("load")
            text = ("%d rpm" % rpm) if on else "off"
            if on and load is not None:
                text += " · load %d %%" % round(load)       # spindle load, as a number
            self.spindle_lbl.set_text(text)
            W.set_class(self.spindle_lbl, "danger", bool(on and load is not None and load >= 90))
            self.feed_ov.set_text("%d %%" % m.overrides[0])
            self.spin_ov.set_text("%d %%" % m.overrides[1])
        running, paused = run.running(), run.paused()
        ok, why = run.can_start()
        self.start_btn.set_label("▶  Resume" if paused else "▶  Start")
        W.set_help(self.start_btn, START_HELP[paused])
        self.start_btn.set_sensitive(paused or ok)
        self.hold_btn.set_sensitive(running and not paused)
        self.abort_btn.set_sensitive(running)
        self.from_line_btn.set_sensitive(ok)
        going = run.going_to_start()
        moving = run.move.active() or run.place.active()
        self.place_btn.set_visible(f is not None and not running and not moving)
        self.place_btn.set_sensitive(not going)
        self.move_btn.set_visible(f is not None and not running and not moving)
        self.move_btn.set_sensitive(run.move.can_begin()[0])
        self.goto_btn.set_visible(f is not None and not running and not moving)
        self.goto_btn.set_label("■  Stop" if going else run.path_label())
        self.goto_btn.set_sensitive(going or run.can_go_to_start()[0])
        self.deeper_btn.set_visible(run.final_pass_enabled())
        self.deeper_btn.set_sensitive(run.can_final_pass())
        self.delete_box.set_sensitive(not running)
        if not ok and why == run.travel_problem():
            why = "Can't start: the job leaves the machine's travel (see above)."
        self.why.set_text("" if ok or running else why)
        self.cover.show_prompt(run.current_prompt())
