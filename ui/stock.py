"""The stock of the loaded file on the screens (owner, 2026-12-26). No GTK here (tested headless).

  - The size and the work zero's place on it come from the file's STOCK/BLOCK comment
    (comm/gcode/stock.py), or from what was typed in on the Run screen's Stock... card.
  - What was typed in wins over the file's comment, is kept per file (settings key stock_entries,
    by path) and stays until it's removed on the card. The card and the file info say which is used.
  - Nothing is guessed: without either there is no stock, and nothing is drawn or checked.
"""
from comm.gcode import stock as S

MM_PER_IN = 25.4
KEEP = 100                         # files remembered, newest last


class StockEntries:
    """What was typed in, per file."""

    def __init__(self, store):
        self.store = store

    def _all(self):
        return [e for e in (self.store.get("stock_entries") or [])
                if isinstance(e, list) and len(e) == 3]

    def get(self, path):
        for p, size, origin in self._all():
            if p == path:
                return S.make(size, origin)
        return None

    def set(self, path, stock):
        """stock None = forget it."""
        rest = [e for e in self._all() if e[0] != path]
        if stock is not None:
            rest.append([path, [round(v, 5) for v in stock.size], [round(v, 5) for v in stock.origin]])
        self.store.set("stock_entries", rest[-KEEP:])


def text(stock, imperial):
    """"100 × 50 × 18 mm"."""
    k, u, d = (MM_PER_IN, "in", 3) if imperial else (1.0, "mm", 2)
    return " × ".join(_trim("%.*f" % (d, v / k)) for v in stock.size) + " " + u


def _trim(t):
    t = t.rstrip("0").rstrip(".") if "." in t else t
    return "0" if t in ("", "-0") else t


class StockForm:
    """The Stock... card's values: mm inside, shown and typed in the card's unit. The zero is picked
    as one of nine points on the stock (and its top or bottom), or typed. A picked point stays that
    point when the size changes; a typed one keeps its distance."""

    FIELDS = (("sx", "Size in X"), ("sy", "Size in Y"), ("sz", "Thickness"),
              ("ox", "X0 from the left edge"), ("oy", "Y0 from the front edge"),
              ("oz", "Z0 above the stock's bottom"))
    LABEL = dict(FIELDS)
    KEYS = tuple(k for k, _l in FIELDS)
    SPOTS = (0.0, 0.5, 1.0)

    def __init__(self, stock, units):
        self.units = "in" if units == "in" else "mm"
        self.size = list(stock.size) if stock else [None] * 3
        self.origin = list(stock.origin) if stock else [None] * 3
        self.spot = [self._spot_of(i) for i in range(3)]       # fraction of the size, None = typed

    def _spot_of(self, i):
        s, o = self.size[i], self.origin[i]
        if s is None or o is None:
            return None
        for f in self.SPOTS:
            if abs(o - f * s) < 0.0005:
                return f
        return None

    def _k(self):
        return MM_PER_IN if self.units == "in" else 1.0

    def set_units(self, units):
        self.units = "in" if units == "in" else "mm"

    def number(self, key):
        i = self.KEYS.index(key)
        v = (self.size + self.origin)[i]
        return "" if v is None else _trim("%.*f" % (4 if self.units == "in" else 3, v / self._k()))

    def text(self, key):
        n = self.number(key)
        return "%s %s" % (n, self.units) if n else "Tap to set"

    def set(self, key, value):
        """value in the card's unit. None, or why it isn't taken (nothing changed then)."""
        i, mm = self.KEYS.index(key), float(value) * self._k()
        if i < 3:
            if mm <= 0:
                return "%s must be more than 0." % self.LABEL[key]
            self.size[i] = mm
            if self.spot[i] is not None:
                self.origin[i] = self.spot[i] * mm
        else:
            i -= 3
            self.origin[i] = mm
            self.spot[i] = self._spot_of(i)
        return None

    def pick(self, axis, f):
        """Zero at fraction f of the stock along axis 0..2 (works before the size is known)."""
        self.spot[axis] = f
        if self.size[axis] is not None:
            self.origin[axis] = f * self.size[axis]

    def problem(self):
        for i, what in enumerate(("size in X", "size in Y", "thickness")):
            if self.size[i] is None:
                return "Set the stock's %s." % what
        if self.origin[0] is None or self.origin[1] is None:
            return "Pick where X0 Y0 is on the stock."
        if self.origin[2] is None:
            return "Pick where Z0 is."
        return None

    def stock(self):
        return None if self.problem() else S.make(self.size, self.origin)
