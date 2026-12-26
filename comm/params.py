"""gDeck's parameter table: the numbers that used to be fixed in the code (probe back-offs, homing
overtravel, retract heights, timeouts, ...), now changeable in Setup > Parameters.

Each Param has a default (the old hard-coded value, so nothing changes until someone edits it),
a unit, an allowed range and a group. Only values that differ from the default are stored
(settings key "params": {key: value}), so a later default change reaches every machine that
never touched it.

Units: "mm" and "mm/min" are stored in mm and shown in the display units; "s", "min", "%",
"rpm", "x" (a count) are shown as they are.

Reading a value:
  value(key, settings)   settings: anything with .get("params") (ui Store, a dict); routines and
                         UI code that hold the store use this.
  value(key)             the process-wide copy set by configure() (the G-code layer and other code
                         that has no store). ui/app.py calls configure() at start and on change.

Left out on purpose (not machine behaviour, or fixed by the hardware / protocol): unit
conversions, USB timings and buffer sizes, flash addresses, colours and animation sizes, Grbl /
RTS protocol numbers.

stdlib only (comm/ runs on the Pi's Python 3.11 with no extra packages).
"""
from collections import namedtuple

STORE_KEY = "params"

Param = namedtuple("Param", "key default unit lo hi group label hint integer")


def _p(key, default, unit, lo, hi, group, label, hint, integer=False):
    return Param(key, default, unit, lo, hi, group, label, hint, integer)


GROUPS = ("Probing", "Hole center", "Rod center", "Center by hand", "Homing",
          "Tool setter and tool change", "Spindle", "Load pause", "G-code", "Stock", "Bed holes", "Screens and files")

