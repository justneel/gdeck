"""The bar along the top of every screen: machine state, current tool,
and Exit (the connection text was dropped, owner 2026-12-01). Research: show state on every screen, one name per
concept (docs/ui-research.md)."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from . import widgets as W  # noqa: E402


class TopBar(Gtk.Box):
    default_exit = None          # set by the app: every bar gets the Exit button
    on_pill = None               # set by the app: called with the last view when the pill is tapped
    rotation_text = None         # set by the app: () -> '↻ 0.412°' while a stock rotation is set, else ''

    def __init__(self, title=None, on_exit=None):
        super().__init__(spacing=18)
        W.style(self, "topbar")
        on_exit = on_exit or TopBar.default_exit
        self.pill = W.label("", "pill", xalign=0.5)
        # In an EventBox so a tap works (e.g. "Not homed" offers Home all) and the pill keeps its look.
        self.pill_box = Gtk.EventBox()
        self.pill_box.add(self.pill)
        self.pill_box.connect("button-release-event", lambda *_: self._pill_tapped())
        self.pill_box.set_no_show_all(True)  # shown on the first refresh (Setup never refreshes)
        self.pack_start(self.pill_box, False, False, 0)
        self._view = None
        if title:
            self.pack_start(W.label(title, "title"), False, False, 0)
        self.info = W.label("", "hint")
        self.pack_start(self.info, False, False, 0)
        if on_exit:
            self.pack_end(W.button("Exit", on_exit, "seg", help=(
                "Shut the touchscreen down, or reboot it (the start-up selector shows after a "
                "reboot).")), False, False, 0)
        # Stock rotation in use (Probe > Stock rotation): on every screen, next to Exit.
        self.rot = W.label("", "rot-chip", xalign=0.5)
        self.rot.set_no_show_all(True)
        self.pack_end(self.rot, False, False, 0)

    def refresh(self, v, tool=""):
        """v: MachinePanel.view(); tool: e.g. "T3 · 41.2 mm"."""
        self._view = v
        self.pill_box.show()
        self.pill.show()
        self.pill.set_text(v.state)
        for t in ("ready", "busy", "warn", "bad"):
            W.set_class(self.pill, t, t == v.tone)
        W.set_class(self.pill, "blink", getattr(v, "blink", False))
        # Only the tool: "G54 · mm" left out (owner, 2026-11-24).
        self.info.set_text(tool or "")
        rt = TopBar.rotation_text() if TopBar.rotation_text is not None else ""
        self.rot.set_text(rt)
        self.rot.set_visible(bool(rt))

    def _pill_tapped(self):
        if self._view is not None and TopBar.on_pill is not None:
            TopBar.on_pill(self._view)
        return True
