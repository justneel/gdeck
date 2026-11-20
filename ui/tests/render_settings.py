"""
Render the Settings screen offscreen at the Pi's 1080x1920 and drive it with the fake controller.
Needs PyGObject + GTK 3 (macOS: brew install gtk+3 pygobject3, then Homebrew's python3.14).

    python3.14 ui/tests/render_settings.py <out_dir>

Uses the factory RTS-X.conf and RTS-X's presets from work/ when present (never committed).
Writes one PNG per tab and per popup, and checks a few taps end up in the store and on the wire.
"""
import os
import struct
import sys
import tempfile
_TMP = tempfile.mkdtemp(prefix="gdeck-render-")
os.environ.setdefault("GDECK_JOB_DIR", os.path.join(_TMP, "gcode"))
os.environ.setdefault("GDECK_TRASH_DIR", os.path.join(_TMP, "trash"))
os.environ.setdefault("GDECK_USB_DIRS", "")
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
RTS1 = os.path.join(ROOT, "work", "1.6.3", "unpacked", "RTS1")
CONF = os.path.join(ROOT, "work", "image-1.6.3", "fs", "home", "rtcnc", ".config", "RealTime CNC",
                    "RTS-X.conf")
if os.path.isdir(RTS1):
    os.environ.setdefault("GDECK_RTS1_DIR", RTS1)

import gi  # noqa: E402
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from comm.settings import Hardware  # noqa: E402
from ui.app import App  # noqa: E402

OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
os.makedirs(OUT, exist_ok=True)


def pump(n=30):
    """Run the main loop for ~n*10 ms: offscreen windows only redraw on frame-clock ticks."""
    for _ in range(n):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def snap(win, name):
    pump()
    path = os.path.join(OUT, name + ".png")
    win.get_pixbuf().savev(path, "png", [], [])
    print(path)


def find(widget, pred, out=None):
    out = [] if out is None else out
    if pred(widget):
        out.append(widget)
    if isinstance(widget, Gtk.Container):
        for c in widget.get_children():
            find(c, pred, out)
    return out


def button_labelled(root, text):
    hits = find(root, lambda w: isinstance(w, Gtk.Button) and w.get_label() == text and w.get_mapped())
    assert hits, "no visible button %r" % text
    return hits[0]


def main():
    win = Gtk.OffscreenWindow()
    win.set_size_request(1080, 1920)
    app = App(fake=True, store_dir=tempfile.mkdtemp(), window=win,
              rtsx_conf=CONF if os.path.exists(CONF) else "/nonexistent", web=False)
    app.start()
    pump()
    fake = app.conn.link
    checks = []

    # stepper hardware so the driver rows show; reconnect to pick up the binary IDENT
    fake.hardware = Hardware.STEPPER
    app.conn.machine.start()
    pump(); app.conn.machine.poll(); pump()
    snap(win, "00_home")
    app.show("settings")
    tabs = app.settings.tabs
    for i in range(tabs.get_n_pages()):
        tabs.set_current_page(i)
        page = tabs.get_nth_page(i)
        title = tabs.get_tab_label(page).get_text().replace("/", "")
        subs = [w for w in find(page, lambda w: isinstance(w, Gtk.Notebook))]
        if subs:
            nb = subs[0]
            for j in range(nb.get_n_pages()):
                nb.set_current_page(j)
                snap(win, "%d%d_%s_%s" % (i + 1, j, title, nb.get_tab_label(nb.get_nth_page(j)).get_text()
                                           .replace(" ", "")))
        else:
            snap(win, "%d0_%s" % (i + 1, title))

    # --- drive: Motor > X > Max Velocity -> number pad 600, in mm/min
    tabs.set_current_page(4)
    pump()
    nb = find(tabs.get_nth_page(4), lambda w: isinstance(w, Gtk.Notebook))[0]
    nb.set_current_page(0)
    pump()
    vel = button_labelled(tabs.get_nth_page(4), app.editor.fmt_velocity(0))
    vel.clicked()
    pad_root = app.popups.current
    for k in ("6", "0", "0", "0"):
        button_labelled(pad_root, k).clicked()
    snap(win, "90_numberpad")
    button_labelled(pad_root, "OK").clicked()
    pump()
    checks.append(("velocity stored", app.store.get("axis_velocity")[0] == 6000.0))
    last = fake.sent(0x82)[-1]
    checks.append(("velocity sent", last[:2] == bytes([4, 0]) and struct.unpack("<f", last[2:])[0] == 6000.0))
    checks.append(("fake updated", fake.settings["max_v"][0] == 6000.0))

    # --- invalid: run current 7 A -> error message, nothing sent
    n_before = len(fake.sent(0x82))
    button_labelled(tabs.get_nth_page(4), app.editor.fmt_current(app.store.get("run_current")[0])).clicked()
    pad_root = app.popups.current
    button_labelled(pad_root, "7").clicked()
    button_labelled(pad_root, "OK").clicked()
    snap(win, "91_error")
    checks.append(("bad current refused", len(fake.sent(0x82)) == n_before))
    button_labelled(app.popups.current, "OK").clicked()

    # --- I/O: rename output 2 with the keyboard
    tabs.set_current_page(1)
    pump()
    button_labelled(tabs.get_nth_page(1), app.store.get("output_labels")[2]).clicked()
    kb_root = app.popups.current
    button_labelled(kb_root, "⌫").clicked()
    for k in ("Shift", "v", "Shift", "a", "c"):
        button_labelled(kb_root, k if k != "v" else "V").clicked() if k == "v" else \
            button_labelled(kb_root, k).clicked()
    snap(win, "92_keyboard")
    button_labelled(kb_root, "OK").clicked()
    pump()
    checks.append(("label renamed", app.store.get("output_labels")[2] == "OUTVac"))

    # --- Defaults: confirm popup, then load
    tabs.set_current_page(7)
    pump()
    if os.path.isdir(RTS1):
        button_labelled(tabs.get_nth_page(7), 'Journeyman 48"x32"').clicked()
        snap(win, "93_preset_confirm")
        button_labelled(app.popups.current, "Load").clicked()
        pump()
        snap(win, "94_preset_loaded")
        checks.append(("preset loaded", app.store.get("axis_max_travel")[:2] == [1220.0, 816.0]))
        button_labelled(app.popups.current, "OK").clicked()

    # --- Network: switch the job-files share on (web server and Pi address faked: web=False here)
    net = app.network
    net.run = lambda cmd, timeout=20: (0, "2: wlan0    inet 192.168.1.50/24 brd x\n", "")
    net.web_port = 80
    tabs.set_current_page(5)
    app.settings.refresh()
    share = find(tabs.get_nth_page(5), lambda w: isinstance(w, Gtk.CheckButton) and
                 w.get_label() == "Share the job files as a network drive")[0]
    snap(win, "96_network_share_off")
    share.set_active(True)
    pump()
    snap(win, "97_network_share_on")
    checks.append(("share toggle", app.store.get("file_share") and
                   "http://192.168.1.50/carve/" in app.settings.share_addr.get_text()))
    share.set_active(False)
    pump()
    checks.append(("share off", not app.store.get("file_share")))

    # --- offline: controller-held controls disabled, banner says so
    app.conn.drop("test")
    tabs.set_current_page(3)
    snap(win, "95_spindle_offline")
    radios = find(tabs.get_nth_page(3), lambda w: isinstance(w, Gtk.RadioButton))
    checks.append(("offline disables", radios and not radios[0].get_sensitive()))

    ok = all(v for _, v in checks)
    for name, v in checks:
        print("%-22s %s" % (name, "ok" if v else "FAIL"))
    print("ALL OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
