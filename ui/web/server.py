"""Web page: live status, job files and the stop buttons, from a laptop or phone on the same network.

Scope (owner, 2026-11-25; docs/web-ui.md): watch the job (state, position, progress, top-view
toolpath, spindle load, "needs you" alerts with sound), manage the job files (folders, rename,
move, delete to the trash, folder uploads, download, load on the touchscreen) and Hold / Abort a
running job. Nothing here starts motion: Start, Resume, jog, home, probe, zero and settings stay on
the touchscreen (the 2026-11-15 "upload only" rule, widened only by the stop buttons). Hold / Abort
are not an E-stop: they need the network, the Pi and gDeck working. Anyone on the network can use
it (owner's choice). Address: http://<pi address>/ (port 80, owner's choice 2026-11-16).

Port 80: the UI runs as rtcnc, which can't listen below 1024, and ufw on the factory image only
lets in 22, 8000 and 8080. So the server listens on 8000 (as before; stock RTS-X uses 8000 for its
own web UI, but the two never run at the same time) and at start-up we add a NAT redirect
80 -> 8000 with `sudo -n iptables` (rtcnc has NOPASSWD sudo, as RTS-X uses for nmcli). The
redirect happens before ufw's input filter sees the packet, so ufw needs no new rule. The factory
image already has this rule (/etc/iptables/rules.v4, loaded at boot by netfilter-persistent, for
RTS-X's web UI on 8000), so normally the check finds it; we only add it (not saved) if it's gone. If it can't be added
(e.g. on a desktop) the page is still on :8000.

Python stdlib only (http.server in a background thread). Files go into the job files (~/gcode).
Each upload can ask to be loaded on the Run screen ("Load it"); that happens only if no program
is running (RunPanel.upload decides, on the GTK main thread).

  GET  /                      the page (ui/web/page.py)
  GET  /api/status            live status (WebApi.status); also for Home Assistant
  GET  /api/events            Server-Sent Events: job_started / job_finished / job_aborted / error /
                              m0_pause / toolchange_waiting / hold / abort / estop (JSON per event)
  GET  /api/events/recent?after=<id>   the same, as a list (for pollers)
  GET  /api/toolpath          loaded file's toolpath summary; /api/toolpath.bin the segments
  GET  /api/ls?dir=<rel>      folders and files; /api/info?path= details; /api/download?path=
  GET  /api/trash             trash items
  GET  /api/files             job files in the top folder [{name, size, mtime}] (old page)
  POST /api/hold | /api/abort                         a running job only
  POST /api/mkdir {dir, name} | /api/rename {path, name} | /api/move {paths, to}
       /api/delete {paths} | /api/restore {ids} | /api/purge {ids} | /api/load {path}
       /api/output {n, on}                            only while no job or routine runs
  PUT  /api/upload?name=<file or sub/folder/file>&dir=<rel>&load=0|1   body = the file
  /cnc/...          the job-files share (WebDAV for Finder, ui/web/dav.py), only while it's on

POSTs must carry the header "X-gDeck: 1": a page on another site can't add it without a CORS
preflight, which this server never allows, so it can't make your browser abort a job.
"""
import json
import os
import queue
import shutil
import subprocess
import threading
import urllib.parse
import socket
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..files import logic as F
from . import dav
from .api import WebError, file_info
from .page import PAGE

PORT = 8000            # what the server listens on
PUBLIC_PORT = 80       # what people type (redirected to PORT)
TLS_PORT = 8443        # HTTPS with the touchscreen's own certificate (ui/web/tls.py)


def _sudo(args):
    try:
        return subprocess.run(["sudo", "-n"] + args, capture_output=True, timeout=10).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def redirect_port(public=PUBLIC_PORT, port=PORT, run=_sudo):
    """Add (once) an iptables NAT rule public -> port. Returns True if the rule is in place."""
    rule = ["PREROUTING", "-p", "tcp", "--dport", str(public), "-j", "REDIRECT",
            "--to-ports", str(port)]
    if run(["iptables", "-t", "nat", "-C"] + rule) == 0:
        return True
    return run(["iptables", "-t", "nat", "-A"] + rule) == 0
