"""What the web page can see and do (docs/web-ui.md), without HTTP. Server: ui/web/server.py.

Owner's choices (2026-11-25): live status first, then files, then a Home Assistant API; nothing
on the page starts motion. The only machine actions are Hold and Abort of a running job (no
Resume), and outputs only while no job or routine runs. Anyone on the home network may use it
(no PIN, as the upload page).

Threads: everything that touches the app (status, hold / abort, files, load) is called on the
GTK main thread by the server (Bridge.call). The event hub is thread-safe: the app pushes from
the main thread, each /api/events connection reads from its own queue.
"""
import os
import queue
import shutil
import threading
import time
from array import array

from comm.gcode import ModalState, m0_message
from comm.gcode.toolpath import build, fmt_duration

from ..files import logic as F

MM_PER_IN = 25.4
MAX_INFO_LINES = 400000       # bigger files: size only (as the Files screen)
WAIT_ALERT_S = 60.0           # "tool change waiting" again after this long (forum: phone alert)


class WebError(Exception):
    """A refused request: (HTTP code, message for the page)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


# ------------------------------------------------------------------ events

class EventHub:
    """Job events for the page's alerts and for Home Assistant (Server-Sent Events)."""

    def __init__(self, keep=50, clock=time.time):
        self.clock = clock
        self._lock = threading.Lock()
        self._subs = []
        self._recent = []
        self._keep = keep
        self._id = 0

    def push(self, kind, **data):
        with self._lock:
            self._id += 1
            ev = {"id": self._id, "type": kind, "time": self.clock()}
            ev.update(data)
            self._recent = (self._recent + [ev])[-self._keep:]
            subs = list(self._subs)
        for q in subs:
            q.put(ev)
        return ev

    def recent(self, after=0):
        with self._lock:
            return [e for e in self._recent if e["id"] > after]

    def subscribe(self):
        q = queue.Queue()
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def close(self):
        """Wake every reader (server stopping)."""
        with self._lock:
            subs, self._subs = self._subs, []
        for q in subs:
            q.put(None)


# ------------------------------------------------------------------ paths

def _clean_part(p):
    p = p.strip()
    if not p or p in (".", "..") or p.startswith(".") or "\0" in p or "/" in p or "\\" in p:
        raise WebError(400, "Bad name: %r" % p)
    return p


def rel_parts(rel):
    """'a/b/c.nc' -> ['a', 'b', 'c.nc']; refuses .., hidden names, absolute paths."""
    rel = (rel or "").replace("\\", "/").strip("/")
    return [_clean_part(p) for p in rel.split("/")] if rel else []


