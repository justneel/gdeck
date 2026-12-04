"""Full-screen step card: what the machine needs from the user right now (tool change, turn the
spindle on, program complete, an error). Dims everything behind it and takes all touches, so it
can't be missed (forum complaint: a small mid-screen confirm blends into the jog screen).

show(prompt) with a ui.run.logic.Prompt (title, text, buttons [(id, label, style)], steps
[(text, 'done'|'now'|'todo')]); None hides it. Rebuilds only when the prompt changes.
"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from . import widgets as W  # noqa: E402
from .toolanim import ToolChangeAnim  # noqa: E402

CSS_CLASS = "popup-shade"

# Long-press text of a card's buttons, by (card kind, button id); the card knows what it asked.
HELP = {
    ("toolchange", "tc_ok"): "Tap when you've done what the card says. The machine carries on "
                             "with the next step of the tool change.",
    ("toolchange", "abort"): "Stops the tool change now.",
    ("spindle", "spindle_done"): "Tell the machine you've switched the spindle as asked, so the "
                                 "job carries on.",
    ("load", "load_resume"): "Starts the spindle, lowers the bit back into the cut and carries "
                             "on with the job.",
    ("load", "abort"): "Stops the job now. It can't be resumed.",
    ("reload", "reload_yes"): "Loads the new version of the file. The job starts from the top.",
    ("reload", "reload_no"): "Keeps the version you already loaded.",
    ("m0", "m0_resume"): "Carries on with the job from where the M0 paused it.",
    ("m0", "abort"): "Stops the job now. It can't be resumed.",
    ("error", "ok"): "Closes this message.",
    ("complete", "ok"): "Closes this message.",
}


def _help(p, ident, style):
    if (p.kind, ident) in HELP:
        return HELP[(p.kind, ident)]
    if p.kind == "toolchange" and ident.startswith("tc_tool:"):
        return ("Tell the machine this is the bit you put in. Its length is then measured and "
                "the job carries on." if ident != "tc_tool:0" else
                "The bit you put in isn't one of your tools: it's recorded as an unknown tool.")
    if style == "abort":
        return "Stops what is running now."
    return None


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
        if p.kind == "toolchange":
            self.box.pack_start(ToolChangeAnim(), False, False, 0)     # at the top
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
        # One row; with several choices (a tool change's tools) a single vertical list, in the
        # order given (the Tools list's), and Stop / Abort on its own row below, away from them.
        main = [b for b in p.buttons if b[2] != "abort"]
        stops = [b for b in p.buttons if b[2] == "abort"]
        # Positive on the right (owner, 2026-11-24): in a row, Stop / Abort / Cancel come first.
        rows = [stops + main] if len(main) <= 1 else [[b] for b in main] + [stops]
        lst = self.box
        if len(main) > 6:                 # a long tool list scrolls instead of running off screen
            sw = Gtk.ScrolledWindow()
            sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sw.set_min_content_height(6 * 172)
            lst = W.vbox(22)
            sw.add(lst)
            W.drag_scroll(sw)
            self.box.pack_start(sw, False, False, 0)
        for buttons in rows:
            if lst is not self.box and buttons is rows[-1]:
                lst = self.box
            row = Gtk.Box(spacing=18, homogeneous=True)
            for ident, label, style in buttons:
                b = W.button(label, lambda i=ident: self.on_press(i), "big", style,
                             help=_help(p, ident, style))
                b.get_child().set_line_wrap(True)
                b.get_child().set_justify(Gtk.Justification.CENTER)
                b.get_child().set_max_width_chars(60 if len(main) > 1 else 18)
                row.pack_start(b, True, True, 0)
            lst.pack_start(row, False, False, 0)
        self.box.show_all()
        self.set_no_show_all(False)
        self.show_all()