MAX_UPLOAD = 256 * 1024 * 1024


class Bridge:
    """What the page needs from the app. Calls that touch the UI run through `in_main`
    (GLib.idle_add in the app, direct in tests)."""

    def __init__(self, job_dir, status, uploaded, in_main=None, share=None, api=None):
        self.job_dir = job_dir          # callable -> folder
        self.status = status            # callable -> dict
        self.uploaded = uploaded        # callable(path, load) -> (loaded, message)
        self.in_main = in_main or (lambda fn: fn())
        self.share = None               # dav.Share while the job-files share is on, else None
        self.api = api                  # ui.web.api.WebApi (None: only the old upload routes)

    def call(self, fn, timeout=10.0):
        """Run fn on the main thread and wait for its result."""
        box, done = {}, threading.Event()

        def run():
            try:
                box["v"] = fn()
            except Exception as e:             # report, never kill the server thread
                box["e"] = e
            done.set()
            return False
        self.in_main(run)
        if not done.wait(timeout):
            raise TimeoutError("the touchscreen didn't answer")
        if "e" in box:
            raise box["e"]
        return box.get("v")


def make_handler(bridge):
    class Handler(BaseHTTPRequestHandler):
        server_version = "gDeck"
        protocol_version = "HTTP/1.1"      # keep-alive for Finder; every reply has a length
        # Headers and body leave as one write (flushed after each request), and Nagle is off:
        # unbuffered, they went out as two packets and Nagle + the Mac's delayed ACK stalled
        # every request ~40 ms, which made mounting the share (many requests) slow.
        wbufsize = -1

        def setup(self):
            super().setup()
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

        def _is_dav(self):
            p = urllib.parse.urlparse(self.path).path
            return p == dav.PREFIX or p.startswith(dav.PREFIX + "/")

        def _dav(self):
            if self._is_dav():
                dav.handle(self, bridge.share)
            else:
                self.close_connection = True
                self._json(404, {"error": "not found"})

        def log_message(self, fmt, *args):     # quiet
            pass

        def _json(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        def do_HEAD(self):
            self._dav()

        def _send(self, code, data, ctype, extra=()):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _api(self, fn, timeout=10.0):
            """Run fn on the main thread; WebError -> its code, anything else -> 500."""
            try:
                return 200, bridge.call(fn, timeout)
            except WebError as e:
                return e.code, {"ok": False, "message": e.message}
            except TimeoutError as e:
                return 503, {"ok": False, "message": str(e)}
            except Exception as e:                       # noqa: BLE001  report, keep serving
                return 500, {"ok": False, "message": "%s: %s" % (type(e).__name__, e)}

        def do_GET(self):
            if self._is_dav():
                return self._dav()
            url = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(url.query)
            arg = lambda k, d="": (q.get(k) or [d])[0]      # noqa: E731
            api = bridge.api
            path = url.path
            if path in ("/", "/index.html"):
                self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            elif path == "/api/files":
                folder = bridge.job_dir()
                files = [{"name": e.name, "size": e.size, "mtime": e.mtime}
                         for e in F.list_dir(folder, "date") if not e.is_dir]
                self._json(200, files)
            elif path == "/api/status":
                code, obj = self._api(api.status if api else bridge.status, 3.0)
                self._json(code, obj)
            elif api is None:
                self._json(404, {"error": "not found"})
            elif path == "/api/events":
                self._events(api, int(arg("after", "0") or 0))
            elif path == "/api/events/recent":
                self._json(200, api.events.recent(int(arg("after", "0") or 0)))
            elif path == "/api/toolpath":
                self._json(*self._api(api.toolpath_meta))
            elif path == "/api/toolpath.bin":
                code, data = self._api(api.toolpath_bin, 20.0)
                if code == 200:
                    self._send(200, data, "application/octet-stream")
                else:
                    self._json(code, data)
            elif path == "/api/ls":
                self._json(*self._api(lambda: api.ls(arg("dir"))))
            elif path == "/api/trash":
                self._json(*self._api(api.trash_list))
            elif path == "/api/info":
                try:
                    p = api.path(arg("path"))
                    if not os.path.isfile(p):
                        raise WebError(400, "Not a file.")
                    vel = api.store.get("axis_velocity")
                    from ui.controller import gcode_layer
                    self._json(200, file_info(p, min(vel[0], vel[1]), gcode_layer(api.store)))
                except WebError as e:
                    self._json(e.code, {"ok": False, "message": e.message})
                except OSError as e:
                    self._json(500, {"ok": False, "message": str(e)})
            elif path == "/api/download":
                self._download(api, arg("path"))
            else:
                self._json(404, {"error": "not found"})

        def _download(self, api, rel):
            try:
                p = api.path(rel)
                if not os.path.isfile(p):
                    raise WebError(400, "Not a file.")
                size = os.path.getsize(p)
                name = os.path.basename(p)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.send_header("Content-Disposition",
                                 "attachment; filename*=UTF-8''%s" % urllib.parse.quote(name))
                self.end_headers()
                with open(p, "rb") as f:
                    shutil.copyfileobj(f, self.wfile, 65536)
            except WebError as e:
                self._json(e.code, {"ok": False, "message": e.message})

        def _events(self, api, after):
            """Server-Sent Events until the client goes away (keep-alive comment every 15 s)."""
            q = api.events.subscribe()
            self.close_connection = True
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                for ev in api.events.recent(after):
                    self._sse(ev)
                while True:
                    try:
                        ev = q.get(timeout=15.0)
                    except queue.Empty:
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                        continue
                    if ev is None:
                        return
                    if ev["id"] > after:
                        self._sse(ev)
            except (OSError, ValueError):
                pass
            finally:
                api.events.unsubscribe(q)

        def _sse(self, ev):
            self.wfile.write(("id: %d\nevent: %s\ndata: %s\n\n" % (
                ev["id"], ev["type"], json.dumps(ev))).encode())
            self.wfile.flush()

        def do_POST(self):
            url = urllib.parse.urlparse(self.path)
            api = bridge.api
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if n < 0 or n > 1 << 20:
                self.close_connection = True
                return self._json(413, {"ok": False, "message": "Too big"})
            raw = self.rfile.read(n) if n else b""
            if api is None:
                return self._json(404, {"error": "not found"})
            if self.headers.get("X-gDeck") != "1":
                return self._json(403, {"ok": False, "message": "Missing X-gDeck header"})
            try:
                body = json.loads(raw or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"ok": False, "message": "Body must be a JSON object"})
            g = body.get
            lst = lambda k: [str(x) for x in (g(k) or []) if isinstance(x, str)]   # noqa: E731
            routes = {
                "/api/hold": lambda: api.hold(),
                "/api/abort": lambda: api.abort(),
                "/api/mkdir": lambda: api.mkdir(str(g("dir", "")), str(g("name", ""))),
                "/api/rename": lambda: api.rename(str(g("path", "")), str(g("name", ""))),
                "/api/move": lambda: api.move(lst("paths"), str(g("to", ""))),
                "/api/delete": lambda: api.delete(lst("paths")),
                "/api/restore": lambda: api.restore(lst("ids")),
                "/api/purge": lambda: api.purge(lst("ids")),
                "/api/load": lambda: api.load(str(g("path", ""))),
                "/api/output": lambda: api.set_output(g("n"), bool(g("on"))),
            }
            fn = routes.get(url.path)
            if fn is None:
                return self._json(404, {"error": "not found"})
            code, res = self._api(fn)
            if code == 200:
                res = {"ok": True, "message": res}
            self._json(code, res)

        def do_PUT(self):
            if self._is_dav():
                return self._dav()
            url = urllib.parse.urlparse(self.path)
            if url.path != "/api/upload":
                self.close_connection = True
                self._json(404, {"error": "not found"})
                return
            q = urllib.parse.parse_qs(url.query)
            name = (q.get("name") or [""])[0]
            sub = (q.get("dir") or [""])[0]
            load = (q.get("load") or ["0"])[0] == "1"
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if n < 0 or n > MAX_UPLOAD:
                self.close_connection = True
                self._json(413, {"ok": False, "message": "File too big"})
                return
            data = self.rfile.read(n)
            try:
                if bridge.api is not None:
                    folder, name = bridge.api.upload_target(sub, name)
                else:
                    folder = bridge.job_dir()
                path = F.save_upload(name, data, folder)
            except WebError as e:
                self._json(e.code, {"ok": False, "loaded": False, "message": e.message})
                return
            except (ValueError, OSError) as e:
                self._json(400, {"ok": False, "loaded": False, "message": str(e)})
                return
            try:
                loaded, msg = bridge.call(lambda: bridge.uploaded(path, load))
            except Exception as e:
                loaded, msg = False, "Saved %s (%s)." % (os.path.basename(path), e)
            self._json(200, {"ok": True, "loaded": bool(loaded), "message": msg,
                             "name": os.path.basename(path)})

    for _m in dav.DAV_METHODS:
        setattr(Handler, "do_" + _m, Handler._dav)
    return Handler


