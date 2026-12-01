"""The probe confirmation's animation: a 3D view of the workpiece (and probe block), the bit, and
the route it will drive, drawn with cairo. draw() needs only a cairo context (so it renders
offscreen in tests); ProbeAnim is the thin GTK widget that plays it in a loop.

Drawn: the workpiece slab, the block (if used), the rings where the bit touches down, the planned
route (dashed), the bit moving along it, each touch point lighting up when it's reached, a chip
per axis with the current one highlighted, and where zero ends up (green). The tool diameter is
to scale with everything else.
"""
import math

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

from . import sequence as S  # noqa: E402

PITCH = math.radians(42)
YAW = math.radians(28)            # sideways turn from a straight-on front view
FPS = 25
HOLD = 1.2                         # s: rest at the end before it loops
BIT_LEN = 14.0                     # drawn length of the cutting part, mm
SHANK = 30.0                       # drawn length of the collet above it, mm

BG = (0.09, 0.10, 0.12)
WOOD_TOP, WOOD_X, WOOD_Y = (0.46, 0.36, 0.24), (0.33, 0.25, 0.16), (0.38, 0.29, 0.19)
BLOCK_TOP, BLOCK_X, BLOCK_Y = (0.80, 0.83, 0.86), (0.55, 0.58, 0.62), (0.66, 0.69, 0.73)
METAL_TOP = (0.55, 0.58, 0.62)
BIT = (1.0, 0.62, 0.18)
GREEN = (0.43, 0.84, 0.54)
GREY = (0.62, 0.68, 0.73)


class View:
    """Orthographic projection of scene mm to the drawing area, fitted to the whole route."""

    def __init__(self, seq, w, h, top_margin=90, margin=24):
        # From the front, turned sideways by YAW toward the side whose faces the bit touches
        # (seq.view: +1 the workpiece's outer faces, -1 the block's inner faces).
        self.f = (seq.view * seq.ix * math.sin(YAW), math.cos(YAW))   # look direction
        self.r = (self.f[1], -self.f[0])                              # screen right
        pts = [self.raw(p) for p in seq.points()]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        pad = 5.0                                           # mm of slab around the action
        x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
        self.k = min((w - 2 * margin) / (x1 - x0), (h - top_margin - margin) / (y1 - y0))
        self.ox = w / 2 - (x1 + x0) / 2 * self.k
        self.oy = top_margin + (h - top_margin - margin) / 2 + (y1 + y0) / 2 * self.k

    def raw(self, p):
        along = p[0] * self.f[0] + p[1] * self.f[1]
        return (p[0] * self.r[0] + p[1] * self.r[1],
                p[2] * math.cos(PITCH) + along * math.sin(PITCH))

    def __call__(self, p):
        x, y = self.raw(p)
        return self.ox + x * self.k, self.oy - y * self.k

    def depth(self, p):
        return p[0] * self.f[0] + p[1] * self.f[1]


def _poly(cr, pts, fill, line=None):
    cr.move_to(*pts[0])
    for p in pts[1:]:
        cr.line_to(*p)
    cr.close_path()
    cr.set_source_rgb(*fill)
    if line:
        cr.fill_preserve()
        cr.set_source_rgb(*line)
        cr.set_line_width(1.5)
        cr.stroke()
    else:
        cr.fill()


def _box(cr, v, b, top, fx, fy, edge=None):
    """The three faces of a box that face the viewer: top, an X face, a Y face."""
    xs = b.x0 if v.f[0] * 1 > 0 else b.x1     # the X face toward the viewer is on the near side
    ys = b.y0 if v.f[1] * 1 > 0 else b.y1
    # near side = smaller depth: if looking toward +x, the near face is at x0
    _poly(cr, [v((xs, b.y0, b.z0)), v((xs, b.y1, b.z0)), v((xs, b.y1, b.z1)), v((xs, b.y0, b.z1))],
          fx, edge)
    _poly(cr, [v((b.x0, ys, b.z0)), v((b.x1, ys, b.z0)), v((b.x1, ys, b.z1)), v((b.x0, ys, b.z1))],
          fy, edge)
    _poly(cr, [v((b.x0, b.y0, b.z1)), v((b.x1, b.y0, b.z1)), v((b.x1, b.y1, b.z1)),
               v((b.x0, b.y1, b.z1))], top, edge)


