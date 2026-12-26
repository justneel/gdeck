"""The Run screen's behaviour, without GTK (unit-tested).

What it does:
  - load(path): reads the file, checks every line with the G-code layer (nothing can start with
    a line the controller would reject), builds the toolpath for the preview, size and time.
  - start / hold / resume / abort, start from a line, feed and spindle overrides.
  - go_to_start: before a job, G0 to where its first cut starts (toolpath.first_cut); when the
    owner jogged away from the work since the last job / probe / X-Y zero, first back along that
    path (ui/jogpath.py), so a tool change between files doesn't send the bit across a clamp.
  - progress from the line the controller reports: line, percent, elapsed, about how long is left.
  - lets the machine state drive the screen (docs/ui-research.md, point 1): `prompt` is the card
    the screen must show full-screen when the job needs the user:
        tool change (M6), "turn the spindle on/off" (manual spindle), program complete, error.
    Each prompt has a title, text and buttons; press(button) answers it.
  - after a job that finished normally: optional "Program complete" popup (Setup > Preferences),
    and, if "Delete file after run" is ticked, the file goes to the trash.
  - upload(path, load): web uploads; loads the file only if nothing is running (owner's choice
    per upload).
"""
import os
import re
import time
from collections import deque
from dataclasses import dataclass

from comm import params as PARAMS
from comm import state as P
from comm.state import MANUAL_OK
from comm.gcode import GcodeError
from ui.controller import gcode_layer
from comm.gcode.final_pass import FinalPassError, final_pass, lowest_z
from comm.gcode import stock as S
from comm.gcode.operations import operation_at, operations
from comm.gcode.rapids import RapidsError, restore_rapids
from comm.gcode.toolpath import build, fmt_duration
from comm.routines import LoadRetract, ManualToolChange
from comm.state import ToolChangeMode

from ..bedholes import BedHoles
from ..card import Prompt
from comm.gcode.preprocess import ABORT_KEY
from ..gcode_edit import resolve_job_gcode
from ..jogpath import JogPath, machine_mm as jogpath_mpos
from ..stock import StockEntries, StockForm, text as stock_text
from ..stock_rotation import StockRotation
from ..tooling import Tooling
from ..saved_zeros import SavedZeros
from .movejob import MoveJob
from .placestock import PlaceStock

MM_PER_IN = 25.4
WATCH_S = 1.0              # how often the loaded file is checked for a new version


LOAD_LOW, LOAD_HIGH, LOAD_STEPS = 10.0, 90.0, 16   # colour scale: grey at <= 10 %, red at >= 90 %


def load_step(load):
    """Colour step 0..LOAD_STEPS-1 for a spindle load in % (0 = grey, last = red)."""
    t = (load - LOAD_LOW) / (LOAD_HIGH - LOAD_LOW)
    return int(round(max(0.0, min(1.0, t)) * (LOAD_STEPS - 1)))


def _num(v):
    """G-code number: up to 4 decimals, no trailing zeros, never "-0"."""
    t = ("%.4f" % v).rstrip("0").rstrip(".")
    return "0" if t == "-0" else t


