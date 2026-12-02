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

from comm.controllers.rts.settings import Hardware  # noqa: E402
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


def leftmost(root, text):
    """The visible button with this label furthest left (the X column of an axis table)."""
    hits = find(root, lambda w: isinstance(w, Gtk.Button) and w.get_label() == text and w.get_mapped())
    assert hits, "no visible button %r" % text
    return min(hits, key=lambda w: w.get_allocation().x)


def cell(root, row_title, col=1):
    """The axis-table cell in the row named row_title (col 1 = X)."""
    for g in find(root, lambda w: isinstance(w, Gtk.Grid)):
        for c in g.get_children():
            if isinstance(c, Gtk.Label) and c.get_text() == row_title:
                top = g.child_get_property(c, "top-attach")
                return g.get_child_at(col, top)
    raise AssertionError("no table row %r" % row_title)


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
    from ui.settings.screen import CATEGORIES, num
    scr = app.settings
    for i, name in enumerate(CATEGORIES):
        scr.show_page(name)
        app.settings.refresh()
        snap(win, "%d0_%s" % (i + 1, name.replace("/", "")))
        sw = scr.stack.get_visible_child()            # long pages: the bottom half too
        adj = sw.get_vadjustment()
        if adj.get_upper() > adj.get_page_size() + 50:
            adj.set_value(adj.get_upper() - adj.get_page_size())
            snap(win, "%d1_%s_end" % (i + 1, name.replace("/", "")))
            adj.set_value(0)

    def page():
        return scr.stack.get_visible_child()

    # --- Parameters: one changed value (orange name, "Changed (default ...)") and its number pad
    scr.show_page("Parameters")
    checks.append(("params: set probe back-off 1.5", app.editor.set_param("probe.backoff", 1.5) is None
                   and app.store.get("params") == {"probe.backoff": 1.5}))
    snap(win, "97_parameters_changed")
    pb = find(page(), lambda w: isinstance(w, Gtk.Button) and w.get_label() == "1.5 mm")
    checks.append(("params: value button shows 1.5 mm", bool(pb)))
    if pb:
        pb[0].clicked()
        snap(win, "97b_parameters_pad")
        app.popups.close()
    app.editor.reset_params()

    # --- drive: Machine > X max speed -> number pad 6000, in mm/min
    scr.show_page("Machine")
    pump()
    cell(page(), "Max speed (mm/min)").clicked()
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
    cell(page(), "Run current (A)").clicked()
    pad_root = app.popups.current
    button_labelled(pad_root, "7").clicked()
    button_labelled(pad_root, "OK").clicked()
    snap(win, "91_error")
    checks.append(("bad current refused", len(fake.sent(0x82)) == n_before))
    button_labelled(app.popups.current, "OK").clicked()

    # --- I/O: rename output 2 with the keyboard
    scr.show_page("I/O")
    pump()
    button_labelled(page(), app.store.get("output_labels")[2]).clicked()
    kb_root = app.popups.current
    button_labelled(kb_root, "⌫").clicked()
    for k in ("⇧", "V", "a", "c"):                  # Shift is one-shot (Android)
        button_labelled(kb_root, k).clicked()
    snap(win, "92_keyboard")
    button_labelled(kb_root, "OK").clicked()
    pump()
    checks.append(("label renamed", app.store.get("output_labels")[2] == "OUTVac"))

    # --- switches that write the store directly must not pop up "True" (owner, 2026-11-24)
    for name, title in (("I/O", "OUT0 on at start-up"), ("Preferences", '"Program complete" popup')):
        scr.show_page(name)
        app.settings.refresh()
        pump()
        row = find(page(), lambda w: hasattr(w, "switch") and w.title.get_text() == title)[0]
        row.switch.set_active(not row.switch.get_active())
        pump()
        checks.append(("no popup: " + name, app.popups.current is None))
    checks.append(("start-up output stored", app.store.get("output_startup")[0] is True))

    # --- Preferences: job G-code typed with the MDI keys, Enter per line, then loaded from a file
    scr.show_page("Preferences")
    app.settings.refresh()
    pump()
    row = find(page(), lambda w: hasattr(w, "title") and w.title.get_text() == "At the start")[0]
    row.control.clicked()
    pump()
    jg = app.popups.current
    for k in ["M", "6", "4", "P", "2", "Enter ↵", "G", "4", "P", "1"]:
        button_labelled(app.popups.current, k).clicked()
        pump(3)
    snap(win, "99a_job_gcode_typed")
    checks.append(("job gcode lines", app.settings._job_editor.model.result() == ["M64 P2", "G4 P1"]))
    button_labelled(app.popups.current, "Save").clicked()
    pump()
    checks.append(("job gcode saved", app.store.get("job_gcode").get("start") == ["M64 P2", "G4 P1"]))
    jobdir = os.environ["GDECK_JOB_DIR"]
    os.makedirs(jobdir, exist_ok=True)
    with open(os.path.join(jobdir, "dust_down.nc"), "w") as f:
        f.write("%\n(boot down)\nM64 P2\nG4 P1\n%\n")
    row.control.clicked()
    pump()
    button_labelled(app.popups.current, "Load file").clicked()
    pump()
    lst = find(app.popups.current, lambda w: isinstance(w, Gtk.ListBox))[0]
    lst.emit("row-activated", lst.get_row_at_index(0))
    snap(win, "99b_job_gcode_file_ask")
    button_labelled(app.popups.current, "Always use file").clicked()
    pump()
    checks.append(("job gcode linked", app.store.get("job_gcode").get("start") ==
                   {"file": os.path.join(jobdir, "dust_down.nc")}))
    row.control.clicked()
    snap(win, "99c_job_gcode_linked")
    button_labelled(app.popups.current, "Cancel").clicked()
    pump()
    del jg

    # --- one-finger drag scrolling (touchscreen arrives as a mouse; owner, 2026-11-24)
    scr.show_page("Jogging")
    pump()
    sw = page()
    adj = sw.get_vadjustment()
    adj.set_value(0)
    g = sw._drag_scroll
    g.emit("drag-begin", 500.0, 900.0)
    g.emit("drag-update", 0.0, -5.0)                 # a wobbly tap: no scroll
    checks.append(("tap doesn't scroll", adj.get_value() == 0))
    g.emit("drag-update", 0.0, -400.0)               # finger up 400 px: page down 400
    checks.append(("drag scrolls", abs(adj.get_value() - min(400, adj.get_upper() - adj.get_page_size())) < 1))
    g.emit("drag-end", 0.0, -400.0)
    g.emit("drag-begin", 500.0, 900.0)
    g.emit("drag-update", 0.0, 3000.0)               # past the top: clamped
    checks.append(("drag clamps", adj.get_value() == adj.get_lower()))
    g.emit("drag-end", 0.0, 3000.0)

    # --- Debug: live readout fills in
    scr.show_page("Debug")
    scr.tick()
    pump()
    checks.append(("debug readout", "State: IDLE" in scr.debug_state.get_text()))
    snap(win, "98_debug")

    # --- Backup: preset confirm popup, then load
    scr.show_page("Backup")
    pump()
    if os.path.isdir(RTS1):
        rows = find(page(), lambda w: hasattr(w, "title") and w.title.get_text() == 'Journeyman 48"x32"')
        rows[0].control.clicked()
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
    scr.show_page("Network")
    app.settings.refresh()
    share = find(page(), lambda w: hasattr(w, "switch") and
                 w.title.get_text() == "Share the job files as a network drive")[0].switch
    snap(win, "96_network_share_off")
    share.set_active(True)
    pump()
    snap(win, "97_network_share_on")
    checks.append(("share toggle", app.store.get("file_share") and
                   "http://192.168.1.50/cnc/" in app.settings.share_addr.get_text()))
    share.set_active(False)
    pump()
    checks.append(("share off", not app.store.get("file_share")))

    # --- offline: controller-held controls disabled, banner says so
    # (checked before the snapshot: the app reconnects to the fake controller by itself soon after)
    app.conn.drop("test")
    scr.show_page("Spindle")
    app.settings.refresh()
    choices = find(page(), lambda w: isinstance(w, Gtk.Button) and "choice" in
                   w.get_style_context().list_classes())
    checks.append(("offline disables", bool(choices) and not choices[0].get_sensitive()))
    checks.append(("offline banner", scr.banner.get_visible()))
    snap(win, "95_spindle_offline")

    ok = all(v for _, v in checks)
    for name, v in checks:
        print("%-22s %s" % (name, "ok" if v else "FAIL"))
    print("ALL OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
