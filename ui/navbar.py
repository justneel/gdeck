"""Bottom navigation bar: six tabs with icons (Machine, Run, Probe, Files, Tools, Setup).

The icons are drawn with cairo (simple line art on a 24-unit grid, like an outline icon font) so
they look the same everywhere: no icon theme or icon font needs to be installed on the Pi.
"""
import math

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from . import desktop_scale

from . import widgets as W  # noqa: E402

HELP = {   # by page name: the long-press text of each tab
    "machine": "Opens the Machine screen: position, jogging, homing, zeroing and macros.",
    "run": "Opens the Run screen: load a job file, preview the toolpath, start, hold and abort.",
    "probe": "Opens the Probe screen: find the work zero (X, Y, Z) with the probe.",
    "files": "Opens the Files screen: job files on the touchscreen or a USB stick, and the trash.",
    "tools": "Opens the Tools screen: tool list, tool changes and tool length measuring.",
    "settings": "Opens Setup: spindle, tools, probe, I/O, network, preferences and backup.",
}

TABS = [  # (page name, label, icon)
    ("machine", "Machine", "crosshair"),
    ("run", "Run", "play"),
    ("probe", "Probe", "probe"),
    ("files", "Files", "folder"),
    ("tools", "Tools", "tool"),
    ("settings", "Setup", "gear"),
]

CSS = b"""
.navbar { background-color: #1d2227; border-top: 2px solid #2f3840; }
button.navtab { border-radius: 0; border: none; background-color: #1d2227; padding: 10px 0 8px 0;
                min-height: 112px; }
button.navtab label { font-size: 26px; color: #c9d1d8; }
button.navtab.selected { background-color: #4a535c; box-shadow: inset 0 4px #6fd58a; }
button.navtab.selected label { color: #ffffff; }
"""

ICON_PX = 52


# ------------------------------------------------------------ icons (24 x 24 grid)

def _crosshair(cr):
    cr.arc(12, 12, 7, 0, 2 * math.pi)
    cr.stroke()
    for x1, y1, x2, y2 in ((12, 1.5, 12, 7), (12, 17, 12, 22.5), (1.5, 12, 7, 12), (17, 12, 22.5, 12)):
        cr.move_to(x1, y1)
        cr.line_to(x2, y2)
    cr.stroke()
    cr.arc(12, 12, 1.4, 0, 2 * math.pi)
    cr.fill()


def _play(cr):
    cr.move_to(7, 4.5)
    cr.line_to(19.5, 12)
    cr.line_to(7, 19.5)
    cr.close_path()
    cr.stroke()


def _probe(cr):
    # a touch probe: body, stylus and ball tip over a surface line
    cr.rectangle(8.5, 2.5, 7, 8)
    cr.stroke()
    cr.move_to(12, 10.5)
    cr.line_to(12, 16.5)
    cr.stroke()
    cr.arc(12, 18.2, 1.8, 0, 2 * math.pi)
    cr.stroke()
    cr.move_to(3, 21.5)
    cr.line_to(21, 21.5)
    cr.stroke()


def _folder(cr):
    cr.move_to(3, 6.5)
    cr.line_to(9.5, 6.5)
    cr.line_to(11.5, 8.5)
    cr.line_to(21, 8.5)
    cr.line_to(21, 19)
    cr.line_to(3, 19)
    cr.close_path()
    cr.stroke()


def _tool(cr):
    # an end mill: shank, then the fluted cutting part with a pointed-ish tip
    cr.rectangle(9, 2.5, 6, 8)
    cr.stroke()
    cr.move_to(9.5, 10.5)
    cr.line_to(9.5, 19)
    cr.line_to(12, 21.5)
    cr.line_to(14.5, 19)
    cr.line_to(14.5, 10.5)
    cr.stroke()
    for y in (12.5, 15.5):
        cr.move_to(9.5, y + 2)
        cr.line_to(14.5, y)
    cr.stroke()


def _gear(cr):
    teeth, r_out, r_in = 8, 9.5, 7.2
    for i in range(teeth * 2):
        a0 = i * math.pi / teeth
        r = r_out if i % 2 == 0 else r_in
        for a in (a0 + 0.12, a0 + math.pi / teeth - 0.12):
            x, y = 12 + r * math.cos(a), 12 + r * math.sin(a)
            (cr.move_to if i == 0 and a == a0 + 0.12 else cr.line_to)(x, y)
    cr.close_path()
    cr.stroke()
    cr.arc(12, 12, 3, 0, 2 * math.pi)
    cr.stroke()


ICONS = {"crosshair": _crosshair, "play": _play, "probe": _probe, "folder": _folder,
         "tool": _tool, "gear": _gear}


class Icon(Gtk.DrawingArea):
    def __init__(self, name, size=ICON_PX):
        super().__init__()
        self.name, self.size = name, size
        self.selected = False
        self.set_size_request(size, size)
        self.set_halign(Gtk.Align.CENTER)
        self.connect("draw", self._draw)

    def _draw(self, _w, cr):
        size = desktop_scale.px(self.size)        # the desktop preview's --scale (1 on the Pi)
        s = size / 24.0
        cr.translate((self.get_allocated_width() - size) / 2, 0)
        cr.scale(s, s)
        cr.set_line_width(1.8)
        cr.set_line_cap(1)      # round
        cr.set_line_join(1)
        if self.selected:
            cr.set_source_rgb(1, 1, 1)
        else:
            cr.set_source_rgb(0.79, 0.82, 0.85)
        ICONS[self.name](cr)


class NavBar(Gtk.Box):
    """on_select(name) is called when a tab is tapped; select(name) only updates the highlight."""

    def __init__(self, on_select, tabs=TABS):
        super().__init__(homogeneous=True)
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2)
        W.style(self, "navbar")
        self.tabs = {}
        for name, text, icon in tabs:
            b = W.set_help(W.style(Gtk.Button(), "navtab"), HELP.get(name))
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            ic = Icon(icon)
            inner.pack_start(ic, False, False, 0)
            inner.pack_start(Gtk.Label(label=text), False, False, 0)
            b.add(inner)
            b.connect("clicked", lambda _b, n=name: on_select(n))
            self.tabs[name] = (b, ic)
            self.pack_start(b, True, True, 0)

    def select(self, name):
        for n, (b, ic) in self.tabs.items():
            W.set_class(b, "selected", n == name)
            ic.selected = n == name
            ic.queue_draw()


def blank_page(title, what):
    """Placeholder for a screen that isn't built yet."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
    W.style(box, "screen")
    box.set_valign(Gtk.Align.CENTER)
    box.pack_start(W.label(title, "title", xalign=0.5), False, False, 0)
    hint = W.label(what, "hint", xalign=0.5, wrap=True)
    hint.set_justify(Gtk.Justification.CENTER)
    box.pack_start(hint, False, False, 0)
    return box
