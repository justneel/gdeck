"""Bed holes on the screens (owner, 2026-12-17): the hole file, which holes have a screw in, the
Run screen's clash check and the drill / bore job. No GTK here (tested headless).

  - The hole file is ~/.config/gdeck/holes.json (format: comm/gcode/bedholes.py). Setup >
    Preferences > Bed holes loads one from the job folder (an upload, WebDAV or a USB copy) by
    copying it there. Re-read when it changes on disk.
  - Screws: tap a hole in the Run screen's preview to mark it (settings key bedholes_screwed: hole
    ids, so marks survive a restart and edits to the file that don't move the hole).
  - Heads sit on the workpiece: Z0 on the stock top (default) -> head base at work Z 0; Z0 on the
    bed -> at the stock thickness (Setup). When the loaded file's stock is known (ui/stock.py), its
    top is used instead.
  - Bit size per move: the T of the last M6 (Toolpath.tool) looked up in the tool list, or the
    tool in the spindle for moves before any M6. A bit whose diameter isn't known is checked as
    0 wide and the warning says so (gDeck doesn't guess a size).
"""
import os
import shutil

from comm import params as PARAMS
from comm.gcode import bedholes as BH
from comm.gcode.rotation import turn

from .settings.store import default_dir

FILE_NAME = "holes.json"


def _listdir(d):
    try:
        return sorted(os.listdir(d))
    except OSError:
        return []


def _mtime(p):
    try:
        return os.stat(p).st_mtime
    except OSError:
        return 0.0


