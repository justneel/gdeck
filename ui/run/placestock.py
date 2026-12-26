"""Place stock (owner, 2026-12-26): put the real stock where the preview shows it, using the bit as a
stop to slide it against. No GTK here.

Three stops, each just outside the stock's edge by the bit's radius: two on the front edge, which
square the stock, and one on the left edge. The back or right edge is used instead when the machine
can't reach past the front or left one.

  - THIS MOVES THE MACHINE, one stop per tap: Z up to the top of its travel, then X / Y. gDeck never
    lowers the bit: something may lie under it, so the user steps Z down beside the stock.
  - The spindle must be off, and X, Y and Z homed. The bit's diameter and the stock's size must be
    known (neither is guessed).
  - An edge that sits at a saved zero (ui/saved_zeros.py) can use what's there, such as a fence, as
    its stop. The bit isn't sent to that edge then: it would come down on the fence. One point on the
    other edge is enough, since the fence squares the stock.
  - It ends by itself, with `notice` saying why, when the work zero, the stock, its rotation or the
    bit changes: the stops belong to the old ones.
  - Nothing is saved: the work zero stays where Move job (or a probe) put it.
"""
import math
from dataclasses import dataclass

from comm import params as PARAMS

from .. import controller

MM_PER_IN = 25.4
TOL = 0.01             # mm: at a saved zero
AT_MM = 0.05           # the bit counts as at a stop when this close


@dataclass(frozen=True)
class Stop:
    name: str          # "front left"
    edge: str          # the stock's edge it touches: front / back / left / right
    x: float           # where the bit's centre goes, machine mm
    y: float


def stops(corners, offset, bit_d, lo, hi, inset, fenced=""):
    """([Stop], None) or (None, message): two on the front edge and one on the left. corners: the stock's four (x, y) in work coordinates,
    counter-clockwise from the front left; offset: the work offset; lo / hi: the machine's X / Y
    travel; inset: how far from the stock's corners the two front stops are (at most a quarter of
    the edge, so they stay well apart). fenced: axes whose edge rests on a fence, "X" (left / right)
    and / or "Y" (front / back): no stops there, and one in the middle of the other edge."""
    pts = [(x + offset[0], y + offset[1]) for x, y in corners]

    def on(edge, i, name_at):
        (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % 4]
        length = math.hypot(x1 - x0, y1 - y0)
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        out = []
        for name, t in name_at(length):
            x = x0 + ux * t + uy * bit_d / 2.0         # (uy, -ux) points away from the stock
            y = y0 + uy * t - ux * bit_d / 2.0
            out.append(Stop(name, edge, x, y))
        return out

    def reach(found):
        return all(lo[0] <= s.x <= hi[0] and lo[1] <= s.y <= hi[1] for s in found)

    def pair(edge, flip):
        def at(length):
            d = min(inset, length / 4.0)
            a, b = (length - d, d) if flip else (d, length - d)
            return [(edge + " left", a), (edge + " right", b)]
        return at

    def middle(edge):
        return lambda length: [(edge, length / 2.0)]
    ends = [[]] if "Y" in fenced else [
        on("front", 0, middle("front") if "X" in fenced else pair("front", False)),
        on("back", 2, middle("back") if "X" in fenced else pair("back", True))]
    sides = [[]] if "X" in fenced else [on("left", 3, middle("left")), on("right", 1, middle("right"))]
    end, side = next((e for e in ends if reach(e)), None), next((s for s in sides if reach(s)), None)
    if end is None or side is None:
        return None, ("The bit can't reach past the stock's %s edges from this position, so it can't be "
                      "a stop. Move the job away from the end of the machine's travel."
                      % ("front and back" if end is None else "left and right"))
    return end + side, None


