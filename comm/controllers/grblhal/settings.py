"""gDeck's machine settings (ui/settings/store.py units) as grblHAL $ settings,
pushed on every connect like the stock push (comm.controllers.rts.settings.connect_settings).

grblHAL keeps its own settings in flash, but pushing them keeps the two firmwares on the same
machine values and lets the Settings screen stay the one place to change them.

Not run against a real controller: the homing values and direction bits in particular must be
checked on the machine.
"""

KEYS = ("axis_reversed", "axis_resolution", "axis_velocity", "axis_acceleration",
        "axis_min_travel", "axis_max_travel", "axis_home_coarse", "axis_home_fine",
        "params")   # Setup > Parameters overrides: pull-off ($27) and parking ($56 / $57)

from ... import params as PARAMS

STATUS_REPORT_MASK = 511 | 1024
N_AXES = 3          # gDeck drives X Y Z (no A axis yet); ganged motors are the board's business


def _f(v):
    s = ("%.4f" % float(v)).rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def setup_settings(v):
    """`v` maps KEYS to store values -> [(number, text)] in a fixed order.

    Units: store lengths mm, speeds mm/min, acceleration mm/min^2 (grblHAL wants mm/s^2), homing
    speeds signed mm/min (the sign is the direction the axis moves to find its switch)."""
    # $10 is grblHAL's report mask, not Grbl 1.1's two bits: 1 left out Pn (switches, probe,
    # E-stop), FS, WCO, Ov, Ln (2026-12-14, no inputs seen on the RTS-2). grblHAL's default 511
    # (MPos, buffer, Ln, FS, Pn, WCO, Ov, PRB, WCO sync) + 1024: the alarm code in the state
    # ("Alarm:17"), so an alarm raised before gDeck connected is known.
    out = [(10, str(STATUS_REPORT_MASK)),
           (13, "0"),           # report in mm
           # Homing: enable (1), single-axis $HX (2), force set origin (8: machine 0 at the
           # switch, so travel limits are the same numbers on every firmware), keep homed over a soft reset (128: our abort resets).
           (22, "139")]
    rev = sum(1 << a for a in range(N_AXES) if v["axis_reversed"][a])
    out.append((3, str(rev)))
    # Homing direction: bit set = toward negative. The store's coarse homing speed is negative when
    # the axis homes toward negative.
    home_neg = sum(1 << a for a in range(N_AXES) if float(v["axis_home_coarse"][a]) < 0)
    out.append((23, str(home_neg)))
    coarse = max(abs(float(v["axis_home_coarse"][a])) for a in range(N_AXES))
    fine = max(abs(float(v["axis_home_fine"][a])) for a in range(N_AXES))
    out += [(24, _f(fine)), (25, _f(coarse)), (27, _f(pull_off(v)))]
    for a in range(N_AXES):
        out.append((100 + a, _f(v["axis_resolution"][a])))
    for a in range(N_AXES):
        out.append((110 + a, _f(v["axis_velocity"][a])))
    for a in range(N_AXES):
        out.append((120 + a, _f(float(v["axis_acceleration"][a]) / 3600.0)))
    for a in range(N_AXES):
        travel = abs(float(v["axis_max_travel"][a]) - float(v["axis_min_travel"][a]))
        out.append((130 + a, _f(travel)))
    # Parking, for "raise the bit when the job pauses on high load" (safety-door command):
    # Z to just under its top (machine 0 with force set origin), back down the last 5 mm at
    # 300 mm/min, like comm.routines.retract.
    out += [(41, "1"), (42, "2"), (56, _f(PARAMS.value("retract.clearance", v))),
            (57, _f(PARAMS.value("retract.feed", v))), (58, "-1"),
            (59, _f(v["axis_velocity"][2]))]
    return out


def pull_off(v):
    """$27: the coarse back-off (Setup > Parameters > Homing, X / Y), where the slow pass
    starts (parking uses it). grblHAL has one value for every axis."""
    return PARAMS.value("home.backoff_xy", v)


def slow_home_limit_s(v):
    """Automatic homing after a parked shutdown (ui/autohome.py) on grblHAL: how long $H may run
    with $25 (seek) slowed to $24 (the slow speed) before gDeck stops it. Per axis, one after the
    other: the slow pass distance (Setup > Parameters > Homing, X / Y or Z) for the search, then
    three pull-off lengths (pull-off, locate, final pull-off), all at $24; plus
    home.auto_grbl_margin_s. Each axis one after the other, whatever homing cycles ($44-$46) the
    build has, so with X and Y in one cycle it allows more than they need."""
    rate = max(abs(float(v["axis_home_fine"][a])) for a in range(N_AXES)) or 1.0
    dist = sum(PARAMS.value("home.fine_z" if a == "Z" else "home.fine_xy", v) + 3 * pull_off(v)
               for a in "XYZ")
    return dist / (rate / 60.0) + PARAMS.value("home.auto_grbl_margin_s", v)


def home_ends(v):
    """{axis: (toward, clearance_mm)}: -1 when the axis homes toward its low end ($23 bit set,
    axis_home_coarse negative), +1 otherwise; clearance = the pull-off pushed as $27."""
    return {a: (-1 if float(v["axis_home_coarse"][i]) < 0 else 1, pull_off(v))
            for i, a in enumerate("XYZ")}


class Lines(list):
    """The $ lines, carrying the store values they came from (GrblMachine.set_setting uses them
    to turn a later Settings-screen change into the $ lines that change)."""
    values = None


def setup_lines(v):
    out = Lines("$%d=%s" % (n, t) for n, t in setup_settings(v))
    out.values = dict(v)
    return out