class BedHoles:
    def __init__(self, store, tooling, directory=None):
        self.store = store
        self.tooling = tooling
        self.dir = directory or getattr(store, "dir", None) or default_dir()
        self._map = None
        self._sig = None
        self.error = None                 # why the hole file couldn't be read, or None
        self.stock_top = lambda: None     # work Z of the loaded file's stock top, None = not known

    @property
    def path(self):
        return os.path.join(self.dir, FILE_NAME)

    # ------------------------------------------------------------ the file

    def map(self):
        """HoleMap, or None (no file, or it has an error: see .error)."""
        try:
            st = os.stat(self.path)
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            self._map, self._sig, self.error = None, None, None
            return None
        if sig != self._sig:
            self._sig = sig
            try:
                self._map, self.error = BH.HoleMap.load(self.path), None
            except BH.HoleFileError as e:
                self._map, self.error = None, str(e)
        return self._map

    def install(self, src):
        """Check the hole file `src` and copy it in as the one gDeck uses. None or a message."""
        try:
            m = BH.HoleMap.load(src)
        except BH.HoleFileError as e:
            return str(e)
        try:
            os.makedirs(self.dir, exist_ok=True)
            tmp = self.path + ".tmp"
            shutil.copyfile(src, tmp)
            os.replace(tmp, self.path)
        except OSError as e:
            return "Can't copy the hole file: %s" % e.strerror
        self._sig = None
        ids = set(m.by_id)
        self.store.set("bedholes_screwed", [i for i in self.screwed_ids() if i in ids])
        return None

    @staticmethod
    def candidates(dirs):
        """Hole files to offer: *.json in `dirs` and one folder down (USB sticks), newest first."""
        found = []
        for d in dirs:
            for root in [d] + sorted(os.path.join(d, n) for n in _listdir(d)
                                     if os.path.isdir(os.path.join(d, n)) and not n.startswith(".")):
                for n in _listdir(root):
                    p = os.path.join(root, n)
                    if n.lower().endswith(".json") and not n.startswith(".") and os.path.isfile(p):
                        found.append(p)
        return sorted(set(found), key=lambda p: -_mtime(p))

    def remove(self):
        try:
            os.remove(self.path)
        except OSError:
            pass
        self._sig = None
        self.store.set("bedholes_screwed", [])

    def summary(self):
        m = self.map()
        if m is None:
            return self.error or "No hole file"
        heads = sorted({(h.head_d, h.head_h) for h in m.holes})
        text = "%s: %d holes" % (m.name, len(m))
        if len(heads) == 1 and heads[0][0]:
            text += ", heads ⌀%g × %g mm" % heads[0]
        return text

    # ------------------------------------------------------------ screws

    def show(self):
        return bool(self.store.get("bedholes_show"))

    def screwed_ids(self):
        return list(self.store.get("bedholes_screwed") or [])

    def screws(self):
        m = self.map()
        if m is None:
            return []
        return [m.by_id[i] for i in self.screwed_ids() if i in m.by_id]

    def has_screw(self, hole):
        return hole.id in self.screwed_ids()

    def set_screw(self, hole, on):
        ids = [i for i in self.screwed_ids() if i != hole.id]
        if on:
            ids.append(hole.id)
        self.store.set("bedholes_screwed", ids)

    def clear_screws(self):
        self.store.set("bedholes_screwed", [])

    # ------------------------------------------------------------ heights and bits

    def base_z(self):
        """Work Z of the surface the screw heads sit on (the stock top): the loaded file's stock if
        it's known, else Setup's."""
        top = self.stock_top()
        if top is not None:
            return top
        if self.store.get("bedholes_z0") == "bed":
            return float(self.store.get("bedholes_stock_thickness") or 0.0)
        return 0.0

    def bit_diameter(self, tool):
        """Diameter (mm) of toolpath tool `tool` (-1 = the one in the spindle), or None if unknown."""
        tl = self.tooling
        if tool is None or tool < 0:
            return tl.current_diameter()
        if not tl.tracks_diameter():
            return None
        t = tl.tool(tool) if tl.tracks_number() else None
        d = float(t.get("diameter") or 0.0) if t else 0.0
        return d if d > 0 else None

    # ------------------------------------------------------------ the Run screen check

    def check(self, tp, offset, screws=None, near=None):
        """(clashes, unknown tools) for toolpath tp (work coordinates) with work offset (x, y, ..).
        unknown tools: toolpath tool values whose bit diameter isn't known (checked as 0 wide).
        screws: holes to check instead of the marked ones. near: the toolpath's NearHoles, faster
        when only the offset changes (Move job)."""
        if screws is None:
            screws = self.screws()
        if not screws or tp is None or offset is None:
            return [], []
        unknown = []

        def radius(t):
            d = self.bit_diameter(t)
            if d is None:
                unknown.append(t)
                return 0.0
            return d / 2.0
        gap = PARAMS.value("bedholes.clearance", self.store)
        find = near.clashes if near is not None else lambda *a, **k: BH.clashes(tp, *a, **k)
        found = find(screws, offset, radius, base_z=self.base_z(), clearance=gap, z_clearance=gap)
        return found, sorted(set(unknown))

    def clash_text(self, found, unknown, imperial=False):
        if not found:
            if unknown:
                return ("Bit size not known for %s: the marked screws were checked without the "
                        "bit's width. Set it in Tools." % ", ".join(self._tool_name(t) for t in unknown))
            return None
        k, u, d = (25.4, "in", 3) if imperial else (1.0, "mm", 1)
        parts = []
        for c in found[:4]:
            h = c.hole
            where = "machine X%.*f Y%.*f" % (d, h.x / k, d, h.y / k)
            if c.gap <= 0:
                parts.append("Line %d%s hits the screw at %s." % (c.line, self._tool_text(c.tool), where))
            else:
                parts.append("Line %d%s passes %.*f %s from the head of the screw at %s."
                             % (c.line, self._tool_text(c.tool), d, c.gap / k, u, where))
        if len(found) > 4:
            parts.append("… and %d more screws." % (len(found) - 4))
        text = "The job runs into %d screw%s you marked (bit, head and %.*f %s clearance counted):\n" % (
            len(found), "" if len(found) == 1 else "s",
            d, PARAMS.value("bedholes.clearance", self.store) / k, u) + "\n".join(parts)
        if unknown:
            text += ("\nBit size not known for %s: checked without the bit's width. Set it in "
                     "Tools." % ", ".join(self._tool_name(t) for t in unknown))
        return text

    def _tool_name(self, t):
        return "the tool in the spindle" if t is None or t < 0 else "T%d" % t

    def _tool_text(self, t):
        d = self.bit_diameter(t)
        return " (%s%s)" % ("T%d" % t if t is not None and t >= 0 else "tool in the spindle",
                            ", ⌀%g mm" % d if d else ", size not known")

    # ------------------------------------------------------------ drill / bore

    def hole_job(self, hole, offset, rotation_deg, bit_d, hole_d, depth):
        """(lines, kind) of a job making `hole_d` at `hole` (machine position) from the current work
        zero, or raises HoleJobError. The stock rotation turns jobs about X0 Y0 when they run, so
        the centre is turned back by it here to land on the hole."""
        x, y = hole.x - offset[0], hole.y - offset[1]
        if rotation_deg:
            x, y = turn(x, y, -rotation_deg)
        p = lambda k: PARAMS.value(k, self.store)          # noqa: E731
        return BH.make_hole_job(
            x, y, hole_d, depth, bit_d, feed=p("bedholes.feed"), plunge=p("bedholes.plunge"),
            rpm=p("bedholes.rpm"), safe_z=p("bedholes.safe_z"), peck=p("bedholes.peck"),
            helix_pitch=p("bedholes.helix_pitch"),
            title="Hole at machine X%g Y%g, work zero at machine X%.3f Y%.3f"
            % (hole.x, hole.y, offset[0], offset[1]))

    def job_form(self, hole, bit_d, imperial):
        return HoleJobForm(self, hole, bit_d, imperial)