PARAMS = (
    # ---------------------------------------------------------------- comm/routines/probing.py
    _p("probe.backoff", 2.0, "mm", 0.2, 20.0, "Probing", "Back-off before the slow touch",
       "After the fast touch the bit backs off this far, then touches again slowly (X, Y and Z)."),
    _p("probe.backoff_speed", 0.0, "mm/min", 0.0, 5000.0, "Probing", "Back-off speed",
       "How fast the bit backs off after the fast touch, before the slow touch (X, Y, Z and "
       "hole center), as a normal feed move. 0 = the controller's rapid rate (the old "
       "behaviour). It never changes the controller's rapid rate."),
    _p("probe.return_speed", 0.0, "mm/min", 0.0, 10000.0, "Probing", "Speed of the moves after the touch",
       "The moves right after the slow touch, still next to the surface: in a hole the move back "
       "to the start and to the center, and the back-off after X / Y is set. A normal feed move; "
       "0 = the controller's rapid rate. It never changes the controller's rapid rate."),
    _p("probe.min_backoff", 0.2, "mm", 0.05, 2.0, "Probing", "Smallest back-off",
       "The back-off is the lesser of the back-off setting and how far the bit travelled before "
       "it touched, but never less than this (so a touch right at the start still backs off)."),
    _p("probe.fine_distance", 2.5, "mm", 0.3, 25.0, "Probing", "Slow touch search distance",
       "How far the slow touch searches. Must be more than the back-off."),
    _p("probe.xy_raise", 5.0, "mm", 0.0, 50.0, "Probing", "Lift before moving out",
       "After touching Z, the bit lifts this far before moving out past the edge for X / Y."),
    _p("probe.xy_clearance", 20.0, "mm", 2.0, 100.0, "Probing", "Move out past the edge",
       "How far past the edge (plus the tool radius) the bit goes before lowering for X / Y."),
    _p("probe.block_depth", 10.0, "mm", 1.0, 50.0, "Probing", "Touch depth on the block",
       "How far below the block's top the bit goes for the X / Y touches."),
    _p("probe.workpiece_depth", 8.0, "mm", 1.0, 50.0, "Probing", "Touch depth on the workpiece",
       "How far below the workpiece's top the bit goes for the X / Y touches (no block)."),
    _p("probe.y_inset", 15.0, "mm", 0.0, 100.0, "Probing", "Move along X before the Y touch",
       "After X, the bit moves this far (plus the tool diameter) along X so it touches the Y face."),
    _p("probe.side_backoff", 5.0, "mm", 0.5, 50.0, "Probing", "Back-off after setting X / Y",
       "After X or Y is set, the bit moves this far away from the face."),
    _p("probe.safe_z", 10.0, "mm", 0.0, 100.0, "Probing", "Height above the touched surface at the end",
       "Every probe run ends with the bit at least this far above what it touched: Z zero on a "
       "workpiece, the top of the probe block on a block (never lowered)."),
    _p("probe.angle_warn", 2.0, "°", 0.1, 45.0, "Probing", "Stock rotation warning above",
       "A measured stock rotation larger than this is shown as a warning (a touch may have missed "
       "the edge). It can still be used."),
    _p("probe.unset_z_raise", 10.0, "mm", 0.0, 100.0, "Probing", "Lift at the end if Z isn't set",
       "X or Y alone with no Z zero set: the bit lifts this far from where it is at the end."),
    _p("probe.move_timeout", 5.0, "s", 1.0, 120.0, "Probing", "Short move time limit",
       "Time allowed for each short positioning move of a probe run before it fails."),
    # ---------------------------------------------------------------- comm/routines/hole.py
    _p("hole.min_gap", 3.0, "mm", 0.5, 50.0, "Hole center", "Smallest gap around the bit",
       "Hole diameter minus tool diameter must be at least this."),
    _p("hole.backoff", 2.0, "mm", 0.2, 20.0, "Hole center", "Back-off from the wall",
       "Back-off before the slow touch in holes wider than the small-hole gap."),
    _p("hole.small_gap", 8.0, "mm", 0.5, 100.0, "Hole center", "Small-hole gap",
       "Holes with less gap than this around the bit use the small back-off."),
    _p("hole.small_backoff", 1.0, "mm", 0.1, 20.0, "Hole center", "Back-off in small holes", ""),
    _p("hole.fine_extra", 0.5, "mm", 0.1, 10.0, "Hole center", "Slow touch extra distance",
       "The slow touch searches the back-off plus this."),
    _p("hole.move_timeout", 10.0, "s", 1.0, 120.0, "Hole center", "Return move time limit",
       "Time allowed to return to the start point / move to the center."),
    # ---------------------------------------------------------------- comm/routines/rod.py
    _p("rod.clearance", 10.0, "mm", 2.0, 100.0, "Rod center", "Move out past the rod",
       "How far past the rod's side (plus the tool radius) the bit goes before lowering beside it. "
       "Also how far off the middle the bit may start."),
    _p("rod.depth", 8.0, "mm", 1.0, 100.0, "Rod center", "Touch depth on the rod",
       "How far below the rod's top the bit goes to touch its sides."),
    _p("rod.raise", 5.0, "mm", 0.5, 50.0, "Rod center", "Lift between sides",
       "How far above the rod's top the bit crosses from one side to the other."),
    _p("rod.top_search", 25.0, "mm", 1.0, 200.0, "Rod center", "Search for the top",
       "How far down the bit searches for the rod's top before it gives up."),
    # ---------------------------------------------------------------- ui/probe/hand.py
    _p("hand.fit_warn", 0.1, "mm", 0.005, 5.0, "Center by hand", "Warn when a point is off by",
       "Points marked by hand should lie on one circle. If one is further off than this, the "
       "result is shown as a warning. It can still be used."),
    # ---------------------------------------------------------------- homing (controllers that home step by step)
    _p("home.overtravel_xy", 25.0, "mm", 0.0, 200.0, "Homing", "X / Y search past the travel",
       "The fast pass searches the whole travel plus this for the switch or stall."),
    _p("home.overtravel_z", 5.0, "mm", 0.0, 200.0, "Homing", "Z search past the travel", ""),
    _p("home.backoff_xy", 5.0, "mm", 0.5, 50.0, "Homing", "X / Y back-off after the fast pass",
       "Also where parking near home stops, and the homing pull-off on controllers that home "
       "by themselves."),
    _p("home.backoff_z", 5.0, "mm", 0.5, 50.0, "Homing", "Z back-off after the fast pass", ""),
    _p("home.fine_xy", 15.0, "mm", 1.0, 100.0, "Homing", "X / Y slow pass distance",
       "How far the slow pass searches. Must be more than the back-off."),
    _p("home.fine_z", 15.0, "mm", 1.0, 100.0, "Homing", "Z slow pass distance", ""),
    _p("home.switch_backoff_xy", 10.0, "mm", 0.5, 100.0, "Homing", "X / Y off a pressed switch",
       "Homing that starts with a switch pressed first moves this far off it (switch machines)."),
    _p("home.switch_backoff_z", 10.0, "mm", 0.5, 100.0, "Homing", "Z off a pressed switch", ""),
    _p("home.xy_clearance", 20.0, "mm", 1.0, 200.0, "Homing", "X and Y together: stop short by",
       "Re-homing with X and Y together moves both to this far from the home end first."),
    _p("home.xy_speed_pct", 50.0, "%", 5.0, 100.0, "Homing", "X and Y together: speed",
       "Share of the slower axis's maximum speed for that move."),
    _p("home.auto_countdown_s", 7.0, "s", 3.0, 60.0, "Homing", "Automatic homing countdown",
       "After a parked shutdown (Setup > Preferences > Power): time to cancel before it homes.",
       integer=True),
    _p("home.auto_grbl_margin_s", 3.0, "s", 0.0, 60.0, "Homing",
       "Automatic homing with a time limit: extra time",
       "On controllers that home by themselves, gDeck stops automatic homing (soft reset) once it "
       "runs longer than the slow passes should take plus this."),
    _p("home.auto_settle_s", 2.0, "s", 0.0, 60.0, "Homing", "Automatic homing: ready for",
       "The countdown starts once the machine has been ready (VFD answering) this long."),
    _p("home.timeout_margin", 10.0, "s", 1.0, 120.0, "Homing", "Extra time per move",
       "Each homing move may take its travel time at the set speed plus this."),
    # ---------------------------------------------------------------- toolset.py / toolchange.py
    _p("toolset.backoff", 2.0, "mm", 0.2, 20.0, "Tool setter and tool change",
       "Tool setter back-off", "After the fast touch the bit goes back up to this far above the "
       "trip point, then touches again slowly."),
    _p("toolchange.position_tol", 0.05, "mm", 0.001, 5.0, "Tool setter and tool change",
       "Already at the change position within",
       "Closer than this to the tool change position: no move and no warning."),
    _p("toolchange.pick_delay_s", 5.0, "s", 0.0, 60.0, "Tool setter and tool change",
       "Tool list appears after", "Once the machine is at the change position the card first "
       "shows only the animation; the list of tools to pick from comes this long after."),
    _p("tool.max_diameter", 100.0, "mm", 1.0, 500.0, "Tool setter and tool change",
       "Largest tool diameter", "Tool diameters above this are refused as typing mistakes."),
    # ---------------------------------------------------------------- comm/routines/__init__.py
    _p("spindle.ready_pct", 90.0, "%", 10.0, 100.0, "Spindle", "Reverse spin: at speed from",
       "Probing with reverse spin waits until the spindle reports this share of the set speed."),
    _p("spindle.timeout", 20.0, "s", 2.0, 120.0, "Spindle", "Spin up / down time limit",
       "Time allowed for the spindle to reach speed or to stop during a routine."),
    # ---------------------------------------------------------------- retract.py, ui/run/logic.py
    _p("retract.clearance", 5.0, "mm", 0.5, 50.0, "Load pause", "Slow approach height",
       "Going back into the cut: rapid to this far above the spot, the rest at the approach feed."),
    _p("retract.feed", 300.0, "mm/min", 10.0, 5000.0, "Load pause", "Approach feed", ""),
    _p("retract.speed_tol_pct", 5.0, "%", 1.0, 50.0, "Load pause", "Spindle back up to speed within",
       "The bit goes back down once the spindle is this close to its old speed."),
    _p("load.hold_s", 0.5, "s", 0.0, 30.0, "Load pause", "Load must stay high for",
       "The job pauses only when the load stays at / over the limit this long (not one spike)."),
    _p("load.spinup_pct", 90.0, "%", 10.0, 100.0, "Load pause", "Ignore load until spindle at",
       "The load isn't checked while the spindle is below this share of its speed (spin-up)."),
    # ---------------------------------------------------------------- comm/gcode
    _p("gcode.peck_clearance", 0.254, "mm", 0.01, 10.0, "G-code", "G73 / G83 peck clearance",
       "G83 rapids back down to this far above the last depth; G73 backs off this much."),
    _p("gcode.final_pass_min_flat", 50.0, "%", 1.0, 100.0, "G-code", "Deeper final pass: flat share",
       "A cut gets the deeper final pass only if this share of its XY travel is at its lowest Z."),
    _p("gcode.rapid_margin", 1.0, "mm", 0.0, 50.0, "G-code", "Restore rapids: height above cuts",
       "Restoring rapid moves: across moves turn into G0 only this far or more above the "
       "program's highest cut and plunge start. Straight-up moves always do."),
    # ---------------------------------------------------------------- ui
    # ---------------------------------------------------------------- comm/gcode/stock.py
    _p("stock.overcut", 1.0, "mm", 0.0, 50.0, "Stock", "Cut below the stock before warning",
       "Cutting a little below the stock is normal, to get all the way through. The Run screen warns "
       "when a job cuts deeper below it than this. Only checked when the stock's size is known."),
    # ---------------------------------------------------------------- ui/run/placestock.py
    _p("place.inset", 20.0, "mm", 1.0, 500.0, "Stock", "Place stock: stops from the corners",
       "Place stock puts its two stops along the front edge this far in from the stock's corners, "
       "but at most a quarter of the edge. Further apart squares the stock better."),
    # ---------------------------------------------------------------- comm/gcode/bedholes.py
    _p("bedholes.clearance", 2.0, "mm", 0.0, 50.0, "Bed holes", "Clearance from the screw head",
       "Run screen warning: a move clashes with a marked screw when the bit gets closer than "
       "this to the screw's head, beside it (bit radius and head radius added) or above it."),
    _p("bedholes.safe_z", 5.0, "mm", 1.0, 100.0, "Bed holes", "Drill / bore: safe height",
       "Height above Z0 the made drill / bore job moves at between holes and at the end."),
    _p("bedholes.feed", 500.0, "mm/min", 10.0, 10000.0, "Bed holes", "Drill / bore: feed",
       "Cutting feed of the bore's helix and circle."),
    _p("bedholes.plunge", 200.0, "mm/min", 10.0, 5000.0, "Bed holes", "Drill / bore: plunge feed",
       "Feed going down when drilling."),
    _p("bedholes.peck", 2.0, "mm", 0.1, 50.0, "Bed holes", "Drill: peck depth",
       "Drilling goes down this far, lifts out to clear chips, and goes on."),
    _p("bedholes.helix_pitch", 0.5, "mm", 0.05, 10.0, "Bed holes", "Bore: depth per turn",
       "How far the bore's helix goes down on each turn."),
    _p("bedholes.rpm", 18000, "rpm", 0, 60000, "Bed holes", "Drill / bore: spindle speed",
       "Spindle speed of the made job (M3). 0 = the job doesn't start the spindle.", True),
    _p("idle.countdown_s", 30.0, "s", 5.0, 600.0, "Screens and files", "Power-off countdown",
       "Auto power-off counts down this long before shutting down.", integer=True),
    _p("files.settle_s", 3.0, "s", 0.0, 60.0, "Screens and files", "File still being copied for",
       "A file changed less than this long ago isn't loaded yet (it may still be copying)."),
    _p("web.wait_alert_s", 60.0, "s", 5.0, 3600.0, "Screens and files", "Repeat waiting alert after",
       "The web page alerts again about a tool change still waiting after this long."),
    _p("mdi.history", 20, "x", 1, 200, "Screens and files", "MDI lines remembered", "",
       integer=True),
)

