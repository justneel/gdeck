"""Tool setter setup screen (Setup > Tools > Set up tool setter…): GTK layout only; the steps,
checks and saving are SetterSetup (ui/tools/setter_setup.py).

Top: step and what to do, then the live machine position and what's been captured. Middle: the
shared jog pad. Bottom: Cancel / Back / Next (Done on the last step).
"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from .. import widgets as W  # noqa: E402
from ..jogpad import JogPad  # noqa: E402
from ..topbar import TopBar  # noqa: E402

STEP_TITLE = {"intro": "Tool setter setup", "xy": "Step 1 of 3: over the tool setter",
              "z": "Step 2 of 3: start height", "center": "Step 3 of 3: center the bit",
              "done": "Done"}


class SetterSetupScreen(Gtk.Box):
    def __init__(self, wizard, panel, popups, on_close, tool_text=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        W.style(self, "screen")
        self.wiz, self.panel, self.popups, self.on_close = wizard, panel, popups, on_close
        self.tool_text = tool_text or (lambda: "")
        self.topbar = TopBar("Tool setter setup")
        self.pack_start(self.topbar, False, False, 0)

        body = W.margins(W.vbox(14))
        body.set_margin_bottom(12)
        self.pack_start(body, True, True, 0)

        head = W.vbox(10)
        self.title = W.label("", "title")
        head.pack_start(self.title, False, False, 0)
        self.text = W.label("", wrap=True)
        head.pack_start(self.text, False, False, 0)
        self.grid = Gtk.Grid(row_spacing=6, column_spacing=30)
        head.pack_start(self.grid, False, False, 0)
        self.note = W.label("", "hint", wrap=True)
        self.note.set_no_show_all(True)
        head.pack_start(self.note, False, False, 0)
        body.pack_start(W.section(head), False, False, 0)

        self.jogpad = JogPad(panel, popups, compact=True, title="Jog")
        body.pack_start(self.jogpad, True, True, 0)

        row = Gtk.Box(spacing=14, homogeneous=True)
        self.cancel_btn = W.button("Cancel", self._cancel, "abort", help=(
            "Stops any jog and leaves without changing the tool setter position."))
        self.back_btn = W.button("Back", self._back, "big", help="Goes back one step.")
        self.next_btn = W.button("Next", self._next, "go", help=(
            "Goes on to the next step. Steps 2 and 3 take the machine position as it is now."))
        for b in (self.cancel_btn, self.back_btn, self.next_btn):
            row.pack_start(b, True, True, 0)
        body.pack_start(row, False, False, 0)
        self._rows_key = None

    # ------------------------------------------------------------ actions

    def _cancel(self):
        self.jogpad.stop()
        self.wiz.cancel()
        self.on_close()

    def _back(self):
        self.wiz.back()
        self.refresh()

    def _next(self):
        why = self.wiz.next()
        if why:
            self.popups.message("Tool setter setup", why)
        if not self.wiz.active:
            self.on_close()
            return
        self.refresh()

    # ------------------------------------------------------------ refresh

    def refresh(self):
        v = self.panel.view()
        self.topbar.refresh(v, self.tool_text())
        w = self.wiz
        step = w.step
        self.title.set_text(STEP_TITLE.get(step, ""))
        self.text.set_text(w.text())
        rows = w.rows()
        if rows != self._rows_key:
            self._rows_key = rows
            for c in self.grid.get_children():
                self.grid.remove(c)
            for i, (k, val) in enumerate(rows):
                self.grid.attach(W.label(k, "small"), 0, i, 1, 1)
                self.grid.attach(W.label(val, "small"), 1, i, 1, 1)
            self.grid.show_all()
        note = w.done_note()
        self.note.set_text(note)
        self.note.set_visible(bool(note))
        jogging = step in ("xy", "z", "center")
        self.jogpad.set_visible(jogging)
        if jogging:
            self.jogpad.refresh(v)
        self.back_btn.set_sensitive(step in ("z", "center"))
        self.back_btn.set_visible(step != "done")
        self.cancel_btn.set_visible(step != "done")
        self.next_btn.get_child().set_text("Done" if step == "done" else
                                           "Save" if step == "center" else "Next")
