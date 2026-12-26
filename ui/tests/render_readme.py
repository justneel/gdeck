"""
Render the screenshots in README.md (docs/img/) with the fake controller: the real app at
1080x1920, scaled to 720x1280, running a sample job. Needs GTK 3 and Pillow. The web page shot also
needs node with Playwright; without them it is skipped and the old image stays.

    python3 ui/tests/render_readme.py docs/img
    xvfb-run -a python3 ui/tests/render_readme.py docs/img     (no display)
"""
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from ui.tests import render_screens as RS  # noqa: E402  (sets the job / trash / USB folders)
from ui.tests.render_settings import button_labelled, pump  # noqa: E402
from gi.repository import GLib, Gtk  # noqa: E402
from PIL import Image  # noqa: E402

from comm.controllers.rts import protocol as P  # noqa: E402
from ui.app import App  # noqa: E402
from ui.files import logic as F  # noqa: E402
from ui.web.api import WebApi  # noqa: E402
from ui.web.server import Bridge, UploadServer  # noqa: E402

settle, wait = RS.settle, RS.wait
JOB = "compass_rose_sign.nc"
SIZE = (720, 1280)

WEB_SHOT = """
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 900, height: 740 }, deviceScaleFactor: 1.5 });
  await p.goto(process.argv[2]);
  await p.waitForTimeout(2500);
  await p.screenshot({ path: process.argv[3] });
  await b.close();
})().catch(e => { console.error(e.message); process.exit(1); });
"""


def rounded_rect(w, h, r, z, step=9):
    """Closed outline, centered on X0 Y0, as G1 lines."""
    pts = []
    for cx, cy, a0 in ((w / 2 - r, h / 2 - r, 0), (r - w / 2, h / 2 - r, 90),
                       (r - w / 2, r - h / 2, 180), (w / 2 - r, r - h / 2, 270)):
        for a in range(a0, a0 + 91, step):
            pts.append((cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))))
    pts.append(pts[0])
    return pts


def sample_job():
    """A sign: pocketed ring, an eight-point star, then the outline cut out with a second tool."""
    out = ["(compass rose sign)", "G21 G90 G17", "(STOCK/BLOCK, 260, 220, 12, 130, 110, 12)", "T1 M6", "M3 S18000", "G0 Z15"]

    def path(pts, z, feed):
        out.append("G0 X%.3f Y%.3f" % pts[0])
        out.append("G0 Z2")
        out.append("G1 Z%.3f F400" % z)
        out.extend("G1 X%.3f Y%.3f F%d" % (x, y, feed) for x, y in pts[1:])
        out.append("G0 Z5")

    for z in (-1.5, -3.0):
        for r in range(74, 90, 4):
            out.extend(["G0 X%d Y0" % r, "G0 Z2", "G1 Z%.3f F400" % z])
            for a in range(30, 361, 30):
                x0, y0 = (r * f(math.radians(a - 30)) for f in (math.cos, math.sin))
                x1, y1 = (r * f(math.radians(a)) for f in (math.cos, math.sin))
                out.append("G3 X%.3f Y%.3f I%.3f J%.3f F2400" % (x1, y1, -x0, -y0))
            out.append("G0 Z5")
    for scale in (1.0, 0.8, 0.6, 0.4, 0.2):
        star = []
        for i in range(17):
            r = scale * ((66 if i % 4 == 0 else 44) if i % 2 == 0 else 16)
            a = math.radians(90 + i * 22.5)
            star.append((r * math.cos(a), r * math.sin(a)))
        path(star, -2.0, 1800)
    out += ["G0 Z15", "T2 M6", "M3 S16000", "G0 Z15"]
    for z in (-4, -8, -12):
        path(rounded_rect(240, 200, 24, z), z, 2000)
    return out + ["G0 Z15", "M5", "M30"]


def load_at(line, n):
    """A plausible spindle load for the job line (the fake reports what it is told)."""
    return 38 + 26 * math.sin(line / 9.0) + (22 if line > n * 0.75 else 0)


