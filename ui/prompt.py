"""Full-screen step card: what the machine needs from the user right now (tool change, turn the
spindle on, program complete, an error). Dims everything behind it and takes all touches, so it
can't be missed (forum complaint: RTS-X's blue mid-screen confirm blends into the jog screen).

show(prompt) with a ui.run.logic.Prompt (title, text, buttons [(id, label, style)], steps
[(text, 'done'|'now'|'todo')]); None hides it. Rebuilds only when the prompt changes.
"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from . import widgets as W  # noqa: E402

CSS_CLASS = "popup-shade"


class PromptCover(Gtk.EventBox):
    def __init__(self, on_press):
        super().__init__()
        W.style(self, CSS_CLASS)
        self.on_press = on_press
        self._key = None
        self.box = W.style(W.vbox(22), "popup")
        self.box.set_halign(Gtk.Align.CENTER)
        self.box.set_valign(Gtk.Align.CENTER)
        self.box.set_size_request(960, -1)
        self.add(self.box)
        self.set_no_show_all(True)

    def show_prompt(self, p):
        if p is None:
            self._key = None
            self.hide()
            return
        key = (p.kind, p.title, p.text, tuple(p.buttons), tuple(p.steps))
        if key == self._key:
            return
        self._key = key
        for c in self.box.get_children():
            self.box.remove(c)
        self.box.pack_start(W.label(p.title, "title"), False, False, 0)
        if p.steps:
            steps = W.vbox(6)
            for text, st in p.steps:
                mark = {"done": "✓", "now": "▶", "todo": "○"}[st]
                lbl = W.label("%s  %s" % (mark, text), {"done": "step-done", "now": "step-now",
                                                        "todo": "step-todo"}[st])
                steps.pack_start(lbl, False, False, 0)
            self.box.pack_start(steps, False, False, 0)
        text = W.label(p.text, wrap=True)
        text.set_max_width_chars(46)
        self.box.pack_start(text, False, False, 0)
        # One row; with several choices (a tool change's diameters) they wrap 3 per row and
        # Stop / Abort gets its own row, away from them.
        main = [b for b in p.buttons if b[2] != "abort"]
        # long labels (a tool list: "1/4 downcut · ⌀6.35 mm") two per row, else three
        per = 2 if any(len(b[1]) > 14 for b in main) else 3
        # Positive on the right (owner, 2026-11-24): in a row, Stop / Abort / Cancel come first.
        stops = [b for b in p.buttons if b[2] == "abort"]
        rows = [stops + main] if len(main) <= 1 else \
            [main[i:i + per] for i in range(0, len(main), per)] + \
            [[b for b in p.buttons if b[2] == "abort"]]
        for buttons in rows:
            row = Gtk.Box(spacing=18, homogeneous=True)
            for ident, label, style in buttons:
                b = W.button(label, lambda i=ident: self.on_press(i), "big", style)
                b.get_child().set_line_wrap(True)
                b.get_child().set_justify(Gtk.Justification.CENTER)
                b.get_child().set_max_width_chars(18)
                row.pack_start(b,
                               True, True, 0)
            self.box.pack_start(row, False, False, 0)
        self.box.show_all()
        self.set_no_show_all(False)
        self.show_all()
