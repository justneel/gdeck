"""3D toolpath preview with multi-touch: one finger orbits, two fingers pinch-zoom and pan,
double-tap fits. Buttons for Top / Front / Iso / Fit.

Pinch: GTK may only get the touchscreen as a mouse (no touch events, so GtkGestureZoom never
fires), so two-finger pinch / pan comes from ui/touch.py, which reads the panel's multi-touch
device directly. The GTK zoom gesture stays for systems where touch does arrive.

Drawing uses cairo
(already part of GTK, nothing to install) with GTK's touch gestures. Big files: while a finger is
down only every n-th segment is drawn (at most INTERACTIVE_SEGMENTS), and the full path is drawn
once the gesture ends; the full drawing is cached until the view changes.

Progress during a run (2026-12-03): the job's lines were redrawn in full on every status update
(10 a second), which on the Pi kept the main loop busy long enough to starve the controller's
line stream (the machine paused every few seconds). Now the cut segments are drawn onto the cached
drawing as they're done, the tool marker goes on top of it, and while a job runs progress redraws
the preview at most once every LIVE_REDRAW_S.

Colours by speed (owner, 2026-11-24, like Fusion 360's simulation): blue for the job's main
feed (most of the cuts), green for medium, red for slow (plunges, ramps), yellow for rapids and
very fast feeds (travel, usually off the workpiece; G0 thin and dashed). Grouping is
comm.gcode.toolpath.speed_groups, once per file. The part already run is dim grey; tool position
orange; work zero as labelled X / Y / Z arrows.

Close passes (owner, 2026-11-24): cuts are darker the deeper they are (16 steps, DEPTH_DIM at the
bottom), so stacked stepdowns read as layers, and cut lines get thinner when passes are close
together on screen (line_width), so they stay separate lines.

Bit width (owner, 2026-12-26, show_width): each cut drawn as wide as its bit (set_bits), as the
area the bit's round footprint sweeps, to scale at any angle. Shallow cuts first and deeper ones on
top, as you'd see them in the material; the part already run is grey, darker the deeper. The centre
lines of the cuts to come stay on top. A tool whose size isn't known, and fast G1 travel, keep the
thin line. While a finger is down only the lines are drawn (cheap). It's the full diameter, whatever
the bit's shape.

Machine envelope (owner, 2026-11-24): the machine's travel box, given in work coordinates (machine
limits minus the active work offset), is drawn as a dim wireframe with its floor shaded, so the job
shows where it really sits on the machine. "Fit" / double-tap frames the job (the default); "Machine"
frames the whole envelope.

Stock (owner, 2026-12-26, ui/stock.py): the piece of material as a see-through box, turned with the
stock rotation, behind the toolpath. "Fit" frames it with the job.

Bed holes (owner, 2026-12-17, ui/bedholes.py): holes of the hole file as grey rings on the stock
top, holes with a screw in as the screw's head (orange; red when the job runs into it). A tap
(not a drag) on a hole calls on_hole(hole) - the Run screen's card to mark a screw or drill there.

Move job (owner, 2026-12-26, movejob.py; set_move): seen from the top, one finger slides the job, its
stock and zero over the machine and the holes, which stay put (on_move). Two fingers still zoom and
pan. The job is drawn once to a layer of its own, which is then only shifted: a big file is drawn
again when the finger lifts only if part of it was off the screen.
"""
import bisect
import math
import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gdk, Gtk  # noqa: E402

import cairo  # noqa: E402

from comm.gcode.toolpath import SPEED_MAIN, SPEED_MEDIUM, SPEED_RAPID, SPEED_SLOW, speed_groups  # noqa: E402

from .. import mainlock  # noqa: E402
from .logic import LOAD_HIGH, LOAD_LOW, LOAD_STEPS, load_step  # noqa: E402

INTERACTIVE_SEGMENTS = 12000
LIVE_REDRAW_S = 1.0                                       # job running: progress redraws at most this often
WIDTH_MIN, WIDTH_MAX = 1.2, 2.8                           # cut line width, px
WIDTH_SAMPLES = 8000                                      # segments looked at to pick the width
DEPTH_LEVELS = 16                                         # brightness steps from bottom to top
DEPTH_DIM = 0.42                                          # brightness of the deepest cuts
WIDTH_CELL = 10.0                                         # px, grid for the area the cuts cover
RAPID_RGB = (1.0, 0.85, 0.2)                              # yellow
CUT_RGB = ((SPEED_MAIN, (0.25, 0.5, 1.0)),                # blue, drawn first (most segments)
           (SPEED_MEDIUM, (0.3, 0.85, 0.4)),              # green
           (SPEED_SLOW, (1.0, 0.3, 0.3)),                 # red
           (SPEED_RAPID, RAPID_RGB))                      # fast G1 travel
DONE_RGB = (0.38, 0.4, 0.43)
STOCK_RGB = (0.8, 0.6, 0.38)                              # wood
LAYER_EDGE = 120                                          # px the moved job's layer is bigger, every side
USABLE_RGB = (0.3, 0.95, 0.5)                             # Move job: holes a screw can go in
BAND_DIM = 0.65                                           # bit-width bands against the centre lines
BAND_BATCH = 250                                          # segments per stroke: long wide strokes that
                                                          # cross themselves get slow in cairo
BAND_FLAT = 0.02                                          # least foreshortening of the bit's circle (side view)
LOAD_STOPS = ((0.2, 0.85, 0.3), (1.0, 0.85, 0.15), (1.0, 0.2, 0.2))   # green, yellow, red