def positions(lines):
    """Work position and feed at the end of each job line (index = line number)."""
    pos, feed, out = [0.0, 0.0, 15.0], 0.0, [([0.0, 0.0, 15.0], 0.0)]
    for text in lines:
        rapid = text.startswith("G0")
        for w in () if text.startswith("(") else text.split():
            if w[0] in "XYZ":
                pos["XYZ".index(w[0])] = float(w[1:])
            elif w[0] == "F":
                feed = float(w[1:])
        out.append((list(pos), 8000.0 if rapid else feed))
    return out


def main():
    out = os.path.abspath(sys.argv[1])
    os.makedirs(out, exist_ok=True)
    jobs = os.environ["GDECK_JOB_DIR"]
    os.makedirs(os.path.join(jobs, "Shop fixtures"))
    os.makedirs(os.environ["GDECK_USB_DIRS"])
    job = sample_job()
    small = ["G21", "G0 Z5", "G1 Z-1 F300", "G1 X50 F1000", "G1 Y50", "G1 X0", "G1 Y0", "G0 Z5", "M30"]
    old = time.time() - 3600
    for name, lines in ((JOB, job), ("cabinet_door_left.nc", small), ("coaster_v_carve.nc", small),
                        ("drawer_front.gcode", small), ("spoilboard_surfacing.nc", small)):
        with open(os.path.join(jobs, name), "w") as f:
            f.write("\n".join(lines) + "\n")
        os.utime(os.path.join(jobs, name), (old, old))      # not "copying"

    win = Gtk.OffscreenWindow()
    win.set_size_request(1080, 1920)
    app = App(fake=True, store_dir=tempfile.mkdtemp(), window=win, web=False)
    st = app.store
    for key, value in (("toolchange_mode", 1), ("toolset_enable", True),
                       ("toolset_location", [10.0, 20.0, -50.0]),
                       ("manual_toolchange_location", [300.0, 10.0, -20.0]),
                       ("spindle_reference", 104.0), ("current_tool", 1),
                       ("tools", [{"number": 1, "diameter": 6.35, "name": "1/4 downcut"},
                                  {"number": 2, "diameter": 3.175, "name": "1/8 upcut"}]),
                       ("output_labels", ["Dust", "VFD power", "Air", "Lights"]),
                       ("output_startup", [False, True, False, False])):
        st.set(key, value)
    app.start()
    pump()
    fake = app.conn.link
    fake.homed = [True] * 4
    fake.mpos = [420.0, 330.0, -20.0, 0.0]
    fake.offset = [400.0, 320.0, -60.0, 0.0]
    fake.contacts = {(2, -1): -95.0}
    fake.lines_per_poll = 1
    settle(app, 1.0)

    def snap(name):
        settle(app, 0.4)
        raw = os.path.join(tempfile.gettempdir(), "gdeck-readme.png")
        win.get_pixbuf().savev(raw, "png", [], [])
        im = Image.open(raw).convert("RGB")
        assert im.size == (1080, 1920), im.size
        im.resize(SIZE, Image.LANCZOS).save(os.path.join(out, name + ".png"), optimize=True)
        print(name)

    def click(root, label):
        b = button_labelled(root, label)
        assert b is not None, label
        b.clicked()

    # The fake only counts job lines: make it report the position, feed, spindle and load that go
    # with the line it is on, as a controller cutting this job would.
    where = positions(job)
    reply, feed = fake._reply, [0.0]

    def with_feed(op, data=b""):
        if op == P.Reply.STATUS_LITE:
            data = data[:18] + struct.pack("<2f", feed[0], feed[0]) + data[26:]
        return reply(op, data)
    fake._reply = with_feed

    def cutting():
        line = app.conn.machine.current_line or 0
        on = app.run.running() and app.run.toolchange is None and 4 <= line < len(where)
        feed[0] = where[line][1] if on else 0.0
        if on:                                  # (off: the tool change routine has the spindle)
            fake.spindle_rpm = 18000
            fake.mpos[:3] = [w + o for w, o in zip(where[line][0], fake.offset)]
            fake.spindle_load = load_at(line, len(job))

    def until(cond, seconds=60):
        def step():
            cutting()
            return cond()
        assert wait(app, step, seconds), "timed out: %s, %s" % (app.conn.machine.status, app.run.last_result)

    def idle():
        until(lambda: app.conn.machine.status["state"] == P.MachState.IDLE, 20)

    snap("machine")

    app.show("files")
    scr = app.files_screen
    row = next(r for r in scr.rows if getattr(r.data, "name", "") == JOB)
    scr._pick(row)
    scr.list.select_row(row)
    settle(app, 0.6)
    snap("files")
    click(scr, "Load")
    settle(app, 0.5)

    run = app.run_screen
    click(run, "▶  Start")
    click(app.popups.current, "Start")
    until(lambda: (app.conn.machine.current_line or 0) > 125)
    snap("run")

    # the web page, from the same running job
    api = WebApi(lambda: app.conn.machine, app.run, app.panel, app.store, app.trash)
    srv = UploadServer(Bridge(F.job_dir, app._web_status, app._web_upload, in_main=GLib.idle_add,
                              api=api), port=0, public_port=None, host="127.0.0.1")
    if shutil.which("node") and srv.start():
        js = os.path.join(tempfile.mkdtemp(), "shot.js")
        with open(js, "w") as f:
            f.write(WEB_SHOT)
        fake.lines_per_poll = 0                 # the job waits while the browser starts
        p = subprocess.Popen(["node", js, "http://127.0.0.1:%d/" % srv.httpd.server_address[1],
                              os.path.join(out, "web.png")])
        wait(app, lambda: p.poll() is not None, 40)
        print("web" if p.poll() == 0 else "web: skipped (Playwright failed)")
        fake.lines_per_poll = 1
        srv.stop()

    until(lambda: app.run.toolchange is not None and app.run.toolchange.waiting == "clear")
    app.run.press("tc_ok")
    until(lambda: app.run.toolchange is not None and app.run.toolchange.waiting == "change")
    settle(app, 1.2)
    snap("tool-change")
    app.run.press("tc_ok")
    until(lambda: app.run.last_result == "complete", 45)
    app.run.press("ok")
    app.show("run")
    run._toggle_load()
    snap("spindle-load")
    run._toggle_load()
    fake.spindle_rpm, fake.spindle_load = 0, 0.0
    app.run.load(os.path.join(jobs, JOB))

    # travel check: work zero too close to the X end
    saved = list(fake.offset)
    fake.offset[0] = st.get("axis_max_travel")[0] - 60.0
    settle(app, 0.5)
    run.refresh()
    snap("travel-check")
    fake.offset[:] = saved
    settle(app, 0.5)

    # probing
    app.show("probe")
    ps = app.probe_screen
    app.probe.set_mode("XYZ")
    app.probe.set_corner("FL")
    app.probe.set_source("block")
    click(ps, "Probe")
    settle(app, 2.0)
    snap("probe-route")
    app.popups.close()

    # stock rotation: two touches on the front edge
    ps.rot_measure.clicked()
    settle(app)
    ps.edge_btns["front"].clicked()
    ps.angle_src_btns["workpiece"].clicked()
    for n, (x, face) in enumerate(((260.0, 162.0), (560.0, 168.283)), 1):
        idle()
        fake.mpos = [x, face - 12.0, -45.0, 0.0]
        fake.contacts = {(1, +1): face}
        settle(app)
        ps.start_btn.clicked()
        settle(app)
        click(app.popups.current, "Touch %d" % n)
        if n == 1:
            until(lambda: app.probe.result is not None and not app.probe.running())
    until(lambda: app.probe.angle_pending is not None)
    snap("stock-rotation")
    click(app.popups.current, "Use 1.200°")
    app.panel.rotation.clear()

    app.run.tooling.add_run_time(1, 3 * 3600 + 12 * 60)
    app.show("tools")
    snap("tools")
    app.show("settings")
    app.settings.show_page("Preferences")
    snap("setup")
    return 0


if __name__ == "__main__":
    sys.exit(main())
