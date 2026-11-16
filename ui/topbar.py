"""The bar along the top of every screen: machine state, work offset and units, current tool,
connection, and (Machine screen only) Exit. Research: show state on every screen, one name per
concept (docs/ui-research.md)."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from . import widgets as W  # noqa: E402


class TopBar(Gtk.Box):
    def __init__(self, title=None, on_exit=None):
        super().__init__(spacing=18)
        W.style(self, "topbar")
        self.pill = W.label("", "pill", xalign=0.5)
        self.pack_start(self.pill, False, False, 0)
        if title:
            self.pack_start(W.label(title, "title"), False, False, 0)
        self.info = W.label("", "hint")
        self.pack_start(self.info, False, False, 0)
        if on_exit:
            self.pack_end(W.button("Exit", on_exit, "seg"), False, False, 0)
        self.conn = W.label("", "hint")
        self.pack_end(self.conn, False, False, 0)

    def refresh(self, v, tool=""):
        """v: MachinePanel.view(); tool: e.g. "T3 · 41.2 mm"."""
        self.pill.set_text(v.state)
        for t in ("ready", "busy", "warn", "bad"):
            W.set_class(self.pill, t, t == v.tone)
        parts = [v.wcs, v.units]
        if tool:
            parts.append(tool)
        self.info.set_text(" · ".join(parts))
        self.conn.set_text(v.connection)