def _signature(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


@dataclass
class Loaded:
    path: str
    name: str
    lines: list
    toolpath: object
    errors: list
    tools: list
    ops: list = None                   # [(line, operation name)] from CAM comments
    rapids: bool = False               # loaded with "Restore rapid moves" (lines are the result)
    rapids_result: object = None       # comm.gcode.rapids.Rapids, or None
    rapids_error: str = None           # why rapids couldn't be restored
    rotation: float = 0.0              # stock rotation (degrees) it was checked and previewed with
    file_stock: object = None          # comm.gcode.stock.Stock of its STOCK/BLOCK comment, or None


class RunPanel:
    def __init__(self, machine, store, trash=None, clock=time.monotonic, panel=None):
        self._machine = machine
        self.store = store
        self.trash = trash
        self.clock = clock
        self.panel = panel                 # MachinePanel (homed / units helpers)
        self.file = None                   # Loaded
        self._abort_lines, self._abort_at = deque(), 0.0     # "After an abort" G-code still to send
        self.prompt = None
        self.started_at = None
        self.ended_at = None
        self.paused_at = None
        self.paused_total = 0.0
        self.last_result = None            # 'complete' | 'aborted' | 'error'
        self.toolchange = None             # ManualToolChange routine while one runs
        self.tooling = Tooling(store)
        self.bedholes = BedHoles(store, self.tooling)   # bed holes and the screws marked in them
        self.stocks = StockEntries(store)  # stock sizes typed in (ui/stock.py)
        self.bedholes.stock_top = self._stock_top
        self._overcut_cache = None         # (key, overcut())
        # The preview's bit width (owner, 2026-12-26)
        self.preview_bits = {}             # toolpath tool -> mm, typed in for the preview only
        self._start_bit = None             # size of the bit that was in when the job started
        self._cut_tools = (None, [])       # (toolpath, the tools it cuts with)
        self._screw_cache = None           # (key, (clashes, unknown tools))
        # Probe > Stock rotation (shared with the Machine / Probe screens through the panel)
        self.rotation = getattr(panel, "rotation", None) or StockRotation(store)
        # the way back to the work after jogging away (shared with the Machine screen's panel)
        self.jog_path = getattr(panel, "jog_path", None) or JogPath(store)
        self.zeros = SavedZeros(panel) if panel is not None else None   # only read here
        self.move = MoveJob(self)          # sliding the job over the bed holes (movejob.py)
        self.place = PlaceStock(self)      # sliding the stock against the bit (placestock.py)
        self.delete_after_run = bool(store.get("delete_after_run"))
        self.on_change = lambda: None      # the screen sets this (loaded file changed)
        self._spindle_prompted = None
        self._tick_at = None
        self._run_acc = 0.0                # spindle-on job seconds not yet added to the tool
        self._load_since = None            # when the load first reached the limit
        self.overload = None               # {"load", "limit", "stage"} while paused for load
        self.retract = None                # LoadRetract routine while one runs
        self._file_sig = None              # (mtime_ns, size) of the loaded file when it was read
        self._seen_sig = None              # last signature polled (a change must hold for 2 polls)
        self._asked_sig = None             # signature the reload popup was shown / declined for
        self._watch_at = None
        # Spindle load history (owner, 2026-12-01): highest load % seen on each file line, kept in
        # memory after the run until the next file is loaded or the next run starts. The preview
        # can colour the cuts already run by it. load_version changes when the colours would.
        self.load_by_line = {}
        self.load_version = 0
        self._goto = None                  # G-code lines still to send while going to the start
        self._goto_stopped = False         # inside stop_go_to_start: its "aborted" isn't a job's
        self._goto_path = False            # this go-to-start goes back along the jog path
        self._goto_failed = ""             # card title when its moves are stopped by an error

    @property
    def machine(self):
        return self._machine()

    # ------------------------------------------------------------ file

    def rapids_enabled(self):
        """Setup > Preferences: the Files screen's "Restore rapid moves" box."""
        return bool(self.store.get("rapids_enabled"))

    def rapids_default(self):
        """The box's starting state: the last choice, off while the feature is turned off."""
        return self.rapids_enabled() and bool(self.store.get("rapids_last"))

    def load(self, path, rapids=None, remember=True):
        """Load a G-code file. Returns None or a message. Refused while a job runs.
        rapids: restore rapid moves (comm/gcode/rapids.py) in what is shown and run; the file on
        disk is untouched. True / False is remembered as the next default; None = that default
        (web uploads, reloading a changed file)."""
        if self.running():
            return "A program is running. Stop it before loading another file."
        if self.move.saving():
            return "The work zero is being saved. Try again in a moment."
        try:
            with open(path, errors="replace") as f:
                lines = f.read().splitlines()
        except OSError as e:
            return "Can't read %s: %s" % (os.path.basename(path), e)
        if rapids is None:
            rapids = self.rapids_default()
        else:
            rapids = bool(rapids) and self.rapids_enabled()
            if self.rapids_enabled() and remember:
                self.store.set("rapids_last", rapids)
        result = error = None
        if rapids:
            vel = self.store.get("axis_velocity")
            try:
                result = restore_rapids(lines, rapid_mm_min=min(vel[0], vel[1]))
                lines = result.lines
            except RapidsError as e:
                error = str(e)
        self.move.cancel()
        if self.file is None or self.file.path != path:
            self.preview_bits = {}
        self.file = self._check(path, lines)
        self.file.rapids, self.file.rapids_result, self.file.rapids_error = rapids, result, error
        self._file_sig = self._asked_sig = self._seen_sig = _signature(path)
        self.clear_load_history()
        self.last_result = None
        self.prompt = None
        self.on_change()
        return None

    def job_macros(self):
        """Setup > Preferences > G-code added to every job (linked files read now)."""
        return resolve_job_gcode(self.store.get("job_gcode"))[0]

    def _check(self, path, lines):
        m = self.machine
        macros, problems = resolve_job_gcode(self.store.get("job_gcode"))
        rot = self.rotation.angle()
        if m is not None:
            prog = m.check_program(lines, macros=macros, rotation=rot)
            layer = m.gcode
        else:
            from comm.gcode import ModalState
            layer = gcode_layer(self.store)
            prog = layer.translate_program(lines, ModalState(), macros=macros, rotation=rot)
        vel = self.store.get("axis_velocity")
        # the preview and the travel check see what really runs: job G-code, drill cycles, G52,
        # G68 and the stock rotation
        src = prog.source if prog.source is not None else layer.expand(lines, macros, rotation=rot)
        tp = build(src, rapid_mm_min=min(vel[0], vel[1]), total=len(lines))
        errors = [GcodeError(p) for p in problems] + list(prog.errors)
        return Loaded(path, os.path.basename(path), lines, tp, errors, tp.tools,
                      operations(lines), rotation=rot, file_stock=S.from_lines(lines))

    def _watch_rotation(self):
        """The stock rotation changed (measured, cleared, turned off) since the file was checked:
        check it again, so the preview, the travel check and the job all use the new one."""
        f = self.file
        if f is None or self.running() or abs(f.rotation - self.rotation.angle()) < 1e-9:
            return False
        new = self._check(f.path, f.lines)
        new.rapids, new.rapids_result, new.rapids_error = f.rapids, f.rapids_result, f.rapids_error
        self.file = new
        self.on_change()
        return True

    def unload(self):
        if not self.running():
            self.move.cancel()
            self.file = None
            self.clear_load_history()
            self.on_change()

    def clear_load_history(self):
        if self.load_by_line:
            self.load_version += 1
        self.load_by_line = {}

    def record_load(self):
        """Keep the highest spindle load seen on the line being run (needs a load reading, i.e.
        a spindle that reports it, and the spindle turning)."""
        m = self.machine
        load = m.spindle.get("load")
        line = m.current_line or 0
        if load is None or line <= 0 or not (m.status.get("spindle_on") or (m.spindle.get("rpm") or 0) > 0):
            return
        old = self.load_by_line.get(line)
        if old is None or load > old:
            self.load_by_line[line] = load
            if old is None or load_step(old) != load_step(load):
                self.load_version += 1

    def set_delete_after_run(self, on):
        self.delete_after_run = bool(on)
        self.store.set("delete_after_run", self.delete_after_run)

    def info(self):
        """Lines for the file card: size, time, tools, problems."""
        f = self.file
        if f is None:
            return []
        tp = f.toolpath
        imperial = self._units() == "in"
        k, u = (MM_PER_IN, "in") if imperial else (1.0, "mm")
        sx, sy, sz = tp.size()
        out = ["%d lines" % len(f.lines)]
        if tp.has_cuts:
            out.append("%.*f x %.*f x %.*f %s" % (3 if imperial else 1, sx / k, 3 if imperial else 1,
                                                  sy / k, 3 if imperial else 1, sz / k, u))
            out.append("Lowest Z %.*f %s" % (3 if imperial else 2, tp.lo[2] / k, u))
        st = self.stock()
        if st is not None:
            out.append("Stock %s (%s)" % (stock_text(st, imperial), self.stock_source()))
        out.append("About %s" % fmt_duration(tp.seconds))
        r = self.rapids_text()
        if r:
            out.append(r)
        if f.tools:
            names = self.tooling.label if self.tooling.tracks_number() else (lambda t: "T%d" % t)
            out.append("Tools: " + ", ".join(names(t) for t in f.tools))
        return out

    def rapids_text(self):
        """File card line for "Restore rapid moves", or "" when it wasn't asked for."""
        f = self.file
        if f is None or not f.rapids:
            return ""
        if f.rapids_error:
            return "Rapids not restored: " + f.rapids_error
        r = f.rapids_result
        if not r.count:
            return "Rapids: none to restore"
        safe = [s for s in r.safe_z_mm if s is not None]
        imperial = self._units() == "in"
        k, u = (MM_PER_IN, "in") if imperial else (1.0, "mm")
        text = "Rapids restored: %d moves" % r.count
        if safe:
            text += " (above Z %.*f %s)" % (3 if imperial else 2, min(safe) / k, u)
        if r.seconds_saved >= 1:
            text += ", %s faster" % fmt_duration(r.seconds_saved)
        return text

    # ------------------------------------------------------------ the stock

    def stock(self):
        """comm.gcode.stock.Stock of the loaded file: typed in, else the file's comment, else None."""
        f = self.file
        return (self.stocks.get(f.path) or f.file_stock) if f else None

    def stock_source(self):
        """Where stock() comes from: 'entered' / 'from the file', or ''."""
        f = self.file
        if f is None:
            return ""
        return "entered" if self.stocks.get(f.path) else "from the file" if f.file_stock else ""

    def set_stock(self, stock):
        """Use `stock` for the loaded file from now on; None = back to the file's own, if any."""
        if self.file is not None:
            self.stocks.set(self.file.path, stock)

    def stock_form(self):
        last = self.store.get("stock_units")
        return StockForm(self.stock(), last if last in ("mm", "in") else self._units())

    def _stock_top(self):
        st = self.stock()
        return st.hi[2] if st else None

    def overcut(self):
        """(mm below the stock, file line, toolpath tool) of the deepest cut when it goes further
        below the stock than Setup > Parameters allows, else None (or the stock isn't known)."""
        f, st = self.file, self.stock()
        if f is None or st is None:
            return None
        key = (id(f.toolpath), st, PARAMS.value("stock.overcut", self.store))
        if self._overcut_cache is None or self._overcut_cache[0] != key:
            self._overcut_cache = (key, S.overcut(f.toolpath, st, key[2]))
        return self._overcut_cache[1]

    def overcut_problem(self):
        """None, or the warning text for cuts too far below the stock."""
        o = self.overcut()
        if o is None:
            return None
        deep, line, tool = o
        k, u, d = (MM_PER_IN, "in", 3) if self._units() == "in" else (1.0, "mm", 2)
        return ("Cuts %.*f %s below the stock (line %d, %s). Your limit is %g %s."
                % (d, deep / k, u, line, self.bit_name(tool),
                   round(PARAMS.value("stock.overcut", self.store) / k, 4), u))

    # ------------------------------------------------------------ bit width in the preview

    def cut_tools(self):
        """Toolpath tools the file cuts with (-1 = the one in the spindle at the start)."""
        tp = self.file.toolpath if self.file else None
        if tp is None:
            return []
        if self._cut_tools[0] is not tp:
            self._cut_tools = (tp, sorted({t for t, k in zip(tp.tool, tp.kind) if k}))
        return self._cut_tools[1]

    def bit_widths(self):
        """{toolpath tool: bit diameter in mm} for the cuts, without the ones not known: from the
        tool list, else what was typed in for the preview. Called on every refresh: a tool change
        during the job must not change the size of the bit it started with."""
        if not self.running():
            self._start_bit = self.bedholes.bit_diameter(-1)
        out = {}
        for t in self.cut_tools():
            d = (self._start_bit if t < 0 else self.bedholes.bit_diameter(t)) or self.preview_bits.get(t)
            if d:
                out[t] = d
        return out

    def unknown_bits(self):
        """Toolpath tools the file cuts with whose diameter isn't known."""
        known = self.bit_widths()
        return [t for t in self.cut_tools() if t not in known]

    def bit_name(self, tool):
        return "the bit in the spindle" if tool < 0 else "T%d" % tool

    def set_preview_bit(self, tool, mm):
        """Diameter to draw `tool` with in the preview; the tool list isn't changed."""
        if mm and mm > 0:
            self.preview_bits[tool] = float(mm)

    # ------------------------------------------------------------ deeper final pass

    def final_pass_enabled(self):
        """Setup > Preferences: the Run screen's "Deeper final pass" button."""
        return bool(self.store.get("final_pass_enabled"))

    def can_final_pass(self):
        return self.final_pass_enabled() and self.file is not None and not self.running()

    def final_pass_plan(self, depth_mm):
        """(FinalPass, None) for the loaded file, or (None, message). Writes nothing."""
        if not self.can_final_pass():
            return None, "Load a file first (and stop the running job)."
        try:
            return final_pass(self.file.lines, depth_mm, self.file.name), None
        except FinalPassError as e:
            return None, str(e)

    def make_final_pass(self, depth_mm):
        """Write the deeper final pass next to the loaded file ("<name>-deeper.ngc", never over an
        existing file) and load it. Returns (path, None) or (None, message)."""
        plan, why = self.final_pass_plan(depth_mm)
        if plan is None:
            return None, why
        folder, name = os.path.split(self.file.path)
        stem, ext = os.path.splitext(name)
        stem = re.sub(r"-deeper\d*$", "", stem)
        path, n = os.path.join(folder, stem + "-deeper" + ext), 1
        while os.path.exists(path):
            n += 1
            path = os.path.join(folder, "%s-deeper%d%s" % (stem, n, ext))
        try:
            with open(path, "w") as f:
                f.write("\n".join(plan.lines) + "\n")
        except OSError as e:
            return None, "Can't write %s: %s" % (os.path.basename(path), e)
        stock = self.stock()
        why = self.load(path)
        if why:
            return None, why
        if stock != self.stock():
            self.set_stock(stock)              # the same piece of material
        return path, None

    # ------------------------------------------------------------ state

    def _units(self):
        m = self.machine
        if m is not None:
            return m.modal.units
        return "in" if self.store.get("imperial_units") else "mm"

    def running(self):
        m = self.machine
        return m is not None and m.program_running

    def paused(self):
        """Feed hold, or stopped at an M0."""
        m = self.machine
        return self.running() and (m.status["state"] == P.MachState.HOLD or
                                   getattr(m, "m0_pause", None) is not None or
                                   self.overload is not None)

    def progress(self):
        """(current line, total lines, fraction 0..1, elapsed s, left s or None)."""
        m = self.machine
        f = self.file
        if f is None:
            return 0, 0, 0.0, 0.0, None
        total = len(f.lines)
        line = (m.current_line or 0) if (m is not None and (self.running() or self.started_at)) else 0
        if self.last_result == "complete":
            line = total
        frac = min(1.0, line / total) if total else 0.0
        elapsed = self.elapsed()
        left = None
        tp = f.toolpath
        if self.running() and tp.seconds > 0:
            done_est = tp.seconds_until(line)
            rest_est = max(tp.seconds - done_est, 0.0)
            # scale the estimate by how the job is really going (accel, overrides)
            ratio = (elapsed / done_est) if done_est > 30 and elapsed > 30 else 1.0
            left = rest_est * max(0.5, min(ratio, 3.0))
        return line, total, frac, elapsed, left

    def operation(self):
        """Name of the CAM operation the running job is in (from its comments), or None."""
        f = self.file
        if f is None or not self.running():
            return None
        return operation_at(f.ops, self.machine.current_line)

    def elapsed(self):
        if self.started_at is None:
            return 0.0
        end = self.ended_at if self.ended_at is not None else self.clock()
        paused = self.paused_total + ((end - self.paused_at) if self.paused_at else 0.0)
        return max(0.0, end - self.started_at - paused)

    def can_start(self):
        """(ok, why)."""
        m = self.machine
        if self.file is None:
            return False, "Load a file first (Files)."
        if self.file.errors:
            return False, "The file has lines the controller can't run."
        if m is None or m.status["state"] is None:
            return False, "Not connected"
        if self.running():
            return False, "Already running"
        if self._goto is not None:
            return False, "Moving to the start point"
        if self.move.active():
            return False, "Finish or cancel Move job first."
        if self.place.active():
            return False, "Finish or cancel Place stock first."
        ok, why = self.machine_ready()
        if not ok:
            return False, why
        if self.envelope()[0] is None:
            return False, "Waiting for the work offset from the controller."
        problem = self.travel_problem()
        if problem:
            return False, problem
        return True, ""

    def machine_ready(self, axes=3):
        """(ok, why): connected, idle and the first `axes` axes homed."""
        m = self.machine
        if m is None or m.status["state"] is None:
            return False, "Not connected"
        if m.busy:
            return False, "Machine busy"
        st = m.status["state"]
        if st not in MANUAL_OK:
            return False, "Machine not ready (%s)" % getattr(st, "name", st)
        if m.homed is None or not all(m.homed[:axes]):
            return False, "Home the machine first."
        return True, ""

    def travel_problem(self):
        """None, or why the loaded file would leave the machine's travel from the current work zero
        (and tool length offset). Doesn't need homing or an idle machine, so the Run screen shows it
        from the moment the file loads and updates it as the work zero changes (owner, 2026-11-24)."""
        if self.file is None:
            return None
        lo, hi = self.envelope()
        if lo is None:
            return None
        for i, d in enumerate(self.move.moved()):      # Move job: from the zero being chosen
            lo[i], hi[i] = lo[i] - d, hi[i] - d
        out = self.file.toolpath.outside(lo, hi)
        return self._outside_text(out, lo, hi) if out else None

    # ------------------------------------------------------------ screws in the bed holes

    def screw_clashes(self):
        """(clashes, unknown tools) of the loaded file against the screws marked in the bed holes,
        from the current work zero (comm/gcode/bedholes.clashes). ([], []) when nothing to check.
        Cached: worked out again when the file, work zero, screws or bit sizes change."""
        f, m = self.file, self.machine
        off = getattr(m, "work_offset", None) if m is not None else None
        bh, move = self.bedholes, self.move
        if f is None or off is None or not bh.screwed_ids() or bh.map() is None or move.dragging:
            return [], []
        if move.active():
            off = move.pos
        key = (self.check_key(off), tuple(bh.screwed_ids()))
        if self._screw_cache is None or self._screw_cache[0] != key:
            near = move.near() if move.active() else None
            self._screw_cache = (key, bh.check(f.toolpath, off, near=near))
        return self._screw_cache[1]

    def check_key(self, off):
        """What a check of the loaded file against the bed holes depends on, screw marks aside."""
        st, bh = self.store, self.bedholes
        return (id(self.file), round(off[0], 4), round(off[1], 4), bh.base_z(), id(bh.map()),
                repr(st.get("params")), repr(st.get("tools")), st.get("current_tool"),
                st.get("current_unknown_dia"), st.get("current_tool_unknown"),
                st.get("tool_track_diameter"), st.get("tool_track_number"))

    def screw_problem(self):
        """None, or the warning text for moves that run into a marked screw."""
        found, unknown = self.screw_clashes()
        return self.bedholes.clash_text(found, unknown, self._units() == "in")

    def hole_job(self, hole, hole_d, depth, bit_d):
        """Write a drill / bore job for bed hole `hole` (from the current work zero) into the job
        folder and load it. Returns (path, kind, None) or (None, None, message)."""
        from ..files.logic import job_dir
        from comm.gcode.bedholes import HoleJobError
        if self.running():
            return None, None, "A program is running."
        m = self.machine
        off = getattr(m, "work_offset", None) if m is not None else None
        if off is None:
            return None, None, "The work offset isn't known yet (connect to the controller)."
        try:
            lines, kind = self.bedholes.hole_job(hole, off, self.rotation.angle(), bit_d, hole_d,
                                                 depth)
        except HoleJobError as e:
            return None, None, str(e)
        if self.stock() is not None:           # the hole goes into the same piece of material
            lines.insert(lines.index("G21 G90 G17 G94") + 1, self.stock().comment())
        folder = job_dir()
        stem = "%s-X%g-Y%g" % (kind, hole.x, hole.y)
        path, n = os.path.join(folder, stem + ".ngc"), 1
        while os.path.exists(path):
            n += 1
            path = os.path.join(folder, "%s-%d.ngc" % (stem, n))
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "w") as fh:
                fh.write("\n".join(lines) + "\n")
        except OSError as e:
            return None, None, "Can't write %s: %s" % (os.path.basename(path), e.strerror)
        why = self.load(path, rapids=False, remember=False)   # made with rapids already
        return (None, None, why) if why else (path, kind, None)

    def envelope(self):
        """Machine travel in work coordinates (mm), as the controller counts work Z:
        work = machine - work offset - (Z only) tool length offset, the same as the Machine screen's
        readout and the tool marker. Z is where the bit's tip can reach. (None, None) if not known.
        Used for the preview's box and to refuse jobs that would leave it (owner, 2026-11-24)."""
        m = self.machine
        off = getattr(m, "work_offset", None) if m is not None else None
        if off is None:
            return None, None
        tlo = getattr(m, "tool_offset", None) or 0.0
        lo_t, hi_t = self.store.get("axis_min_travel"), self.store.get("axis_max_travel")
        lo = [min(lo_t[i], hi_t[i]) - off[i] - (tlo if i == 2 else 0.0) for i in range(3)]
        hi = [max(lo_t[i], hi_t[i]) - off[i] - (tlo if i == 2 else 0.0) for i in range(3)]
        return lo, hi

    def work_z(self, machine_z=None):
        """Work Z of the bit tip in mm, as the Machine screen reads it, or None if not known.
        machine_z: of that machine Z (mm) instead of where the bit is."""
        m = self.machine
        off = getattr(m, "work_offset", None) if m is not None else None
        mpos = m.status.get("mpos") if m is not None else None
        if off is None or not mpos:
            return None
        z = m.modal.to_mm("Z", mpos[2]) if machine_z is None else machine_z
        return z - off[2] - (getattr(m, "tool_offset", None) or 0.0)

    def _outside_text(self, out, lo, hi):
        imperial = self._units() == "in"
        k, u, d = (MM_PER_IN, "in", 3) if imperial else (1.0, "mm", 1)
        parts = []
        for i, a, b in out:
            ax = "XYZ"[i]
            over = []
            if b > hi[i]:
                over.append("%.*f %s past the %s end" % (d, (b - hi[i]) / k, u,
                                                         "top" if i == 2 else "+"))
            if a < lo[i]:
                over.append("%.*f %s past the %s end" % (d, (lo[i] - a) / k, u,
                                                         "bottom" if i == 2 else "-"))
            parts.append("%s goes %.*f to %.*f %s, the machine reaches %.*f to %.*f here (%s)."
                         % (ax, d, a / k, d, b / k, u, d, lo[i] / k, d, hi[i] / k,
                            " and ".join(over)))
        return ("The job goes outside the machine's travel from this work zero. Move the work "
                "zero or check the file.\n" + "\n".join(parts))

    # ------------------------------------------------------------ go to the first cut

    def start_point(self):
        """(x, y, z) work mm where the loaded file's first cutting move starts, or None."""
        f = self.file
        return f.toolpath.first_cut if f is not None and f.toolpath.first_cut_known else None

    def going_to_start(self):
        return self._goto is not None

    def can_go_to_start(self):
        """(ok, why) for the Run screen's "Go to start" (owner, 2026-12-14): the same checks as
        Start (homed, idle, job inside the travel), and the file must say where its first cut
        starts."""
        f = self.file
        if f is not None and f.toolpath.first_cut is None:
            return False, "The file has no cutting moves."
        if f is not None and not f.toolpath.first_cut_known:
            return False, ("The file's first cut starts wherever the bit is (it doesn't set X, Y "
                           "and Z before it).")
        ok, why = self.can_start()
        if not ok:
            return ok, why
        if self._abort_lines or self.work_z() is None:
            return False, "Machine busy"
        return True, ""

    def go_to_start_text(self):
        """Confirm popup text if Setup > Preferences asks before go-to moves, else None."""
        if not self.store.get("origin_prompt"):
            return None
        x, y, z = self.start_point()
        imperial = self._units() == "in"
        k, u, d = (MM_PER_IN, "in", 3) if imperial else (1.0, "mm", 1)
        text = ("Move to where the job's first cut starts: X %.*f Y %.*f Z %.*f %s? Z moves first "
                "when that lifts the bit. Check it is clear of clamps."
                % (d, x / k, d, y / k, d, z / k, u))
        if self._path_moves():
            text += ("\n\nFirst back along the way you jogged away (Z first where that lifts the "
                     "bit), allowing for the new tool's length.")
        return text

    def _path_moves(self):
        """Machine positions (mm) to go back through before the start, or []."""
        m = self.machine
        if m is None:
            return []
        top = max(self.store.get("axis_min_travel")[2], self.store.get("axis_max_travel")[2])
        return self.jog_path.return_moves(m, top)

    def path_label(self):
        """Go to start's label: says when it will go back along the jog path."""
        return "Go to start via jog path" if self._path_moves() else "Go to start"

    def go_to_start(self):
        """G90 G0 to start_point() in work coordinates (the job's own frame, tool length offset
        included): Z first when that lifts the bit, last when it lowers it, so X / Y never travel
        lower than the bit is now or than the start point. Returns None or why not.
        Moves the machine."""
        ok, why = self.can_go_to_start()
        if not ok:
            return why
        x, y, z = self.start_point()
        k = MM_PER_IN if self._units() == "in" else 1.0
        m = self.machine
        lines = []
        moves = self._path_moves()
        start_z = self.work_z()
        if moves:
            # back along the jog path (machine coordinates), then from its anchor to the start
            here = jogpath_mpos(m)
            for step in JogPath.legs(here, moves):
                if step[0] == "z":
                    lines.append("G90 G53 G0 Z%s" % _num(step[1] / k))
                else:
                    lines.append("G90 G53 G0 X%s Y%s" % (_num(step[1] / k), _num(step[2] / k)))
            start_z = self.work_z(moves[-1][2])
        xy, zl = "G90 G0 X%s Y%s" % (_num(x / k), _num(y / k)), "G90 G0 Z%s" % _num(z / k)
        lines += [zl, xy] if z >= start_z else [xy, zl]
        return self.send_moves(lines, "Go to start stopped", path=bool(moves))

    def send_moves(self, lines, failed, path=False):
        """Send G-code moves one after the other (Go to start, Place stock); going_to_start() until
        the last is done. failed: the card's title if the controller stops them. path: they go back
        along the jog path. Returns None or why not. Moves the machine."""
        self._goto = deque(lines[1:])
        self._goto_path, self._goto_failed = path, failed
        self.jog_path.paused = True                # our own moves aren't jogs
        try:
            self.machine.mdi(lines[0])
        except (GcodeError, RuntimeError) as e:
            self._goto_end(False)
            return str(e)
        return None

    def _goto_end(self, ok):
        self._goto = None
        self.jog_path.paused = self.place.active()     # it doesn't record while placing the stock
        self.place.moves_ended(ok)

    def stop_go_to_start(self):
        if self._goto is None:
            return
        self._goto_stopped = True          # the "aborted" abort() emits is ours
        self._goto_end(False)              # stopped part way: the jog path still leads back
        m = self.machine
        try:
            if m is not None:
                m.abort()
        finally:
            self._goto_stopped = False

    def _goto_event(self, kind, info):
        """Next line of a go-to-start; True if the event belonged to it."""
        if self._goto is None:
            return kind == "aborted" and self._goto_stopped
        if kind == "done" and info.get("job") == "mdi":
            if not self._goto:
                self._goto_end(True)
                if self._goto_path:
                    self.jog_path.clear()          # followed to the end: at the job's start now
                return True
            try:
                self.machine.mdi(self._goto.popleft())
            except (GcodeError, RuntimeError):
                self._goto_end(False)
            return True
        if kind in ("error", "aborted"):
            self._goto_end(False)          # not a job: no abort G-code, no "aborted" result
            if kind == "error":
                self.prompt = Prompt("error", self._goto_failed,
                                     info.get("text") or "The controller stopped the move.",
                                     [("ok", "OK", "value")])
            return True
        return False

    def debug_skip(self):
        """M codes Setup > Debug leaves out of the program."""
        skip = set()
        if self.store.get("debug_no_spindle"):
            skip |= {"M3", "M4"}
        if self.store.get("debug_no_coolant"):
            skip |= {"M8", "M9"}
        return skip

    def start_warnings(self):
        """Things to confirm before starting (empty = start right away)."""
        m = self.machine
        out = []
        if self.store.get("debug_no_spindle"):
            out.append("DEBUG: the spindle stays off (M3 / M4 left out). Air cut only: cutting "
                       "material with a still bit breaks it.")
        if self.store.get("debug_no_coolant"):
            out.append("DEBUG: M8 / M9 are left out (coolant / dust output not switched).")
        if m is not None and m.status["state"] == P.MachState.SPINDLE_ERROR:
            out.append("The spindle (VFD) isn't answering. The job will run but the spindle may "
                       "not turn.")
        z = self.work_z()
        if z is not None and z < -0.01:
            imperial = self._units() == "in"
            out.append("The bit is below Z zero (Z %.*f %s). Check it is clear of the workpiece "
                       "before the job moves." % ((3, z / MM_PER_IN, "in") if imperial
                                                  else (1, z, "mm")))
        f = self.file
        mode = self.store.get("toolchange_mode")
        if self.tooling.tracks_number():
            changes = bool(f and f.tools and (len(f.tools) > 1 or
                                              f.tools[0] != self.store.get("current_tool")))
        else:
            changes = bool(f and f.tools)          # every M6 runs the change in these modes
        if changes:
            if mode == ToolChangeMode.DISABLED:
                out.append("The file changes tools (%s) but tool changes are off in Setup > Tool."
                           % ", ".join("T%d" % t for t in f.tools))
            elif not self.store.get("toolset_enable"):
                out.append("The file changes tools; there is no tool setter, so you'll have to "
                           "re-zero Z after each change.")
        screws = self.screw_problem()
        if screws:
            out.append(screws)
        deep = self.overcut_problem()
        if deep:
            out.append(deep)
        return out

    def start(self, from_line=1):
        """Returns None or a message. Moves the machine: air-cut test with the spindle unplugged."""
        self._watch_rotation()             # checked (errors, travel) with the rotation that runs
        ok, why = self.can_start()
        if not ok:
            return why
        if self.store.get("toolchange_mode") == ToolChangeMode.RAPID_CHANGE and self.file.tools:
            return ("This file changes tools and Setup > Tool is set to RapidChange ATC, which this "
                    "version doesn't support. Set tool changes to Manual to run it.")
        try:
            # Every job starts at 100 % feed and spindle (owner, 2026-12-03): an override left
            # from the last job must not carry over.
            self.machine.reset_overrides()
            self.machine.run(self.file.lines, start_line=from_line, skip=self.debug_skip(),
                             macros=self.job_macros(), rotation=self.file.rotation)
        except (GcodeError, RuntimeError) as e:
            return str(e)
        self.started_at, self.ended_at = self.clock(), None
        self.clear_load_history()
        self.paused_at, self.paused_total = None, 0.0
        self.last_result = None
        self.prompt = None
        return None

    SPIN_UP = (P.MachState.SPINDLE_SPINWAIT, P.MachState.SPINDLE_DELAY)

    def hold(self):
        """Feed hold. While the spindle is spinning up the controller ignores a hold and would then
        run the buffered moves, so Hold cancels the job instead (owner, 2026-12-01)."""
        if not self.running():
            return
        if self.machine.status["state"] in self.SPIN_UP:
            self.abort()
            return
        self.machine.feed_hold()

    def motor_fault(self):
        """True while a driver reports an alarm (the motor error mask)."""
        m = self.machine
        return m is not None and any(getattr(m, "motor_errors", None) or ())

    def resume(self):
        """Returns None, or why it didn't (a driver is still in alarm)."""
        if self.running() and self.motor_fault():
            return ("A motor driver still reports an alarm. Fix it (see the Motor error window), "
                    "then resume.")
        if self.overload is not None:
            self.press("load_resume")              # put the bit back first
        elif self.running():
            self.machine.resume()

    def abort(self):
        m = self.machine
        self._flush_run_time()
        self.overload, self.retract = None, None
        if m is not None:
            m.abort()
        self.toolchange = None
        self.prompt = None

    # ------------------------------------------------------------ G-code after an abort

    ABORT_WAIT_S = 0.5                 # let the controller finish the abort before sending
    ABORT_GIVE_UP_S = 15.0             # not idle by then (E-stop, alarm): drop it

    def _queue_abort_gcode(self):
        """An abort skips the program's own M9 / end G-code, so Setup > Preferences > "After an
        abort" (default M9, dust off; owner, 2026-12-02) runs once the machine is idle. tick() sends it."""
        lines = self.job_macros().get(ABORT_KEY) or []
        self._abort_lines = deque(lines)
        self._abort_at = self.clock()

    def _run_abort_gcode(self, now):
        m = self.machine
        if not self._abort_lines:
            return
        if m is None or now - self._abort_at > self.ABORT_GIVE_UP_S:
            self._abort_lines.clear()
            return
        if now - self._abort_at < self.ABORT_WAIT_S or m.busy or self.running():
            return
        if m.status["state"] != P.MachState.IDLE:
            return
        try:
            m.mdi(self._abort_lines.popleft())
        except (GcodeError, RuntimeError):
            self._abort_lines.clear()

    def feed(self, d):
        m = self.machine
        if m is not None:
            {1: m.feed_override_up, -1: m.feed_override_down, 0: m.reset_overrides}[d]()

    def spindle(self, d):
        m = self.machine
        if m is not None:
            {1: m.spindle_override_up, -1: m.spindle_override_down, 0: m.reset_overrides}[d]()

    # ------------------------------------------------------------ machine events

    def on_event(self, kind, **info):
        m = self.machine
        if self._goto_event(kind, info):
            return
        self.jog_path.on_event(m, kind, info)
        if kind == "program_start":
            self.started_at = self.started_at or self.clock()
        elif kind == "state":
            st = info["state"]
            if st == P.MachState.HOLD and self.running() and self.paused_at is None:
                self.paused_at = self.clock()
            elif self.paused_at is not None and st != P.MachState.HOLD and self.overload is None:
                self.paused_total += self.clock() - self.paused_at
                self.paused_at = None
            if st == P.MachState.HOLD and self.overload and self.overload["stage"] == "holding":
                self._overload_held()
            if self.running() and st in (P.MachState.SPINDLE_USER_ON, P.MachState.SPINDLE_USER_OFF):
                on = st == P.MachState.SPINDLE_USER_ON
                self.prompt = Prompt("spindle", "Spindle",
                                     "Turn the spindle %s, then tap Continue." % ("ON" if on else "OFF"),
                                     [("spindle_done", "Continue", "go")])
            if st == P.MachState.ESTOP and self.running():
                self.prompt = Prompt("error", "E-stop", "The E-stop was pressed. The job stopped.",
                                     [("ok", "OK", "value")])
        elif kind == "motor_errors":
            # A driver alarm the controller itself didn't act on (owner, 2026-12-14: an unplugged
            # Y motor stayed IDLE, nothing stopped): pause the job. In MOTOR_ERROR / E-stop the
            # controller has stopped it already.
            if (any(info.get("errors") or ()) and self.running() and not self.paused() and
                    m.status["state"] not in (P.MachState.MOTOR_ERROR, P.MachState.ESTOP)):
                self.hold()
        elif kind == "m0_pause":
            if self.paused_at is None:
                self.paused_at = self.clock()
            msg = info.get("message") or ""
            self.prompt = Prompt("m0", "Program paused (M0)",
                                 ((msg + "\n\n") if msg else "") +
                                 "The program stopped at line %d. Tap Resume to carry on." %
                                 info.get("line", 0),
                                 [("m0_resume", "Resume", "go"), ("abort", "Abort job", "abort")])
        elif kind == "m0_resume":
            if self.paused_at is not None:
                self.paused_total += self.clock() - self.paused_at
                self.paused_at = None
            if self.prompt is not None and self.prompt.kind == "m0":
                self.prompt = None
        elif kind == "toolchange_request":
            self._flush_run_time()                 # the time so far belongs to the old tool
            self._start_toolchange(info.get("tool", 0))
        elif kind == "routine_done" and info.get("name") == "retract" and self.retract:
            self.retract = None
            if info["ok"]:
                self._end_overload()
                if m is not None:
                    m.resume()
            else:
                self.overload = None
                if m is not None:
                    m.abort()
                self.prompt = Prompt("error", "Spindle load pause",
                                     "%s\n\nThe job was stopped." % info.get("message", ""),
                                     [("ok", "OK", "value")])
        elif kind == "routine_done" and info.get("name") == "toolchange" and self.toolchange:
            tc, self.toolchange = self.toolchange, None
            if info["ok"]:
                self.tooling.changed(tc)
                self.prompt = None
                if tc.needs_z_reprobe:
                    self.prompt = Prompt("error", "Tool changed",
                                         "No tool setter: the new tool's length isn't known. The "
                                         "job continues with the old Z zero.", [("ok", "OK", "value")])
            else:
                self.tooling.lost()
                if m is not None:
                    m.set_tool_offset(0.0)
                    m.abort()
                self.prompt = Prompt("error", "Tool change failed",
                                     "%s\n\nThe job was stopped." % info.get("message", ""),
                                     [("ok", "OK", "value")])
        elif kind == "program_end":
            pass                                   # "done" follows once the queue has drained
        elif kind == "done" and info.get("job") == "program":
            self._finished()
        elif kind == "aborted":
            if self.started_at and self.ended_at is None:
                self.jog_path.job_ended(m)         # the bit is at the work: a new way back starts
            self._flush_run_time()
            self.ended_at = self.clock()
            self.last_result = "aborted"
            self._queue_abort_gcode()
        elif kind == "error" and (self.running() or self.started_at and self.ended_at is None):
            self.jog_path.job_ended(m)
            self._flush_run_time()
            self.ended_at = self.clock()
            self.last_result = "error"
            line = info.get("line")
            self.prompt = Prompt("error", "Controller error" if info.get("code") is not None
                                 else "G-code error",
                                 "%s%s\n\nThe job stopped." % (info.get("text", "error"),
                                                               " (line %s)" % line if line else ""),
                                 [("ok", "OK", "value")])

    def _start_toolchange(self, tool):
        m = self.machine
        if m is None:
            return
        cur = self.store.get("current_tool")
        if tool == 0 and self.tooling.tracks_number():
            m.abort()
            self.prompt = Prompt("error", "Tool change", "The program asked for a tool change "
                                 "without a tool number (T). The job was stopped.",
                                 [("ok", "OK", "value")])
            return
        if self.store.get("toolchange_mode") == ToolChangeMode.DISABLED or \
                self.tooling.skip_program_change(tool):
            # Same tool (or tool changes off): carry on without stopping.
            m.continue_after_toolchange()
            return
        nxt, now = self.tooling.change_labels(tool)
        tc = ManualToolChange(self.store, next_tool=tool, current_tool=cur,
                              next_label=nxt, current_label=now,
                              return_to=m.status["mpos"], spindle_rpm=m.spindle.get("rpm", 0),
                              spindle_target=m.spindle.get("target", 0),
                              spindle_reference=self.store.get("spindle_reference"),
                              old_tool_offset=m.tool_offset or 0.0)
        self.toolchange = tc
        try:
            m.run_routine(tc, during_job=True)
        except RuntimeError as e:
            self.toolchange = None
            m.abort()
            self.prompt = Prompt("error", "Tool change", str(e), [("ok", "OK", "value")])

    def toolchange_prompt(self):
        """The tool-change card, built fresh from the routine's state."""
        tc = self.toolchange
        if tc is None:
            return None
        return self.tooling.prompt(tc, self._units() == "in", "Cancel")

    def overload_prompt(self):
        """The card while a job is paused for high spindle load (built fresh each time)."""
        o = self.overload
        if o is None:
            return None
        head = ("The spindle load reached %d %% (limit %d %%), so the job paused."
                % (round(o["load"]), o["limit"]))
        r = self.retract
        if r is not None and r.waiting is None:
            return Prompt("load", "Spindle load", head + "\n\n" + (r.status or "Raising the bit."),
                          [("abort", "Abort job", "abort")])
        if r is not None:
            text = (head + "\n\nThe bit is raised and the spindle is off. Check the bit and the "
                    "work, then tap Resume: the spindle starts, the bit goes back down into the "
                    "cut and the job carries on.")
        else:
            text = head + "\n\nTap Resume to carry on, or Abort."
        return Prompt("load", "Spindle load", text,
                      [("load_resume", "Resume", "go"), ("abort", "Abort job", "abort")])

    def current_prompt(self):
        return self.toolchange_prompt() or self.overload_prompt() or self.prompt

    def press(self, button, diameter=None, unit=None):
        """Answer the current prompt."""
        m = self.machine
        if self.toolchange and self.tooling.press(self.toolchange, button, diameter, unit):
            pass
        elif button == "load_resume":
            if self.retract is not None:
                self.retract.confirm()             # routine_done then resumes the job
            elif self.overload is not None:
                self._end_overload()
                if m is not None:
                    m.resume()
        elif button == "m0_resume":
            if m is not None:
                m.resume()
            self.prompt = None
        elif button == "spindle_done":
            if m is not None:
                m.spindle_release()
            self.prompt = None
        elif button == "abort":
            self.abort()
        elif button == "reload_yes":
            self.prompt = None
            if self.file is not None:
                self.load(self.file.path, rapids=self.file.rapids)
        else:                                      # incl. "reload_no": keep the loaded version
            self.prompt = None

    # ------------------------------------------------------------ tool run time

    def tick(self):
        """Called every UI refresh: counts the time the loaded tool cuts (job running, spindle on,
        not paused, not in a tool change) for the Tools screen's run time per tool."""
        now = self.clock()
        self._run_abort_gcode(now)
        self._watch_file(now)
        self._watch_rotation()
        self.move.tick()
        self.place.tick()
        last, self._tick_at = self._tick_at, now
        if last is None or not self.running():
            return
        m = self.machine
        self.record_load()
        self._watch_load(now)
        on = bool(m.status.get("spindle_on") or (m.spindle.get("rpm") or 0) > 0)
        if on and not self.paused() and self.toolchange is None:
            self._run_acc += min(max(now - last, 0.0), 2.0)
        if self._run_acc >= 60.0:                   # don't write the SD card every refresh
            self._flush_run_time()

    # ------------------------------------------------------------ loaded file replaced

    def _watch_file(self, now):
        """The loaded file changed on disk (new upload through the web page or the share) while no
        job runs: ask whether to load the new version. Waits until the file stops changing (two
        polls with the same signature, so a copy in progress doesn't ask early); a declined
        version isn't asked about again."""
        if self.file is None:
            return
        if self._watch_at is not None and now - self._watch_at < WATCH_S:
            return
        self._watch_at = now
        m = self.machine
        if self.running() or (m is not None and m.busy):
            return
        sig = _signature(self.file.path)
        settled = sig == self._seen_sig
        self._seen_sig = sig
        if sig is None or not settled or sig in (self._file_sig, self._asked_sig):
            return
        if self.prompt is not None:               # another card is up: ask when it's gone
            return
        self._asked_sig = sig
        self.prompt = Prompt("reload", "File changed",
                             "%s was replaced with a new version.\n\nLoad the new version?"
                             % self.file.name,
                             [("reload_yes", "Load new version", "go"),
                              ("reload_no", "Keep current", "value")])

    # ------------------------------------------------------------ spindle load pause

    def _watch_load(self, now):
        """Setup > Spindle: pause the job when the load stays at / over the limit."""
        m = self.machine
        if not self.store.get("load_pause") or self.overload is not None or self.paused() or \
                self.toolchange is not None or m.routine is not None:
            self._load_since = None
            return
        load = m.spindle.get("load")
        rpm, target = m.spindle.get("rpm") or 0, m.spindle.get("target") or 0
        spun_up = rpm > 0 and (not target or rpm >= PARAMS.value("load.spinup_pct", self.store) / 100.0 * target * m.overrides[1] / 100.0)
        limit = int(self.store.get("load_pause_pct"))
        if load is None or not spun_up or load < limit:
            self._load_since = None
            return
        if self._load_since is None:
            self._load_since = now
        if now - self._load_since < PARAMS.value("load.hold_s", self.store):
            return
        self._load_since = None
        self.overload = {"load": load, "limit": limit, "stage": "holding"}
        if self.paused_at is None:
            self.paused_at = now
        m.feed_hold()
        if m.status["state"] == P.MachState.HOLD:
            self._overload_held()

    def _overload_held(self):
        """The job is in feed hold: raise the bit (if set), else just wait for the user."""
        m = self.machine
        self.overload["stage"] = "paused"
        if not self.store.get("load_retract") or m is None:
            return
        r = LoadRetract(self.store, spindle_rpm=m.spindle.get("rpm", 0),
                        spindle_target=m.spindle.get("target", 0))
        try:
            m.run_routine(r, during_job=True)
            self.retract = r
        except RuntimeError as e:
            self.prompt = Prompt("error", "Spindle load", "Couldn't raise the bit: %s. The job is "
                                 "paused." % e, [("ok", "OK", "value")])

    def _end_overload(self):
        self.overload = None
        if self.paused_at is not None:
            self.paused_total += self.clock() - self.paused_at
            self.paused_at = None

    def _flush_run_time(self):
        acc, self._run_acc = self._run_acc, 0.0
        n = self.store.get("current_tool")
        if acc > 0 and n:
            self.tooling.add_run_time(n, acc)

    def _finished(self):
        self.jog_path.job_ended(self.machine)
        self._flush_run_time()
        self.ended_at = self.clock()
        self.last_result = "complete"
        f = self.file
        deleted = None
        if self.delete_after_run and f is not None and self.trash is not None:
            try:
                self.trash.put(f.path)
                deleted = f.name
            except OSError as e:
                deleted = "!" + str(e)
        text = "%s finished in %s." % (f.name if f else "Program", fmt_duration(self.elapsed()))
        if deleted and not deleted.startswith("!"):
            text += "\n\n%s was moved to the trash (Files > Trash)." % deleted
        elif deleted:
            text += "\n\nCouldn't move the file to the trash: %s" % deleted[1:]
        if self.store.get("program_end_popup") or (deleted and deleted.startswith("!")):
            self.prompt = Prompt("complete", "Program complete", text, [("ok", "OK", "value")])
        if deleted and not deleted.startswith("!"):
            self.file = None
            self.clear_load_history()
            self.on_change()

    # ------------------------------------------------------------ web uploads

    def upload(self, path, load):
        """A file arrived from the web page. Loads it only when asked and nothing is running.
        Returns (loaded, message)."""
        if not load:
            return False, "Saved %s." % os.path.basename(path)
        m = self.machine
        busy = self.running() or (m is not None and m.busy)
        if busy:
            return False, "Saved %s. Not loaded: a program is running." % os.path.basename(path)
        err = self.load(path)
        if err:
            return False, err
        if self.file.errors:
            return True, "Loaded %s, but it has %d line(s) the controller can't run." % (
                self.file.name, len(self.file.errors))
        return True, "Loaded %s." % self.file.name
