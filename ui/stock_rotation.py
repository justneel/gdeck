"""The measured stock rotation (Probe > Stock rotation), without GTK (unit-tested).

What it is: the angle the stock sits at on the bed, measured with two touches on one edge
(comm/routines/angle.py). Jobs are turned by it about the work zero X0 Y0 before they're sent
(comm/gcode/rotation.py, the same as a G68 at the start of the job), so the cut lines up with the
stock. The owner confirms every measured angle; above probe.angle_warn (Setup > Parameters) the
confirmation is a warning, never a refusal.

Lifetime: like a work offset (owner, 2026-12-16). Stored in the settings ("stock_rotation"), so a
restart keeps it, together with the X / Y work offset it belongs to. It ends when:
  - a new X or Y zero is set (Machine screen Zero / Zero XY / Zero all, any X / Y / hole probe:
    they call clear()), or the active X / Y work offset changes any other way (G10 in MDI or a
    macro, another work offset, a controller that lost it): check() compares and clears, but only
    once X and Y are homed (owner, 2026-12-18: at power-on, before homing, the controller's
    offset isn't the one it keeps, and the rotation was cleared though the zero came back);
  - the owner taps Clear (Run screen / Probe screen, with a confirmation);
  - a new angle is confirmed (it replaces the old one, it doesn't add).
A new Z zero keeps it.

Setup > General > Probe > "Stock rotation" (stock_rotation_enabled, on by default) turns the
feature off: nothing is shown and angle() is 0 (a stored angle stays, unused, until cleared).

The Work DRO ignores it (machine axes, owner's choice). Step jogs can follow it (Machine screen
checkbox, off by default, reset whenever the angle changes); joystick jogs never do.
"""
import math

from comm import params as PARAMS

OFFSET_TOL = 0.001          # mm: a work offset change smaller than this is the same zero


class StockRotation:
    def __init__(self, store):
        self.store = store
        self.version = 0          # bumps on every change (screens re-check the loaded job)
        self.last_cleared = ""    # why it was last cleared automatically (shown once), or ""
        self.jog_follows = False  # Machine screen step jogs turn with it (checkbox, default off)

    # ------------------------------------------------------------ reading

    def enabled(self):
        return bool(self.store.get("stock_rotation_enabled"))

    def _data(self):
        d = self.store.get("stock_rotation")
        return d if isinstance(d, dict) and "deg" in d else None

    def active(self):
        return self.enabled() and self._data() is not None

    def angle(self):
        """Degrees, counter-clockwise positive (G68 R); 0 when none or the feature is off."""
        d = self._data()
        return float(d["deg"]) if d is not None and self.enabled() else 0.0

    def info(self):
        """{'deg', 'edge', 'span'} of the active rotation, or None."""
        return self._data() if self.enabled() else None

    def warn_limit(self):
        return PARAMS.value("probe.angle_warn", self.store)

    def is_large(self, deg):
        return abs(deg) > self.warn_limit()

    # ------------------------------------------------------------ changing

    def set(self, deg, edge, span_mm, work_offset):
        """A confirmed measurement. work_offset: the machine's active offset (x, y, ...) mm, or
        None if not known (then only clear() ends it)."""
        off = [round(float(v), 4) for v in work_offset[:2]] if work_offset is not None else None
        self.store.set("stock_rotation", {"deg": round(float(deg), 4), "edge": edge,
                                          "span": round(float(span_mm), 2), "offset": off})
        self.last_cleared = ""
        self._changed()

    def clear(self, why=""):
        """Returns True if there was one to clear."""
        if self._data() is None:
            return False
        self.store.set("stock_rotation", {})
        self.last_cleared = why
        self._changed()
        return True

    def _changed(self):
        self.version += 1
        self.jog_follows = False

    def check(self, machine):
        """Called often: clears the rotation when the active X / Y work offset is no longer the
        one it was measured with. Returns True if it cleared it."""
        d = self._data()
        if d is None or machine is None:
            return False
        off = getattr(machine, "work_offset", None)
        if off is None:
            return False
        homed = getattr(machine, "homed", None)
        if not homed or not all(homed[:2]):
            return False             # not homed yet: the offset may not be the kept one
        if d.get("offset") is None:                  # measured before the offset was known
            d["offset"] = [round(float(v), 4) for v in off[:2]]
            self.store.set("stock_rotation", d)
            return False
        if any(abs(float(off[i]) - float(d["offset"][i])) > OFFSET_TOL for i in (0, 1)):
            return self.clear("A new X or Y zero was set.")
        return False

    # ------------------------------------------------------------ text

    @staticmethod
    def fmt(deg):
        return "%.3f°" % deg

    @staticmethod
    def direction(deg):
        if abs(deg) < 0.0005:
            return "square"
        return "counter-clockwise" if deg > 0 else "clockwise"

    def chip_text(self):
        """Top bar: '↻ 0.412°', or '' when none."""
        return ("↻ " + self.fmt(self.angle())) if self.active() else ""

    def banner_text(self):
        return "Stock rotation accounted for: %s" % self.fmt(self.angle())

    def zero_note(self):
        """Extra line for an X / Y zero confirmation, or ''."""
        if not self.active():
            return ""
        return "This also clears the stock rotation (%s)." % self.fmt(self.angle())

    # ------------------------------------------------------------ jogging

    def turn_step(self, dx, dy):
        """A step jog (display units) turned with the stock when the checkbox is on."""
        if not (self.jog_follows and self.active()) or (not dx and not dy):
            return dx, dy
        a = math.radians(self.angle())
        c, s = math.cos(a), math.sin(a)
        return dx * c - dy * s, dx * s + dy * c
