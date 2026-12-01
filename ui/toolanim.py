"""Looping 3D-style animation for the tool-change card: the old bit drops out of the collet and
slides away, then the new bit slides in under the spindle and rises into the collet.

`pose(t)` is pure (no GTK, unit-tested): for t seconds into the loop it returns where each bit is,
as fractions of the picture, so the drawing and the tests share one timeline.
"""
import math

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

LOOP_S = 6.0
FRAME_MS = 40

# (end time s, what happens) - the loop, in order.
#   0.0-0.5 hold   0.5-1.7 old bit drops out   1.7-2.7 old slides away, new slides in
#   2.7-4.0 new bit rises into the collet   4.0-6.0 hold
OUT_START, OUT_END = 0.5, 1.7
SWAP_END = 2.7
IN_END = 4.0

SEATED, DROPPED = 0.0, 1.0      # z: 0 = bit in the collet, 1 = fully out below it


def _ease(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def pose(t):
    """{'old': (x, z, alpha), 'new': (x, z, alpha)} at t seconds into the loop.
    x: -1 = far left, 0 = under the spindle, 1 = far right. z: 0 seated, 1 dropped. alpha 0-1."""
    t %= LOOP_S
    if t < OUT_START:
        old = (0.0, SEATED, 1.0)
        new = (1.0, DROPPED, 0.0)
    elif t < OUT_END:
        old = (0.0, _ease((t - OUT_START) / (OUT_END - OUT_START)), 1.0)
        new = (1.0, DROPPED, 0.0)
    elif t < SWAP_END:
        k = _ease((t - OUT_END) / (SWAP_END - OUT_END))
        old = (-1.0 * k, DROPPED, 1.0 - k)
        new = (1.0 - k, DROPPED, k)
    elif t < IN_END:
        old = (-1.0, DROPPED, 0.0)
        new = (0.0, DROPPED * (1.0 - _ease((t - SWAP_END) / (IN_END - SWAP_END))), 1.0)
    else:
        old = (-1.0, DROPPED, 0.0)
        new = (0.0, SEATED, 1.0)
    return {"old": old, "new": new}


class ToolChangeAnim(Gtk.DrawingArea):
    def __init__(self, height=340):
        super().__init__()
        self.set_size_request(-1, height)
        self.t = 0.0
        self._id = None
        self.connect("draw", self._draw)
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())

    def _start(self):
        if self._id is None:
            self._id = GLib.timeout_add(FRAME_MS, self._tick)

    def _stop(self):
        if self._id is not None:
            GLib.source_remove(self._id)
            self._id = None

    def _tick(self):
        self.t = (self.t + FRAME_MS / 1000.0) % LOOP_S
        self.queue_draw()
        return True

    # ------------------------------------------------------------ drawing

    @staticmethod
    def _bit(cr, cx, top, bottom, r, spin, rgb, alpha):
        """A shaded cylinder (shank + fluted cutter) seen slightly from above."""
        import cairo
        if alpha <= 0.01:
            return
        ry = r * 0.32                                   # ellipse squash = viewing angle
        shank_end = top + (bottom - top) * 0.45
        # cutter body: lit from the left, so a horizontal gradient reads as a round surface
        for y0, y1, base in ((top, shank_end, 0.82), (shank_end, bottom, 1.0)):
            rr = r * 0.78 if base == 0.82 else r
            g = cairo.LinearGradient(cx - rr, 0, cx + rr, 0)
            g.add_color_stop_rgba(0.0, rgb[0] * 0.55, rgb[1] * 0.55, rgb[2] * 0.55, alpha)
            g.add_color_stop_rgba(0.3, min(1, rgb[0] * 1.25), min(1, rgb[1] * 1.25),
                                  min(1, rgb[2] * 1.25), alpha)
            g.add_color_stop_rgba(1.0, rgb[0] * 0.35, rgb[1] * 0.35, rgb[2] * 0.35, alpha)
            ery = rr * 0.32
            cr.save()
            cr.move_to(cx - rr, y0)
            cr.line_to(cx - rr, y1)
            cr.curve_to(cx - rr, y1 + ery * 1.33, cx + rr, y1 + ery * 1.33, cx + rr, y1)
            cr.line_to(cx + rr, y0)
            cr.close_path()
            cr.set_source(g)
            cr.fill()
            cr.restore()
        # helical flutes: slanted lines that slide with `spin`, clipped to the cutter
        cr.save()
        cr.rectangle(cx - r, shank_end, 2 * r, bottom - shank_end + ry)
        cr.clip()
        cr.set_source_rgba(0, 0, 0, 0.35 * alpha)
        cr.set_line_width(2.5)
        step = 26.0
        for i in range(-2, int((bottom - shank_end) / step) + 3):
            y = shank_end + i * step + (spin % 1.0) * step
            cr.move_to(cx - r, y + r * 0.9)
            cr.curve_to(cx - r * 0.3, y + r * 0.45, cx + r * 0.3, y + r * 0.2, cx + r, y)
            cr.stroke()
        cr.restore()
        # top cap of the shank
        cr.save()
        cr.translate(cx, top)
        cr.scale(r * 0.78, ry * 0.78)
        cr.arc(0, 0, 1, 0, 2 * math.pi)
        cr.restore()
        cr.set_source_rgba(rgb[0] * 1.3 if rgb[0] < 0.75 else 1, min(1, rgb[1] * 1.3),
                           min(1, rgb[2] * 1.3), alpha)
        cr.fill()

    def _draw(self, _w, cr):
        import cairo
        w, h = self.get_allocated_width(), self.get_allocated_height()
        cx = w / 2.0
        # floor shadow-line and background panel
        cr.set_source_rgba(1, 1, 1, 0.05)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        sp_w, sp_h = 170.0, h * 0.30
        nut_w, nut_h = 110.0, 30.0
        collet_y = sp_h + nut_h
        # bits: seated, the shank top is hidden inside the collet; dropped, it hangs clear below
        bit_len = h - collet_y - 56.0
        r = 22.0
        p = pose(self.t)
        spread = min(w * 0.30, 260.0)
        spin = self.t * 1.5
        for key, rgb in (("old", (0.85, 0.55, 0.25)), ("new", (0.30, 0.70, 0.45))):
            x, z, alpha = p[key]
            top = collet_y - bit_len * 0.35 + z * (bit_len * 0.35 + 18.0)
            bottom = top + bit_len
            self._bit(cr, cx + x * spread, top, bottom, r, spin, rgb, alpha)
        # spindle: a block with a collet nut at the bottom, fixed at the top centre
        g = cairo.LinearGradient(cx - sp_w / 2, 0, cx + sp_w / 2, 0)
        g.add_color_stop_rgb(0.0, 0.22, 0.24, 0.28)
        g.add_color_stop_rgb(0.35, 0.55, 0.58, 0.64)
        g.add_color_stop_rgb(1.0, 0.16, 0.17, 0.20)
        cr.set_source(g)
        cr.rectangle(cx - sp_w / 2, 0, sp_w, sp_h)
        cr.fill()
        g2 = cairo.LinearGradient(cx - nut_w / 2, 0, cx + nut_w / 2, 0)
        g2.add_color_stop_rgb(0.0, 0.40, 0.42, 0.46)
        g2.add_color_stop_rgb(0.3, 0.82, 0.84, 0.88)
        g2.add_color_stop_rgb(1.0, 0.28, 0.29, 0.33)
        cr.set_source(g2)
        cr.move_to(cx - nut_w / 2, sp_h)
        cr.line_to(cx - nut_w / 2, sp_h + nut_h)
        cr.curve_to(cx - nut_w / 2, sp_h + nut_h + 14, cx + nut_w / 2, sp_h + nut_h + 14,
                    cx + nut_w / 2, sp_h + nut_h)
        cr.line_to(cx + nut_w / 2, sp_h)
        cr.close_path()
        cr.fill()
        # redraw the nut front over the seated shank so it looks inserted
        cr.set_source_rgb(0.5, 0.52, 0.56)
        cr.set_line_width(2)
        cr.move_to(cx - nut_w / 2, collet_y)
        cr.curve_to(cx - nut_w / 2, collet_y + 14, cx + nut_w / 2, collet_y + 14,
                    cx + nut_w / 2, collet_y)
        cr.stroke()
        return False
