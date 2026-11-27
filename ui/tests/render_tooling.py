"""
Render the manual tool-change options (ui/tooling.py) offscreen at 1080x1920 with the fake
controller: Setup > Tools tracking switches, the Tools screen per combination, the tool chooser, the
tool-change card with diameter buttons, and the Probe screen asking for a missing diameter.
Needs GTK 3 (macOS: Homebrew python3.14).

    python3.14 ui/tests/render_tooling.py <out_dir>
"""
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
_TMP = tempfile.mkdtemp(prefix="gdeck-render-")
os.environ["GDECK_JOB_DIR"] = os.path.join(_TMP, "gcode")
os.environ["GDECK_TRASH_DIR"] = os.path.join(_TMP, "trash")
os.environ["GDECK_USB_DIRS"] = os.path.join(_TMP, "usb")

import gi  # noqa: E402
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from ui.app import App  # noqa: E402
from ui.tests.render_settings import button_labelled, pump  # noqa: E402
import ui.tests.render_machine as RM  # noqa: E402
from ui.tests.render_screens import settle, wait  # noqa: E402

OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
os.makedirs(OUT, exist_ok=True)
RM.OUT = OUT


def main():
    os.makedirs(os.environ["GDECK_JOB_DIR"])
    os.makedirs(os.environ["GDECK_USB_DIRS"])
    win = Gtk.OffscreenWindow()
    win.set_size_request(1080, 1920)
    app = App(fake=True, store_dir=tempfile.mkdtemp(), window=win, rtsx_conf="/nonexistent", web=False)
    st = app.store
    st.set("toolchange_mode", 1)
    st.set("toolset_enable", True)
    st.set("toolset_location", [10.0, 20.0, -50.0])
    st.set("manual_toolchange_location", [300.0, 10.0, -20.0])
    st.set("tools", [{"number": 1, "diameter": 6.35, "name": "1/4 downcut"},
                     {"number": 2, "diameter": 0.0, "name": "60° vee"},
                     {"number": 5, "diameter": 3.175, "name": ""}])
    st.set("current_tool", 2)
    app.start()
    pump()
    fake = app.conn.link
    fake.homed = [True] * 4
    fake.mpos = [300.0, 200.0, -10.0, 0.0]
    fake.contacts = {(2, -1): -95.0}
    settle(app, 1.0)
    checks = []

    # table mode: the chooser, and Probe asking for the vee's diameter (with the checkbox)
    app.show("tools")
    settle(app)
    button_labelled(app.tools_screen, "Change tool…").clicked()
    settle(app)
    RM.snap(win, "60_tools_table_chooser")
    checks.append(("chooser lists names", button_labelled(app.popups.current, "T1  ·  1/4 downcut  ·  ⌀6.35 mm")
                   is not None))
    app.popups.close()
    app.show("probe")
    app.probe.set_mode("XYZ")
    settle(app)
    RM.snap(win, "61_probe_no_diameter")
    button_labelled(app.probe_screen, "Start probing").clicked()
    settle(app)
    RM.snap(win, "62_probe_ask_diameter")
    checks.append(("ask has checkbox", any(isinstance(w, Gtk.CheckButton) for w in
                                           _all(app.popups.current))))
    app.popups.close()

    # name + diameter tracked, number off: the change asks which listed tool went in
    st.set("tool_track_number", False)
    app.show("settings")
    app.settings.show_page("Tools")
    settle(app)
    RM.snap(win, "63_setup_tool_tracking")
    app.show("tools")
    settle(app)
    RM.snap(win, "64_tools_pick_mode")
    app.tools.change_tool()
    checks.append(("asks clear", wait(app, lambda: app.tools.waiting() == "clear")))
    app.tools.press("tc_ok")
    checks.append(("asks which tool", wait(app, lambda: app.tools.waiting() == "change", 30)))
    settle(app)
    RM.snap(win, "65_toolchange_pick_tool")
    app.tools.press("tc_tool:1")
    checks.append(("change done", wait(app, lambda: app.tools.result is not None, 60)))
    settle(app)
    RM.snap(win, "66_tools_after_change")
    checks.append(("tool 1 loaded", st.get("current_tool") == 1))

    # drag to reorder (numbers off), Android-style: lift the last tool, move it to the top
    scr = app.tools_screen
    app.show("tools")
    settle(app)
    rows = scr._rows()
    checks.append(("drag handles shown", len(rows) > 1 and all(
        getattr(r.get_child(), "handle", None) is not None for r in rows)))
    before = [t["number"] for t in app.tools.table()]
    last_t = app.tools.table()[-1]
    _x, fy = rows[-1].translate_coordinates(scr, 20, 30)
    scr._lift(rows[-1], last_t, fy)
    settle(app)
    RM.snap(win, "66a_tools_lifted")
    checks.append(("lifted leaves a gap", rows[-1].get_child().get_opacity() == 0.0 and
                   "dropgap" in rows[-1].get_style_context().list_classes()))
    _x, top = rows[0].translate_coordinates(scr, 0, 0)
    for step in range(1, 6):                       # glide up to above the first row
        scr._move(fy + (top - 10 - fy) * step / 5)
        scr._apply_move()                          # (on the machine: on the next frame)
        settle(app, 0.05)
    settle(app)
    RM.snap(win, "66b_tools_dragging")
    checks.append(("gap moved to the top", scr._rows()[0] is rows[-1]))
    # the owner's drag log (2026-11-26): the finger is read in screen coordinates, which don't move
    # when the gap (the row widget) moves; the same screen position must keep giving the same spot
    d = scr._drag
    d["base_root"] = 1000.0
    scr._move_screen(1000.0 + 25)
    scr._apply_move()
    f1, gap1 = d["finger"], d["index"]
    scr._move_screen(1000.0 + 25)
    scr._apply_move()
    checks.append(("finger steady after gap moves", d["finger"] == f1 and d["index"] == gap1))

    # the owner's case (recording 2026-11-26): many small moves with no layout pass in between;
    # the gap must stay under the floating row, not jump around on stale positions
    _x, mid0 = scr._rows()[1].translate_coordinates(scr, 0, 0)
    agree, last = True, -1
    for k in range(40):
        scr._move(top - 10 + k * 3)                # finger moves steadily down, no layout pass
        scr._apply_move()
        d = scr._drag
        agree &= scr._rows().index(d["row"]) == d["index"] >= last   # never jumps back up
        last = d["index"]
    settle(app)
    checks.append(("gap follows the floating row", agree and last >= 1))
    scr._move(top - 10)
    scr._apply_move()
    settle(app)
    scr._drop()
    settle(app)
    after = [t["number"] for t in app.tools.table()]
    checks.append(("drop saves the order", after == [before[-1]] + before[:-1]))
    RM.snap(win, "66c_tools_reordered")

    # nothing tracked
    for k in ("tool_track_name", "tool_track_diameter"):
        st.set(k, False)
    settle(app)
    RM.snap(win, "67_tools_nothing_tracked")
    st.set("tool_track_number", True)
    st.set("tool_track_name", True)
    st.set("tool_track_diameter", True)

    checks.append(("fits 1080x1920", not RM.TOO_TALL))
    ok = all(v for _, v in checks)
    for name, v in checks:
        print("%-24s %s" % (name, "ok" if v else "FAIL"))
    print("ALL OK" if ok else "FAILED")
    return 0 if ok else 1


def _all(w):
    out = [w]
    if isinstance(w, Gtk.Container):
        for c in w.get_children():
            out += _all(c)
    return out


if __name__ == "__main__":
    sys.exit(main())