def load_color(step):
    """Green (step 0, load 10 % or less) through yellow to red (last step, 90 % or more)."""
    t = step / (LOAD_STEPS - 1) * (len(LOAD_STOPS) - 1)
    i = min(int(t), len(LOAD_STOPS) - 2)
    f = t - i
    return tuple(LOAD_STOPS[i][k] + (LOAD_STOPS[i + 1][k] - LOAD_STOPS[i][k]) * f for k in range(3))


def depth_levels(tp, idx, levels=DEPTH_LEVELS):
    """Segment indices idx split by height (mid-point Z) into `levels` lists, deepest first:
    drawn darkest to brightest, so the top passes end up in front."""
    out = [[] for _ in range(levels)]
    pts = tp.pts
    z0 = tp.lo[2] if tp.has_cuts else 0.0
    span = (tp.hi[2] - z0) if tp.has_cuts else 0.0
    if span <= 1e-6:
        out[-1] = list(idx)
        return out
    k = levels / span
    for i in idx:
        z = (pts[6 * i + 2] + pts[6 * i + 5]) / 2
        out[max(0, min(levels - 1, int((z - z0) * k)))].append(i)
    return out


def depth_level(tp, i, levels=DEPTH_LEVELS):
    """The depth step of segment i, as depth_levels sorts them."""
    span = (tp.hi[2] - tp.lo[2]) if tp.has_cuts else 0.0
    if span <= 1e-6:
        return levels - 1
    z = (tp.pts[6 * i + 2] + tp.pts[6 * i + 5]) / 2
    return max(0, min(levels - 1, int((z - tp.lo[2]) * levels / span)))


def depth_shade(rgb, level, levels=DEPTH_LEVELS):
    """Colour for depth step `level` (0 = deepest): DEPTH_DIM of rgb at the bottom, full at the top."""
    t = DEPTH_DIM + (1.0 - DEPTH_DIM) * level / max(levels - 1, 1)
    return tuple(v * t for v in rgb)


