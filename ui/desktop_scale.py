"""Desktop preview only (`python3 -m ui.app --fake --scale 0.4`): shrink gDeck so its 1080x1920
portrait layout fits a laptop screen. GTK 3 has no fractional scaling, so this multiplies every
pixel size gDeck sets: every CSS provider's px values (font sizes, padding, borders),
set_size_request, margins and box / grid spacing. Cairo drawings scale with the areas they are given.

Never used on the Pi (no --scale there): apply() must run before any widget is built.
"""
import re
import sys

from gi.repository import Gtk

FACTOR = 1.0
DESIGN_W, DESIGN_H = 1080, 1920


def px(v):
    """A design pixel size -> scaled (never below 1 unless it was 0 or negative, e.g. -1 = unset)."""
    if v is None or v <= 0:
        return v
    return max(1, int(round(v * FACTOR)))


def css(text):
    if FACTOR == 1.0:
        return text
    return re.sub(r"(\d+(?:\.\d+)?)px", lambda m: "%dpx" % px(float(m.group(1))), text)


def apply(factor):
    global FACTOR
    FACTOR = float(factor)
    if FACTOR == 1.0:
        return
    load = Gtk.CssProvider.load_from_data

    def load_scaled(self, data, *a):
        text = data.decode() if isinstance(data, bytes) else data
        return load(self, css(text).encode(), *a)
    Gtk.CssProvider.load_from_data = load_scaled
    W = Gtk.Widget
    size_request = W.set_size_request
    W.set_size_request = lambda self, w, h: size_request(self, px(w), px(h))
    for side in ("start", "end", "top", "bottom"):
        name = "set_margin_" + side
        orig = getattr(W, name)
        setattr(W, name, lambda self, v, _o=orig: _o(self, px(v)))
    box_init, box_spacing = Gtk.Box.__init__, Gtk.Box.set_spacing

    def init(self, *a, **k):
        if "spacing" in k:
            k["spacing"] = px(k["spacing"])
        box_init(self, *a, **k)
    Gtk.Box.__init__ = init
    Gtk.Box.set_spacing = lambda self, v: box_spacing(self, px(v))
    for name in ("set_row_spacing", "set_column_spacing"):
        orig = getattr(Gtk.Grid, name)
        setattr(Gtk.Grid, name, lambda self, v, _o=orig: _o(self, px(v)))


def desktop():
    """A desktop run (Mac, or any --scale): show the mouse pointer. The Pi is Linux at scale 1."""
    return FACTOR != 1.0 or sys.platform != "linux"


def window_size():
    return px(DESIGN_W), px(DESIGN_H)
