"""
Render the Run, Files, Probe and Tools screens offscreen at 1080x1920 with the fake controller,
walking through a job with an M6 tool change. Needs GTK 3 (macOS: Homebrew python3.14).

    python3.14 ui/tests/render_screens.py <out_dir>
"""
import math
import os
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
_TMP = tempfile.mkdtemp(prefix="gdeck-render-")
JOBS = os.path.join(_TMP, "gcode")
USB = os.path.join(_TMP, "usb")
os.environ["GDECK_JOB_DIR"] = JOBS
os.environ["GDECK_TRASH_DIR"] = os.path.join(_TMP, "trash")
os.environ["GDECK_USB_DIRS"] = USB

import gi  # noqa: E402
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from ui.app import App  # noqa: E402
from ui.tests.render_machine import snap as _snap, TOO_TALL  # noqa: E402
from ui.tests.render_settings import button_labelled, pump  # noqa: E402

def _walk(w):
    yield w
    if isinstance(w, Gtk.Container):
        for c in w.get_children():
            yield from _walk(c)


OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
os.makedirs(OUT, exist_ok=True)
import ui.tests.render_machine as RM  # noqa: E402
from comm.controllers.rts import protocol as P  # noqa: E402
RM.OUT = OUT


def snap(win, name):
    _snap(win, name)