class WebApi:
    def __init__(self, machine, run, panel, store, trash, job_dir=F.job_dir, clock=time.monotonic,
                 busy_paths=lambda: ()):
        self._machine = machine          # callable -> Machine or None
        self.run, self.panel, self.store, self.trash = run, panel, store, trash
        self.job_dir = job_dir
        self.clock = clock
        self.busy_paths = busy_paths     # files the network share is still writing
        self.events = EventHub()
        self._tp_key, self._tp = None, None
        self._waiting = None             # (kind, since, alerted again)

    @property
    def machine(self):
        return self._machine()

    # ============================================================== status

    def status(self):
        m, run = self.machine, self.run
        v = self.panel.view()
        units = v.units
        k = MM_PER_IN if units == "in" else 1.0
        out = {"state": v.state, "tone": v.tone, "connected": m is not None and
               m.status.get("state") is not None, "units": units, "wcs": v.wcs,
               "file": run.file.name if run.file else None,
               "file_path": self.rel(run.file.path) if run.file else None,
               "running": run.running(), "paused": run.paused(),
               "homed": bool(m is not None and m.homed and all(m.homed[:3])),
               "tool": run.tooling.current_text(units == "in") or None,
               "routine": getattr(v, "routine", None) or None,
               "result": run.last_result}
        out["axes"] = [{"axis": r.axis, "work": r.work, "machine": r.machine, "homed": r.homed}
                       for r in v.rows]
        line, total, frac, elapsed, left = run.progress()
        out["progress"] = {"line": line, "total": total, "fraction": round(frac, 4),
                           "elapsed": round(elapsed, 1), "left": None if left is None else round(left),
                           "elapsed_text": fmt_duration(elapsed) if elapsed else "",
                           "left_text": fmt_duration(left) if left is not None else "",
                           "operation": m0_message(run.operation() or "") or None}
        p = run.current_prompt()
        out["prompt"] = None if p is None else {"kind": p.kind, "title": p.title, "text": p.text}
        out["can_stop"] = run.running()
        if m is not None:
            sp = m.spindle
            out["feed"] = {"actual": round(m.status.get("feed", 0) / k, 1),
                           "target": round(m.status.get("target_feed", 0) / k, 1),
                           "unit": "in/min" if units == "in" else "mm/min",
                           "override": m.overrides[0]}
            out["spindle"] = {"on": bool(m.status.get("spindle_on") or sp.get("rpm")),
                              "rpm": sp.get("rpm") or 0, "load": sp.get("load"),
                              "override": m.overrides[1]}
            out["outputs"] = [{"n": i, "label": lbl, "on": bool(m.outputs and m.outputs[i])}
                              for i, lbl in enumerate(self.store.get("output_labels"))]
            out["inputs"] = list(m.inputs) if m.inputs is not None else None
            out["tool_pos"] = self._tool_pos(m, k)
        return out

    def _tool_pos(self, m, k):
        if m.work_offset is None:
            return None
        tlo = getattr(m, "tool_offset", None) or 0.0
        return [round((m.status["mpos"][i] - m.work_offset[i] - (tlo if i == 2 else 0.0)) / k, 4)
                for i in range(3)]

    # ============================================================== stop buttons (only)

    def hold(self):
        if not self.run.running():
            raise WebError(409, "No job is running.")
        if self.run.paused():
            return "Already paused."
        self.run.hold()
        self.events.push("hold", source="web")
        return "Hold sent. Resume on the touchscreen."

    def abort(self):
        if not self.run.running():
            raise WebError(409, "No job is running.")
        self.run.abort()
        self.events.push("abort", source="web")
        return "Job aborted."

    # ============================================================== outputs (Home Assistant)

    def set_output(self, n, on):
        m = self.machine
        if m is None:
            raise WebError(503, "Not connected.")
        if not isinstance(n, int) or not 0 <= n <= 3:
            raise WebError(400, "Output must be 0 to 3.")
        if m.busy:
            raise WebError(409, "Outputs can't be switched from the web while a job or routine runs.")
        m.set_output(n, bool(on))
        return "%s %s." % (self.store.get("output_labels")[n], "on" if on else "off")

    # ============================================================== events from the app

    def on_event(self, kind, **info):
        """Called with every Machine event (main thread)."""
        run = self.run
        name = run.file.name if run.file else None
        if kind == "program_start":
            self.events.push("job_started", file=name)
        elif kind == "done" and info.get("job") == "program":
            self.events.push("job_finished", file=name,
                             elapsed=round(run.elapsed(), 1), text=fmt_duration(run.elapsed()))
        elif kind == "aborted":
            self.events.push("job_aborted", file=name)
        elif kind == "error" and (run.running() or run.started_at):
            self.events.push("error", text=info.get("text"), line=info.get("line"))
        elif kind == "m0_pause":
            self.events.push("m0_pause", line=info.get("line"), message=info.get("message") or "")
        elif kind == "m0_resume":
            self.events.push("resumed", line=info.get("line"))
        elif kind == "estop":
            self.events.push("estop")

    def tick(self):
        """UI refresh: 'needs you' alerts for the tool-change card, and again after a minute."""
        p = self.run.current_prompt()
        kind = p.kind if p is not None else None
        if kind != (self._waiting or (None,))[0]:
            self._waiting = (kind, self.clock(), False) if kind else None
            if kind == "toolchange":
                self.events.push("toolchange_waiting", title=p.title, text=p.text, again=False)
            return
        if self._waiting and not self._waiting[2] and kind in ("toolchange", "m0") and \
                self.clock() - self._waiting[1] >= WAIT_ALERT_S:
            self._waiting = (kind, self._waiting[1], True)
            self.events.push("toolchange_waiting" if kind == "toolchange" else "m0_pause",
                             title=p.title, text=p.text, again=True)

    # ============================================================== toolpath (top view)

    def toolpath_meta(self):
        f = self.run.file
        if f is None:
            return {"id": None}
        tp = f.toolpath
        k = MM_PER_IN if self.panel.units() == "in" else 1.0
        lo, hi = self.run.envelope()
        return {"id": "%x" % id(f), "segments": len(tp), "file": f.name,
                "lo": [round(v, 3) for v in tp.move_lo[:2]] if tp.has_cuts else None,
                "hi": [round(v, 3) for v in tp.move_hi[:2]] if tp.has_cuts else None,
                "travel_lo": None if lo is None else [round(v, 3) for v in lo[:2]],
                "travel_hi": None if hi is None else [round(v, 3) for v in hi[:2]],
                "scale": k}

    def toolpath_bin(self):
        """Native-endian (the Pi and browsers are little-endian), n segments: x0[n] y0[n] x1[n]
        y1[n] float32 (work mm), line[n] int32 (file line), kind[n] uint8 (0 rapid, 1 cut).
        Cached per loaded file."""
        f = self.run.file
        if f is None:
            return b""
        if self._tp_key == id(f):
            return self._tp
        tp = f.toolpath
        pts = tp.pts
        cols = [pts[c::6] for c in (0, 1, 3, 4)]
        data = b"".join(c.tobytes() for c in cols) + array("i", tp.line).tobytes() + bytes(tp.kind)
        self._tp_key, self._tp = id(f), data
        return data

    # ============================================================== files

    def root(self):
        return self.job_dir()

    def path(self, rel, must_exist=True):
        root = os.path.realpath(self.root())
        p = os.path.join(root, *rel_parts(rel))
        real = os.path.realpath(p)
        if real != root and not real.startswith(root + os.sep):
            raise WebError(400, "Outside the job files.")
        if must_exist and not os.path.exists(p):
            raise WebError(404, "Not found: %s" % rel)
        return p

    def rel(self, path):
        root = os.path.realpath(self.root())
        real = os.path.realpath(path)
        if real == root:
            return ""
        if not real.startswith(root + os.sep):
            return None
        return os.path.relpath(real, root).replace(os.sep, "/")

    def _loaded_rel(self):
        return self.rel(self.run.file.path) if self.run.file else None

    def _refuse_running(self, paths):
        """A running job's file (or a folder holding it) can't be moved or deleted."""
        if not self.run.running() or self.run.file is None:
            return
        busy = os.path.realpath(self.run.file.path)
        for p in paths:
            rp = os.path.realpath(p)
            if busy == rp or busy.startswith(rp + os.sep):
                raise WebError(409, "%s is running. Wait until the job ends." % os.path.basename(p))

    def ls(self, rel=""):
        p = self.path(rel)
        if not os.path.isdir(p):
            raise WebError(400, "Not a folder.")
        busy = self.busy_paths()
        now = time.time()
        folders, files = [], []
        for e in F.list_dir(p, "name"):
            if e.is_dir:
                folders.append({"name": e.name, "mtime": e.mtime})
            else:
                files.append({"name": e.name, "size": e.size, "mtime": e.mtime,
                              "copying": F.copying(e, busy, now)})
        return {"dir": "/".join(rel_parts(rel)), "folders": folders, "files": files,
                "loaded": self._loaded_rel(), "running": self.run.running()}

    def mkdir(self, rel, name):
        parent = self.path(rel)
        p = os.path.join(parent, _clean_part(name))
        if os.path.exists(p):
            raise WebError(409, "%s already exists." % name)
        os.makedirs(p)
        return "Created %s." % name

    def rename(self, rel, name):
        p = self.path(rel)
        name = _clean_part(name)
        if os.path.isfile(p) and not F.is_gcode(name):
            raise WebError(400, "Keep a G-code ending (%s), or the Files screen won't list it." %
                           ", ".join(F.GCODE_EXT[:4]))
        dst = os.path.join(os.path.dirname(p), name)
        if os.path.exists(dst):
            raise WebError(409, "%s already exists." % name)
        self._refuse_running([p])
        os.rename(p, dst)
        self._follow_loaded(p, dst)
        return "Renamed to %s." % name

    def move(self, rels, to):
        dest = self.path(to)
        if not os.path.isdir(dest):
            raise WebError(400, "Not a folder.")
        srcs = [self.path(r) for r in rels]
        self._refuse_running(srcs)
        moved = 0
        for s in srcs:
            rd, rs = os.path.realpath(dest), os.path.realpath(s)
            if rd == rs or rd.startswith(rs + os.sep):
                raise WebError(400, "Can't move a folder into itself.")
            if os.path.dirname(rs) == rd:
                continue
            dst = F.unique_path(dest, os.path.basename(s))
            shutil.move(s, dst)
            self._follow_loaded(s, dst)
            moved += 1
        return "Moved %d item%s." % (moved, "" if moved == 1 else "s")

    def _follow_loaded(self, old, new):
        """The loaded (not running) file was renamed or moved: keep pointing at it."""
        f = self.run.file
        ro, rp = os.path.realpath(old), os.path.realpath(f.path) if f is not None else ""
        if f is not None and (rp == ro or rp.startswith(ro + os.sep)):
            f.path = os.path.join(new, os.path.relpath(f.path, old)) if os.path.isdir(new) \
                else new
            f.name = os.path.basename(f.path)
            self.run.on_change()

    def delete(self, rels):
        paths = [self.path(r) for r in rels]
        self._refuse_running(paths)
        for p in paths:
            lp = os.path.realpath(self.run.file.path) if self.run.file is not None else ""
            rp = os.path.realpath(p)
            if lp and (lp == rp or lp.startswith(rp + os.sep)):
                self.run.unload()
            self.trash.put(p)
        return "Moved %d item%s to the trash." % (len(paths), "" if len(paths) == 1 else "s")

    def trash_list(self):
        return [{"id": i["id"], "name": i["name"], "from": self.rel(i["from"]) or "",
                 "deleted": i["deleted"], "size": i.get("size", 0)} for i in self.trash.items()]

    def restore(self, ids):
        for i in ids:
            try:
                self.trash.restore(i)
            except StopIteration:
                raise WebError(404, "Not in the trash any more.") from None
        return "Restored %d item%s." % (len(ids), "" if len(ids) == 1 else "s")

    def purge(self, ids):
        for i in ids:
            self.trash.purge(i)
        return "Deleted %d item%s for good." % (len(ids), "" if len(ids) == 1 else "s")

    def load(self, rel):
        p = self.path(rel)
        if not os.path.isfile(p):
            raise WebError(400, "Not a file.")
        loaded, msg = self.run.upload(p, True)
        if not loaded:
            raise WebError(409, msg)
        return msg

    def upload_target(self, rel_dir, name):
        """(folder, file name) for an upload: `name` may carry subfolders (folder uploads), which
        are created. The folder must be inside the job files."""
        parts = rel_parts(name.replace("\\", "/"))
        if not parts:
            raise WebError(400, "No file name.")
        folder = self.path(rel_dir)
        for sub in parts[:-1]:
            folder = os.path.join(folder, sub)
            os.makedirs(folder, exist_ok=True)
        return folder, parts[-1]


def file_info(path, rapid_mm_min=5000.0, layer=None):
    """For the page's file details (run in the server thread: big files take a while)."""
    st = os.stat(path)
    out = {"name": os.path.basename(path), "size": st.st_size, "mtime": st.st_mtime}
    with open(path, errors="replace") as f:
        lines = f.read().splitlines()
    out["lines"] = len(lines)
    if len(lines) > MAX_INFO_LINES:
        return out
    prog = layer.translate_program(lines, ModalState())   # the selected controller's layer
    tp = build(prog.source, rapid_mm_min=rapid_mm_min, total=len(lines))
    out["errors"] = [str(e) for e in prog.errors[:5]]
    out["error_count"] = len(prog.errors)
    out["tools"] = tp.tools
    out["time"] = round(tp.seconds)
    out["time_text"] = fmt_duration(tp.seconds)
    out["size_mm"] = [round(v, 2) for v in tp.size()] if tp.has_cuts else None
    out["lowest_z_mm"] = round(tp.lo[2], 3) if tp.has_cuts else None
    return out


__all__ = ["WebApi", "WebError", "EventHub", "file_info", "rel_parts"]
