"""Web upload page: send G-code files to the machine from a laptop or phone on the same network.

Upload only, by the owner's choice (2026-11-15): the touchscreen stays the only place that moves
the machine. Address: http://<pi address>/ (port 80, owner's choice 2026-11-16).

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

  GET  /              the page
  GET  /api/files     job files [{name, size, mtime}]
  GET  /api/status    {state, file, running}
  PUT  /api/upload?name=<file>&load=0|1   body = the file  ->  {ok, loaded, message}
  /carve/...          the job-files share (WebDAV for Finder, ui/web/dav.py), only while it's on
"""
import json
import os
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..files import logic as F
from . import dav

PORT = 8000            # what the server listens on
PUBLIC_PORT = 80       # what people type (redirected to PORT)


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

    def __init__(self, job_dir, status, uploaded, in_main=None, share=None):
        self.job_dir = job_dir          # callable -> folder
        self.status = status            # callable -> dict
        self.uploaded = uploaded        # callable(path, load) -> (loaded, message)
        self.in_main = in_main or (lambda fn: fn())
        self.share = None               # dav.Share while the job-files share is on, else None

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

        def do_GET(self):
            if self._is_dav():
                return self._dav()
            url = urllib.parse.urlparse(self.path)
            if url.path in ("/", "/index.html"):
                data = PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif url.path == "/api/files":
                folder = bridge.job_dir()
                files = [{"name": e.name, "size": e.size, "mtime": e.mtime}
                         for e in F.list_dir(folder, "date") if not e.is_dir]
                self._json(200, files)
            elif url.path == "/api/status":
                try:
                    self._json(200, bridge.call(bridge.status, 3.0))
                except Exception as e:
                    self._json(503, {"error": str(e)})
            else:
                self._json(404, {"error": "not found"})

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
                path = F.save_upload(name, data, bridge.job_dir())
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
    def __init__(self, bridge, port=PORT, host="", public_port=PUBLIC_PORT, redirect=redirect_port):
        self.bridge, self.port, self.host = bridge, port, host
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
        if self.wanted_public and self.wanted_public != self.port:
            if self.redirect(self.wanted_public, self.port):
                self.public_port = self.wanted_public
            else:
                self.error = "port %d redirect not added; page is on %d" % (self.wanted_public,
                                                                          self.port)
        return True

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CNC upload</title>
<style>
:root { --bg:#16191d; --card:#1f252b; --line:#2f3840; --text:#e8ecef; --dim:#9aa7b2;
        --go:#138a6a; --warn:#c98a1b; --bad:#b3362c; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:17px/1.45 system-ui, sans-serif; }
main { max-width:760px; margin:0 auto; padding:20px 16px 48px; }
h1 { font-size:24px; margin:0 0 4px; } .dim { color:var(--dim); }
#status { margin:0 0 18px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:18px; margin-bottom:18px; }
#drop { border:2px dashed #3a4b59; border-radius:10px; padding:34px 16px; text-align:center; cursor:pointer; }
#drop.over { border-color:var(--go); background:#13261f; }
label.opt { display:flex; gap:10px; align-items:flex-start; margin-top:14px; }
label.opt input { width:22px; height:22px; margin-top:2px; }
button { font:inherit; background:var(--go); color:#fff; border:0; border-radius:8px; padding:10px 18px; }
.bar { height:10px; background:#0d0f12; border-radius:6px; overflow:hidden; margin-top:12px; display:none; }
.bar > div { height:100%; width:0; background:var(--go); }
#log div { padding:6px 0; border-bottom:1px solid var(--line); }
.ok { color:#6fd58a; } .err { color:#ff8a7e; }
table { width:100%; border-collapse:collapse; } td { padding:8px 4px; border-bottom:1px solid var(--line); }
td.r { text-align:right; color:var(--dim); white-space:nowrap; }
</style></head><body><main>
<h1>Send files to the CNC</h1>
<p id="status" class="dim">Connecting...</p>
<div class="card">
  <div id="drop">Drop G-code files here, or <button id="pick" type="button">Choose files</button>
    <input id="file" type="file" multiple accept=".nc,.gcode,.ngc,.tap,.cnc,.gc,.txt" hidden></div>
  <label class="opt"><input type="checkbox" id="load">
    <span>Load it on the Run screen when it arrives<br><span class="dim">Only if no program is
    running. With several files, the last one is loaded.</span></span></label>
  <div class="bar" id="bar"><div></div></div>
  <div id="log"></div>
</div>
<div class="card"><b>Job files</b> <span class="dim">(newest first)</span>
  <table id="files"></table></div>
<p class="dim">Upload only. Start, stop and jog from the touchscreen.</p>
</main><script>
const $ = s => document.querySelector(s);
const loadBox = $("#load");
try { loadBox.checked = localStorage.getItem("gdeck-load") === "1"; } catch (e) {}
loadBox.onchange = () => { try { localStorage.setItem("gdeck-load", loadBox.checked ? "1" : "0"); } catch (e) {} };
function size(n) { return n < 1024 ? n + " B" : n < 1048576 ? (n/1024).toFixed(1) + " KB" : (n/1048576).toFixed(1) + " MB"; }
function esc(s) { return s.replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }
function log(text, cls) { const d = document.createElement("div"); d.className = cls || ""; d.textContent = text; $("#log").prepend(d); }
async function refresh() {
  try {
    const s = await (await fetch("/api/status")).json();
    $("#status").textContent = (s.state || "?") + (s.file ? " · loaded: " + s.file : " · no file loaded") + (s.running ? " · program running" : "");
  } catch (e) { $("#status").textContent = "Touchscreen not answering"; }
  try {
    const f = await (await fetch("/api/files")).json();
    $("#files").innerHTML = f.slice(0, 60).map(x => "<tr><td>" + esc(x.name) + "</td><td class=r>" + size(x.size) + "</td><td class=r>" + new Date(x.mtime*1000).toLocaleString() + "</td></tr>").join("") || "<tr><td class=dim>No files yet</td></tr>";
  } catch (e) {}
}
function upload(file, load) {
  return new Promise(res => {
    const x = new XMLHttpRequest();
    x.open("PUT", "/api/upload?name=" + encodeURIComponent(file.name) + "&load=" + (load ? 1 : 0));
    const bar = $("#bar"), fill = bar.firstElementChild;
    bar.style.display = "block"; fill.style.width = "0";
    x.upload.onprogress = e => { if (e.lengthComputable) fill.style.width = (100 * e.loaded / e.total) + "%"; };
    x.onload = () => { let r = {}; try { r = JSON.parse(x.responseText); } catch (e) {}
      log(r.message || (file.name + ": " + x.status), r.ok ? "ok" : "err"); res(); };
    x.onerror = () => { log(file.name + ": upload failed", "err"); res(); };
    x.send(file);
  });
}
async function send(files) {
  files = Array.from(files);
  for (let i = 0; i < files.length; i++) await upload(files[i], loadBox.checked && i === files.length - 1);
  $("#bar").style.display = "none"; refresh();
}
$("#pick").onclick = e => { e.stopPropagation(); $("#file").click(); };
$("#drop").onclick = () => $("#file").click();
$("#file").onchange = e => send(e.target.files);
const drop = $("#drop");
drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = e => { e.preventDefault(); drop.classList.remove("over"); send(e.dataTransfer.files); };
refresh(); setInterval(refresh, 5000);
</script></body></html>
"""
