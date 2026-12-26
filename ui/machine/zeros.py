"""The Saved zeros popups of the Machine screen: GTK layout only; behaviour is in
ui/saved_zeros.py (SavedZeros)."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango  # noqa: E402

from .. import widgets as W  # noqa: E402
from ..help import COMMON  # noqa: E402
from ..saved_zeros import AXES, NAME_MAX  # noqa: E402

LIST_HEIGHT = 1000


class ZerosPopups:
    """zeros: SavedZeros. popups: ui.widgets.Popups."""

    def __init__(self, zeros, popups):
        self.zeros, self.popups = zeros, popups

    def _report(self, err):
        """Shows an error. True if there was none."""
        if err:
            self.popups.message("Can't do that", err)
        return not err

    # ------------------------------------------------------------ the list

    def open(self):
        z = self.zeros
        v = W.vbox(16)
        v.pack_start(W.label("Saved zeros", "title"), False, False, 0)
        v.pack_start(W.label("Work zeros at places that don't move, such as a fence screwed to the "
                             "bed. Positions are machine positions.", "hint", wrap=True),
                     False, False, 0)
        rows = W.vbox(12)
        entries = z.all()
        for name, pos in entries:
            rows.pack_start(self._row(name, pos), False, False, 0)
        if not entries:
            rows.pack_start(W.label("None yet. Probe or zero X or Y at the fence, then tap Save "
                                    "current zero.", wrap=True), False, False, 0)
        sw = W.drag_scroll(Gtk.ScrolledWindow())
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_propagate_natural_height(True)
        sw.set_max_content_height(LIST_HEIGHT)
        sw.add(rows)
        v.pack_start(sw, False, False, 0)
        v.pack_start(self.popups._buttons(
            ("Close", self.popups.close, (), COMMON["close"]),
            ("Save current zero", self.ask_axes, ("yes",),
             "Keeps the X or Y work zero that is set now under a name you choose.")),
            False, False, 0)
        self.popups._show(v)

    def _row(self, name, pos):
        row = Gtk.Box(spacing=12)
        text = W.vbox(2)
        title = W.label(name)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        text.pack_start(title, False, False, 0)
        text.pack_start(W.label(self.zeros.text(pos), "hint"), False, False, 0)
        row.pack_start(text, True, True, 0)
        row.pack_start(W.button("Edit", lambda: self.edit(name), "seg", help=(
            "Rename this zero, update it to the zero that is set now, or delete it.")),
            False, False, 0)
        row.pack_start(W.button("Use", lambda: self.ask_use(name), "seg", help=(
            "Makes this the %s work zero. Nothing moves." % " and ".join(pos))), False, False, 0)
        return row

    def ask_use(self, name):
        def go():
            self.popups.close()
            self._report(self.zeros.use(name))
        text = self.zeros.confirm_text(name)
        if text:
            self.popups.confirm("Use saved zero", text, go, yes="Use", no="Cancel")
        else:
            go()

    # ------------------------------------------------------------ saving

    def ask_axes(self):
        """Which of X and Y to keep. Neither is chosen at first: saving one too many would move
        that zero later, when only the other was wanted."""
        z = self.zeros
        if not self._report(z.unavailable()):
            return
        cur, chosen = z.current(), set()
        v = W.vbox(20)
        v.pack_start(W.label("Save current zero", "title"), False, False, 0)
        note = " The stock rotation isn't saved with it." if z.panel.rotation.active() else ""
        v.pack_start(W.label("Which work zero do you want to keep? Using it later leaves the other "
                             "axis alone." + note, wrap=True), False, False, 0)
        row = Gtk.Box(spacing=18, homogeneous=True)
        buttons = self.popups._buttons(
            ("Cancel", self.open, (), COMMON["cancel"]),
            ("Next", lambda: self._ask_name("".join(chosen)), ("yes",), "Asks for a name."))
        following = buttons.get_children()[1]
        following.set_sensitive(False)

        def toggle(a, b):
            chosen.symmetric_difference_update(a)
            W.set_class(b, "selected", a in chosen)
            following.set_sensitive(bool(chosen))
        for a in AXES:
            b = W.button(z.text({a: cur[a]}), None, "seg",
                         help="Keeps the %s work zero, at this machine position." % a)
            b.connect("clicked", lambda b, a=a: toggle(a, b))
            row.pack_start(b, True, True, 0)
        v.pack_start(row, False, False, 0)
        v.pack_start(buttons, False, False, 0)
        self.popups._show(v)

    def _ask_name(self, axes):
        def named(name):
            old = self.zeros.find(name)
            if old is None:
                self._save(name, axes)
            else:
                self._ask_replace(old, axes)
        self.popups.text("Save current zero", "Name for this zero, such as the fence it belongs to:",
                         named, max_len=NAME_MAX)

    def _ask_replace(self, old, axes):
        name, pos = old
        cur = self.zeros.current()
        if cur is None:
            self._report(self.zeros.unavailable() or "The work zero isn't known.")
            return
        self.popups.confirm(
            "Replace %s" % name, "Saved: %s\nNew: %s" % (
                self.zeros.text(pos), self.zeros.text({a: cur[a] for a in axes})),
            lambda: self._save(name, axes), yes="Replace", no="Cancel")

    def _save(self, name, axes):
        if self._report(self.zeros.save(name, axes)):
            self.open()

    # ------------------------------------------------------------ editing one

    def edit(self, name):
        e = self.zeros.find(name)
        if e is None:
            self.open()
            return
        axes = "".join(e[1])

        def rename():
            self.popups.text("Rename", "Name for this zero:",
                             lambda t: self._report(self.zeros.rename(name, t)) and self.open(),
                             initial=name, max_len=NAME_MAX)

        def update():
            if self._report(self.zeros.unavailable()):
                self._ask_replace(e, axes)

        def delete():
            self.popups.confirm("Delete saved zero", "Delete %s? The work zero that is set now "
                                "doesn't change." % name,
                                lambda: (self.zeros.delete(name), self.open()),
                                yes="Delete", no="Cancel")
        v = W.vbox(16)
        v.pack_start(W.label(name, "title"), False, False, 0)
        v.pack_start(W.label(self.zeros.text(e[1]), "hint"), False, False, 0)
        for text, fn, hlp in (
                ("Rename", rename, "Changes the name."),
                ("Update to current zero", update, "Replaces the saved %s position with the work "
                 "zero that is set now, for example after you probed the fence again."
                 % " and ".join(axes)),
                ("Delete", delete, "Removes this saved zero (asks first)."),
                ("Back", self.open, "Goes back to the list.")):
            v.pack_start(W.button(text, fn, "big", help=hlp), False, False, 0)
        self.popups._show(v)
