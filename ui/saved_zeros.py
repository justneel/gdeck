"""Saved zeros (owner, 2026-12-26): X / Y work zeros kept under a name, to set again without
probing. For a fence or stop that always goes back to the same place, such as a bar screwed to the
bed's holes. No GTK here.

  - A saved zero is the X and / or Y work offset, in machine coordinates (mm), so it doesn't depend
    on the display units or the active work offset (G54..). An axis that isn't in it is left alone.
    It's only as good as the homing: after a change to the home switches, the travel or the motor
    settings, probe the place again and update it.
  - No Z: that depends on the bit and the stock.
  - save() keeps the work zero that is active now (just probed, or set with Zero), not where the
    bit is.
  - use() sets it with G10 L20 at the current position, the line the Zero buttons use, so every
    controller takes it. Nothing moves. The position it's worked out from could be out of date, so
    tick() checks that the controller reports the offset asked for, and says so if it doesn't.
  - Like any new X or Y zero, it clears the stock rotation. A rotation isn't saved with a zero.
"""
import time

from comm import state as P

MM_PER_IN = 25.4
AXES = "XY"
NAME_MAX = 24
TOL = 0.01             # mm: the controller's offset is the one asked for
CONFIRM_S = 5.0        # s to wait for the controller to report it


class SavedZeros:
    """panel: ui.machine.logic.MachinePanel."""

    def __init__(self, panel, clock=time.monotonic):
        self.panel, self.clock = panel, clock
        self._wait = None              # (name, {axis: mm}, clock time sent) until it's confirmed

    # ------------------------------------------------------------ the list

    def all(self):
        """[(name, {axis: mm})], by name."""
        out = []
        for e in self.panel.store.get("saved_zeros"):
            try:
                pos = {a: float(e["pos"][a]) for a in AXES if a in e["pos"]}
                name = str(e["name"])
            except (KeyError, TypeError, ValueError):
                continue               # not one of ours (settings.json edited by hand)
            if name and pos:
                out.append((name, pos))
        return sorted(out, key=lambda e: e[0].lower())

    def find(self, name):
        """The (name, pos) called `name`, whatever its capitals, or None."""
        key = name.strip().lower()
        return next((e for e in self.all() if e[0].lower() == key), None)

    def _write(self, entries):
        self.panel.store.set("saved_zeros", [{"name": n, "pos": p} for n, p in entries])

    def _others(self, name):
        return [e for e in self.all() if e[0].lower() != name.strip().lower()]

    # ------------------------------------------------------------ text

    def text(self, pos):
        """'X 100.000  Y 312.400 mm' (machine position, display units)."""
        inch = self.panel.units() == "in"
        k, digits = (MM_PER_IN, 4) if inch else (1.0, 3)
        return "  ".join("%s %.*f" % (a, digits, pos[a] / k) for a in AXES if a in pos) \
            + (" in" if inch else " mm")

    # ------------------------------------------------------------ saving

    def current(self):
        """{axis: mm}: the X / Y work zero that is active now, or None when it isn't known."""
        m = self.panel.machine
        off = getattr(m, "work_offset", None) if m is not None else None
        return None if off is None else {a: float(off[i]) for i, a in enumerate(AXES)}

    def unavailable(self):
        """Why no zero can be saved or used now, or ""."""
        ok, why = self.panel._can_move()
        if not ok:
            return why
        if self.panel.jogging():
            return "Wait for the jog to finish."
        if self._wait is not None:
            return "Waiting for the controller to confirm the last zero."
        if self.current() is None:
            return "Waiting for the work offset from the controller."
        return ""

    def save(self, name, axes):
        """Keep the active work zero of `axes` as `name`, replacing one with that name.
        Returns an error or None."""
        name = name.strip()[:NAME_MAX]
        why = self.unavailable()
        if why:
            return why
        if not name:
            return "Give the zero a name."
        axes = [a for a in AXES if a in axes]
        if not axes:
            return "Choose X, Y or both."
        cur = self.current()
        self._write(self._others(name) + [(name, {a: round(cur[a], 4) for a in axes})])
        return None

    def rename(self, old, new):
        new = new.strip()[:NAME_MAX]
        e, other = self.find(old), self.find(new)
        if e is None:
            return "That zero isn't saved any more."
        if not new:
            return "Give the zero a name."
        if other is not None and other != e:
            return "There is already a zero called %s." % other[0]
        self._write(self._others(old) + [(new, e[1])])
        return None

    def delete(self, name):
        self._write(self._others(name))

    # ------------------------------------------------------------ using one

    def confirm_text(self, name):
        """The question to ask first, or None (Setup > Preferences, like the Zero buttons)."""
        e = self.find(name)
        note = self.panel.rotation.zero_note()
        if e is None or not (note or self.panel.store.get("wcs_zero_prompt")):
            return None
        return "Set the %s work zero to %s (machine %s)? Nothing moves.%s" % (
            " and ".join(e[1]), e[0], self.text(e[1]), "\n" + note if note else "")

    def use(self, name):
        """Make it the work zero. Returns an error or None."""
        e, why = self.find(name), self.unavailable()
        if e is None:
            return "That zero isn't saved any more."
        if why:
            return why
        panel, m = self.panel, self.panel.machine
        k = MM_PER_IN if panel.units() == "in" else 1.0
        words = " ".join("%s%.4f" % (a, (m.status["mpos"][P.AXES.index(a)] - mm) / k)
                         for a, mm in e[1].items())
        err = panel._mdi("G10 L20 P0 " + words)
        if err is None:
            self._wait = (e[0], e[1], self.clock())
            panel.rotation.clear()
            panel.jog_path.anchor(m)       # the old way back leads to the old zero
        return err

    def tick(self):
        """Every UI refresh. A message once if the zero that was set didn't arrive, else None."""
        if self._wait is None:
            return None
        name, pos, sent = self._wait
        cur = self.current()
        if cur is not None and all(abs(cur[a] - mm) <= TOL for a, mm in pos.items()):
            self._wait = None
        elif self.clock() - sent > CONFIRM_S:
            self._wait = None
            return ("The controller didn't confirm the zero %s. Check the %s work position before "
                    "you start a job." % (name, " and ".join(pos)))
        return None