MM_PER_IN = 25.4


class HoleJobForm:
    """The Drill / bore card's values (owner, 2026-12-17: feeds and speeds in inches or mm, with a
    switch). Kept in mm; shown and typed in the card's unit. The feeds, speed, pecks, pitch and safe
    height are Setup > Parameters > Bed holes values: changing one here saves it there, so it's
    remembered for the next hole."""

    # key, label, kind (len / speed / rpm), parameter key (None = this job only)
    FIELDS = (("bit_d", "Bit diameter", "len", None),
              ("hole_d", "Hole diameter", "len", None),
              ("depth", "Depth below Z0", "len", None),
              ("feed", "Feed", "speed", "bedholes.feed"),
              ("plunge", "Plunge feed", "speed", "bedholes.plunge"),
              ("rpm", "Spindle speed", "rpm", "bedholes.rpm"),
              ("peck", "Drill: peck depth", "len", "bedholes.peck"),
              ("helix_pitch", "Bore: depth per turn", "len", "bedholes.helix_pitch"),
              ("safe_z", "Safe height above Z0", "len", "bedholes.safe_z"))
    KIND = {k: kind for k, _l, kind, _p in FIELDS}
    PARAM = {k: p for k, _l, _k, p in FIELDS}
    LABEL = {k: lab for k, lab, _k, _p in FIELDS}

    def __init__(self, bedholes, hole, bit_d, imperial):
        self.bh, self.hole, self.store = bedholes, hole, bedholes.store
        self.job = {"bit_d": bit_d or None, "hole_d": hole.hole_d or None, "depth": None}
        last = self.store.get("bedholes_job_units")
        self.units = last if last in ("mm", "in") else ("in" if imperial else "mm")

    # ------------------------------------------------------------ values (mm)

    def mm(self, key):
        p = self.PARAM[key]
        return PARAMS.value(p, self.store) if p else self.job[key]

    def set_units(self, units):
        self.units = "in" if units == "in" else "mm"
        self.store.set("bedholes_job_units", self.units)

    def _k(self):
        return MM_PER_IN if self.units == "in" else 1.0

    def unit(self, key):
        kind = self.KIND[key]
        if kind == "rpm":
            return "rpm"
        return self.units + ("/min" if kind == "speed" else "")

    def number(self, key):
        """The value as typed in the card's unit ('' if not set)."""
        v = self.mm(key)
        if v is None:
            return ""
        if self.KIND[key] == "rpm":
            return "%d" % round(v)
        d = (4 if self.KIND[key] == "len" else 2) if self.units == "in" else \
            (3 if self.KIND[key] == "len" else 1)
        t = ("%.*f" % (d, v / self._k())).rstrip("0").rstrip(".")
        return "0" if t in ("", "-0") else t

    def text(self, key):
        n = self.number(key)
        return ("%s %s" % (n, self.unit(key))) if n else "Tap to set"

    def set(self, key, value):
        """value in the card's unit. None, or why it isn't taken (nothing changed then)."""
        v = float(value)
        if self.KIND[key] != "rpm":
            v *= self._k()
        p = self.PARAM[key]
        if p is None:
            if v <= 0:
                return "%s must be more than 0." % self.LABEL[key]
            self.job[key] = v
            return None
        par = PARAMS.BY_KEY[p]
        if par.integer:
            v = int(round(v))
        if v < par.lo or v > par.hi:
            k = 1.0 if self.KIND[key] == "rpm" else self._k()
            return "%s must be %s to %s %s." % (self.LABEL[key], _g(par.lo / k), _g(par.hi / k),
                                               self.unit(key))
        why = PARAMS.check(p, v, PARAMS.values(self.store))
        if why:
            return why
        self.store.set(PARAMS.STORE_KEY, PARAMS.with_value(self.store.get(PARAMS.STORE_KEY), p, v))
        return None

    # ------------------------------------------------------------ the job

    def kind(self):
        b, h = self.job["bit_d"], self.job["hole_d"]
        if not b or not h or b > h + 0.01:
            return None
        return "drill" if (h - b) / 2.0 < 0.05 else "bore"

    def problem(self):
        """Why the job can't be made yet, or None."""
        for key, what in (("bit_d", "bit diameter"), ("hole_d", "hole diameter"),
                          ("depth", "depth below Z0")):
            if not self.job[key]:
                return "Set the %s." % what
        if self.kind() is None:
            return "The bit is wider than the hole."
        return None

    def summary(self):
        k = self.kind()
        if k == "drill":
            return "Drills straight down in pecks: the bit is the hole's size."
        if k == "bore":
            return "Bores: a helix down, then a full circle at the depth (the hole is wider than the bit)."
        return self.problem() or ""


def _g(v):
    t = ("%.4f" % v).rstrip("0").rstrip(".")
    return "0" if t in ("", "-0") else t