def _ring(cr, v, c, z, r, color, width=3, dash=None, fill=None):
    """A circle flat on a horizontal surface at height z."""
    pts = [v((c[0] + r * math.cos(a), c[1] + r * math.sin(a), z))
           for a in [i * math.pi / 18 for i in range(37)]]
    cr.move_to(*pts[0])
    for p in pts[1:]:
        cr.line_to(*p)
    cr.close_path()
    if fill:
        cr.set_source_rgba(*fill)
        cr.fill_preserve()
    cr.set_source_rgba(*color)
    cr.set_line_width(width)
    cr.set_dash(dash or [])
    cr.stroke()
    cr.set_dash([])


def _bit(cr, v, tip, r, glow=0.0):
    """The bit: an orange cutter on a grey collet, standing on `tip`."""
    x, y, z = tip
    k = v.k
    sx, sy = v((x, y, z))
    rr = max(r * k, 4.0)
    ratio = math.sin(PITCH)

    def ell(cx, cy, rad, color, up=False):
        cr.save()
        cr.translate(cx, cy)
        cr.scale(1, ratio)
        cr.arc(0, 0, rad, 0, 2 * math.pi)
        cr.restore()
        cr.set_source_rgb(*color)
        cr.fill()

    h1 = BIT_LEN * math.cos(PITCH) * k
    h2 = (BIT_LEN + SHANK) * math.cos(PITCH) * k
    cr.set_source_rgb(0.30, 0.33, 0.36)                      # collet (a bit wider)
    cr.rectangle(sx - rr * 1.5, sy - h2, rr * 3, h2 - h1)
    cr.fill()
    ell(sx, sy - h2, rr * 1.5, (0.42, 0.46, 0.5))
    cr.set_source_rgb(*BIT)                                  # cutter
    cr.rectangle(sx - rr, sy - h1, rr * 2, h1)
    cr.fill()
    ell(sx, sy - h1, rr, (1.0, 0.75, 0.4))
    ell(sx, sy, rr, (0.85, 0.5, 0.12))
    if glow > 0:
        cr.set_source_rgba(1, 1, 1, 0.8 * glow)
        cr.set_line_width(3)
        cr.save()
        cr.translate(sx, sy)
        cr.scale(1, ratio)
        cr.arc(0, 0, rr + 6 + 14 * (1 - glow), 0, 2 * math.pi)
        cr.restore()
        cr.stroke()


def _chips(cr, seq, active, w):
    cr.select_font_face("Sans", 0, 1)
    cr.set_font_size(30)
    x = 16
    for i, (letter, text) in enumerate(seq.steps):
        label = "%s  %s" % (letter, text)
        ext = cr.text_extents(label)
        cw = ext.width + 36
        on = i == active
        cr.set_source_rgb(*(GREEN if on else (0.2, 0.24, 0.28)))
        cr.new_sub_path()
        rad = 14
        cr.arc(x + cw - rad, 14 + rad, rad, -math.pi / 2, 0)
        cr.arc(x + cw - rad, 46 - rad + 14, rad, 0, math.pi / 2)
        cr.arc(x + rad, 46 - rad + 14, rad, math.pi / 2, math.pi)
        cr.arc(x + rad, 14 + rad, rad, math.pi, 1.5 * math.pi)
        cr.close_path()
        cr.fill()
        cr.set_source_rgb(*((0.04, 0.14, 0.08) if on else GREY))
        cr.move_to(x + 18, 14 + 34)
        cr.show_text(label)
        x += cw + 12


def _axes(cr, v, w, h):
    """Small X / Y arrows (the view turns with the corner, so say which way is which)."""
    ox, oy = w - 70, h - 40
    cr.select_font_face("Sans", 0, 1)
    cr.set_font_size(22)
    for name, d in (("X", (1, 0, 0)), ("Y", (0, 1, 0))):
        a = v.raw((0, 0, 0))
        b = v.raw(d)
        dx, dy = b[0] - a[0], -(b[1] - a[1])
        n = math.hypot(dx, dy) or 1
        ex, ey = ox + dx / n * 36, oy + dy / n * 36
        cr.set_source_rgb(*GREY)
        cr.set_line_width(3)
        cr.move_to(ox, oy)
        cr.line_to(ex, ey)
        cr.stroke()
        cr.move_to(ex + dx / n * 6 - 7, ey + dy / n * 6 + 8)
        cr.show_text(name)


