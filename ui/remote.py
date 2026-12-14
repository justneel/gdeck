"""Remote control of a running gDeck over SSH, for test sessions (owner, 2026-12-13: "you should be
able to control gdeck and the firmware through ssh to automate most of it").

Off unless asked for: `touch ~/.config/gdeck/remote_control` (or `python3 -m ui.app --remote`),
then restart gDeck. It listens on a Unix socket, ~/.config/gdeck/remote.sock, mode 0600: only the
Pi's own user (over SSH) can reach it, nothing on the network. Remove the flag to turn it off.

Client, on the Pi (from gdeck/):

    python3 -m ui.remote status
    python3 -m ui.remote raw line='$I'              # a $ line to the controller, replies back
    python3 -m ui.remote mdi line='G0 X10'           # through gDeck's G-code layer, like MDI
    python3 -m ui.remote ui                          # screen, popup text, buttons on screen
    python3 -m ui.remote click label='Home all'      # presses a visible button
    python3 -m ui.remote screenshot path=/tmp/s.png
    python3 -m ui.remote py code='m.status'          # anything else, inside gDeck
    python3 -m ui.remote help

Every command but `wait` / `raw`'s reply window runs on the GTK thread with the machine lock held
(ui/mainlock.py), exactly like a tap on the screen, so it goes through the same checks: motion is
refused while not set up, not homed, in a job, and so on. Nothing here bypasses gDeck.

Also kept, for `traffic` / `events`: the last controller traffic (the controller's own trace_lines,
so without the status polls) and the last machine events, whether or not the Debug trace is on.
"""
import collections
import json
import os
import socket
import sys
import threading
import time
import traceback

FLAG_NAME = "remote_control"
SOCK_NAME = "remote.sock"
KEEP = 3000                      # traffic lines / events kept
TIMEOUT_S = 30.0


def conf_dir():
    return os.environ.get("GDECK_CONF") or os.path.expanduser("~/.config/gdeck")


def enabled(store_dir=None):
    return os.path.exists(os.path.join(store_dir or conf_dir(), FLAG_NAME))


def sock_path(store_dir=None):
    return os.path.join(store_dir or conf_dir(), SOCK_NAME)


# ------------------------------------------------------------------ traffic tap


class Ring:
    """Numbered entries; since(n) gives those after n."""

    def __init__(self, keep=KEEP):
        self.items = collections.deque(maxlen=keep)
        self.seq = 0
        self._lock = threading.Lock()

    def add(self, **entry):
        with self._lock:
            self.seq += 1
            entry.update(n=self.seq, t=round(time.time(), 3))
            self.items.append(entry)

    def since(self, n=0, limit=500):
        with self._lock:
            out = [e for e in self.items if e["n"] > n]
        return out[-limit:] if limit else out


class TapLink:
    """Wraps the controller link: everything sent and received goes into the ring as text."""

    def __init__(self, link, ring, trace_lines):
        self.link, self.ring, self.trace_lines = link, ring, trace_lines

    def _keep(self, tag, data, outgoing):
        try:
            for text in self.trace_lines(data, outgoing):
                self.ring.add(dir=tag, text=text)
        except Exception:                 # never let the tap break the connection
            self.ring.add(dir=tag, text=repr(data))

    def write(self, data):
        self._keep("TX", data, True)
        self.link.write(data)

    def read(self):
        data = self.link.read()
        if data:
            self._keep("RX", data, False)
        return data

    def close(self):
        self.link.close()

    def __getattr__(self, name):          # anything else the machine asks the link for
        return getattr(self.link, name)


# ------------------------------------------------------------------ helpers


def _name(v):
    return getattr(v, "name", v)


def _widget_text(w):
    from gi.repository import Gtk
    if isinstance(w, Gtk.Button):
        t = w.get_label()
        if t:
            return t
        return " ".join(_texts(w, buttons=False)) or None
    if isinstance(w, Gtk.Label):
        return w.get_text()
    return None


def _walk(w):
    from gi.repository import Gtk
    yield w
    if isinstance(w, Gtk.Container):
        for c in w.get_children():
            yield from _walk(c)


