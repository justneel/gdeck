"""Move job (owner, 2026-12-26): slide the loaded job and its stock over the bed holes on screen,
then save where it ended up as the X / Y work zero. The machine doesn't move. No GTK here.

  - Everything is kept in machine coordinates: `base` is the X / Y work offset it began with, `pos`
    the planned one. Nothing is sent before save(); cancel() also puts the screw marks back.
  - save() sets the zero with G10 L20 at the current position, the line the Zero buttons use, so
    every controller takes it. It ends once the controller reports the new offset, else says so.
  - A saved zero (ui/saved_zeros.py, a fence on the bed) can place the job: hold() puts the job's zero
    there on the axes it holds, and those then stay put until released, so the job slides along the
    fence.
  - The checks (marked screws, usable holes, travel) are made for `pos`. They wait while a finger
    drags (`dragging`).
  - Usable holes: the screw's head is all on the stock and no move comes near it. Nothing is
    called usable while the stock or the size of a bit isn't known.
  - It ends by itself, with `notice` saying why, when the work zero is changed elsewhere, a stock
    rotation is measured or the connection is lost: the plan no longer fits what is shown.
  - A new X / Y zero clears the stock rotation, so it has to be cleared before the job is moved:
    what is shown is then what will run.
"""
from comm import params as PARAMS
from comm.gcode import GcodeError
from comm.gcode.bedholes import NearHoles

from .. import mainlock

MM_PER_IN = 25.4
TOL = 0.01             # mm: the controller's offset is the one asked for
SAVE_TIMEOUT = 5.0     # s to wait for the controller to report it