def line_width(tp, a, b, c, d, e):
    """Cut line width in px for this view: half the average on-screen gap between passes, so
    stepdowns and stepovers that are only a few px apart stay separate lines instead of merging
    into a solid band (owner, 2026-11-24). Gap = screen area the cuts cover / their drawn length;
    the area is counted on a WIDTH_CELL grid, not the bounding box (a diagonal part fills little
    of its box). Zooming in widens the lines again, up to WIDTH_MAX."""
    pts, kind = tp.pts, tp.kind
    n = len(kind)
    stride = max(1, n // WIDTH_SAMPLES)
    length = 0.0
    cells = set()
    for i in range(0, n, stride):
        if not kind[i]:
            continue
        j = 6 * i
        x0, y0, z0, x1, y1, z1 = pts[j:j + 6]
        u0, v0 = a * x0 + b * y0, c * x0 + d * y0 + e * z0
        u1, v1 = a * x1 + b * y1, c * x1 + d * y1 + e * z1
        du, dv = u1 - u0, v1 - v0
        seg = math.hypot(du, dv)
        length += seg
        for k in range(int(seg // WIDTH_CELL) + 2):      # a point at least every cell
            t = min(1.0, k * WIDTH_CELL / seg) if seg else 0.0
            cells.add((int((u0 + du * t) // WIDTH_CELL), int((v0 + dv * t) // WIDTH_CELL)))
    length *= stride                                     # the segments skipped are as long
    if length <= 0:
        return WIDTH_MAX
    gap = len(cells) * WIDTH_CELL * WIDTH_CELL / length
    return max(WIDTH_MIN, min(WIDTH_MAX, 0.5 * gap))


def pinch_view(scale0, pan0, c0, d0, c, d, mid):
    """Two fingers that started d0 px apart around c0 are now d apart around c: the new
    (scale, pan), zooming about the fingers' midpoint (the point under them stays under them)
    and panning with it. mid: the view's centre in px (screen = mid + pan + scale * model)."""
    f = max(d, 1.0) / max(d0, 1.0)
    scale = max(1e-3, scale0 * f)
    pan = [c[i] - mid[i] - (c0[i] - mid[i] - pan0[i]) * f for i in (0, 1)]
    return scale, pan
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
        self._cache = None                # [key, ImageSurface, segments already drawn as done]
        self._redraw_id = None
        self.clock = time.monotonic
        self._live_last = None            # when progress last redrew while a job ran
        self._live_id = None              # pending throttled redraw (GLib source id)
        self._auto_fit = True             # fit again when resized, until the user moves the view
        self.envelope = None              # (lo, hi) machine travel in work coordinates, mm
        self.fit_target = "job"           # what fit() frames: "job" | "machine" (envelope + job)
        self._groups = None               # (tp id, speed_groups(tp))
        self._levels = None               # (tp id, {speed group: depth_levels})
        self._fast = None                 # (tp id, _travel())
        self.show_load = False            # colour the cuts already run by spindle load
        self.load_by_line = {}            # file line -> highest spindle load % (RunPanel's dict)
        self.load_version = 0             # changes when the colours would
        self.show_width = False           # draw the cuts as wide as the bit
        self.bits = {}                    # toolpath tool -> bit diameter, mm (missing = not known)
        self.unknown_bits = ""            # names of the tools whose size isn't known
        self._width = WIDTH_MAX           # cut line width for the last full drawing, px
        self._size = None
        self.stock = None                 # (four (x, y) corners, bottom z, top z) or None (set_stock)
        self.holes = ()                   # [(Hole, work x, work y, screwed, clash)] (set_holes)
        self.holes_z = 0.0                # work Z the screw heads sit on
        self._holes_key = None
        self.usable = frozenset()         # ids of the holes drawn as usable (Move job)
        self.on_hole = None               # fn(Hole) on a tap on a hole
        self.move = None                  # Move job: (x, y) mm the job is drawn away, None = off
        self.on_move = None               # fn(x, y, done): a finger slid the job there
        self._move_start = None           # self.move when the finger went down
        self._sliding = False             # a finger is sliding the job now
        self._layer = None                # [key, surface, x px, y px, all of the job is on it]
        self._view_before = None          # (yaw, pitch, fit target) before Move job / Place stock
        self.stops = None                 # Place stock: [(work x, work y, current, edge)] or None
        self.stop_d = 0.0                 # the bit's diameter there, mm
        self._moved = False               # the finger moved since it went down (no tap)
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
        self.tap.connect("released", self._released)
        self._pinch = None                # (scale0, pan0, c0, d0) while two fingers are down
        self._pinch_hold = False          # after a pinch: the remaining finger doesn't orbit
        try:
            from ..touch import Touchscreen
            Touchscreen.get().add_listener(self._touches)
        except Exception:                 # no touchscreen device (desktop): mouse wheel zooms
            pass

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

    def set_load(self, by_line, version):
        """The spindle load history to colour by (shown only while show_load is on)."""
        self.load_by_line = by_line
        if version != self.load_version:
            self.load_version = version
            if self.show_load:
                self._cache = None
                self._request_draw(self._live_last is not None)

    def set_show_load(self, on):
        if bool(on) != self.show_load:
            self.show_load = bool(on)
            self._invalidate()

    def set_bits(self, bits, unknown=""):
        """Bit diameters in mm by toolpath tool (Toolpath.tool); leave out the ones not known.
        unknown: names of those, for the note in the corner."""
        if unknown != self.unknown_bits:
            self.unknown_bits = unknown
            self.queue_draw()
        if bits != self.bits:
            self.bits = dict(bits)
            if self.show_width:
                self._refit()

    def set_show_width(self, on):
        if bool(on) != self.show_width:
            self.show_width = bool(on)
            self._refit()

    def _refit(self):
        if self._auto_fit:
            self.fit()
        else:
            self._invalidate()

    def set_envelope(self, lo, hi):
        """Machine travel box in work coordinates (None, None = unknown)."""
        env = None if lo is None else (tuple(lo), tuple(hi))
        if env != self.envelope:
            self.envelope = env
            if self._auto_fit:
                self.fit()
            else:
                self._invalidate()

    def set_stock(self, corners, z0=0.0, z1=0.0):
        """The stock's four (x, y) corners in work coordinates, counter-clockwise from above, and
        its bottom and top Z. corners None = no stock drawn."""
        new = (tuple(corners), z0, z1) if corners else None
        if new != self.stock:
            self.stock = new
            self._refit()

    def set_holes(self, holes, base_z=0.0):
        """Bed holes to draw: [(Hole, work x, work y, screwed, clash)], heads on work Z base_z."""
        key = (tuple((h.id, round(x, 3), round(y, 3), bool(sc), bool(cl))
                     for h, x, y, sc, cl in holes), round(base_z, 3))
        if key != self._holes_key:
            self._holes_key = key
            self.holes, self.holes_z = list(holes), float(base_z)
            self._invalidate()

    def set_usable(self, ids):
        """Holes to draw as usable for a screw (green)."""
        if ids != self.usable:
            self.usable = frozenset(ids)
            self._invalidate()

    def set_move(self, move):
        """Move job: draw the job (x, y) mm from where its zero is; None = off, the view as before."""
        if move is None:
            if self.move is not None:
                self.move = self._layer = self._move_start = None
                self._sliding = False
                self.yaw, self.pitch, self.fit_target = self._view_before
                self._auto_fit = True
                self.fit()
            return
        first = self.move is None
        if first:
            self._view_before = (self.yaw, self.pitch, self.fit_target)
            self._cache = None
            self.yaw, self.pitch = VIEWS["top"]
            self._auto_fit = True
        if first or tuple(move) != self.move:
            self.move = tuple(move)
            if first:
                self.fit()
            self.queue_draw()

    def set_stops(self, stops, bit_d=0.0):
        """Place stock: the places the bit is a stop at, numbered, seen from the top at first;
        None = off, the view as before."""
        if stops == self.stops:
            return
        was, self.stops, self.stop_d = self.stops, stops, bit_d
        if was is None:
            self._view_before = (self.yaw, self.pitch, self.fit_target)
            self.yaw, self.pitch = VIEWS["top"]
            self.fit_target = "job"
        elif stops is None:
            self.yaw, self.pitch, self.fit_target = self._view_before
        if was is None or stops is None:
            self._auto_fit = True
            self.fit()
        self.queue_draw()

    def _draw_stops(self, cr):
        a, b, c, d, e, kx, ky = self._projector()
        z = self.stock[2] if self.stock is not None else 0.0
        cr.select_font_face("Sans", 0, 1)
        cr.set_font_size(26)
        for n, (x, y, now, edge) in enumerate(self.stops):
            px, py = a * x + b * y + kx, c * x + d * y + e * z + ky
            cr.set_source_rgb(*(USABLE_RGB if now else (0.75, 0.8, 0.85)))
            cr.new_path()
            cr.arc(px, py, max(self.stop_d / 2.0 * self.scale, 4.0), 0, 2 * math.pi)
            (cr.fill if now else cr.stroke)()
            # the number on the side away from the job
            dx, dy = px - self.get_allocated_width() / 2, py - self.get_allocated_height() / 2
            far = max(self.stop_d / 2.0 * self.scale, 4.0) + 24
            nx, ny = (0, math.copysign(far, dy)) if edge in ("front", "back") else (math.copysign(far, dx), 0)
            ext = cr.text_extents(str(n + 1))
            cr.move_to(px + nx - ext.width / 2 - ext.x_bearing, py + ny - ext.height / 2 - ext.y_bearing)
            cr.show_text(str(n + 1))

    def hole_at(self, sx, sy, within=28.0):
        """The bed hole drawn nearest screen point (sx, sy), if within `within` px, else None."""
        if not self.holes:
            return None
        a, b, c, d, e, kx, ky = self._projector()
        best, bd = None, within
        for h, x, y, sc, _cl in self.holes:
            z = self.holes_z + (h.head_h if sc else 0.0)
            px, py = a * x + b * y + kx, c * x + d * y + e * z + ky
            dist = math.hypot(px - sx, py - sy)
            if dist <= bd:
                best, bd = h, dist
        return best

    def set_progress(self, line, tool=None, live=False):
        """Done up to file line `line`, tool at work position `tool`. live: a job is running, so
        redraw at most once every LIVE_REDRAW_S (the drawing keeps the cut part; only the new
        segments are drawn)."""
        if not live:
            self._live_last = None
        if line != self.done_line or tool != self.tool:
            self.done_line, self.tool = line, tool
            self._request_draw(live)

    def _request_draw(self, live):
        if not live:
            if self._live_id is not None:
                GLib.source_remove(self._live_id)
                self._live_id = None
            self.queue_draw()
            return
        if self._live_id is not None:
            return                                       # a redraw is already due
        now = self.clock()
        wait = 0.0 if self._live_last is None else self._live_last + LIVE_REDRAW_S - now
        if wait <= 0:
            self._live_last = now
            self.queue_draw()
        else:
            self._live_id = GLib.timeout_add(max(1, int(wait * 1000)), self._live_due)

    def _live_due(self):
        self._live_id = None
        self._live_last = self.clock()
        self.queue_draw()
        return False

    def set_view(self, name):
        self._auto_fit = True
        if name in ("fit", "machine"):
            self.fit_target = "job" if name == "fit" else "machine"
            self.fit()
            return
        self.yaw, self.pitch = VIEWS[name]
        self.fit()

    def fit(self):
        tp = self.tp
        w, h = max(self.get_allocated_width(), 200), max(self.get_allocated_height(), 200)
        self.pan = [0.0, 0.0]
        boxes = []
        if tp is not None and len(tp):
            lo, hi = (tp.lo, tp.hi) if tp.has_cuts else _bounds(tp)
            r = max(self.bits.values(), default=0.0) / 2 if self.show_width else 0.0
            boxes.append(((lo[0] - r, lo[1] - r, lo[2]), (hi[0] + r, hi[1] + r, hi[2])))
        if self.stock is not None:
            pts, z0, z1 = self.stock
            xs, ys = zip(*pts)
            boxes.append(((min(xs), min(ys), z0), (max(xs), max(ys), z1)))
        if self.envelope is not None and (self.fit_target == "machine" or not boxes):
            boxes.append(self.envelope)
        if self.move is not None:                 # the job where it is now, on the whole machine
            mx, my = self.move
            boxes = [((lo[0] + mx, lo[1] + my, lo[2]), (hi[0] + mx, hi[1] + my, hi[2]))
                     for lo, hi in boxes if (lo, hi) != self.envelope]
            if self.envelope is not None:
                boxes.append(self.envelope)
        if not boxes:
            self.center, self.scale = (0.0, 0.0, 0.0), 2.0
            self._invalidate()
            return
        lo = [min(b[0][i] for b in boxes) for i in range(3)]
        hi = [max(b[1][i] for b in boxes) for i in range(3)]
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
        if self.tp is None and self.envelope is None and not self.holes:
            cr.set_source_rgb(0.45, 0.5, 0.55)
            cr.select_font_face("Sans", 0, 0)
            cr.set_font_size(30)
            text = "No file loaded"
            ext = cr.text_extents(text)
            cr.move_to((w - ext.width) / 2, h / 2)
            cr.show_text(text)
            return
        if self.move is not None:
            self._draw_moving(cr, w, h)
            return
        key = (w, h, self.yaw, self.pitch, self.scale, tuple(self.pan),
               self.interacting, self.envelope, id(self.tp), self.show_load,
               self.load_version if self.show_load else 0, self._holes_key, self.stock,
               tuple(sorted(self.bits.items())) if self.show_width else None)
        split = self._split()
        if self._cache is None or self._cache[0] != key or split < self._cache[2]:
            surf = cairo.ImageSurface(cairo.FORMAT_RGB24, max(w, 1), max(h, 1))
            with mainlock.released():            # slow on big files: let the controller be polled
                self._render(cairo.Context(surf), w, h)
            self._cache = [key, surf, split]
        elif split > self._cache[2]:
            # only the segments cut since the last drawing, on top of the cached one
            self._draw_done(cairo.Context(self._cache[1]), self._cache[2], split)
            self._cache[2] = split
        cr.set_source_surface(self._cache[1], 0, 0)
        cr.paint()
        if self.stops is not None:
            cr.set_line_width(2.5)
            self._draw_stops(cr)
        self._draw_tool(cr)
        if self.show_load:
            self._draw_load_legend(cr, w, h)
        if self.show_width and self.tp is not None and self.unknown_bits:
            cr.select_font_face("Sans", 0, 0)
            cr.set_font_size(18)
            cr.set_source_rgb(0.62, 0.67, 0.72)
            cr.move_to(14, h - (76 if self.show_load else 16))
            cr.show_text("Bit size not known: " + self.unknown_bits)

    def _render(self, cr, w, h):
        cr.set_source_rgb(0.05, 0.06, 0.07)
        cr.paint()
        a, b, c, d, e, kx, ky = self._projector()
        tp = self.tp
        if self.envelope is not None:
            self._draw_envelope(cr, a, b, c, d, e, kx, ky)
        if self.stock is not None:
            self._draw_stock(cr, a, b, c, d, e, kx, ky)
        if self.holes:
            self._draw_holes(cr, a, b, c, d, e, kx, ky, screws=False)
        n = len(tp) if tp is not None else 0
        if n:
            self._draw_path(cr, a, b, c, d, e, kx, ky)
        if self.holes:
            self._draw_holes(cr, a, b, c, d, e, kx, ky, screws=True)
        self._draw_origin(cr, a, b, c, d, e, kx, ky)

    def _draw_moving(self, cr, w, h):
        """Move job: the machine and holes where they are, the job's layer shifted to self.move."""
        a, b, c, d, e, kx, ky = self._projector()
        mx, my = self.move
        px, py = a * mx + b * my, c * mx + d * my            # the shift on screen
        key = (w, h, self.scale, tuple(self.pan), self.center, self.interacting, id(self.tp),
               self.show_load, self.load_version if self.show_load else 0, self.stock,
               tuple(sorted(self.bits.items())) if self.show_width else None, self._split())
        lay = self._layer
        if lay is None or lay[0] != key or (
                not lay[4] and not self._sliding and (lay[2], lay[3]) != (px, py)):
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 2 * LAYER_EDGE, h + 2 * LAYER_EDGE)
            to = cairo.Context(surf)
            to.translate(LAYER_EDGE, LAYER_EDGE)
            pan = self.pan
            with mainlock.released():            # slow on big files: let the controller be polled
                self.pan = [pan[0] + px, pan[1] + py]
                try:
                    self._render_job(to)
                    whole = self._job_on_layer(w, h)
                finally:
                    self.pan = pan
            lay = self._layer = [key, surf, px, py, whole]
        if self.envelope is not None:
            self._draw_envelope(cr, a, b, c, d, e, kx, ky)
        cr.set_source_surface(lay[1], round(px - lay[2]) - LAYER_EDGE,
                              round(py - lay[3]) - LAYER_EDGE)
        cr.paint()
        if self.holes:
            self._draw_holes(cr, a, b, c, d, e, kx, ky, screws=False)
            self._draw_holes(cr, a, b, c, d, e, kx, ky, screws=True)
        self._draw_tool(cr)

    def _render_job(self, cr):
        proj = self._projector()
        if self.stock is not None:
            self._draw_stock(cr, *proj)
        if self.tp is not None and len(self.tp):
            self._draw_path(cr, *proj)
        self._draw_origin(cr, *proj)

    def _job_on_layer(self, w, h):
        """True if the whole job, stock and zero are on the layer (the view + LAYER_EDGE)."""
        a, b, c, d, e, kx, ky = self._projector()
        pts = [(0.0, 0.0)] + (list(self.stock[0]) if self.stock is not None else [])
        if self.tp is not None and len(self.tp):
            lo, hi = _bounds(self.tp)
            pts += [(lo[0], lo[1]), (hi[0], hi[1])]
        r = max(self.bits.values(), default=0.0) / 2 * self.scale if self.show_width else 0.0
        edge = max(110.0, r) - LAYER_EDGE         # room for the zero's arrows and wide cuts
        return all(edge <= a * x + b * y + kx <= w - edge and edge <= c * x + d * y + ky <= h - edge
                   for x, y in pts)

    def _speed_groups(self):
        """Segment indices by speed, cached per toolpath."""
        tp = self.tp
        if self._groups is None or self._groups[0] != id(tp):
            self._groups = (id(tp), speed_groups(tp))
        return self._groups[1]

    def _depth_levels(self):
        """Cut segments per speed group, split by height (depth_levels), cached per toolpath."""
        tp = self.tp
        if self._levels is None or self._levels[0] != id(tp):
            groups = self._speed_groups()
            self._levels = (id(tp), {g: depth_levels(tp, [i for i in groups[g] if tp.kind[i]])
                                     for g, _rgb in CUT_RGB})
        return self._levels[1]

    def _travel(self):
        """Fast G1 moves (SPEED_RAPID: travel, usually off the workpiece), cached per toolpath."""
        tp = self.tp
        if self._fast is None or self._fast[0] != id(tp):
            self._fast = (id(tp), {i for i in self._speed_groups()[SPEED_RAPID] if tp.kind[i]})
        return self._fast[1]

    def _segments(self, cr, idx, a, b, c, d, e, kx, ky):
        pts = self.tp.pts
        last = None
        drawn = 0
        for i in idx:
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

    def _bands(self, cr, idx):
        """Segments idx as wide as their bit, in the current colour; returns the ones to draw as
        thin lines instead (bit size not known, or fast G1 travel). The bit's circle seen at this angle is an ellipse, so the path is stroked with
        that as the pen (cairo strokes with the matrix in force at stroke time)."""
        a, b, c, d, e, kx, ky = self._projector()
        cp = math.cos(math.radians(self.pitch))
        if cp < BAND_FLAT:                               # from the side: a pen can't be flat
            yaw = math.radians(self.yaw)
            pen = cairo.Matrix(a, -self.scale * math.sin(yaw) * BAND_FLAT,
                               b, -self.scale * math.cos(yaw) * BAND_FLAT)
        else:
            pen = cairo.Matrix(a, c, b, d)
        pts, tools, bits = self.tp.pts, self.tp.tool, self.bits
        travel = self._travel()
        thin = []
        last = held = width = None                       # held: a point < 1 px on, not drawn yet
        count = 0

        def stroke():
            nonlocal held, count
            if held is not None:
                cr.line_to(*held)
                held = None
            if count:
                cr.save()
                cr.transform(pen)
                cr.set_line_width(width)
                cr.stroke()
                cr.restore()
                count = 0
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for i in idx:
            dia = bits.get(tools[i])
            if not dia or i in travel:
                thin.append(i)
                continue
            if dia != width or count >= BAND_BATCH:
                stroke()
                width, last = dia, None
            j = 6 * i
            x0, y0, z0, x1, y1, z1 = pts[j:j + 6]
            p0 = (a * x0 + b * y0 + kx, c * x0 + d * y0 + e * z0 + ky)
            p1 = (a * x1 + b * y1 + kx, c * x1 + d * y1 + e * z1 + ky)
            end = held or last
            if end is None or abs(end[0] - p0[0]) > 0.5 or abs(end[1] - p0[1]) > 0.5:
                if held is not None:
                    cr.line_to(*held)
                    held = None
                cr.move_to(*p0)
                cr.line_to(*p1)                          # a plunge seen from above: a round dot
                last = p1
                count += 1
            elif abs(last[0] - p1[0]) < 1.0 and abs(last[1] - p1[1]) < 1.0:
                held = p1
            else:
                held = None
                cr.line_to(*p1)
                last = p1
                count += 1
        stroke()
        return thin

    def _done_bands(self, cr, idx):
        """Cuts already run, as wide as the bit, in the order they ran: grey, darker the deeper, so
        each pass shows on top of the one above it. Returns the ones for thin lines."""
        tp = self.tp
        thin, run, level = [], [], None
        for i in idx:
            k = depth_level(tp, i)
            if k != level and run:
                cr.set_source_rgb(*depth_shade(DONE_RGB, level))
                thin += self._bands(cr, run)
                run = []
            level = k
            run.append(i)
        if run:
            cr.set_source_rgb(*depth_shade(DONE_RGB, level))
            thin += self._bands(cr, run)
        return thin

    def _split(self):
        """Number of segments done: those on file lines up to done_line."""
        tp = self.tp
        if tp is None or not self.done_line:
            return 0
        return min(bisect.bisect_right(tp.line, self.done_line), len(tp))

    def _draw_done(self, cr, start, end):
        """Segments start..end-1 just cut, over the cached drawing in the 'already run' colour
        (or the spindle load colours), as _draw_path draws them."""
        tp = self.tp
        kind = tp.kind
        idx = [i for i in range(start, end) if kind[i]]
        if not idx:
            return
        self._draw_cut(cr, idx)

    def _draw_cut(self, cr, idx):
        """Cuts idx in the 'already run' colour, or the spindle load colours."""
        if not idx:
            return
        tp = self.tp
        proj = self._projector()
        wide = self.show_width and not self.interacting
        if self.show_load:
            by_step = {}
            for i in idx:
                load = self.load_by_line.get(tp.line[i])
                by_step.setdefault(-1 if load is None else load_step(load), []).append(i)
            for k in sorted(by_step):                  # no reading (grey) first, heavy cuts on top
                cr.set_source_rgb(*(DONE_RGB if k < 0 else load_color(k)))
                self._lines(cr, self._bands(cr, by_step[k]) if wide else by_step[k], proj)
            return
        if wide:
            idx = self._done_bands(cr, idx)
        cr.set_source_rgb(*DONE_RGB)
        self._lines(cr, idx, proj)

    def _lines(self, cr, idx, proj):
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_width(self._width)
        self._segments(cr, idx, *proj)

    def _draw_path(self, cr, a, b, c, d, e, kx, ky):
        tp = self.tp
        n = len(tp)
        step = max(1, n // INTERACTIVE_SEGMENTS) if self.interacting else 1
        split = self._split()
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        groups = self._speed_groups()
        kind = tp.kind
        # G0 rapids: thin, dashed, yellow
        cr.set_source_rgba(*RAPID_RGB, 0.6)
        cr.set_line_width(1.2)
        cr.set_dash([5, 7])
        self._segments(cr, [i for i in groups[SPEED_RAPID][::step] if not kind[i]],
                       a, b, c, d, e, kx, ky)
        cr.set_dash([])
        # cuts not run yet, by speed; slow ones on top of the main feed. Width follows how close
        # the passes are on screen; while a finger is down the last one is kept (cheaper)
        if not self.interacting:
            self._width = line_width(tp, a, b, c, d, e)
        # darker the deeper (depth_levels), so passes stacked on screen read as layers
        levels = self._depth_levels()
        if self.show_width and not self.interacting:
            for k in reversed(range(DEPTH_LEVELS)):         # deepest on top: the floor that's left
                for g, rgb in CUT_RGB:
                    idx = [i for i in levels[g][k] if i >= split]
                    if idx:
                        cr.set_source_rgb(*(v * BAND_DIM for v in depth_shade(rgb, k)))
                        self._bands(cr, idx)
        cr.set_line_width(self._width)
        for g, rgb in CUT_RGB:
            for k, lv in enumerate(levels[g]):
                idx = [i for i in lv[::step] if i >= split]
                if idx:
                    cr.set_source_rgb(*depth_shade(rgb, k))
                    self._segments(cr, idx, a, b, c, d, e, kx, ky)
        # cuts already run
        if split:
            self._draw_cut(cr, [i for i in range(0, min(split, n), step) if kind[i]])

    def _draw_origin(self, cr, a, b, c, d, e, kx, ky):
        """Work zero: X / Y / Z arrows, 90 px long whatever the zoom, labelled."""
        L = 90.0 / max(self.scale, 1e-6)
        cr.select_font_face("Sans", 0, 1)
        cr.set_font_size(22)
        for (vx, vy, vz), col, name in (((L, 0, 0), (0.95, 0.35, 0.35), "X"),
                                        ((0, L, 0), (0.35, 0.9, 0.45), "Y"),
                                        ((0, 0, L), (0.45, 0.65, 1.0), "Z")):
            ex, ey = a * vx + b * vy + kx, c * vx + d * vy + e * vz + ky
            cr.set_source_rgb(*col)
            cr.set_line_width(3)
            cr.move_to(kx, ky)
            cr.line_to(ex, ey)
            cr.stroke()
            cr.move_to(ex + 4, ey - 4)
            cr.show_text(name)
        cr.arc(kx, ky, 6, 0, 2 * math.pi)
        cr.set_source_rgb(1, 1, 1)
        cr.fill()

    def _draw_envelope(self, cr, a, b, c, d, e, kx, ky):
        """Machine travel: shaded floor (lowest Z) and a dim wireframe box."""
        (x0, y0, z0), (x1, y1, z1) = self.envelope

        def P(x, y, z):
            return a * x + b * y + kx, c * x + d * y + e * z + ky
        floor = [P(x0, y0, z0), P(x1, y0, z0), P(x1, y1, z0), P(x0, y1, z0)]
        cr.set_source_rgba(0.35, 0.4, 0.45, 0.18)
        cr.move_to(*floor[0])
        for p in floor[1:]:
            cr.line_to(*p)
        cr.close_path()
        cr.fill()
        cr.set_source_rgb(0.32, 0.36, 0.4)
        cr.set_line_width(1.5)
        cr.set_dash([])
        corners = {(i, j, k): P((x0, x1)[i], (y0, y1)[j], (z0, z1)[k])
                   for i in (0, 1) for j in (0, 1) for k in (0, 1)}
        for (i, j, k), p in corners.items():
            for q in ((1 - i, j, k), (i, 1 - j, k), (i, j, 1 - k)):
                if q > (i, j, k):
                    cr.move_to(*p)
                    cr.line_to(*corners[q])
        cr.stroke()

    def _draw_stock(self, cr, a, b, c, d, e, kx, ky):
        """The faces turned to the viewer lightly filled; every edge, the hidden ones dimmer."""
        pts, z0, z1 = self.stock
        yaw, pitch = math.radians(self.yaw), math.radians(self.pitch)
        sy, cy, sp, cp = math.sin(yaw), math.cos(yaw), math.sin(pitch), math.cos(pitch)
        bottom = [(a * x + b * y + kx, c * x + d * y + e * z0 + ky) for x, y in pts]
        top = [(a * x + b * y + kx, c * x + d * y + e * z1 + ky) for x, y in pts]
        faces = [(top, cp > 1e-6, 0.20), (bottom, False, 0.0)]
        for i in range(4):
            j = (i + 1) % 4
            nx, ny = pts[j][1] - pts[i][1], pts[i][0] - pts[j][0]      # outward (counter-clockwise)
            seen = -(nx * sy + ny * cy) * sp > 1e-6
            faces.append(([bottom[i], bottom[j], top[j], top[i]], seen, 0.12))
        cr.set_dash([])
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for shown in (False, True):                       # hidden edges first
            for face, seen, fill in faces:
                if seen != shown:
                    continue
                cr.move_to(*face[0])
                for p in face[1:]:
                    cr.line_to(*p)
                cr.close_path()
                if seen:
                    cr.set_source_rgba(*STOCK_RGB, fill)
                    cr.fill_preserve()
                cr.set_source_rgba(*STOCK_RGB, 0.9 if seen else 0.3)
                cr.set_line_width(2.0 if seen else 1.2)
                cr.stroke()

    def _draw_holes(self, cr, a, b, c, d, e, kx, ky, screws):
        """Empty holes (screws=False): thin grey rings of the hole's size on the stock top.
        Screws (screws=True): the head as a short cylinder, orange, red when the job hits it."""
        z0 = self.holes_z
        ring = [(math.cos(t * math.pi / 12), math.sin(t * math.pi / 12)) for t in range(24)]

        def outline(x, y, r, z):
            for k, (cx, sy) in enumerate(ring):
                px, py = x + r * cx, y + r * sy
                p = (a * px + b * py + kx, c * px + d * py + e * z + ky)
                (cr.move_to if k == 0 else cr.line_to)(*p)
            cr.close_path()
        cr.set_dash([])
        if not screws:
            cr.set_line_width(1.5)
            cr.set_source_rgba(0.6, 0.65, 0.7, 0.55)
            for h, x, y, sc, _cl in self.holes:
                if not sc and h.id not in self.usable:
                    outline(x, y, max(h.hole_d / 2.0, 1.0), z0)
                    cr.stroke()
            for h, x, y, sc, _cl in self.holes:
                if not sc and h.id in self.usable:           # as big as the screw's head
                    outline(x, y, max(h.head_d / 2.0, h.hole_d / 2.0, 1.0), z0)
                    cr.set_source_rgba(*USABLE_RGB, 0.3)
                    cr.fill_preserve()
                    cr.set_source_rgb(*USABLE_RGB)
                    cr.set_line_width(2.5)
                    cr.stroke()
            return
        for h, x, y, sc, cl in self.holes:
            if not sc:
                continue
            r, top = max(h.head_d / 2.0, h.hole_d / 2.0, 1.0), z0 + h.head_h
            rgb = (1.0, 0.25, 0.25) if cl else (1.0, 0.62, 0.2)
            cr.set_source_rgba(*rgb, 0.35)
            outline(x, y, r, z0)
            cr.fill()
            cr.set_source_rgb(*rgb)
            outline(x, y, r, top)
            cr.fill_preserve()
            cr.set_line_width(1.5)
            cr.set_source_rgb(0.1, 0.1, 0.1)
            cr.stroke()

    def _draw_load_legend(self, cr, w, h):
        """Bottom-left (the bottom right has the Run screen's Go to start): the green-to-red
        scale of the spindle load colours."""
        bw, bh, x0, y0 = 220, 16, 14, h - 40
        grad = cairo.LinearGradient(x0, 0, x0 + bw, 0)
        for k, rgb in enumerate(LOAD_STOPS):
            grad.add_color_stop_rgb(k / (len(LOAD_STOPS) - 1), *rgb)
        cr.set_source(grad)
        cr.rectangle(x0, y0, bw, bh)
        cr.fill()
        cr.select_font_face("Sans", 0, 0)
        cr.set_font_size(18)
        cr.set_source_rgb(0.62, 0.67, 0.72)
        cr.move_to(x0, y0 - 6)
        cr.show_text("Spindle load  %d %%" % LOAD_LOW)
        text = "%d %%" % LOAD_HIGH
        cr.move_to(x0 + bw - cr.text_extents(text).x_advance, y0 - 6)
        cr.show_text(text)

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

    def _touches(self, touches):
        """ui/touch.py: all fingers on the screen, screen px. Two on the preview = pinch / pan."""
        if not self.get_mapped() or self.tp is None:
            return
        win = self.get_window()
        if win is None:
            return
        _ok, ox, oy = win.get_origin()
        w, h = self.get_allocated_width(), self.get_allocated_height()
        pts = [(x - ox, y - oy) for x, y in touches.values() if 0 <= x - ox < w and 0 <= y - oy < h]
        if len(pts) >= 2:
            (x0, y0), (x1, y1) = pts[:2]
            c, d = ((x0 + x1) / 2, (y0 + y1) / 2), math.hypot(x1 - x0, y1 - y0)
            if self._pinch is None:
                self._slide_undo()
                if getattr(self, "_start", None) is not None:
                    self.yaw, self.pitch = self._start    # undo the orbit the first finger began
                self._pinch = (self.scale, list(self.pan), c, d)
                self._pinch_hold = True
                self._auto_fit = False
                self.interacting = True
            else:
                s0, p0, c0, d0 = self._pinch
                self.scale, self.pan = pinch_view(s0, p0, c0, d0, c, d, (w / 2, h / 2))
            self.queue_draw()
        elif self._pinch is not None:
            self._pinch = None
            self._gesture_end()

    def _drag_begin(self, _g, _x, _y):
        self._moved = False
        self._auto_fit = False
        self._start = (self.yaw, self.pitch)
        self._move_start = self.move
        self.interacting = self.move is None             # sliding shifts the finished drawing
        self._pinch_hold = self._pinch is not None

    def _drag_update(self, g, dx, dy):
        if self.zoom.is_recognized() or self._pinch is not None or self._pinch_hold:
            return
        if not self._moved and math.hypot(dx, dy) < 12:
            return                                       # still a tap
        self._moved = True
        if self.move is not None:
            if self._move_start is not None:
                x0, y0 = self._move_start
                self._sliding = True
                self.move = (x0 + dx / self.scale, y0 - dy / self.scale)
                if self.on_move is not None:
                    self.on_move(*self.move, False)
                self.queue_draw()
            return
        y0, p0 = self._start
        self.yaw = y0 + dx * 0.3
        self.pitch = max(0.0, min(90.0, p0 - dy * 0.3))
        self.queue_draw()

    def _slide_undo(self):
        """A second finger came down: it's a pinch, so the job goes back to where it was."""
        if self._sliding:
            self._sliding = False
            self.move = self._move_start
            if self.on_move is not None:
                self.on_move(*self.move, True)
        self._move_start = None

    def _zoom_begin(self, g, _seq):
        self._slide_undo()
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
        if self._sliding:
            self._sliding = False
            if self.on_move is not None:
                self.on_move(*self.move, True)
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

    def _released(self, _g, n_press, x, y):
        if n_press != 1 or self._moved or self._pinch is not None or self.on_hole is None:
            return
        h = self.hole_at(x, y)
        if h is not None:
            self.on_hole(h)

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