def draw(cr, w, h, seq, t):
    """One frame of `seq` at time t (seconds)."""
    cr.set_source_rgb(*BG)
    cr.paint()
    v = View(seq, w, h)
    pos, cur, reached, flash = S.at(seq, t)
    sl = seq.slab
    _box(cr, v, sl, METAL_TOP if seq.hole else WOOD_TOP, (0.40, 0.42, 0.46) if seq.hole else WOOD_X,
         (0.45, 0.47, 0.51) if seq.hole else WOOD_Y, edge=(0.62, 0.5, 0.33) if not seq.hole else None)
    if seq.hole:
        cx, cy, R = seq.hole
        _ring(cr, v, (cx, cy), 0.0, R, (0.05, 0.06, 0.07, 1), width=2, fill=(0.05, 0.06, 0.07, 1))
    # the planned route, faint and dashed
    cr.set_line_width(2)
    cr.set_dash([8, 7])
    cr.set_source_rgba(1, 1, 1, 0.28)
    for lg in seq.legs:
        cr.move_to(*v(lg.a))
        cr.line_to(*v(lg.b))
    cr.stroke()
    cr.set_dash([])
    for (x, y, z, rad) in seq.targets:
        if z <= 0:
            _ring(cr, v, (x, y), z, rad + 1.5, (*GREEN, 1.0), width=3, fill=(*GREEN, 0.25))
    # the block, and the bit in front of or behind it
    bit_behind = False
    if seq.block:
        b = seq.block
        bc = ((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2, 0)
        bit_behind = v.depth(pos) > v.depth(bc) and pos[2] < b.z1 - 0.1 and not (
            b.x0 - 1 <= pos[0] <= b.x1 + 1 and b.y0 - 1 <= pos[1] <= b.y1 + 1 and pos[2] > b.z1)
    if bit_behind:
        _bit(cr, v, pos, seq.bit_r, flash)
    if seq.block:
        _box(cr, v, seq.block, BLOCK_TOP, BLOCK_X, BLOCK_Y, edge=(0.9, 0.92, 0.95))
        for (x, y, z, rad) in seq.targets:
            if z > 0:
                _ring(cr, v, (x, y), z, rad + 1.5, (*GREEN, 1.0), width=3, fill=(*GREEN, 0.25))
    # touch points: hollow until reached, then solid
    for i, lg in enumerate(seq.legs):
        if not lg.contact:
            continue
        px, py = v(lg.contact)
        done = i in reached
        cr.set_source_rgb(*(GREEN if done else GREY))
        cr.arc(px, py, 11 if done else 9, 0, 2 * math.pi)
        if done:
            cr.fill()
        else:
            cr.set_line_width(3)
            cr.stroke()
    if seq.origin:
        px, py = v(seq.origin)
        cr.set_source_rgb(*GREEN)
        cr.select_font_face("Sans", 0, 1)
        cr.set_font_size(24)
        cr.arc(px, py, 8, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(0.04, 0.14, 0.08)
        cr.arc(px, py, 3, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(*GREEN)
        text = "X0 Y0" if seq.steps and len(seq.steps) > 1 else "0"
        cr.move_to(px - 16 - cr.text_extents(text).width, py + 8)
        cr.show_text(text)
    if not bit_behind:
        _bit(cr, v, pos, seq.bit_r, flash)
    letters = [s[0] for s in seq.steps]
    _chips(cr, seq, letters.index(seq.legs[cur].step) if seq.legs[cur].step in letters else 0, w)
    _axes(cr, v, w, h)


class ProbeAnim(Gtk.DrawingArea):
    """Plays the route in a loop while it's on screen."""

    def __init__(self, seq, width=840, height=520):
        super().__init__()
        self.seq = seq
        self.set_size_request(width, height)
        self.t = 0.0
        self._timer = None
        self.connect("draw", lambda _w, cr: draw(cr, self.get_allocated_width(),
                                                 self.get_allocated_height(), self.seq, self.t))
        self.connect("map", self._start)
        self.connect("unmap", self._stop)
        self.connect("destroy", self._stop)

    def _start(self, *_a):
        if self._timer is None:
            self._timer = GLib.timeout_add(int(1000 / FPS), self._tick)

    def _stop(self, *_a):
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None

    def _tick(self):
        self.t += 1.0 / FPS
        if self.t > self.seq.total + HOLD:
            self.t = 0.0
        self.queue_draw()
        return True
