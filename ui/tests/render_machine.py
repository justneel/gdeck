"""
Render the Machine (home) screen offscreen at the Pi's 1080x1920, driven by the fake controller.
Needs PyGObject + GTK 3 (macOS: brew install gtk+3 pygobject3, then Homebrew's python3.14).

    python3.14 ui/tests/render_machine.py <out_dir>

Writes one PNG per state and checks a few taps end up on the wire.
"""
import os
import struct
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

import gi  # noqa: E402
_TMP = tempfile.mkdtemp(prefix="gdeck-render-")
os.environ.setdefault("GDECK_JOB_DIR", os.path.join(_TMP, "gcode"))
os.environ.setdefault("GDECK_TRASH_DIR", os.path.join(_TMP, "trash"))
os.environ.setdefault("GDECK_USB_DIRS", "")
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from comm import state as P  # noqa: E402
from ui.app import App  # noqa: E402
from ui.tests.render_settings import button_labelled, find, pump  # noqa: E402

OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
os.makedirs(OUT, exist_ok=True)


TOO_TALL = []


def snap(win, name):
    pump()
    path = os.path.join(OUT, name + ".png")
    pix = win.get_pixbuf()
    pix.savev(path, "png", [], [])
    if pix.get_height() > 1920:
        TOO_TALL.append("%s: %d px" % (name, pix.get_height()))
    print(path)


def settle(app, n=8):
    for _ in range(n):
        app.conn.machine.poll()
        pump(2)
    app.machine_screen.refresh()