def _shown(w):
    return w.get_mapped() and w.is_visible()


def _texts(root, buttons=True):
    from gi.repository import Gtk
    out = []
    for w in _walk(root):
        if w is root or not _shown(w):
            continue
        if isinstance(w, Gtk.Label) and w.get_text().strip():
            if not any(isinstance(p, Gtk.Button) for p in _parents(w, root)) or not buttons:
                out.append(w.get_text().strip())
    return out


def _parents(w, root):
    p = w.get_parent()
    while p is not None and p is not root:
        yield p
        p = p.get_parent()


def _buttons(root):
    from gi.repository import Gtk
    out = []
    for w in _walk(root):
        if isinstance(w, Gtk.Button) and _shown(w):
            t = _widget_text(w)
            if t:
                out.append((t.strip(), w))
    return out


# ------------------------------------------------------------------ server


class Server:
    def __init__(self, app, path=None):
        self.app = app
        self.path = path or sock_path()
        self.traffic = Ring()
        self.events = Ring()
        self.sock = None
        self.ns = {}                      # py command's globals, kept between calls

    # --- hooks the app calls

    def wrap_link(self, link, trace_lines):
        return TapLink(link, self.traffic, trace_lines)

    def on_event(self, kind, info):
        if kind == "mpos":
            return
        safe = {k: (v if isinstance(v, (int, float, str, bool, type(None), list, tuple, dict))
                    else repr(v)) for k, v in info.items()}
        self.events.add(kind=kind, info=safe)

    # --- socket

    def start(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        old = os.umask(0o177)
        try:
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.bind(self.path)
        finally:
            os.umask(old)
        os.chmod(self.path, 0o600)
        self.sock.listen(4)
        threading.Thread(target=self._accept, name="gdeck-remote", daemon=True).start()
        print("%s gdeck: remote control on %s" % (time.strftime("%F %T"), self.path), flush=True)

    def stop(self):
        if self.sock is not None:
            try:
                self.sock.close()
                os.unlink(self.path)
            except OSError:
                pass

    def _accept(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            f = conn.makefile("rwb")
            for raw in f:
                try:
                    req = json.loads(raw.decode())
                    reply = {"ok": True, "result": self.handle(req)}
                except Exception as e:
                    reply = {"ok": False, "error": "%s: %s" % (type(e).__name__, e),
                             "trace": traceback.format_exc(limit=4)}
                f.write((json.dumps(reply, default=repr) + "\n").encode())
                f.flush()

    # --- running on the GTK thread

    def _main(self, fn):
        """Run fn on the GTK thread with the machine lock (as a tap would) and return its value."""
        from . import mainlock
        box = {}

        def run():
            try:
                box["v"] = fn()
            except BaseException as e:    # noqa: B902 - handed back to the caller's thread
                box["e"] = e
        if mainlock.LOCK is not None:
            mainlock.LOCK.deliver(run)
        else:                             # not threaded (tests): through GLib
            from gi.repository import GLib
            done = threading.Event()
            GLib.idle_add(lambda: (run(), done.set(), False)[-1])
            if not done.wait(TIMEOUT_S):
                raise TimeoutError("the screen didn't answer")
        if "e" in box:
            raise box["e"]
        return box.get("v")

    # --- commands

    def handle(self, req):
        cmd = req.pop("cmd", "help")
        fn = getattr(self, "cmd_" + cmd, None)
        if fn is None:
            raise ValueError("unknown command %r (try help)" % cmd)
        return fn(**req)

    def cmd_help(self):
        return {name[4:]: (getattr(self, name).__doc__ or "").strip()
                for name in sorted(dir(self)) if name.startswith("cmd_")}

    def _machine(self):
        m = self.app.conn.machine
        if m is None:
            raise RuntimeError("no controller connected (%s)" % self.app.conn.error)
        return m

    def cmd_status(self):
        """Connection, firmware, state, positions, homed, blocks, alarms, screen, job."""
        def get():
            app, m = self.app, self.app.conn.machine
            out = {"connected": m is not None, "conn_error": app.conn.error,
                   "controller_setting": app.store.get("controller_firmware"),
                   "screen": app.stack.get_visible_child_name(),
                   "popup": bool(app.popups.current),
                   "job_file": app.run.file.name if app.run.file else None,
                   "job_running": app.run.running(), "job_progress": app.run.progress()}
            if m is not None:
                st = dict(m.status)
                st["state"] = _name(st.get("state"))
                out.update(machine=type(m).__name__, status=st,
                           homed=getattr(m, "homed", None),
                           motion_block=getattr(m, "motion_block", None),
                           motor_errors=getattr(m, "motor_errors", None),
                           version=getattr(m, "version", None),
                           plugins=getattr(m, "plugins", None),
                           expressions=getattr(m, "expressions", None),
                           driver_faults=getattr(m, "driver_faults", None),
                           ngc=m.gcode.dialect.ngc, dialect=m.gcode.dialect.firmware,
                           board=getattr(m, "board", None),
                           busy=m.job is not None or m.routine is not None)
            return out
        return self._main(get)

    def cmd_events(self, since=0, limit=200):
        """Machine events after number `since` (each has n; pass the last n next time)."""
        return self.events.since(int(since), int(limit))

    def cmd_traffic(self, since=0, limit=300):
        """Controller traffic (TX/RX, without status polls) after number `since`."""
        return self.traffic.since(int(since), int(limit))

    def cmd_raw(self, line, wait=1.0):
        """Send one line to the controller as written ($I, $$, $RTS, $SDS, $X, $N=v, $J=...);
        returns the traffic of the next `wait` seconds. gDeck queues it like its own queries."""
        start = self.traffic.seq
        self._main(lambda: self._machine()._queue(line, "query"))
        time.sleep(float(wait))
        return [e["dir"] + " " + e["text"] for e in self.traffic.since(start, 0)]

    def cmd_mdi(self, line, wait=0.5):
        """A G-code line through gDeck's G-code layer, as the MDI popup sends it (idle only)."""
        start = self.traffic.seq
        self._main(lambda: self._machine().mdi(line))
        time.sleep(float(wait))
        return [e["dir"] + " " + e["text"] for e in self.traffic.since(start, 0)]

    def cmd_rt(self, what):
        """hold | resume | abort | unlock | reset_motor (soft reset; firmware pulses faulted drivers)."""
        calls = {"hold": "feed_hold", "resume": "resume", "abort": "abort", "unlock": "unlock",
                 "reset_motor": "reset_motor"}
        if what not in calls:
            raise ValueError("one of %s" % ", ".join(calls))
        return self._main(lambda: getattr(self._machine(), calls[what])())

    def cmd_home(self, axis="all"):
        """Home like the Machine screen's buttons (axis: all, x, y, z, xy)."""
        return self._main(lambda: self.app.panel.home(axis))

    def cmd_jog(self, x=0.0, y=0.0, z=0.0, a=0.0, speed=1000.0):
        """A relative jog (mm, mm/min), as one step."""
        return self._main(lambda: self._machine().jog_by(float(x), float(y), float(z), float(a),
                                                          float(speed)))

    def cmd_load(self, path):
        """Load a job file (as from Files); Run shows it."""
        return self._main(lambda: self.app._load_file(path))

    def cmd_start(self, from_line=1):
        """Start the loaded job (Run's Start, without its confirmation card)."""
        return self._main(lambda: self.app.run.start(int(from_line)))

    def cmd_show(self, screen):
        """Switch screen: machine, run, probe, files, tools, settings."""
        return self._main(lambda: self.app.show(screen))

    def cmd_ui(self):
        """What is on the screen: screen name, popup texts and buttons, screen buttons."""
        def get():
            app = self.app
            name = app.stack.get_visible_child_name()
            scr = app.stack.get_visible_child()
            out = {"screen": name, "buttons": [t for t, _w in _buttons(scr)],
                   "texts": _texts(scr)[:80]}
            if app.popups.current is not None:
                out["popup_texts"] = _texts(app.popups.current)
                out["popup_buttons"] = [t for t, _w in _buttons(app.popups.current)]
            return out
        return self._main(get)

    def cmd_click(self, label, index=0):
        """Press a visible button by its text (popup first; exact, then case-insensitive part)."""
        def press():
            app = self.app
            roots = ([app.popups.current] if app.popups.current is not None else []) + \
                [app.stack.get_visible_child(), app.nav]
            for root in roots:
                btns = _buttons(root)
                for match in (lambda t: t == label, lambda t: label.lower() in t.lower()):
                    hits = [w for t, w in btns if match(t)]
                    if hits:
                        w = hits[int(index)]
                        if not w.get_sensitive():
                            raise RuntimeError("%r is greyed out" % label)
                        w.clicked()
                        return _widget_text(w)
                if app.popups.current is not None and root is app.popups.current:
                    raise RuntimeError("a popup is open and has no %r: %s" %
                                       (label, [t for t, _w in btns]))
            raise RuntimeError("no button %r on screen" % label)
        return self._main(press)

    def cmd_screenshot(self, path="/tmp/gdeck-screen.png"):
        """PNG of the whole screen (scp it back to look at it)."""
        def grab():
            from gi.repository import Gdk
            root = Gdk.get_default_root_window()
            pb = Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())
            pb.savev(path, "png", [], [])
            return path
        return self._main(grab)

    def cmd_wait(self, until="idle", timeout=60.0):
        """Wait (not holding anything) until the machine is idle with nothing queued
        (until=idle) or a state name (e.g. ALARM); returns the state reached."""
        end = time.monotonic() + float(timeout)
        while time.monotonic() < end:
            def get():
                m = self.app.conn.machine
                if m is None:
                    return None, True
                return _name(m.status.get("state")), m.job is not None or m.routine is not None
            state, busy = self._main(get)
            if until == "idle" and state == "IDLE" and not busy:
                return state
            if until != "idle" and state == until.upper():
                return state
            time.sleep(0.2)
        raise TimeoutError("still %s after %s s" % (state, timeout))

    def cmd_py(self, code):
        """Run Python inside gDeck (GTK thread, lock held). Names: app, m (machine), panel, run,
        store, server. An expression returns its value; statements return None (set `_`)."""
        def go():
            ns = self.ns
            ns.update(app=self.app, m=self.app.conn.machine, panel=self.app.panel,
                      run=self.app.run, store=self.app.store, server=self)
            try:
                return eval(compile(code, "<remote>", "eval"), ns)
            except SyntaxError:
                exec(compile(code, "<remote>", "exec"), ns)
                return ns.get("_")
        return self._main(go)

    def cmd_restart(self):
        """Quit gDeck; the launcher's runner shows the selector, which starts it again."""
        return self._main(lambda: self.app.quit(0))


# ------------------------------------------------------------------ client


def call(req, path=None, timeout=None):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout or TIMEOUT_S + float(req.get("timeout", 0) or 0) + float(req.get("wait", 0) or 0))
    s.connect(path or sock_path())
    with s:
        f = s.makefile("rwb")
        f.write((json.dumps(req) + "\n").encode())
        f.flush()
        return json.loads(f.readline().decode())


def _value(text):
    try:
        return json.loads(text)
    except ValueError:
        return text


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    path = None
    if argv[0].startswith("--sock="):
        path = argv.pop(0)[7:]
    req = {"cmd": argv[0]}
    for a in argv[1:]:
        k, _, v = a.partition("=")
        req[k] = v if k in ("line", "code", "label", "path") else _value(v)
    try:
        reply = call(req, path)
    except (FileNotFoundError, ConnectionRefusedError):
        print("gDeck isn't running with remote control (touch %s, then restart gDeck)" %
              os.path.join(conf_dir(), FLAG_NAME), file=sys.stderr)
        return 3
    if not reply.get("ok"):
        print(reply.get("error"), file=sys.stderr)
        print(reply.get("trace", ""), file=sys.stderr)
        return 1
    res = reply.get("result")
    if isinstance(res, list) and all(isinstance(x, str) for x in res):
        print("\n".join(res))
    else:
        print(json.dumps(res, indent=1, default=repr))
    return 0


if __name__ == "__main__":
    sys.exit(main())