class MoveJob:
    def __init__(self, run):
        self.run = run
        self.base = None               # (x, y) work offset at the start, None = not moving a job
        self.pos = None                # (x, y) planned work offset
        self.held = {}                 # axis -> name of the saved zero it stays at
        self.dragging = False
        self.notice = ""               # why it ended by itself, shown once
        self._screws = []              # screw marks to put back on cancel
        self._saving = None            # clock time save() was sent
        self._near = None              # (key, NearHoles)
        self._usable = None            # (key, (ids, reason))

    # ------------------------------------------------------------ begin / end

    def active(self):
        return self.base is not None

    def saving(self):
        return self._saving is not None

    def offset(self):
        m = self.run.machine
        off = getattr(m, "work_offset", None) if m is not None else None
        return None if off is None else (float(off[0]), float(off[1]))

    def can_begin(self):
        """(ok, why)."""
        if self.run.file is None:
            return False, "Load a file first (Files)."
        if not len(self.run.file.toolpath):
            return False, "The file has no moves."
        return self._ready()

    def _ready(self):
        run = self.run
        if run.running():
            return False, "A program is running."
        if run.place.active():
            return False, "Finish or cancel Place stock first."
        if run.going_to_start():
            return False, "Moving to the start point"
        if run.panel is not None and run.panel.jogging():
            return False, "Wait for the jog to finish."
        ok, why = run.machine_ready(axes=2)
        if ok and self.offset() is None:
            return False, "Waiting for the work offset from the controller."
        return ok, why

    def begin(self):
        """None or a message."""
        ok, why = self.can_begin()
        if not ok:
            return why
        if self.run.rotation.active():
            return "Clear the stock rotation first."
        self.base = self.pos = self.offset()
        self.held = {}
        self.dragging, self.notice, self._saving = False, "", None
        self._screws = self.run.bedholes.screwed_ids()
        return None

    def cancel(self):
        """Back to how it was, screw marks included. Not while the zero is being saved."""
        if self.active() and not self.saving():
            self.run.store.set("bedholes_screwed", self._screws)
            self._end()

    def _end(self, notice=""):
        self.base = self.pos = self._saving = None
        self.dragging, self.held = False, {}
        self.notice = notice
        self._near = self._usable = None

    # ------------------------------------------------------------ moving

    def moved(self):
        """(x, y) mm the job is away from where it was."""
        return (self.pos[0] - self.base[0], self.pos[1] - self.base[1]) if self.active() else (0.0, 0.0)

    def set_moved(self, x=None, y=None):
        """An axis held at a saved zero doesn't move."""
        if not self.active() or self.saving():
            return
        self.pos = tuple(p if v is None or a in self.held else b + float(v)
                         for a, b, p, v in zip("XY", self.base, self.pos, (x, y)))

    def step(self, dx, dy):
        x, y = self.moved()
        self.set_moved(x + dx, y + dy)

    def hold(self, name, pos):
        """Put the job's zero at the saved zero `name` ({axis: machine mm}) and keep it there."""
        if self.active() and not self.saving():
            self.pos = tuple(float(pos.get(a, p)) for a, p in zip("XY", self.pos))
            self.held.update({a: name for a in pos})

    def release(self, axis):
        """Let `axis` move again, from where it is."""
        self.held.pop(axis, None)

    def save(self):
        """Make the planned position the X / Y zero. None or a message."""
        if not self.active() or self.saving():
            return None
        ok, why = self._ready()
        if not ok:
            return why
        run, m = self.run, self.run.machine
        k = MM_PER_IN if run._units() == "in" else 1.0
        words = " ".join("%s%.4f" % (a, (m.status["mpos"][i] - self.pos[i]) / k)
                         for i, a in enumerate("XY"))
        try:
            m.mdi("G10 L20 P0 " + words)
        except (GcodeError, RuntimeError) as e:
            return str(e)
        self._saving = run.clock()
        return None

    def tick(self):
        """Every UI refresh: ends a save, or a plan that no longer fits."""
        if not self.active():
            return
        run, off = self.run, self.offset()

        def at(p):
            return off is not None and all(abs(a - b) <= TOL for a, b in zip(off, p))
        if self.saving():
            if at(self.pos):
                run.rotation.clear()
                run.jog_path.anchor(run.machine)     # the old way back leads to the old zero
                self._end()
            elif run.clock() - self._saving > SAVE_TIMEOUT:
                self._end("The controller didn't confirm the new zero. Check X and Y on the "
                          "Machine screen before you start the job.")
        elif off is None:
            self._end("The connection to the controller was lost. The work zero wasn't changed.")
        elif not at(self.base):
            self._end("The work zero was changed somewhere else, so the position you were "
                      "choosing was dropped.")
        elif run.rotation.active():
            self._end("A stock rotation was measured, so the position you were choosing was "
                      "dropped. The work zero wasn't changed.")

    # ------------------------------------------------------------ holes

    def near(self):
        """NearHoles of the loaded job: which moves are near a hole, quickly, wherever it is."""
        run, bh = self.run, self.run.bedholes
        hm = bh.map()
        top = max((h.head_h for h in hm.holes), default=0.0) if hm is not None else 0.0
        top += bh.base_z() + PARAMS.value("bedholes.clearance", run.store)
        tp = run.file.toolpath
        if self._near is None or self._near[0] is not tp or self._near[1] != top:
            with mainlock.released():        # a second or so on big files: keep polling
                self._near = (tp, top, NearHoles(tp, top))
        return self._near[2]

    def usable(self):
        """(ids of the holes a screw can go in, why none can be told or '')."""
        run, bh = self.run, self.run.bedholes
        hm, st = bh.map(), run.stock()
        if not self.active() or self.dragging or hm is None or run.file is None:
            return frozenset(), ""
        if st is None:
            return frozenset(), "Enter the stock's size to see which holes you can use."
        key = (run.check_key(self.pos), st)
        if self._usable is None or self._usable[0] != key:
            self._usable = (key, self._find_usable(hm, st))
        return self._usable[1]

    def _find_usable(self, hm, st):
        (x0, y0, _), (x1, y1, _) = st.lo, st.hi
        inside = []
        for h in hm.holes:
            x, y = h.x - self.pos[0], h.y - self.pos[1]
            r = max(h.head_d, h.hole_d) / 2.0
            if x0 + r <= x <= x1 - r and y0 + r <= y <= y1 - r:
                inside.append(h)
        run = self.run
        found, unknown = run.bedholes.check(run.file.toolpath, self.pos, inside, self.near())
        if unknown:
            return frozenset(), ("The size of %s isn't known, so gDeck can't tell which holes you "
                                 "can use. Set it in Tools."
                                 % ", ".join(run.bit_name(t) for t in unknown))
        hit = {c.hole.id for c in found}
        return frozenset(h.id for h in inside if h.id not in hit), ""

    def toggle_screw(self, hole):
        if self.active() and not self.saving():
            bh = self.run.bedholes
            bh.set_screw(hole, not bh.has_screw(hole))
