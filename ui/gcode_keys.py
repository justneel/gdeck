"""The G-code keys (GTK): the MDI popup, Setup's job G-code and macros type with the same keys.
LinesEditor is the several-lines popup (job G-code, macros).

Either the G-code keypad (letters + number pad, ui/gcode_edit LETTERS / DIGITS) or the full
on-screen keyboard in caps lock, whichever "mdi_keyboard" says. Logic is in ui/gcode_edit.py.
"""
import os

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from . import widgets as W  # noqa: E402
from .gcode_edit import DIGITS, KEYBOARDS, LETTERS, MAX_LEN  # noqa: E402


class _CapsKeyboard(W.Keyboard):
    """The full keyboard; ⌫ on an empty line goes to on_key('back') (removes the line)."""

    def __init__(self, text, on_text, on_key):
        self._on_key = on_key
        super().__init__(text, max_len=MAX_LEN, display=False, caps=True, on_change=on_text)

    def press(self, k):
        if k == "back" and not self.model.text:
            self._on_key("back")
            return
        super().press(k)


class GcodeKeys(Gtk.Box):
    """kind: 'gcode' | 'full'. on_key(k): a keypad key ('space', 'back', 'clear', 'enter' or a
    character). on_text(text): the full keyboard's whole line after a key. axes: the machine's
    axes ('A' is greyed out without one). enter: show an Enter key (several lines)."""

    def __init__(self, kind, text, on_key, on_text, axes="XYZ", enter=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.kb = None
        edit = Gtk.Box(spacing=8, homogeneous=True)
        if kind == "full":
            self.kb = _CapsKeyboard(text, on_text, on_key)
            self.pack_start(self.kb, False, False, 0)
            extra = (("Clear", "clear"),)
        else:
            keys = Gtk.Box(spacing=24)
            for rows in (LETTERS, DIGITS):
                g = Gtk.Grid(row_spacing=8, column_spacing=8, column_homogeneous=True)
                for r, row in enumerate(rows):
                    for c, k in enumerate(row):
                        b = W.button(k, lambda k=k: on_key(k), "key",
                                     help=("Adds this letter (an axis or G-code word) to the line."
                                           if k.isalpha() else "Types this character in the line."))
                        if k == "A" and "A" not in axes:
                            b.set_sensitive(False)
                        g.attach(b, c, r, 1, 1)
                keys.pack_start(g, True, True, 0)
            self.pack_start(keys, False, False, 0)
            extra = (("Space", "space"), ("⌫", "back"), ("Clear", "clear"))
        if enter:
            extra += (("Enter ↵", "enter"),)
        for text_, k in extra:
            edit.pack_start(W.button(text_, lambda k=k: on_key(k), "key",
                                     help=EDIT_HELP[k]), True, True, 0)
        self.pack_start(edit, False, False, 0)

    def show_text(self, text):
        """Keep the full keyboard's copy in step (cleared after Send, another line chosen...)."""
        if self.kb is not None and self.kb.model.text != text:
            self.kb.model.text = text


EDIT_HELP = {"clear": "Clears the line.", "space": "Types a space.", "back": "Deletes the last character.",
             "enter": "Finishes this line and starts a new one."}
KIND_HELP = {"gcode": "Shows keys for G-code words and digits.",
             "full": "Shows the full keyboard."}

def keyboard_buttons(current, on_kind):
    """The 'G-code keys' / 'Full keyboard' toggle for a popup header."""
    out = []
    for kind, text in KEYBOARDS:
        b = W.button(text, lambda kind=kind: on_kind(kind), "seg", help=KIND_HELP[kind])
        W.set_class(b, "selected", current == kind)
        out.append(b)
    return out


class LinesEditor:
    """Popup: edit G-code lines with the MDI keys (Enter = new line, tap a line to change it,
    ✕ removes it), or load a G-code file and choose "This time" (copy the lines in) or "Always use
    file" (keep referring to it). Used by Setup's job G-code and the Machine screen's macros.

    on_save(lines) -> None or what's wrong (shown; the editor stays open).
    on_link(path)  -> None or what's wrong: "Always use file" chosen.
    linked: the file it refers to now; Save with its lines unchanged keeps the link (no on_save).
    on_close(): after Save / link / Cancel. pick_file(title, on_path): the job-file chooser."""

    def __init__(self, popups, store, title, lines, on_save, on_link=None, linked=None,
                 on_close=None, pick_file=None, axes="XYZ"):
        from .gcode_edit import LinesModel
        self.popups, self.store, self.title = popups, store, title
        self.on_save, self.on_link, self.on_close = on_save, on_link, on_close
        self.pick_file, self.axes = pick_file, axes
        self.model = LinesModel(lines)
        self.linked = linked
        self.linked_lines = self.model.result() if linked else None
        self.shade = None
        self._shape = None
        self._rows = []
        self._build()

    # ------------------------------------------------------------ layout

    def _build(self):
        from .gcode_edit import keyboard
        v = W.vbox(14)
        head = Gtk.Box(spacing=12)
        head.pack_start(W.label(self.title, "title"), True, True, 0)
        for b in keyboard_buttons(keyboard(self.store), self._keyboard):
            head.pack_start(b, False, False, 0)
        v.pack_start(head, False, False, 0)

        self._lines = W.vbox(6)
        self._sw = W.drag_scroll(Gtk.ScrolledWindow())
        self._sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._sw.set_size_request(-1, 420)
        self._sw.add(self._lines)
        v.pack_start(self._sw, False, False, 0)
        self._status = W.label("", "hint", wrap=True)
        v.pack_start(self._status, False, False, 0)

        self.keys = GcodeKeys(keyboard(self.store), self.model.text, self._key, self._typed,
                              axes=self.axes, enter=True)
        v.pack_start(self.keys, False, False, 0)
        row = Gtk.Box(spacing=18, homogeneous=True)
        if self.pick_file:
            row.pack_start(W.button("Load file", self._load, "big",
                                     help="Picks a G-code file to use as these lines."), True, True, 0)
        row.pack_start(W.button("Cancel", self._cancel, "big",
                                 help="Closes this without saving your changes."), True, True, 0)
        row.pack_start(W.button("Save", self._save, "big", "value",
                                 help="Saves these lines and closes this."), True, True, 0)
        v.pack_start(row, False, False, 0)
        v.pack_start(W.label("Enter starts a new line; tap a line to change it, ✕ removes it.",
                             "small", wrap=True), False, False, 0)
        self.shade = self.popups._show(v).get_parent()
        self._shape = None
        self.refresh()

    def live(self):
        """Still the popup on screen (not closed or replaced)."""
        return self.shade is not None and self.popups.current is self.shade

    def _label(self, i):
        t = self.model.lines[i]
        return (t + "_") if i == self.model.cur else (t or " ")

    def refresh(self):
        if not self.live():
            return
        m = self.model
        shape = (len(m.lines), m.cur)
        if shape != self._shape:                  # rebuild the rows (after this click is done)
            self._shape = shape
            from gi.repository import GLib
            GLib.idle_add(self._build_rows)
        else:
            for i, (b, _x) in enumerate(self._rows):
                b.set_label(self._label(i))
                b.get_child().set_xalign(0.0)     # (set_label makes a new, centred label)
        self.keys.show_text(m.text)
        if m.error:
            msg = m.error
        elif self.linked and m.result() == self.linked_lines:
            msg = ("Uses %s (changes to the file are used). Change a line to save your own "
                   "copy instead." % os.path.basename(self.linked))
        else:
            msg = ""
        self._status.set_text(msg)
        W.set_class(self._status, "danger", bool(m.error))

    def _build_rows(self):
        if not self.live():
            return False
        m, box = self.model, self._lines
        for c in box.get_children():
            box.remove(c)
            c.destroy()
        self._rows = []
        for i in range(len(m.lines)):
            r = Gtk.Box(spacing=8)
            b = W.button(self._label(i), lambda i=i: self._select(i), "cell",
                         help="Edit this line with the keys below.")
            b.get_child().set_xalign(0.0)
            W.set_class(b, "selected", i == m.cur)
            x = W.button("✕", lambda i=i: self._delete(i), "cell",
                         help="Removes this line.")
            r.pack_start(b, True, True, 0)
            r.pack_start(x, False, False, 0)
            box.pack_start(r, False, False, 0)
            self._rows.append((b, x))
        box.show_all()
        from gi.repository import GLib
        GLib.idle_add(self._scroll)
        return False

    def _scroll(self):
        """Keep the current line in view."""
        if not self.live() or self.model.cur >= len(self._rows):
            return False
        a = self._rows[self.model.cur][0].get_parent().get_allocation()
        adj = self._sw.get_vadjustment()
        page = adj.get_page_size()
        if a.y < adj.get_value():
            adj.set_value(a.y)
        elif a.y + a.height > adj.get_value() + page:
            adj.set_value(a.y + a.height - page)
        return False

    # ------------------------------------------------------------ actions

    def _key(self, k):
        self.model.press(k)
        self.refresh()

    def _typed(self, text):
        self.model.set_text(text)
        self.refresh()

    def _select(self, i):
        self.model.select(i)
        self.refresh()

    def _delete(self, i):
        self.model.delete(i)
        self.refresh()

    def _keyboard(self, kind):
        from .gcode_edit import set_keyboard
        set_keyboard(self.store, kind)            # shared with MDI
        self._build()

    def _done(self):
        self.shade = None
        self.popups.close()
        if self.on_close:
            self.on_close()

    def _cancel(self):
        self._done()

    def _save(self):
        m = self.model
        if self.linked and m.result() == self.linked_lines:
            self._done()                          # unchanged: keeps using the file
            return
        why = self.on_save(m.result())
        if why:
            m.error = why
            self.refresh()
            return
        self._done()

    def _load(self):
        """Pick a G-code file, then: copy its lines in once, or always use the file."""
        self.pick_file("G-code for: " + self.title, self._ask)

    def _ask(self, path):
        from .gcode_edit import read_gcode_file
        lines, err = read_gcode_file(path)
        if err:
            self.popups.message(self.title, err, on_close=self._build)
            return

        def once():
            self.model.replace(lines)             # (drops the link; Save checks the lines)
            self.linked = self.linked_lines = None
            self._build()

        def always():
            why = self.on_link(path)
            if why:
                self.popups.message(self.title, why, on_close=self._build)
                return
            self._done()

        v = W.vbox(24)
        v.pack_start(W.label("Use " + os.path.basename(path), "title"), False, False, 0)
        n = len(lines)
        text = ("%d line%s. Load them this one time (you can edit them; later changes to the file "
                "aren't used)" % (n, "" if n == 1 else "s"))
        if self.on_link:
            text += (", or always use the file (it's read again every time, so changes to it are "
                     "picked up)?")
            buttons = (("Cancel", self._build, (), "Goes back without loading the file."),
                       ("This time", once, (), "Copies the file's lines in once; later changes "
                                               "to the file aren't used."),
                       ("Always use file", always, ("value",), "Reads the file again every "
                                                               "time, so changes to it are "
                                                               "picked up."))
        else:
            text += "?"
            buttons = (("Cancel", self._build, (), "Goes back without loading the file."),
                       ("Load", once, ("value",), "Copies the file's lines in."))
        v.pack_start(W.label(text, wrap=True), False, False, 0)
        v.pack_start(self.popups._buttons(*buttons), False, False, 0)
        self.popups._show(v)