class PlaceStock:
    def __init__(self, run):
        self.run = run
        self.stops = []                # [] = off
        self.fences = {}               # axis -> (saved zero's name, the stock's edge on it)
        self.offset = (0.0, 0.0)       # the work offset and bit diameter they were made for
        self.bit_d = 0.0
        self.i = None                  # the stop gone to last, None = none yet
        self.notice = ""               # why it ended by itself, shown once
        self._made_for = None          # what the stops were worked out from
        self._leaving = False          # the lift at the end is under way

    def active(self):
        return bool(self.stops)

    # ------------------------------------------------------------ begin / end

    def _basis(self):
        """What the stops depend on, or None while it isn't known."""
        run, st = self.run, self.run.stock()
        off, d = run.move.offset(), run.tooling.current_diameter()
        if run.file is None or st is None or off is None or not d:
            return None
        return (st, round(off[0], 3), round(off[1], 3), round(run.file.rotation, 4), float(d),
                tuple(run.store.get("axis_min_travel")[:3]), tuple(run.store.get("axis_max_travel")[:3]))

    def why_not(self):
        """Why the machine can't move to a stop now, or ''."""
        run, m = self.run, self.run.machine
        if run.running():
            return "A program is running."
        if run.going_to_start():
            return "The machine is moving."
        if run.panel is not None and run.panel.jogging():
            return "Wait for the jog to finish."
        ok, why = run.machine_ready()
        if not ok:
            return why
        if m.status.get("spindle_on") or m.spindle.get("rpm"):
            return "Turn the spindle off first: your hands will be next to the bit."
        return ""

    def can_begin(self):
        """(ok, why)."""
        run = self.run
        if run.file is None:
            return False, "Load a file first (Files)."
        if run.move.active():
            return False, "Finish or cancel Move job first."
        if run.stock() is None:
            return False, "Enter the stock's size first (Stock…)."
        if not run.tooling.current_diameter():
            return False, ("The size of the bit in the spindle isn't known. Set it in Tools: the stops "
                           "are half a bit away from the stock.")
        why = self.why_not()
        if not why and self._basis() is None:
            why = "Waiting for the work offset from the controller."
        return not why, why

    def fences_here(self):
        """{axis: (name, edge)}: edges of the stock that sit at a saved zero now."""
        run, st, off = self.run, self.run.stock(), self.run.move.offset()
        if run.zeros is None or st is None or off is None or run.file.rotation:
            return {}
        out = {}
        for i, (a, edges) in enumerate((("X", ("left", "right")), ("Y", ("front", "back")))):
            name = next((n for n, pos in run.zeros.all()
                         if a in pos and abs(pos[a] - off[i]) <= TOL), None)
            edge = (edges[0] if abs(st.origin[i]) <= TOL else
                    edges[1] if abs(st.origin[i] - st.size[i]) <= TOL else None)
            if name and edge:
                out[a] = (name, edge)
        return out

    def begin(self, fences=None):
        """fences: fences_here(), when they're the stops for their edges. None or a message. Nothing
        moves yet."""
        ok, why = self.can_begin()
        if not ok:
            return why
        run = self.run
        a, b = run.store.get("axis_min_travel"), run.store.get("axis_max_travel")
        found, why = stops(run.stock().corners(run.file.rotation), run.move.offset(),
                           run.tooling.current_diameter(), [min(p) for p in zip(a, b)],
                           [max(p) for p in zip(a, b)], PARAMS.value("place.inset", run.store),
                           "".join(fences or {}))
        if found is None:
            return why
        if not found:
            return ("Push the stock against %s, then clamp or tape it. The bit isn't needed as a stop."
                    % self.fence_text(fences))
        self.fences = dict(fences or {})
        self.stops, self.i, self.notice, self._leaving = found, None, "", False
        self._made_for = self._basis()
        self.offset, self.bit_d = run.move.offset(), run.tooling.current_diameter()
        run.jog_path.paused = True         # stepping down beside the stock isn't a way back to it
        return None

    def end(self, notice=""):
        """Stop guiding. Nothing moves."""
        if not self.active():
            return
        self.stops, self.i, self._leaving = [], None, False
        self.notice = notice
        self.run.jog_path.clear()
        self.run.jog_path.paused = self.run.going_to_start()

    # ------------------------------------------------------------ moving

    def top(self):
        """Machine Z to travel at: the top, short of the switch as parking is."""
        a, b = self.run.store.get("axis_min_travel")[2], self.run.store.get("axis_max_travel")[2]
        return max(a, b) - controller.home_ends(self.run.store)["Z"][1]

    def _lines(self, stop=None):
        k = MM_PER_IN if self.run._units() == "in" else 1.0
        lines = ["G90 G53 G0 Z%.4f" % (self.top() / k)]
        if stop is not None:
            lines.append("G90 G53 G0 X%.4f Y%.4f" % (stop.x / k, stop.y / k))
        return lines

    def go(self, i):
        """Up, then over to stop i. None or why not. Moves the machine."""
        if not self.active():
            return None
        why = self.why_not() or self.run.send_moves(self._lines(self.stops[i]), "Place stock stopped")
        if why:
            return why
        self.i = i
        return None

    def next_stop(self):
        """Index of the stop to go to next, None after the last."""
        n = 0 if self.i is None else self.i + 1 if self.at_stop() else self.i
        return n if n < len(self.stops) else None

    def finish(self):
        """Lift the bit off the stock, then end. None or why not. Moves the machine (Z up only)."""
        why = self.why_not() or self.run.send_moves(self._lines(), "Place stock stopped")
        if why:
            return why
        self._leaving = True
        return None

    def stop(self):
        """Stop the move or jog under way."""
        self._leaving = False
        if self.run.going_to_start():
            self.run.stop_go_to_start()
        elif self.run.panel is not None:
            self.run.panel.stop()

    def moving(self):
        return self.active() and self.run.going_to_start()

    def at_stop(self):
        """The bit is at the stop gone to last (X and Y)."""
        m = self.run.machine
        if self.i is None or m is None or self.moving():
            return False
        s, p = self.stops[self.i], m.status["mpos"]
        return abs(p[0] - s.x) <= AT_MM and abs(p[1] - s.y) <= AT_MM

    def moves_ended(self, ok):
        """RunPanel: the moves sent last finished, or were stopped."""
        if self._leaving:
            self._leaving = False
            if ok:
                self.end("Set Z0 on top of the stock next. If the stock is only a little bigger than "
                         "the job, probe X and Y too.")

    def tick(self):
        """Every UI refresh: ends it when the stops no longer fit."""
        if not self.active() or self.moving():
            return
        m = self.run.machine
        if m is None or m.status["state"] is None:
            self.end("The connection to the controller was lost.")
        elif m.homed is not None and not all(m.homed[:3]):
            self.end("The machine lost its position. Home it, then start Place stock again.")
        elif self._basis() != self._made_for:
            self.end("The work zero, the stock or the bit changed, so the stops no longer fit. Start "
                     "Place stock again.")

    # ------------------------------------------------------------ text

    @staticmethod
    def fence_text(fences):
        """'Left fence (left edge) and Stop (front edge)'."""
        return " and ".join("%s (%s edge)" % f for f in fences.values())

    def text(self):
        """What to do now."""
        if self._leaving:
            return "Lifting the bit…"
        if self.moving():
            return "Moving to point %d. Keep your hands clear." % (self.i + 1)
        if self.i is None:
            n = len(self.stops)
            text = ("The bit goes to %s, and you slide the stock against it. Use a bit with straight "
                    "sides, or a pin. " % ("%d places around the stock" % n if n > 1 else
                                           "the stock's %s edge" % self.stops[0].edge))
            if self.fences:
                text += "Keep the stock against %s all the time. " % self.fence_text(self.fences)
            return text + ("Take the clamps off and slide the stock away a little, so it isn't under "
                           "the first point (%s)." % self.stops[0].name)
        s = self.stops[self.i]
        if not self.at_stop():
            return "The bit isn't at point %d any more. Go there again." % (self.i + 1)
        how = ("If the stock is under the bit, slide it away first. Step Z down until the bit is "
               "beside the %s edge, above the bed. Slide the stock gently against it" % s.edge)
        last = " Then clamp or tape the stock."
        if self.fences:
            return how + ", keeping it against %s.%s" % (self.fence_text(self.fences), last)
        if self.i == 0:
            return how + "."
        if self.i == 1:
            return how + (" without moving it at point 1. Then tap Point 1 to check that it still "
                          "touches there.")
        return how + ", along the %s edge without turning it.%s" % (self.stops[0].edge, last)