def main():
    win = Gtk.OffscreenWindow()
    win.set_size_request(1080, 1920)
    app = App(fake=True, store_dir=tempfile.mkdtemp(), window=win,
              web=False)
    app.start()
    pump()
    fake = app.conn.link
    scr = app.machine_screen
    checks = []

    settle(app)
    snap(win, "00_powered_on_not_homed")

    button_labelled(scr, "⌂  Home all").clicked()
    snap(win, "01_home_confirm")
    button_labelled(app.popups.current, "Home").clicked()
    settle(app, 3)
    snap(win, "01b_homing")
    checks.append(("homing locks jog", scr.jogpad.cover.get_visible()))
    import time
    end = time.monotonic() + 15
    while app.conn.machine.routine is not None and time.monotonic() < end:
        settle(app, 2)
    checks.append(("home all homes", fake.homed[:3] == [True, True, True]))
    fake.homed = [False] * 4
    settle(app)

    fake.state = P.MachState.SPINDLE_ERROR
    settle(app)
    snap(win, "02_spindle_error")
    scr.jogpad.set_mode("joystick")
    snap(win, "02b_spindle_error_joystick")      # worst case for height
    scr.jogpad.set_mode("step")
    fake.state = P.MachState.IDLE

    fake.homed = [True] * 4
    fake.mpos = [312.4, 201.88, -28.3, 0.0]
    fake.offset = [312.4, 201.88, -41.0, 0.0]
    settle(app)
    snap(win, "03_ready_step")

    checks.append(("home cleared work zero", len(fake.sent(0x13)) == 3))   # X, Y, Z (default)
    n13 = len(fake.sent(0x13))
    button_labelled(scr, "Zero XY").clicked()
    snap(win, "04_confirm_zero")
    button_labelled(app.popups.current, "Yes").clicked()
    settle(app)
    checks.append(("zero sent 0x13", len(fake.sent(0x13)) - n13 == 2))

    button_labelled(scr, "10").clicked()
    pump()
    button_labelled(scr, "X+").clicked()
    settle(app)
    last = struct.unpack("<5f", fake.sent(0x20)[-1])
    checks.append(("step 10 mm", last[:4] == (10.0, 0.0, 0.0, 0.0)))
    snap(win, "05_after_step")

    scr.jogpad.set_mode("joystick")
    settle(app)
    snap(win, "06_joystick_idle")
    stick = scr.jogpad.xy_stick
    w, h = stick.get_allocated_width(), stick.get_allocated_height()
    stick._press(w * 0.72, h * 0.32)
    settle(app, 3)
    snap(win, "07_joystick_dragging")
    v = struct.unpack("<4f", fake.sent(0x21)[-1])
    checks.append(("stick sends x+,y+", v[0] > 0.3 and v[1] > 0.3))
    stick.release()
    settle(app, 2)
    checks.append(("release stops", struct.unpack("<4f", fake.sent(0x21)[-1]) == (0, 0, 0, 0)))

    scr.jogpad.set_mode("step")
    settle(app)
    button_labelled(scr, "Saved zeros").clicked()
    snap(win, "07_zeros_empty")
    app.store.set("saved_zeros", [{"name": "Corner stop, back left", "pos": {"X": 12.5, "Y": 780.25}}])
    button_labelled(app.popups.current, "Save current zero").clicked()
    pump()
    checks.append(("zeros: an axis has to be chosen",
                   not button_labelled(app.popups.current, "Next").get_sensitive()))
    y0 = app.conn.machine.work_offset[1]
    button_labelled(app.popups.current, "Y %.3f mm" % y0).clicked()
    snap(win, "07_zeros_axes")
    button_labelled(app.popups.current, "Next").clicked()
    pump()
    for k in "bar":
        find(app.popups.current, lambda w: isinstance(w, Gtk.Button)
             and (w.get_label() or "").lower() == k)[0].clicked()
    snap(win, "07_zeros_name")
    button_labelled(app.popups.current, "OK").clicked()
    snap(win, "07_zeros_list")
    bar = scr.zeros.find("bar")
    checks.append(("zeros: only Y saved", bar is not None and bar[1] == {"Y": round(y0, 4)}))
    scr.zeros_ui.edit("bar")
    snap(win, "07_zeros_edit")
    fake.offset[1] = y0 + 40
    settle(app)
    scr.zeros_ui.open()
    pump()
    button_labelled(app.popups.current, "Use").clicked()
    snap(win, "07_zeros_use")
    button_labelled(app.popups.current, "Use").clicked()
    settle(app, 12)
    checks.append(("zeros: Use sets Y", abs(app.conn.machine.work_offset[1] - y0) < 0.01))
    checks.append(("zeros: closed, no message", app.popups.current is None))
    button_labelled(scr, "MDI").clicked()
    pump()
    n40 = len(fake.sent(0x40))
    for k in ("G", "0", "X", "1", "0", "Y", "5"):
        button_labelled(app.popups.current, k).clicked()
    snap(win, "07a_mdi_typed")
    button_labelled(app.popups.current, "Send").clicked()
    settle(app)
    checks.append(("mdi sends line", ">G0X10Y5" in [p.decode() for p in fake.sent(0x40)[n40:]]))
    end = time.monotonic() + 10
    while (scr.mdi.running() or scr.mdi.unavailable()) and time.monotonic() < end:
        settle(app, 2)
    for k in ("G", "3", "8", ".", "2"):
        button_labelled(app.popups.current, k).clicked()
    button_labelled(app.popups.current, "Send").clicked()
    settle(app)
    snap(win, "07a_mdi_error_history")
    checks.append(("mdi shows G-code error", bool(scr.mdi.error) and "idle" not in scr.mdi.error))
    button_labelled(app.popups.current, "Full keyboard").clicked()
    pump()
    checks.append(("mdi keeps line on switch", scr.mdi.text == "G38.2"))
    button_labelled(app.popups.current, "Clear").clicked()
    end = time.monotonic() + 10
    while scr.mdi.unavailable() and time.monotonic() < end:
        settle(app, 2)
    n40 = len(fake.sent(0x40))
    for k in ("G", "0", "space", "Z", "5"):
        button_labelled(app.popups.current, "Space" if k == "space" else k).clicked()
    snap(win, "07a_mdi_full_keyboard")
    checks.append(("full keyboard types caps", scr.mdi.text == "G0 Z5"))
    button_labelled(app.popups.current, "Send").clicked()
    settle(app)
    checks.append(("full keyboard sends", ">G0Z5" in [p.decode() for p in fake.sent(0x40)[n40:]]))
    checks.append(("keyboard clears after send", scr._mdi_ui["kb"].kb.model.text == ""))
    button_labelled(app.popups.current, "G-code keys").clicked()
    pump()
    button_labelled(app.popups.current, "Close").clicked()
    pump()
    checks.append(("mdi closes", app.popups.current is None))
    scr.jogpad.set_mode("joystick")

    button_labelled(scr, "+ Add macro").clicked()
    snap(win, "07b_macros")
    checks.append(("macro list opens", app.popups.current is not None))
    button_labelled(app.popups.current, "Edit").clicked()
    button_labelled(app.popups.current, "Edit G-code").clicked()
    pump()
    for k in ["G", "5", "3", "G", "0", "Z", "0", "Enter ↵", "G", "5", "3", "G", "0", "X", "0"]:
        button_labelled(app.popups.current, k).clicked()
        pump(3)
    snap(win, "07c_macro_editor")
    button_labelled(app.popups.current, "Save").clicked()
    pump()
    checks.append(("macro typed", any(ok and app.macros.lines(i) == ["G53 G0 Z0", "G53 G0 X0"]
                                      for i, _n, _p, ok in app.macros.all())))
    checks.append(("back to macro menu", "Edit G-code" in [b.get_label() for b in find(
        app.popups.current, lambda w: isinstance(w, Gtk.Button))]))
    app.popups.close()
    scr.jogpad.set_mode("step")

    fake.state = P.MachState.ESTOP
    settle(app)
    snap(win, "08_estop")
    fake.state = P.MachState.IDLE

    app.conn.drop("test")
    app.machine_screen.refresh()
    snap(win, "09_disconnected")

    # bottom nav: every tab switches the page and highlights itself
    for name, (btn, _icon) in app.nav.tabs.items():
        btn.clicked()
        pump(3)
        checks.append(("nav " + name, app.stack.get_visible_child_name() == name
                       and btn.get_style_context().has_class("selected")))
        if name != "settings":
            snap(win, "10_nav_" + name)
    app.nav.tabs["machine"][0].clicked()

    # long press: help card on top, and the button's own tap doesn't happen
    hits = []
    b = button_labelled(scr, "Home all")
    b.connect("clicked", lambda _b: hits.append(1))
    settle(app, 8)
    b._long_press.emit("pressed", 10.0, 10.0)
    settle(app, 2)
    snap(win, "90_long_press_help")
    checks.append(("long press shows help", app.popups.help_current is not None))
    checks.append(("long press doesn't tap", not hits))
    app.popups.help_dismiss()          # a tap fades it away
    settle(app, 30)
    checks.append(("help tap fades it", app.popups.help_current is None))
    # turn off when not used: countdown dialog after the set time, Cancel keeps it on
    now = [0.0]
    app.idle.clock = lambda: now[0]
    app.idle.cancel()
    calls = []
    import ui.app as A
    real_call, A.subprocess.call = A.subprocess.call, lambda cmd: calls.append(cmd)
    app.fake = False                     # run the command (captured above), not the fake's print
    try:
        now[0] += 30 * 60 + 5
        settle(app, 8)
        checks.append(("idle countdown shows", app._idle_popup is not None and
                       app.popups.current is app._idle_popup))
        now[0] += 12
        settle(app, 8)
        snap(win, "95_idle_countdown")
        checks.append(("countdown counts", "18 seconds" in app._idle_label.get_text()))
        button_labelled(app.popups.current, "Cancel").clicked()
        settle(app, 8)
        checks.append(("cancel closes, no shutdown", app.popups.current is None and not calls))
        now[0] += 30 * 60 + 31
        settle(app, 8)                   # asks
        now[0] += 31
        settle(app, 8)                   # nobody cancelled
        checks.append(("shuts down after 30 s", calls and calls[-1][-3:] == ["/sbin/shutdown", "-h", "now"]
                       and app.popups.current is None))
        # Exit: Cancel | Shut down (green, right), no Reboot, no second question (owner, 2026-12-03)
        app.idle.cancel()
        del calls[:]
        app._system()
        settle(app, 8)
        snap(win, "96_exit")
        card = app.popups.current
        cancel, shut = button_labelled(card, "Cancel"), button_labelled(card, "Shut down")
        checks.append(("exit: Cancel left, green Shut down right",
                       cancel.get_allocation().x < shut.get_allocation().x
                       and shut.get_style_context().has_class("yes")
                       and not cancel.get_style_context().has_class("yes")))
        checks.append(("exit: no Reboot", not find(card, lambda w: isinstance(w, Gtk.Button)
                                                    and w.get_label() == "Reboot")))
        checks.append(("exit: park checkbox kept", bool(find(
            card, lambda w: isinstance(w, Gtk.CheckButton)
            and w.get_label() == "Park near home first"))))
        cancel.clicked()
        settle(app, 8)
        checks.append(("exit: Cancel does nothing", app.popups.current is None and not calls))
        app._system()
        settle(app, 8)
        button_labelled(app.popups.current, "Shut down").clicked()
        settle(app, 8)
        checks.append(("exit: Shut down at once", calls and calls[-1][-3:] ==
                       ["/sbin/shutdown", "-h", "now"] and app.popups.current is None))
        # Launcher box (ui/startup.py): only when started by the launcher with it turned off
        once_file = os.path.join(app.store.dir, "show_launcher_once")

        def launcher_box():
            hits = find(app.popups.current, lambda w: isinstance(w, Gtk.CheckButton)
                        and w.get_label() == "Show the launcher at the next start")
            return hits[0] if hits else None
        app._system()
        settle(app, 8)
        checks.append(("exit: no launcher box without a launcher", not launcher_box()))
        app.popups.close()
        os.environ["GDECK_LAUNCHER"] = "1"
        app._system()
        settle(app, 8)
        checks.append(("exit: no launcher box while it shows anyway", not launcher_box()))
        app.popups.close()
        app.store.set("show_launcher", False)
        app._system()
        settle(app, 8)
        box = launcher_box()
        snap(win, "96_exit_launcher")
        checks.append(("exit: launcher box, off by default", bool(box) and not box.get_active()))
        button_labelled(app.popups.current, "Shut down").clicked()
        settle(app, 8)
        checks.append(("exit: box off -> no request", not os.path.exists(once_file)))
        app._system()
        settle(app, 8)
        checks.append(("exit: box not remembered", not launcher_box().get_active()))
        launcher_box().set_active(True)
        button_labelled(app.popups.current, "Cancel").clicked()
        settle(app, 8)
        checks.append(("exit: ticked + Cancel -> no request", not os.path.exists(once_file)))
        app._system()
        settle(app, 8)
        launcher_box().set_active(True)
        button_labelled(app.popups.current, "Shut down").clicked()
        settle(app, 8)
        checks.append(("exit: ticked + Shut down -> launcher asked for once",
                       os.path.exists(once_file)))
        del os.environ["GDECK_LAUNCHER"]
        app.store.set("show_launcher", True)
        os.remove(once_file)
    finally:
        A.subprocess.call = real_call
        app.fake = True
    checks.append(("fits 1080x1920", not TOO_TALL))
    for t in TOO_TALL:
        print("too tall:", t)
    ok = all(v for _, v in checks)
    for name, v in checks:
        print("%-22s %s" % (name, "ok" if v else "FAIL"))
    print("ALL OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
