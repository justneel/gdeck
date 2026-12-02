"""The bar along the top of every screen: machine state, current tool,
and Exit (the connection text was dropped, owner 2026-12-01). Research: show state on every screen, one name per
concept (docs/ui-research.md)."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from . import widgets as W  # noqa: E402


class TopBar(Gtk.Box):
    default_exit = None          # set by the app: every bar gets the Exit button

    def __init__(self, title=None, on_exit=None):
        super().__init__(spacing=18)
        W.style(self, "topbar")
        on_exit = on_exit or TopBar.default_exit
        self.pill = W.label("", "pill", xalign=0.5)
        self.pill.set_no_show_all(True)     # shown on the first refresh (Setup never refreshes)
        self.pack_start(self.pill, False, False, 0)
        if title:
            self.pack_start(W.label(title, "title"), False, False, 0)
        self.info = W.label("", "hint")
        self.pack_start(self.info, False, False, 0)
        if on_exit:
            self.pack_end(W.button("Exit", on_exit, "seg", help=(
                "Shut the touchscreen down, or reboot it (the start-up selector shows after a "
                "reboot).")), False, False, 0)

    def refresh(self, v, tool=""):
        """v: MachinePanel.view(); tool: e.g. "T3 · 41.2 mm"."""
        self.pill.show()
        self.pill.set_text(v.state)
        for t in ("ready", "busy", "warn", "bad"):
            W.set_class(self.pill, t, t == v.tone)
        W.set_class(self.pill, "blink", getattr(v, "blink", False))
        # Only the tool: "G54 · mm" left out (owner, 2026-11-24).
        self.info.set_text(tool or "")