BY_KEY = {p.key: p for p in PARAMS}

# (a, b): a must be less than b (same unit), checked when either changes.
LESS_THAN = (("probe.backoff", "probe.fine_distance"),
             ("home.backoff_xy", "home.fine_xy"),
             ("home.backoff_z", "home.fine_z"),
             ("hole.small_backoff", "hole.backoff"))

_current = {}


def configure(overrides):
    """Set the process-wide overrides (the store's "params" value)."""
    global _current
    _current = clean(overrides)


def overrides(settings=None):
    if settings is None:
        return _current
    try:
        got = settings.get(STORE_KEY)
    except (KeyError, AttributeError):
        return {}
    return got if isinstance(got, dict) else {}


def value(key, settings=None):
    """The parameter's value: the override if there is a valid one, else the default."""
    p = BY_KEY[key]
    v = overrides(settings).get(key)
    if v is None:
        return p.default
    try:
        v = int(round(float(v))) if p.integer else float(v)
    except (TypeError, ValueError):
        return p.default
    return v if p.lo <= v <= p.hi else p.default


def values(settings=None):
    return {p.key: value(p.key, settings) for p in PARAMS}


def check(key, v, current=None):
    """None if `v` (stored units) is allowed for `key`, else why not. current: the other values
    (values()) for the cross checks."""
    p = BY_KEY[key]
    if not p.lo <= v <= p.hi:
        return "%s must be %s to %s." % (p.label, _g(p.lo), _g(p.hi))
    cur = dict(current or {p.key: p.default for p in PARAMS})
    cur[key] = v
    for a, b in LESS_THAN:
        if key in (a, b) and not cur[a] < cur[b]:
            return "%s must be less than %s." % (BY_KEY[a].label, BY_KEY[b].label.lower())
    return None


def with_value(over, key, v):
    """New overrides dict with key set to v (a default value removes the entry)."""
    out = dict(over or {})
    p = BY_KEY[key]
    if abs(float(v) - float(p.default)) < 1e-9:
        out.pop(key, None)
    else:
        out[key] = int(v) if p.integer else float(v)
    return out


def clean(over):
    """Only known keys with numbers: unknown / broken entries are dropped."""
    out = {}
    for k, v in (over or {}).items():
        if k in BY_KEY and isinstance(v, (int, float)) and not isinstance(v, bool):
            out[k] = v
    return out


def _g(v):
    return ("%.4f" % v).rstrip("0").rstrip(".")