class UploadServer:
    def __init__(self, bridge, port=PORT, host="", public_port=PUBLIC_PORT, redirect=redirect_port,
                 tls_port=None, make_cert=None):
        self.bridge, self.port, self.host = bridge, port, host
        self.tls_port, self.make_cert = tls_port, make_cert     # make_cert() -> (cert, key) | None
        self.tls_httpd = None
        self.tls_error = None
        self.httpd = None
        self.error = None
        self.wanted_public = public_port
        self.redirect = redirect
        self.public_port = port         # the port people should use (80 once redirected)

    def start(self):
        try:
            self.httpd = ThreadingHTTPServer((self.host, self.port), make_handler(self.bridge))
        except OSError as e:
            self.error = str(e)
            return False
        self.httpd.daemon_threads = True
        t = threading.Thread(target=self.httpd.serve_forever, name="gdeck-web", daemon=True)
        t.start()
        self._start_tls()
        if self.wanted_public and self.wanted_public != self.port:
            if self.redirect(self.wanted_public, self.port):
                self.public_port = self.wanted_public
            else:
                self.error = "port %d redirect not added; page is on %d" % (self.wanted_public,
                                                                          self.port)
        return True

    def _start_tls(self):
        """HTTPS on tls_port, same handler. A failure only leaves HTTPS off."""
        if self.tls_port is None or self.make_cert is None:
            return
        try:
            files = self.make_cert()
            if not files:
                raise OSError("couldn't make a certificate")
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(*files)
            h = ThreadingHTTPServer((self.host, self.tls_port), make_handler(self.bridge))
            # handshake in the connection's own thread, so a stalled client can't block accept()
            h.socket = ctx.wrap_socket(h.socket, server_side=True, do_handshake_on_connect=False)
        except (OSError, ssl.SSLError) as e:
            self.tls_error = str(e)
            self.tls_httpd = None
            return
        h.daemon_threads = True
        self.tls_httpd = h
        threading.Thread(target=h.serve_forever, name="gdeck-web-tls", daemon=True).start()

    def stop(self):
        if self.bridge.api is not None:
            self.bridge.api.events.close()
        if self.tls_httpd:
            self.tls_httpd.shutdown()
            self.tls_httpd.server_close()
            self.tls_httpd = None
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
