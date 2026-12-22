"""Hole / rod center marked by hand, without GTK (unit-tested): for work that doesn't conduct
(wood, plastic).

The guide asks for four points around the circle (right, back, left, front). At each the user
turns the bit by hand and steps it toward the wall until it just stops turning freely, then taps
Mark. After the fourth, the circle through them gives the center (comm/routines/center.py) and the
result is shown: center, diameter (only when the tool diameter is known) and how far the worst
point is off the circle, a warning above hand.fit_warn (Setup > Parameters). More points can be
marked for a better fit, the last one removed, or all of them started again. The points needn't
be exactly right / back / left / front: spread around is enough.

gDeck moves nothing here: the user jogs, and "Set X0 Y0" only sets the zero, from wherever the bit
is (SetCenter). The spindle must be off: Mark and Start refuse while it's on.

A mark is taken only when the machine stands still: no jog moving or queued, and two position
reports in a row that agree. The marks are machine positions, so they are dropped when homing runs,
an axis isn't homed any more, or the tool diameter changes (another bit doesn't lie on the
same circle).
"""
from comm import params as PARAMS
from comm.routines.center import fit_circle
from comm.state import MANUAL_OK, MachState, SysMode

SIDES = ("right", "back", "left", "front")          # the order asked for: once around
ANGLES = (0, 90, 180, 270)                          # degrees, +X right, +Y back
NEEDED = 4                                          # three fit any circle; the fourth checks it
MAX_POINTS = 12
SAME_MM = 0.002                                     # two position reports this close = standing still
Z_SPREAD_MM = 1.0                                   # marks at different heights: say so


