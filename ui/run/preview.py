"""3D toolpath preview with multi-touch: one finger orbits, two fingers pinch-zoom and pan,
double-tap fits. Buttons for Top / Front / Iso / Fit.

RTS-X draws its preview with vispy (OpenGL) and a camera that only handles mouse events, picked
by Rotate / Pan / Zoom mode buttons, so it can't do two-finger gestures. This one uses cairo
(already part of GTK, nothing to install) with GTK's touch gestures. Big files: while a finger is
down only every n-th segment is drawn (at most INTERACTIVE_SEGMENTS), and the full path is drawn
once the gesture ends; the full drawing is cached until the view or progress changes.

Colours: rapids dim dashed, cut moves blue, the part already run green, tool position orange.
"""
import bisect
import math

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gdk, Gtk  # noqa: E402

import cairo  # noqa: E402

INTERACTIVE_SEGMENTS = 12000
VIEWS = {"top": (0.0, 0.0), "front": (0.0, 90.0), "iso": (-35.0, 55.0)}


class Preview(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.tp = None
        self.done_line = 0
        self.tool = None                  # work position (x, y, z) mm, or None
        self.yaw, self.pitch = VIEWS["iso"]
        self.scale = 1.0                  # px per mm
        self.pan = [0.0, 0.0]             # px
        self.center = (0.0, 0.0, 0.0)     # model centre, mm
        self.interacting = False
        self._cache = None                # (key, ImageSurface)
        self._redraw_id = None
        self._auto_fit = True             # fit again when resized, until the user moves the view
        self._size = None
        self.set_size_request(-1, 600)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.TOUCH_MASK
                        | Gdk.EventMask.SCROLL_MASK)
        self.connect("draw", self._draw)
        self.connect("size-allocate", self._resized)
        self.connect("scroll-event", self._scroll)

        self.drag = Gtk.GestureDrag.new(self)
        self.drag.set_touch_only(False)
        self.drag.connect("drag-begin", self._drag_begin)
        self.drag.connect("drag-update", self._drag_update)
        self.drag.connect("drag-end", self._gesture_end)
        self.zoom = Gtk.GestureZoom.new(self)
        self.zoom.connect("begin", self._zoom_begin)
        self.zoom.connect("scale-changed", self._zoom_changed)
        self.zoom.connect("end", self._gesture_end)
        self.zoom.group(self.drag)        # the two-finger gesture takes over from the drag
        self.tap = Gtk.GestureMultiPress.new(self)
        self.tap.connect("pressed", self._tapped)

    # ------------------------------------------------------------ data

    def _resized(self, _w, alloc):
        size = (alloc.width, alloc.height)
        if size != self._size:
            self._size = size
            if self._auto_fit:
                self.fit()
            else:
                self._invalidate()

    def set_toolpath(self, tp):
        self.tp = tp
        self.done_line = 0
        self._auto_fit = True
        self.fit()

    def set_progress(self, line, tool=None):
        if line != self.done_line or tool != self.tool:
            self.done_line, self.tool = line, tool
            self._invalidate()

    def set_view(self, name):
        self._auto_fit = True
        if name == "fit":
            self.fit()
            return
        self.yaw, self.pitch = VIEWS[name]
        self.fit()

    def fit(self):
        tp = self.tp
        w, h = max(self.get_allocated_width(), 200), max(self.get_allocated_height(), 200)
        self.pan = [0.0, 0.0]
        if tp is None or not len(tp):
            self.center, self.scale = (0.0, 0.0, 0.0), 2.0
            self._invalidate()
            return
        lo, hi = (tp.lo, tp.hi) if tp.has_cuts else (_bounds(tp))
        self.center = tuple((lo[i] + hi[i]) / 2 for i in range(3))
        corners = [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
        self.scale = 1.0
        xs, ys = zip(*(self._proj_raw(p) for p in corners))
        span_x, span_y = max(max(xs) - min(xs), 1e-3), max(max(ys) - min(ys), 1e-3)
        self.scale = 0.85 * min(w / span_x, h / span_y)
        self._invalidate()

    # ------------------------------------------------------------ projection

    def _proj_raw(self, p):
        cy, sy = math.cos(math.radians(self.yaw)), math.sin(math.radians(self.yaw))
        cp, sp = math.cos(math.radians(self.pitch)), math.sin(math.radians(self.pitch))
        x, y, z = p[0] - self.center[0], p[1] - self.center[1], p[2] - self.center[2]
        x1 = x * cy - y * sy
        y1 = x * sy + y * cy
        return x1 * self.scale, -(y1 * cp + z * sp) * self.scale

    def _projector(self):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        cyw, syw = math.cos(math.radians(self.yaw)), math.sin(math.radians(self.yaw))
        cp, sp = math.cos(math.radians(self.pitch)), math.sin(math.radians(self.pitch))
        s, ox, oy = self.scale, w / 2 + self.pan[0], h / 2 + self.pan[1]
        c0, c1, c2 = self.center
        a, b = s * cyw, -s * syw                     # screen x = a*x + b*y + kx
        c, d, e = -s * syw * cp, -s * cyw * cp, -s * sp   # screen y = c*x + d*y + e*z + ky
        kx = ox - a * c0 - b * c1
        ky = oy - c * c0 - d * c1 - e * c2
        return a, b, c, d, e, kx, ky

    # ------------------------------------------------------------ drawing

    def _invalidate(self):
        self._cache = None
        self.queue_draw()

    def _draw(self, _w, cr):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        cr.set_source_rgb(0.05, 0.06, 0.07)
        cr.paint()
        if self.tp is None:
            cr.set_source_rgb(0.45, 0.5, 0.55)
            cr.select_font_face("Sans", 0, 0)
            cr.set_font_size(30)
            text = "No file loaded"
            ext = cr.text_extents(text)
            cr.move_to((w - ext.width) / 2, h / 2)
            cr.show_text(text)
            return
        key = (w, h, self.yaw, self.pitch, self.scale, tuple(self.pan), self.done_line,
               self.interacting)
        if self._cache is None or self._cache[0] != key:
            surf = cairo.ImageSurface(cairo.FORMAT_RGB24, max(w, 1), max(h, 1))
            self._render(cairo.Context(surf), w, h)
            self._cache = (key, surf)
        cr.set_source_surface(self._cache[1], 0, 0)
        cr.paint()
        self._draw_tool(cr)

    def _render(self, cr, w, h):
        cr.set_source_rgb(0.05, 0.06, 0.07)
        cr.paint()
        a, b, c, d, e, kx, ky = self._projector()
        tp = self.tp
        # work origin axes (X red, Y green, Z blue), 20 mm or 60 px
        L = max(20.0, 60.0 / max(self.scale, 1e-6))
        for (vx, vy, vz), col in (((L, 0, 0), (0.85, 0.3, 0.3)), ((0, L, 0), (0.3, 0.8, 0.4)),
                                  ((0, 0, L), (0.35, 0.55, 0.95))):
            cr.set_source_rgb(*col)
            cr.set_line_width(3)
            cr.move_to(kx, ky)
            cr.line_to(a * vx + b * vy + kx, c * vx + d * vy + e * vz + ky)
            cr.stroke()
        n = len(tp)
        if not n:
            return
        step = max(1, n // INTERACTIVE_SEGMENTS) if self.interacting else 1
        pts, kind = tp.pts, tp.kind
        split = bisect.bisect_right(tp.line, self.done_line) if self.done_line else 0
        cr.set_line_width(1.4 if n > 20000 else 2.0)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        # pass 1: rapids (dashed, dim); pass 2: cuts not yet run; pass 3: cuts already run
        for which, rgb, dash in ((0, (0.4, 0.42, 0.45), [6, 6]), (1, (0.35, 0.6, 0.95), []),
                                 (2, (0.35, 0.85, 0.45), [])):
            cr.set_source_rgb(*rgb)
            cr.set_dash(dash)
            last = None
            drawn = 0
            for i in range(0, n, step):
                k = kind[i]
                if which == 0:
                    if k:
                        continue
                elif not k or (which == 1) == (i < split):
                    continue
                j = 6 * i
                x0, y0, z0, x1, y1, z1 = pts[j:j + 6]
                p0 = (a * x0 + b * y0 + kx, c * x0 + d * y0 + e * z0 + ky)
                if last is None or abs(last[0] - p0[0]) > 0.5 or abs(last[1] - p0[1]) > 0.5:
                    cr.move_to(*p0)
                p1 = (a * x1 + b * y1 + kx, c * x1 + d * y1 + e * z1 + ky)
                cr.line_to(*p1)
                last = p1
                drawn += 1
                if drawn % 4000 == 0:
                    cr.stroke()
                    last = None
            cr.stroke()
        cr.set_dash([])

    def _draw_tool(self, cr):
        if self.tool is None:
            return
        a, b, c, d, e, kx, ky = self._projector()
        x, y, z = self.tool
        sx, sy = a * x + b * y + kx, c * x + d * y + e * z + ky
        cr.set_source_rgb(1.0, 0.6, 0.15)
        cr.move_to(sx, sy)
        cr.line_to(sx - 12, sy - 30)
        cr.line_to(sx + 12, sy - 30)
        cr.close_path()
        cr.fill()

    # ------------------------------------------------------------ gestures

    def _drag_begin(self, _g, _x, _y):
        self._auto_fit = False
        self._start = (self.yaw, self.pitch)
        self.interacting = True

    def _drag_update(self, g, dx, dy):
        if self.zoom.is_recognized():
            return
        y0, p0 = self._start
        self.yaw = y0 + dx * 0.3
        self.pitch = max(0.0, min(90.0, p0 - dy * 0.3))
        self.queue_draw()

    def _zoom_begin(self, g, _seq):
        self._auto_fit = False
        self.interacting = True
        self._zoom0 = self.scale
        ok, cx, cy = g.get_bounding_box_center()
        self._pan0 = (list(self.pan), (cx, cy) if ok else (0, 0))

    def _zoom_changed(self, g, factor):
        self.scale = max(1e-3, self._zoom0 * factor)
        ok, cx, cy = g.get_bounding_box_center()
        if ok:
            (px, py), (sx, sy) = self._pan0
            self.pan = [px + (cx - sx), py + (cy - sy)]
        self.queue_draw()

    def _gesture_end(self, *_a):
        self.interacting = False
        if self._redraw_id:
            GLib.source_remove(self._redraw_id)
        self._redraw_id = GLib.timeout_add(120, self._full)

    def _full(self):
        self._redraw_id = None
        if not self.interacting:
            self.queue_draw()
        return False

    def _tapped(self, _g, n_press, _x, _y):
        if n_press == 2:
            self.fit()

    def _scroll(self, _w, ev):
        f = {Gdk.ScrollDirection.UP: 1.15, Gdk.ScrollDirection.DOWN: 1 / 1.15}.get(ev.direction)
        if f:
            self.scale *= f
            self._invalidate()


def _bounds(tp):
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    pts = tp.pts
    for i in range(0, len(pts), 3):
        for k in range(3):
            v = pts[i + k]
            lo[k] = min(lo[k], v)
            hi[k] = max(hi[k], v)
    return lo, hi