def settle(app, seconds=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.conn.machine.poll()
        pump(1)
    app._refresh()
    pump(2)


def wait(app, cond, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not cond():
        settle(app, 0.05)
    return cond()


def sample_job():
    """A pocket and a profile with a tool change, ~600 lines."""
    out = ["(sample job)", "G21 G90 G17", "T1 M6", "M3 S18000", "G0 Z5"]
    for depth in (-1, -2, -3):
        out += ["G0 X20 Y20", "G1 Z%d F300" % depth]
        for r in range(2, 30, 3):
            out += ["G1 X%d Y20 F1500" % (20 + r), "G3 X%d Y20 I%d J0" % (20 - r, -r),
                    "G3 X%d Y20 I%d J0" % (20 + r, r)]
        out.append("G0 Z5")
    out += ["T2 M6", "M3 S16000", "G0 X-15 Y-15 Z5"]
    for depth in (-2, -4, -6):
        out += ["G1 Z%d F300" % depth]
        for i in range(0, 361, 6):
            a = math.radians(i)
            out.append("G1 X%.3f Y%.3f F1800" % (60 + 75 * math.cos(a), 20 + 45 * math.sin(a)))
    out += ["G0 Z10", "M5", "M30"]
    return out


def main():
    os.makedirs(JOBS)
    os.makedirs(USB)
    with open(os.path.join(JOBS, "sign_pocket_and_profile.nc"), "w") as f:
        f.write("\n".join(sample_job()) + "\n")
    for n in ("coaster_v_carve.nc", "shelf_bracket_left.gcode", "test_square_50mm.nc"):
        with open(os.path.join(JOBS, n), "w") as f:
            f.write("G21\nG0 Z5\nG1 Z-1 F300\nG1 X50 F1000\nG1 Y50\nG1 X0\nG1 Y0\nG0 Z5\nM30\n")
    with open(os.path.join(USB, "from_laptop.nc"), "w") as f:
        f.write("G0 X1\n")
    win = Gtk.OffscreenWindow()
    win.set_size_request(1080, 1920)
    app = App(fake=True, store_dir=tempfile.mkdtemp(), window=win, web=False)
    st = app.store
    st.set("toolchange_mode", 1)
    st.set("toolset_enable", True)
    st.set("toolset_location", [10.0, 20.0, -50.0])
    st.set("manual_toolchange_location", [300.0, 10.0, -20.0])
    st.set("spindle_reference", -70.0)
    st.set("tools", [{"number": 1, "diameter": 6.35, "name": "1/4 downcut"},
                     {"number": 2, "diameter": 3.175, "name": "1/8 upcut"}])
    st.set("output_labels", ["Dust", "VFD power", "OUT2", "OUT3"])
    st.set("output_startup", [False, True, False, False])
    st.set("current_tool", 1)
    app.start()
    pump()
    fake = app.conn.link
    fake.homed = [True] * 4
    fake.mpos = [300.0, 200.0, -10.0, 0.0]
    fake.offset = [250.0, 180.0, -40.0, 0.0]
    fake.contacts = {(2, -1): -95.0}
    fake.lines_per_poll = 1
    settle(app, 1.0)
    checks = []
    checks.append(("start-up output on", fake.outputs == [False, True, False, False]))

    # Files
    scr = app.files_screen
    scr.share_urls = lambda: ["http://192.168.1.50/cnc/"]     # network drive on
    app.show("files")
    snap(win, "20_files")
    checks.append(("share note shown", scr.share_note.get_visible() and
                   "/cnc/" in scr.share_addr.get_text()))
    row = next(r for r in scr.rows if getattr(r.data, "name", "") == "sign_pocket_and_profile.nc")
    scr._pick(row)
    scr.list.select_row(row)
    settle(app, 0.6)
    snap(win, "21_files_selected")
    # a file arriving over the network share: listed by itself, "copying" and not loadable
    new = os.path.join(os.environ["GDECK_JOB_DIR"], "arriving_from_mac.nc")
    with open(new, "w") as f:
        f.write("G21\nG0 X10\n")
    scr.busy = lambda: {os.path.realpath(new)}
    settle(app, 1.3)
    row = next((r for r in scr.rows if getattr(r.data, "name", "") == "arriving_from_mac.nc"), None)
    checks.append(("new file noticed", row is not None))
    if row is not None:
        scr._pick(row)
        scr.list.select_row(row)
        snap(win, "21b_files_copying")
        checks.append(("copying: no Load", not any(
            b.get_label() == "Load" for b in scr.actions.get_children())))
    os.utime(new, (time.time() - 60, time.time() - 60))
    scr.busy = lambda: set()
    settle(app, 1.3)
    checks.append(("copied: Load back", any(
        b.get_label() == "Load" for b in scr.actions.get_children())))
    scr.set_source("usb")
    snap(win, "22_files_usb")
    scr.set_source("jobs")
    victim = next(r for r in scr.rows if getattr(r.data, "name", "") == "test_square_50mm.nc")
    scr._pick(victim)
    button_labelled(scr, "Delete").clicked()
    button_labelled(app.popups.current, "Delete").clicked()
    scr.set_source("trash")
    snap(win, "23_files_trash")
    checks.append(("delete goes to trash", len(app.trash.items()) == 1))
    scr.set_source("jobs")
    row = next(r for r in scr.rows if getattr(r.data, "name", "") == "sign_pocket_and_profile.nc")
    scr._pick(row)
    button_labelled(scr, "Load").clicked()
    settle(app, 0.3)
    checks.append(("load shows run", app.stack.get_visible_child_name() == "run"))
    snap(win, "30_run_loaded")
    button_labelled(app.stack.get_visible_child(), "Deeper final pass…").clicked()
    snap(win, "30c_deeper_units")
    button_labelled(app.popups.current, "Inches").clicked()
    snap(win, "30d_deeper_amount")
    checks.append(("deeper final pass asks mm / in, then the amount",
                   any(isinstance(w, Gtk.Label) and "How much deeper (in)" in w.get_text()
                       for w in _walk(app.popups.current))))
    app.popups.close()
    m = app.conn.machine
    lo, hi = app.run_screen._envelope()
    tlo = m.tool_offset or 0.0
    zmin = min(app.store.get("axis_min_travel")[2], app.store.get("axis_max_travel")[2])
    checks.append(("envelope Z counts the tool offset",
                   lo is not None and abs(lo[2] - (zmin - m.work_offset[2] - tlo)) < 1e-6))

    # Work zero too close to the X end: the job would leave the machine, Start is refused
    saved = list(fake.offset)
    fake.offset[0] = app.store.get("axis_max_travel")[0] - 5.0
    settle(app, 0.5)
    app.run_screen.refresh()
    snap(win, "30b_run_out_of_travel")
    rs = app.run_screen
    checks.append(("out of travel: red error, Start off",
                   not rs.start_btn.get_sensitive() and rs.problems.get_visible() and
                   "outside the machine's travel" in rs.problems.get_text()))
    fake.offset[:] = saved
    settle(app, 0.5)
    app.run_screen.refresh()
    checks.append(("re-zeroed: error gone", not rs.problems.get_visible() and
                   rs.start_btn.get_sensitive()))
    checks.append(("go to start shown before the job", rs.goto_btn.get_visible() and
                   rs.goto_btn.get_sensitive()))

    # Run with the tool change
    rs = app.run_screen
    button_labelled(rs, "▶  Start").clicked()
    snap(win, "31_run_confirm")
    button_labelled(app.popups.current, "Start").clicked()
    ok = wait(app, lambda: app.run.toolchange is None and app.run.running() and
              (app.conn.machine.current_line or 0) > 60, 30)
    if app.run.toolchange is not None:        # first M6 (T1 is already in: no card)
        pass
    snap(win, "32_run_running")
    app.run_screen._toggle_expand()
    settle(app, 0.3)
    snap(win, "32b_run_expanded")
    checks.append(("expand hides card", not app.run_screen.file_section.get_visible()))
    app.run_screen._toggle_expand()
    settle(app, 0.2)
    checks.append(("job runs", ok))
    app.show("machine")
    settle(app, 0.3)
    snap(win, "33_machine_jog_locked")
    checks.append(("jog locked in job", app.machine_screen.jogpad.cover.get_visible()))
    ok = wait(app, lambda: app.run.toolchange is not None and app.run.toolchange.waiting == "clear", 60)
    checks.append(("go to start hidden while the job runs", not rs.goto_btn.get_visible()))
    checks.append(("M6 shows card on Run", ok and app.stack.get_visible_child_name() == "run"))
    snap(win, "34_run_toolchange_clear")
    app.run.press("tc_ok")
    ok = wait(app, lambda: app.run.toolchange is not None and app.run.toolchange.waiting == "change", 30)
    snap(win, "35_run_toolchange_insert")
    app.run.press("tc_ok")
    settle(app, 0.5)
    snap(win, "36_run_toolchange_measuring")
    ok = wait(app, lambda: app.run.last_result == "complete", 120)
    checks.append(("job completes", ok))
    snap(win, "37_run_complete")
    checks.append(("T2 is current", st.get("current_tool") == 2))
    app.run.press("ok")

    # Jogged away from the work after the job (owner, 2026-12-16): Go to start goes back that way
    for axis, d in ((2, 20.0), (0, -30.0), (1, 30.0)):
        fake.mpos[axis] += d
        settle(app, 0.3)
    app.show("run")
    app.run_screen.refresh()
    settle(app, 0.2)
    snap(win, "37b_run_goto_via_jog_path")
    checks.append(("go to start via jog path", rs.goto_btn.get_label() == "Go to start via jog path"))

    # M0 with a message (forum request, 2026-11-25), spindle load on the Run screen
    path = os.path.join(tempfile.mkdtemp(prefix="gdeck-m0-"), "flip.nc")
    with open(path, "w") as f:
        f.write("G21 G90\n(MSG, Flip the board over and clamp it)\nM0\nM30\n")
    app.run.load(path)
    fake.spindle_rpm, fake.spindle_load = 18000, 42.0
    fake.write(P.request_spindle_current())
    settle(app, 0.3)
    msg = app.run.start()
    if msg:
        print("M0 job didn't start:", msg)
    ok = wait(app, lambda: app.run.current_prompt() is not None and
              app.run.current_prompt().kind == "m0", 30)
    checks.append(("M0 card", ok))
    snap(win, "38_run_m0_message")
    app.run.press("m0_resume")
    wait(app, lambda: app.run.last_result == "complete", 30)
    app.run.press("ok")
    checks.append(("spindle load shown", "load 42 %" in app.run_screen.spindle_lbl.get_text()))
    os.remove(path)
    fake.spindle_rpm, fake.spindle_load = 0, 0.0

    # Probe
    app.show("probe")
    app.probe.set_corner("BR")
    app.probe.set_source("workpiece")
    settle(app)
    snap(win, "40_probe_workpiece_br")
    checks.append(("probe block / workpiece buttons shown",
                   all(b.get_mapped() for b in app.probe_screen.src_btns.values())))
    ps = app.probe_screen
    ps.axes_btn.clicked()
    settle(app)
    snap(win, "40b_probe_axes_dropdown")
    bx, by = ps.axes_btn.translate_coordinates(app.popups.overlay, 0, 0)
    first = button_labelled(app.popups.current, "X, Y and Z")
    ix, iy = first.translate_coordinates(app.popups.overlay, 0, 0)
    item = button_labelled(app.popups.current, "X only")
    checks.append(("axes drop-down right below its button",
                   abs(ix - bx) < 20 and 0 <= iy - (by + ps.axes_btn.get_allocated_height()) < 30))
    item.clicked()
    settle(app)
    checks.append(("drop-down picks X only", app.probe.mode == "X" and app.popups.current is None))
    app.probe.set_mode("XYZ")
    sx = ps.stop_btn.translate_coordinates(app.popups.overlay, 0, 0)[0]
    gx = ps.start_btn.translate_coordinates(app.popups.overlay, 0, 0)[0]
    rs = app.run_screen
    checks.append(("positive on the right (Stop | Probe, Abort | Hold | Start)", gx > sx and
                   [b for b in rs.start_btn.get_parent().get_children()] ==
                   [rs.abort_btn, rs.hold_btn, rs.start_btn]))
    app.popups.confirm("Confirm", "Go?", lambda: None, yes="Go")
    settle(app)
    snap(win, "40c_confirm_popup")
    yes_b, no_b = button_labelled(app.popups.current, "Go"), button_labelled(app.popups.current, "No")
    checks.append(("confirm: No left, green Go right",
                   yes_b.get_style_context().has_class("yes") and
                   not no_b.get_style_context().has_class("yes") and
                   yes_b.translate_coordinates(no_b, 0, 0)[0] > 0))
    app.popups.close()
    fake.mpos = [300.0, 200.0, -10.0, 0.0]
    fake.contacts = {(2, -1): -40.0, (0, -1): 290.0, (1, -1): 190.0}
    app.probe.start()
    settle(app, 0.4)
    snap(win, "41_probe_running")
    wait(app, lambda: app.probe.result is not None, 40)
    settle(app)
    snap(win, "42_probe_done")
    checks.append(("probe ok", bool(app.probe.result and app.probe.result[0])))
    # Hole center
    sys.path.insert(0, os.path.join(ROOT, "comm", "tests"))
    from test_routines import round_hole
    app.probe.set_mode("HOLE")
    app.probe.set_hole_diameter(25.0)
    settle(app)
    snap(win, "43_probe_hole")
    fake.mpos = [304.0, 196.0, -45.0, 0.0]
    fake.contacts = round_hole(300.0, 200.0, 25.0, app.probe.tool_diameter()[0])
    app.probe.start()
    wait(app, lambda: app.probe.result is not None, 60)
    settle(app)
    snap(win, "44_probe_hole_done")
    checks.append(("hole center ok", bool(app.probe.result and app.probe.result[0])))
    # Rod center
    from test_routines import round_rod
    app.probe.set_mode("ROD")
    app.probe.set_rod_diameter(25.0)
    settle(app)
    snap(win, "44b_probe_rod")
    ps.start_btn.clicked()
    settle(app, 2.0)
    snap(win, "44c_rod_animation")
    fake.mpos = [303.0, 198.0, -30.0, 0.0]
    fake.contacts = round_rod(300.0, 200.0, -40.0, 25.0, app.probe.tool_diameter()[0])
    button_labelled(app.popups.current, "Probe").clicked()
    wait(app, lambda: app.probe.result is not None, 90)
    checks.append(("rod center ok", bool(app.probe.result and app.probe.result[0])))
    # By hand: the guide, the result card, the warning
    ps.hand_btns[True].clicked()
    settle(app)
    snap(win, "44d_rod_by_hand")
    wait(app, lambda: app.conn.machine.status["state"] == P.MachState.IDLE, 10)
    for mode, snaps in (("ROD", "e"), ("HOLE", "h")):
        app.probe.set_mode(mode)
        settle(app)
        ps.start_btn.clicked()
        settle(app)
        snap(win, "44%s_%s_hand_point_1" % (snaps, mode.lower()))
        for i, (dx, dy) in enumerate(((16, 0), (0, 16), (-16, 0), (0, -16.0 if mode == "ROD"
                                                                else -16.6))):
            fake.mpos = [300.0 + dx, 200.0 + dy, -48.0, 0.0]
            settle(app)
            if i == 2:
                snap(win, "44%s_%s_hand_point_3" % (snaps, mode.lower()))
            ps.start_btn.clicked()
            wait(app, lambda: len(app.probe.hand.points) == i + 1, 5)
        settle(app)
        snap(win, "44%s_%s_hand_result" % (snaps, mode.lower()))
        checks.append(("%s by hand: result card" % mode, app.popups.current is not None))
        if mode == "ROD":
            button_labelled(app.popups.current, "Set X0 Y0").clicked()
            wait(app, lambda: app.probe.result is not None, 10)
            checks.append(("rod by hand sets zero", app.probe.result[0] and
                           abs(fake.offset[0] - 300.0) < 0.01 and not app.probe.hand.on))
        else:
            button_labelled(app.popups.current, "Back to points").clicked()
            settle(app)
            snap(win, "44h_hole_hand_done")
            ps.stop_btn.clicked()
            settle(app)
            button_labelled(app.popups.current, "Discard").clicked()
            checks.append(("cancel leaves the guide", not app.probe.hand.on))
    app.probe.set_by_hand(False)
    app.probe.set_mode("XYZ")

    # Stock rotation (owner, 2026-12-16)
    app.probe.set_mode("Z")
    settle(app)
    shown = ps.axes_mode
    ps.axes_btn.clicked()                       # not picked: the first tap picks what it shows
    settle(app)
    checks.append(("drop-down first tap picks it", app.probe.mode == shown and
                   app.popups.current is None))
    app.probe.set_mode("XYZ")
    app.probe.set_source("block")
    settle(app)
    snap(win, "45_probe_rotation_strip")
    checks.append(("rotation strip shown", ps.rot_strip.get_mapped()))
    ps.rot_measure.clicked()
    settle(app)
    snap(win, "46_angle_front_block")
    checks.append(("measure panel replaces zeroing", ps.angle_box.get_mapped() and
                   not ps.setup_box.get_mapped()))
    ps.edge_btns["left"].clicked()
    settle(app)
    snap(win, "46b_angle_left_block")
    ps.edge_btns["front"].clicked()
    ps.angle_src_btns["workpiece"].clicked()
    fake.mpos = [260.0, 150.0, -45.0, 0.0]
    fake.contacts = {(1, +1): 162.0}
    ps.start_btn.clicked()
    settle(app)
    snap(win, "46e_angle_touch_animation")
    checks.append(("touch shows the route first", app.popups.current is not None and
                   not app.probe.running()))
    button_labelled(app.popups.current, "Touch 1").clicked()
    wait(app, lambda: app.probe.result is not None and not app.probe.running(), 40)
    settle(app)
    snap(win, "47_angle_touch2")
    wait(app, lambda: app.conn.machine.status["state"] == P.MachState.IDLE, 10)
    fake.mpos = [560.0, 152.157, -45.0, 0.0]
    fake.contacts = {(1, +1): 164.157}
    ps.start_btn.clicked()
    settle(app)
    button_labelled(app.popups.current, "Touch 2").clicked()
    wait(app, lambda: app.probe.angle_pending is not None, 40)
    settle(app)
    snap(win, "48_angle_confirm")
    use = button_labelled(app.popups.current, "Use 0.412°")
    checks.append(("angle confirm dialog", use is not None))
    use.clicked()
    settle(app)
    snap(win, "49_probe_rotation_set")
    checks.append(("rotation set", abs(app.panel.rotation.angle() - 0.412) < 0.001))
    # a large one: warning card, Cancel keeps the old angle
    ps.rot_measure.clicked()
    wait(app, lambda: app.conn.machine.status["state"] == P.MachState.IDLE, 10)
    for x, face in ((260.0, 162.0), (460.0, 182.0)):
        wait(app, lambda: app.conn.machine.status["state"] == P.MachState.IDLE, 10)
        fake.mpos = [x, face - 12.0, -45.0, 0.0]
        fake.contacts = {(1, +1): face}
        ps.start_btn.clicked()
        settle(app)
        button_labelled(app.popups.current, "Touch %d" % app.probe.angle_step()).clicked()
        wait(app, lambda: not app.probe.running() and app.probe.result is not None, 40)
    settle(app)
    snap(win, "48b_angle_large_warning")
    anyway = button_labelled(app.popups.current, "Use 5.711° anyway")
    checks.append(("large angle warns", anyway is not None and
                   anyway.get_style_context().has_class("warn-yes")))
    button_labelled(app.popups.current, "Cancel").clicked()
    ps.stop_btn.clicked()                       # Cancel the measurement
    settle(app)
    checks.append(("cancel keeps the old angle", abs(app.panel.rotation.angle() - 0.412) < 0.001
                   and not app.probe.angle_on))
    app.show("run")
    settle(app, 0.5)
    snap(win, "49b_run_rotation_banner")
    checks.append(("run banner", app.run_screen.rot_banner.get_mapped() and
                   app.run_screen.rot_text.get_text() == "Stock rotation accounted for: 0.412°"))
    app.run_screen.rot_clear.clicked()
    settle(app)
    snap(win, "49c_run_clear_confirm")
    button_labelled(app.popups.current, "Keep it").clicked()
    app.show("machine")
    settle(app)
    snap(win, "49d_machine_step_rotation_box")
    checks.append(("jog checkbox on Machine", app.machine_screen.jogpad.rot_check.get_mapped()))
    checks.append(("no jog checkbox on Probe", not ps.jogpad.rot_check.get_visible()))
    app.panel.rotation.clear()
    # after a corner probe its touch is position 1 (owner, 2026-12-17)
    app.show("probe")
    app.probe.set_mode("XYZ")
    app.probe.set_source("block")
    app.probe.set_corner("BR")
    fake.mpos = [300.0, 200.0, -10.0, 0.0]
    fake.contacts = {(2, -1): -40.0, (0, +1): 290.0, (1, +1): 190.0}
    wait(app, lambda: app.conn.machine.status["state"] == P.MachState.IDLE, 10)
    app.probe.start()
    wait(app, lambda: app.probe.result is not None and not app.probe.running(), 40)
    settle(app)
    checks.append(("corner probe ok", bool(app.probe.result and app.probe.result[0])))
    ps.rot_measure.clicked()
    settle(app)
    snap(win, "46c_angle_after_corner_probe")
    checks.append(("corner touch is position 1", app.probe.angle_step() == 2 and
                   app.probe.angle_from_corner and app.probe.angle_edge in ("back", "right")))
    checks.append(("only the corner's edges", not ps.edge_btns["front"].get_sensitive() and
                   not ps.edge_btns["left"].get_sensitive() and
                   ps.edge_btns["right"].get_sensitive()))
    ps.start_btn.clicked()
    settle(app)
    snap(win, "46f_angle_touch2_animation")
    app.popups.close()
    ps.pos_btns[1].clicked()
    settle(app)
    snap(win, "46d_angle_position_1_again")
    ps.stop_btn.clicked()
    settle(app)

    # Tools (a tool with cutting time: Reset time button)
    app.run.tooling.add_run_time(2, 3 * 3600 + 12 * 60)
    app.show("tools")
    settle(app)
    snap(win, "50_tools")
    app.tools.change_tool(1)
    wait(app, lambda: app.tools.waiting() == "clear", 20)
    snap(win, "51_tools_change_card")
    app.tools.stop()
    settle(app)

    checks.append(("fits 1080x1920", not TOO_TALL))
    ok = all(v for _, v in checks)
    for name, v in checks:
        print("%-24s %s" % (name, "ok" if v else "FAIL"))
    print("ALL OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