class HandCenter:
    def __init__(self, machine, store, tool_diameter):
        self._machine, self.store, self._tool = machine, store, tool_diameter
        self.on = False
        self.rod = False
        self.points = []          # machine (x, y, z)
        self.reading = None       # the last position while a mark waits for two that agree
        self.fit = None           # the result, once NEEDED points are marked (dict)
        self.error = ""           # why the marks gave no center, or why they were dropped
        self.shown = True         # the screen has shown the current result
        self._dia = 0.0

    # ------------------------------------------------------------ start / end

    def why_not(self):
        """Why nothing can be marked now, or ''."""
        m = self._machine()
        if m is None or m.status["state"] is None:
            return "Not connected"
        if m.homed is None or not all(m.homed[:3]):
            return "Home the machine first."
        if m.status.get("spindle_on"):
            return "Turn the spindle off first: you'll be turning the bit by hand."
        if self.moving():
            return "Wait for the jog to finish."
        if m.busy:
            return "Machine busy"
        if m.status["state"] not in MANUAL_OK:
            return "Machine not ready"
        return ""

    def moving(self):
        m = self._machine()
        return m is not None and (getattr(m, "steps_pending", 0) > 0 or (
            m.status["state"] == MachState.SYSTEM_CTRL
            and m.status.get("sysmode") in (SysMode.JOG_DISTANCE, SysMode.JOG_SPEED)))

    def begin(self, rod):
        why = self.why_not()
        if why:
            return why
        self.on, self.rod = True, bool(rod)
        self.restart()
        return None

    def cancel(self):
        self.on = False
        self.restart()

    def restart(self):
        self.points, self.reading, self.fit, self.error, self.shown = [], None, None, "", True
        self._dia = self._tool() or 0.0

    # ------------------------------------------------------------ marking

    def mark(self):
        """Take the bit's position as a point once it stands still. Returns None or a message."""
        why = self.why_not()
        if why:
            return why
        if len(self.points) >= MAX_POINTS:
            return "That's enough points: use the result, or start again."
        self.check()
        self.reading = ()
        self._machine().request_position()
        return None

    def undo(self):
        self.reading = None
        if self.points:
            self.points.pop()
        self._refit()

    def show_result(self):
        self.shown = False

    def on_event(self, kind, info):
        if not self.on:
            return
        if kind == "routine_done" and info.get("name") == "homing":
            self._drop("The machine was homed, so the points were cleared. Mark them again.")
        elif kind in ("error", "aborted"):
            self.reading = None
        elif kind == "mpos" and self.reading is not None:
            if self.why_not():
                self.reading = None
                self.error = "The machine moved while marking. Mark the point again."
                return
            now = tuple(float(v) for v in info["mpos"][:3])
            if self.reading and max(abs(a - b) for a, b in zip(now, self.reading)) <= SAME_MM:
                self.reading = None
                self._add(now)
            else:
                self.reading = now
                self._machine().request_position()

    def check(self):
        """Called on every refresh: drops marks that no longer belong together."""
        if not self.on:
            return
        m = self._machine()
        if self.points and m is not None and m.homed is not None and not all(m.homed[:3]):
            self._drop("The machine lost its position, so the points were cleared. Home it first.")
        dia = self._tool() or 0.0
        if abs(dia - self._dia) > 1e-6:
            if self.points and self._dia > 0:
                self._drop("The tool diameter changed, so the points were cleared. Mark them again "
                           "with this bit.")
            self._dia = dia
            if self.points:
                self._refit()                # it only became known: the size can be shown now

    def _drop(self, why):
        had = bool(self.points)
        self.restart()
        self.error = why if had else ""

    def _add(self, p):
        for i, q in enumerate(self.points):
            if abs(p[0] - q[0]) < 0.01 and abs(p[1] - q[1]) < 0.01:
                self.error = "That's the same spot as point %d. Move to the next side." % (i + 1)
                return
        self.points.append(p)
        self._refit()
        self.shown = len(self.points) < NEEDED

    def _refit(self):
        self.fit, self.error = None, ""
        if len(self.points) < NEEDED:
            return
        try:
            x, y, r, worst = fit_circle(self.points)
        except ValueError as e:
            self.error = str(e)
            return
        size = (2 * r - self._dia if self.rod else 2 * r + self._dia) if self._dia > 0 else None
        if size is not None and size <= 0:
            self.error = ("These points are closer together than the bit is wide, so they can't be "
                          "around a rod. Check the tool diameter, and that this isn't a hole.")
            return
        zs = [p[2] for p in self.points]
        self.fit = {"center": (x, y), "path": 2 * r, "diameter": size, "worst": worst,
                    "warn": worst > PARAMS.value("hand.fit_warn", self.store),
                    "z_spread": max(zs) - min(zs)}

    # ------------------------------------------------------------ text

    def what(self):
        return "rod" if self.rod else "hole"

    def side(self):
        """The side asked for next, or None once the four are marked."""
        n = len(self.points)
        return SIDES[n] if n < NEEDED else None

    def text(self):
        """What to do now."""
        side = self.side()
        if self.reading is not None:
            return "Reading the position…"
        if side is None:
            return ("Tap Show result, or mark more points anywhere around the %s for a better fit."
                    % self.what())
        n = len(self.points)
        how = ("Turn the bit by hand and step it toward the %s side of the %s. Stop where it just "
               "stops turning freely, then tap Mark." % (side, self.what()))
        if n == 0:
            where = ("Spindle off. Lower the bit beside the rod, on its right." if self.rod else
                     "Spindle off. Lower the bit into the hole, below its top edge.")
            return "%s %s Use the smallest step for the last bit." % (where, how)
        back = ("Step away from the rod and go around it to the %s side, at the same height. If you "
                "cross over it, raise Z first." % side if self.rod else
                "Step away from the wall. Keep Z where it is.")
        return back + " " + how

    def result_notes(self):
        """Lines for the result card, below the center."""
        f = self.fit
        out = []
        if f["warn"]:
            out.append("The points don't quite fit one circle. Mark them again or add more, unless "
                       "the %s isn't quite round." % self.what())
        if f["z_spread"] > Z_SPREAD_MM:
            out.append("The points were marked at different heights. That's fine only if the bit "
                       "and the wall are straight.")
        if f["diameter"] is None:
            out.append("Set the tool diameter to see the %s's size. The center doesn't need it."
                       % self.what())
        out.append("Setting X0 Y0 doesn't move the bit." + (
            " Raise Z above the rod before you go to X0 Y0." if self.rod else ""))
        return out
