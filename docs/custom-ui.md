# gDeck (`ui/`)

Our touchscreen app, started by `ui/run.sh`. GTK 3 on the
Pi's system Python 3.11 (no extra packages), full screen, portrait 1080×1920. Talks to the controller
only through `comm/` (`docs/comm-layer.md`).

Status 2026-11-15: all six screens built (Machine, Run, Probe, Files, Tools, Setup), plus homing,
macros, gamepad jogging and a web upload page. In use on the owner's machine since 2026-11-23
(connecting, homing, jogging, jobs, tool changes). "Fake controller only" below dates from when each part was written.

```
ui/
  app.py              window, pages, Exit card, controller connection (polls every 10 ms), routes
                      machine events to every panel, switches to Run when a job needs the user
  navbar.py           bottom nav: Machine, Run, Probe, Files, Tools, Setup (cairo icons)
  topbar.py           state pill · WCS · units · tool · connection, on every screen
  widgets.py          CSS, number pad, keyboard, message/confirm popups (overlays in the window)
  jogpad.py           the jog area (Step / Joystick) shared by Machine, Probe and tool change
  prompt.py           full-screen step card (tool change, spindle on/off, job complete, errors)
  macros.py           12 macros (name + G-code file)
  saved_zeros.py      named X / Y work zeros (Machine screen, popups in machine/zeros.py)
  gamepad.py          gamepad jogging via /dev/input/js* (Linux joystick API)
  machine/ logic.py   readiness, positions, zero/go/park, homing, jogging (no GTK)  screen.py
  run/     logic.py   load + preflight, start/hold/abort, progress, overrides, prompts  screen.py
           preview.py 3D toolpath preview, multi-touch   movejob.py, movepanel.py  Move job
           placestock.py, placepanel.py  Place stock
  probe/   logic.py   probe choices + run (routines.Probing / HoleCenter)             screen.py
  files/   logic.py   job files, USB, trash (no GTK)                                  screen.py
  tools/   logic.py   tool, tool setter, tool change, tool table, spindle, outputs    screen.py
  settings/ store.py, editor.py, connect.py, presets.py, network.py, screen.py
           updates.py  Updates page (the updater itself: host/update/, docs/releases.md)
  web/     server.py  upload page (stdlib http.server, port 80 via a redirect to 8000)
           dav.py     job-files share for a Mac's Finder (WebDAV on the same server)
  tooling.py          tool in the spindle: tool-change modes, names, diameters, the tool-change card
  card.py             the step card's content (Prompt), no GTK
  features.py         what this version leaves out (RapidChange ATC, rotary axis)
  tests/   test_machine.py, test_screens.py, test_settings.py (headless);
           render_machine.py, render_screens.py, render_settings.py, render_tooling.py
           (GTK offscreen, PNGs)
```

Behaviour lives in the non-GTK `logic.py` modules (unit-tested); `screen.py` files only lay out.
The Pi-driven machine routines (homing, probing, tool setter, manual tool change) are in
`comm/routines/` (`docs/comm-layer.md`).

## Not in this version (owner, 2026-11-16)

**RapidChange ATC and the rotary (A) axis** are left out of the first version. `ui/features.py`
(`ATC`, `ROTARY`) hides them: no RapidChange tool change mode or Easy ATC settings, no A axis in
positions, jog, gamepad, homing (`Homing(..., rotary=False)`), Motor > A Axis, rotary probing
settings or rotary presets. Stored settings are kept as they are. A job with tool changes while
Setup > Tool is RapidChange is refused.

## Machine and controller neutral (owner, 2026-12-03)

`ui/` knows no controller and no machine: everything that differs comes from the selected
controller package (`ui/controller.py` → `comm/controllers/<name>/`: port, connect plan, spindle
choices, firmware labels, home ends, homing limits, traffic log) or from the computer's profile
(`host/`: screen, touch panel and rotation, power-off, web ports). The one list of machines in
`ui/` is Setup → Backup's presets (`ui/settings/presets.py`, files in `~/.config/gdeck/presets/`).

gDeck's settings are its own (`~/.config/gdeck/settings.json`); it never reads another program's.
An installer may write them once before gDeck's first start: for example, copied from
stock RTS-X. Until the machine settings are confirmed (store `machine_set_up`: that import, or
Setup → Machine → **Settings are right**) nothing is pushed on connect and motion stays off
(`ui/settings/connect.py`).

## Owner's wishlist (2026-11-15) and where it is

| Request | Done how |
| --- | --- |
| More interactive web interface | 2026-11-25: status, Hold / Abort, alerts, file manager, HA API (`docs/web-ui.md`). Starting motion stays on the touchscreen. |
| File list: bigger font, space between files | Files screen: 104 px rows, 34 px names, 10 px gaps |
| Remember the movement method everywhere | Step / Joystick, step size and top speed are stored and shared by every jog panel (one `MachinePanel`) |
| Setting for the "program ended" popup | Setup > General > Preferences |
| Probe from any corner | Probe screen: 4 corners, probe block or the workpiece itself; X only / Y only from the drop-down; Start shows a 3D route animation (`ui/probe/anim.py`) |
| Probe a hole's center | Probe screen → Hole center (conductive workpiece); sets X0 Y0, reports the diameter |
| 3D view with multi-touch | Run screen preview: drag = orbit, pinch = zoom, two fingers = pan, double-tap = fit |
| Close passes hard to tell apart in 3D | Cuts darker the deeper they are (16 steps, 42 % at the bottom); cut lines thin out (2.8 → 1.2 px) when passes are close on screen and widen again when zoomed in (`preview.line_width`); G18 / G19 arcs (Fusion's lead-ins) drawn as arcs, not chords (2026-11-24) |
| Machine pauses during jobs (2026-12-03) | The preview redrew all of the job on every status update (10 a second), which held up the main loop that streams lines (USB capture: one line every ~120 ms while cutting, ~8 lines/s, against ~15 needed), so the controller ran dry (STARVED) every few seconds. Now cut segments are drawn onto the cached drawing as they're done, and while running progress redraws at most once a second (`preview.LIVE_REDRAW_S`). And the controller is polled on its own thread (`ui/mainlock.py`: one lock; the GTK thread holds it except while idle and while the preview draws; machine events still run on the GTK thread, the poll waiting as before), so the stream no longer depends on the screen |
| Step jogs stuck "queued", no error (2026-12-17, owner's machine) | With the stock-rotation checkbox shown, every 100 ms refresh called `set_label` with the same text; GTK rebuilds the label anyway, so the whole Machine screen was laid out and redrawn non-stop on the Pi's slow X server. The GTK loop never went idle, so it never let go of the machine lock: the poll thread waited for minutes (gdb: GTK thread always painting, poll thread on the lock; remote control timed out too), no status was read and the queued steps never went out. Fixed twice: the label is set only when it changes (`ui/jogpad.py`), and a thread waiting for the lock now goes first: the GTK loop hands it over after every GTK event (`ui/mainlock.py`), so a busy screen can't stop the polling |
| Delete file after running | Run screen checkbox (remembered); only after a job that finished normally; goes to the trash |
| Trash empties itself | Setup > General > "Empty the trash after" (default 7 days, 0 = never) |
| Web page on port 80 | `http://<pi>/` (2026-11-16, see the web section) |
| Network drive from the Mac | Setup > Network > "Share the job files as a network drive" (2026-11-19, off by default): Finder > Connect to Server, `http://<pi>/cnc/` (see the share section) |
| Auto-load on upload | Per upload on the web page ("Load it..."); only if no program is running |
| Output on at start-up | Setup > I/O > "Outputs on at start-up"; switched on once per connection; E-stop never touches outputs |
| Move with a spindle comm error | `SPINDLE_ERROR` no longer blocks jogging, homing, probing, zero / go-to; starting a job warns |
| RTS-X shows Fast but jogs slow after a run | the jog speed (0x24) is sent at the start of every joystick jog |
| No speed changes / jogging during a job | the jog area is dimmed and covered by "Jogging disabled while a program is running"; `Machine` refuses jog and 0x24 while a program or routine runs |

### From the Onefinity forum (2026-11-25)

Done 2026-11-25 (fake controller only): `M0 (MSG, text)` card, job G-code, drill cycles + G52,
tool run time, spindle load, final run time, X and Y homing together (see the sections below).
The rest of the table is still open.

From all 100 threads in forum.onefinitycnc.com/c/rtcnc-controller/209 (RTS-X up to 1.6.3). Already
covered by gDeck and left out here: probe any corner, tool names, "Program complete" toggle, network
share, run-progress colour, joypad locked during a job, home prompt, nested comments. Strongest first.

| Request | Notes for gDeck |
| --- | --- |
| ✅ `M0 (MSG, text)`: pause and show the text (4 threads; Carbide Create emits M0) | Done: Run card "Program paused (M0)" |
| ✅ Program start / tool change / end macros, like Buildbotics (3) | Done: Setup > Preferences > G-code added to every job |
| G92 inside a file (3; broken in RTS-X 1.6.3, MDI works) | Dialect leaves G92 out; also check `G91 G0 X.. Y..` on one line in macros |
| ✅ G81 / G83 drill cycles, G52 (2) | Done: rewriting extensions (`comm/gcode/preprocess.py`) |
| Resume after a failed tool change / "skip to next tool" (2) | Start from line with modal replay (`comm/controllers/rts/machine.py` TODO) |
| File's G55–G59 used by the bounds check; G53 park moves not flagged (2) | Travel check: check G53 targets in machine coordinates; confirm it follows the file's G5x |
| Notifications and remote: job done, tool change waiting, I/O state for dust collection, remote stop (1, someone built a Home Assistant patch for RTS-X) | Owner wants a fuller web interface (2026-11-25): scoped in `docs/web-ui.md`, waiting on its decisions |
| ✅ Run time per tool, resettable (1) | Done: Tools list "Cut 3 h 12 min", Reset time |
| Gamepad: direct speed buttons (X/Y/A/B), assignable buttons, D-pad step jog, abort button, other pads (F310/F710/Xbox) (5) | Also: dongle plugged in at boot must work, and hot-plug |
| ✅ Spindle load on the Run screen (1) | Done: "18000 rpm · load 42 %" (0xD3 torque, red from 90 %) |
| ✅ Keep the real elapsed time after the job ends (1) | Done: "finished in …" stays until the next start |
| ✅ Home X and Y together (1) | Done for re-homing (see Machine screen); the controller homes one axis at a time |
| Number pad doesn't hide the current value; busy indicator for Wi-Fi scan / update; text entry inserts at the cursor and deletes a selection; clock in the top bar and time zone; confirm popups easy to see (4) | Check `ui/keyboard.py` for the text-entry bugs |
| Jog steps below 0.001" / 0.01 mm (1) | Find out if the controller limits it |
| Go to home when already there hangs RTS-X 1.6.3 (1) | Test our Go 0 / Park with a zero-length move |
| G38.2 / 3D touch probe, point logging like Masso G38.6 (3) | Bigger; reuse the probe routines |

Not for gDeck: S-curve / jerk, feed override above 200 %, MPG pendant, output tied to E-stop
(software only isn't safe), RTS-X's in/mm display bug (firmware or RTS-X); ATC and rotary (out of
this version); post processors and the laser M3/M5 issue.

### Next up (owner, 2026-11-28): start from line with modal restore

Chosen after comparing with ncSender (ncsender.xyz, a grblHAL sender), which reads the program up
to the chosen line and restores tool, spindle speed, feed, units and coolant before resuming. It also
answers the forum's "resume after a failed tool change / skip to next tool" request above.

- Today: Run screen → Start from line is hidden; `Machine.run_program(start_line=…)` skips the
  earlier lines but replays nothing (TODO in `comm/controllers/rts/machine.py`).
- Replay before the first line: units (G20/G21), distance mode (G90/G91, G90.1/G91.1), plane
  (G17–G19), WCS (G54–G59) and G52 / G10 offsets set earlier in the file, feed mode and F, tool
  (T + tool offset, asking for a tool change if the loaded tool differs), S and M3/M4, coolant
  (M7/M8). Modal state comes from `comm/gcode/` (parse to the line, take its state).
- Entry move: raise Z to a safe height in machine coordinates, rapid in X/Y to the line's start
  point, spin up (wait like a normal start), then feed Z down to the start depth.
- Edge cases: starting inside a drill cycle or arc (start at the cycle / block itself), job G-code
  (start / around M6) and M0 cards, cutting time per tool, preview's "already cut" grey.
- Pick the line from the preview or the G-code list; show what will be restored before Start.
- Motion change: air-cut test with the spindle unplugged before real use.

## Navigation

A bar of six tabs along the bottom: **Machine** (home), **Run**, **Probe**, **Files**, **Tools**,
**Setup**. Every screen has the top bar (state, WCS, units, tool, connection). Leaving Machine or
Probe stops any jog. When a running job needs the user (M6, manual spindle, an error, job complete)
the UI switches to Run and shows a full-screen card.

Buttons (owner, 2026-11-24 and 2026-12-03): the positive button is always on the right of the
negative one (Cancel / No / Stop / Abort on the left), in dialogs and on screens (Run: Abort / Hold /
Start; Probe: Stop / Probe). In a dialog that confirms something the right button is green
(`yes` class); Cancel is never highlighted. A button that opens a short list (Probe's X, Y and Z ▾)
drops it down right below itself (`Popups.dropdown`), not a centred dialog.

## Machine screen (home)

- **Before you can cut:** shown until everything is OK (connected, E-stop, motors, spindle, homed),
  each failed check with its fix. **Home all** is the main button.
- **Re-homing X and Y together (forum, 2026-11-25):** Home all on a machine whose X and Y are still
  homed: after Z, one diagonal move takes X and Y to 20 mm from their home ends (half the slower
  axis's top speed), then X and Y home one by one as before over the short distance left
  (`comm/controllers/rts/homing.py`). First homing after power-on is unchanged. The controller can only
  home one axis at a time (`0x10` takes one axis), so the search itself can't be shared. Setup >
  Machine > Homing (gDeck) turns it off. Air-cut test: it moves both axes at once.
- **Turn off when not used (owner, 2026-11-27, `ui/idle.py`):** Setup > Preferences > Power,
  on by default (`auto_power_off`), time adjustable 1 min to 24 h (`auto_power_off_min`, 30).
  Use = a tap / key anywhere (a GDK event hook sees it before any widget), gamepad buttons or a
  stick outside its dead zone, a web upload, or the machine doing anything (job running or
  paused, routine, any state but idle / E-stop / motor or spindle error, spindle on). When the
  time is up a "Turning off" card counts down 30 s; Cancel restarts the full time, and the
  machine getting busy or another popup replacing it also cancels. Then the same command as
  Exit > Shut down runs (logged to launcher.log). It never parks, whatever the Exit checkbox
  says: nothing moves with nobody watching. The desktop fake only prints the command.
- **Exit card (owner, 2026-12-03):** Exit (top bar) opens one "Shut down" card: text, the park
  checkbox below, then Cancel (left) and a green Shut down (right) that runs at once; the card is
  the confirmation. No Reboot (rare; power-cycling does it, and the selector shows at boot).
  Stock RTS-X: power icon > RESTART / REBOOT / SHUTDOWN, then "Confirm Shutdown?" Yes / No.
- **Park near home before power-off (owner, 2026-11-25):** Exit (top bar) has a "Park near home
  first" checkbox, remembered (`park_before_power_off`), greyed out with "Only available once the
  machine is homed" while it isn't (the saved choice stays). With it on, Shut down first
  sends `G53 G0` to 5 mm from each X/Y/Z home end (homing's coarse back-off, where its slow pass
  starts; Z lifts first, or lowers last when it's at the very top), then runs the command. If the
  park fails (controller error, motor error), a "Parking failed" note shows for 3 s and it shuts
  down anyway, not remembered as parked (logged to launcher.log); Stop on the Parking
  card stops the move and runs nothing. A finished park saves `parked_axes` = "XYZ": the next Home
  of those axes while they aren't homed (the controller was powered off) skips the coarse seek and
  runs the 15 mm slow pass
  straight away; an axis not found within it (moved while off) homes the usual way at full speed.
  Used once per axis. `MachinePanel.park_near_home`, `Homing(parked=...)`. Air-cut test first.
- **Home by itself after a parked shutdown (owner, 2026-12-03):** Setup > Preferences > Power,
  off by default (`auto_home_after_park`). After a park, once the controller is ready at power-on
  (set up, E-stop out, motors OK, the VFD answering) with no axis homed and no other popup open,
  and has stayed so 2 s, a "Homing" dialog counts down 7 s (both in Setup > Parameters > Homing)
  with Cancel and Home now. Time up: Home all with `slow_only` (`Homing(slow_only=True)`): only
  the slow pass of each parked axis; an axis not found within it, not parked, or with its switch
  already pressed fails the homing (no fast seek, no default-speed back-off). Asked once per
  controller connection; E-stop or another popup stops it; the VFD dropping out closes it and it
  waits again. How each controller limits it (`SLOW_HOME_FROM_PARK`): stock, "distance" (above);
  grblHAL, "time": its `$H` always searches (up to 1.5 x the travel), so gDeck sets `$25` (seek)
  to `$24` (slow) for that `$H`, puts it back after (re-sent until acknowledged; the next connect
  pushes it anyway) and stops the cycle with a soft reset after `slow_home_limit_s()` (per axis
  the slow pass distance + 3 pull-offs at `$24`, axes one after the other, + 3 s: 30 s with the
  defaults), then sends `$X` once it restarts so Home all works. grblHAL ignores a feed hold
  while homing (`machine_limits.c`), so Abort during any grblHAL homing now resets too.
  `ui/autohome.py`.
- **Positions:** work and machine position per axis; Zero (`G10 L20 P0 X0`), Go 0, Home per axis;
  Zero XY, Zero all, Saved zeros, Go to XY 0, Park, Home all. Homing asks first, then runs
  `comm.controllers.rts.homing.Homing` (Z, X, Y, then A); the line under the buttons says what it is doing.
- **Saved zeros (owner, 2026-12-26, `ui/saved_zeros.py`):** for a fence or stop that always goes
  back to the same place, such as a bar screwed to the bed's holes. **Save current zero** keeps the
  active X and / or Y work offset under a name (setting `saved_zeros`, machine mm); **Use** makes it
  the work zero of the active offset with `G10 L20`, nothing moves, and an axis it doesn't hold is
  left alone. gDeck then waits up to 5 s for the controller to report that offset and says so if it
  doesn't. It clears the stock rotation like any new X or Y zero. **Edit**: rename, update to the
  current zero, delete. No Z: it depends on the bit and the stock. A saved zero relies on homing, so
  update it after a change to the home switches, travel or motor settings.
- **Jog** (`ui/jogpad.py`): Step (arrows with diagonals, Stop, Z / A columns, step sizes from Setup)
  or Joystick (drag stick and sliders, Slow / Medium / Fast). Jog speed isn't limited before homing. While a program or routine runs the area is covered (see the wishlist table).
- **Macros:** the first 4 assigned macros, and All macros (12 slots: run, rename, Edit G-code,
  clear). Edit G-code is the job G-code line editor (`ui/gcode_keys.LinesEditor`): MDI keys, Enter
  per line, checked on Save and written to `~/gcode/macros/<name>.nc`; Load file copies a file in
  ("This time") or makes the macro run that file itself ("Always use file"). Running one asks first; it streams like a program (so the jog lock
  applies). Imported from RTS-X's `macros` setting on first start.
- **MDI** (`ui/mdi.py`, first button in the macros row): a popup with the typed line, a G-code
  keypad (letters + number pad; a letter after a number starts a new word) or the full on-screen
  keyboard in caps lock (switch at the top, remembered as `mdi_keyboard`), Send / Stop, and the
  last 20 lines sent (tap one to edit or resend; remembered as `mdi_history`). The line goes
  through `Machine.mdi()`, so the G-code extensions apply and anything the dialect refuses is
  shown under the line with nothing sent. Like Zero / Go / Park: only while idle and homed.

## Run screen

- File card: name, lines, size, lowest Z, estimated time, tools; problems (lines the controller
  can't run) in red, and then Start is refused. Load file (Files), Delete file after it runs,
  Start from line (warns that modal state isn't replayed yet).
- **Travel check (2026-11-24):** a red error in the file card, from the moment the file loads
  (homed or not) and re-checked on every refresh so it follows the work zero and tool offset,
  says which axis overshoots and by how much; Start stays off while it shows. It fires when any move (cuts and rapids) would leave the machine's travel from the
  current work zero: Setup's min/max travel minus the work offset (and the tool length offset on
  Z), the same box the preview draws (`RunPanel.travel_problem`, `Toolpath.outside`). Axes the program
  never sets, and axes after a G53 / G28 move, aren't checked (their position isn't known).
- **Preview:** cairo, no OpenGL needed (RTS-X uses vispy/OpenGL with mouse-only camera modes). Top /
  Top / Isometric / Fit buttons; rapids dashed, cuts blue, the part already run green, the tool orange.
  Big files are thinned while a finger is down and redrawn in full after.
- **Bit width:** the preview's "Bit width" button draws each cut as wide as its bit, to scale at any
  angle, deeper cuts on top and darker. Sizes come from Tools (`RunPanel.bit_widths`). For one that
  isn't known the button asks; the answer is only used to draw this file, and a skipped one stays a
  thin line with a note in the corner. Fast G1 travel stays thin too. The full diameter is drawn
  whatever the bit's shape (Tools has no shapes), so a V-bit's shallow cuts look too wide.
- **Stock** (`comm/gcode/stock.py`, `ui/stock.py`): the piece of material as a see-through box in the
  preview, turned with the stock rotation ("Hide stock" hides it; Fit frames it too). Read from the
  comment `(STOCK/BLOCK, length, width, height, originX, originY, originZ)`: the program's units, the
  origin is the work zero from the stock's lower front left corner. There's no G-code standard for it;
  this is the CutViewer comment that Carbide Create and some Fusion posts write. "Stock…" enters or
  changes it: the zero is one of nine points and the top or bottom, or typed. An entry is kept per file
  (`stock_entries`, by path) and wins over the comment until it's removed on the card. Without either,
  nothing is drawn or checked. With a stock:
  - a cut deeper below it than Setup → Parameters → Stock (1 mm) gives a red warning, repeated by
    Start; it doesn't block the job. Rapids aren't counted;
  - screw heads sit on its top, instead of where Setup → Bed holes says;
  - Deeper final pass and Drill / bore jobs keep it.
- **Move job** (`ui/run/movejob.py`, `movepanel.py`, `Preview.set_move`): slides the job and its stock
  over the machine and the bed holes, seen from the top, to pick an X / Y zero without probing. One
  finger drags, two zoom and pan, − / + move by the step jog distances, or type the distance. The
  controls replace the file card, overrides and Start / Hold / Abort meanwhile.
  - Usable holes are green: the screw's head is all on the stock and every move keeps the clearance
    of the screw check (`docs/bed-holes.md`). Without a stock or a bit's size none is shown, and the
    panel says why. Tapping a hole marks or unmarks a screw.
  - Screw and travel warnings are for the position shown. They're worked out when the finger lifts.
  - "Use this position" sends `G10 L20 P0 X… Y…` for the current position (nothing moves, Z stays) and
    waits until the controller reports the new offset. Cancel sends nothing and puts the screw marks
    back. A position outside the travel can be used, but Start refuses it.
  - "Saved zeros" puts the job's X and / or Y zero at a saved one and holds it there, so the job slides
    along that fence. The same popup releases it.
  - Needs X and Y homed and an idle machine. A stock rotation has to be cleared first (it asks),
    because a new X / Y zero ends it. A work zero changed elsewhere drops the position, with a notice.
- **Place stock** (`ui/run/placestock.py`, `placepanel.py`): puts the real stock where the preview shows
  it. **Moves the machine**, one point per tap: Z to the top of its travel, then X / Y (`G53 G0`).
  - Points 1 and 2 are on the front edge, Setup → Parameters → Stock → "stops from the corners" (20 mm)
    in from its corners, and square the stock. Point 3 is halfway along the left edge. Each is half the
    bit's diameter outside the stock. The back or right edge is used when the machine can't reach past
    the front or left one.
  - When an edge of the stock is at a saved zero (the zero is on that edge and equals the saved one),
    it asks whether a fence is there now. If so, the bit isn't sent to that edge, and one point in the
    middle of the other edge is enough. With fences on both, no point is needed.
  - gDeck never lowers the bit: the user steps Z down beside the stock and slides the stock against it.
    Any point can be gone to again as a check. "Lift and finish" only moves Z up.
  - Needs X, Y and Z homed, the spindle off (checked before every move), the stock's size and the
    diameter of the bit in the spindle. It ends with a notice when the zero, stock or bit changes.
  - It saves nothing, and Start waits until it's finished or canceled. The jog path (Go to start) is
    dropped.
- Progress (line from 0xD7, percent, elapsed, about how long is left: the estimate is scaled by how
  the job is really going), live feed and spindle, feed and spindle overrides (large + / − buttons, Reset; every job start sets both back to
  100 %, owner 2026-12-03).
- **Abort / Hold / Start** in a fixed row at the bottom (Start on the right). Start asks first, listing warnings
  (spindle not answering, tool changes without a tool setter / with tool changes off). Hold → the
  button becomes Resume; the streamer never sends Cycle Start while held.
- **M6:** the controller stops with TOOLCHANGE_REQUEST; the card shows the steps (raise Z and spindle
  off → "Machine is clear: move" → "Done: T3 is in" → measure → back to the job) and the job
  continues on its own (`comm.routines.ManualToolChange`). What the card asks
  depends on the tool change mode (see "Manual tool changes" below). Tool changes off, or (table mode
  only) the same tool: carries on (RTS-X does the same). RapidChange ATC jobs are refused (not in
  this version).
- Manual spindle (`SPINDLE_USER_ON/OFF`): card "Turn the spindle ON, then Continue" (0x70).
- End: "Program complete" card (if on in Setup), then delete-after-run moves the file to the trash.
  The progress line then says "finished in …" (the real run time, pauses left out) until the next
  start (stock RTS-X replaces it with a shorter number; forum).
- **M0 (forum, 2026-11-25):** the controller stops (PAUSE_STARTED, `0xDC`) and the card "Program
  paused (M0)" shows the message: the M0 line's comment (`M0 (MSG, Flip it)` or `M0 (Flip it)`), else
  a comment-only line right above it. Resume (on the card or the Start button) sends Cycle Start;
  nothing else does (`Machine.m0_pause` holds the stream). Stock RTS-X 1.6.3 does the same. M1 is still refused.
- **Spindle load:** "18000 rpm · load 42 %" next to the spindle override, from the torque RTS-X
  shows as its 0-100 bar (`0xD3` bytes 2-3, |signed| / 10); red from 90 %.
- **Pause on high load (owner, 2026-11-25; Setup > Spindle > Spindle load, off by default):** when
  the load stays at or above the limit (default 90 %) for 0.5 s, not while the spindle is below 90 %
  of its target speed (spin-up), the job gets a feed hold and the card "Spindle load" shows the load
  reached. With "Raise the bit when it pauses" (on by default) `comm.routines.LoadRetract` then runs:
  system mode, Z straight up to the top of travel, spindle off; Resume (card or Start button)
  spins the spindle back up (within 5 %), lowers rapid to 5 mm above the spot and the last 5 mm at
  300 mm/min, leaves system mode and sends Cycle Start. Without it, Resume just continues. Paused
  time doesn't count as run time. **TODO(hw):** that the controller allows system-mode moves during
  a feed hold and resumes the program after them; air-cut test with a low limit first.
- **Job G-code (forum, 2026-11-25):** Setup > Preferences > G-code added to every job: at the start,
  before every M6, after every M6, before the first M2 / M30 (or after the last line). Typed one line
  per Enter with the same keys as MDI (G-code keypad or full keyboard, one shared choice;
  `ui/gcode_edit.py`, `ui/gcode_keys.py`), or loaded from a G-code file: "This time" copies its
  lines in, "Always use file" stores `{"file": path}` and re-reads it for every job (a missing or
  unreadable file is a load error, so the job won't start). Checked when saved (no M6, M2 / M30). Added on the Pi when the job is translated
  (`comm/gcode/preprocess.py`), so it also shows in the preview and the travel check; lines carry
  the N number of the file line they're attached to. Units, G90/G91, plane, work offset and F it
  changes are put back right after it.
- **Drill cycles and G52** are rewritten into G0 / G1 / G4 on the Pi before the job is checked, so
  the preview and travel check show each hole (see `docs/comm-layer.md`).

## Probe screen

X, Y and Z / Z only; Probe block / On the workpiece; corner picked on a top-view drawing (tap near
a corner). Tool diameter: with "Use tool diameter for probing" on, the loaded tool's; if it has
none, Start asks for it (number pad), with a checkbox "Set this diameter on <tool>" (default off)
in table / diameter mode: ticked saves it to the tool table entry / loaded diameter, unticked uses it
for this run only. Setting off: a typed-in diameter ("Tool diameter…", asked at Start if missing,
remembered). Z only never needs it. Live probe test (0xB4 every refresh): touch the block to the bit, it lights up. Start
asks first; Stop aborts. The shared jog pad (compact) to place the bit. Choices are remembered.

**Hole center** (third mode, ours: `comm/routines/hole.py`, conductive workpiece only, so no
block/workpiece choice and no corner). The user jogs the bit into the hole, below its top edge,
roughly central, and enters the approximate hole diameter ("Hole diameter…", asked at Start if not
set, remembered as `probe_hole_diameter`). It touches the +X and −X walls (coarse, back off 2 mm or
1 mm in tight holes, fine), moves to the midpoint, does the same in Y, then X again for the true X
diameter, moves to the center and sets X0 Y0 there; Z is unchanged. Each search goes at most the
entered diameter, so a wrong guess stops instead of driving across. Refused if the hole isn't at
least 3 mm wider than the bit. Tool diameter is optional (only the reported diameter uses it).
Result: "Hole center set as X0 Y0. Diameter X …, Y …". Fake controller only (`round_hole()` in
`comm/tests/test_routines.py` simulates a round hole); air-cut test first.

**Rod center** (`comm/routines/rod.py`): the same from the outside of a conductive rod. The bit starts
over the rod, roughly central; the approximate diameter is `probe_rod_diameter`. It touches the top (at
most `rod.top_search` down; Z zero isn't changed), then for each side: up `rod.raise`, out past it by
`rod.clearance`, down to `rod.depth` below the top, in to touch. The move down is a probing move, so a
rod bigger than entered stops the bit and fails the run. It ends `probe.safe_z` above the top, over the
center. Refused before moving if X / Y travel has no room to go around. TODO(hw): here a probing move
that touches nothing is followed by more moves (every other routine ends there); not tried on the
stock controller. Fake controller only; air-cut test first.

**Hole / Rod center by hand** (`ui/probe/hand.py`, `comm/routines/center.py`): for work that doesn't
conduct. "By hand" (`probe_center_by_hand`, remembered) makes Start swap the top section for a guide.
The user turns the bit by hand, steps it in until it just stops turning freely, and taps Mark, four
times around. Each mark is the bit's center with its edge on the wall, so the marks lie on a circle
around the same center whatever the bit's diameter; the least-squares circle gives it, and the fourth
mark (three always fit) shows a bad one, as a warning above `hand.fit_warn`. A mark needs two equal
position reports with no jog moving, and the spindle off. gDeck moves nothing: Set X0 Y0 only sets the
zero, and the bit stays. Fake controller only.

**Account for workpiece alignment** (labeled "Stock rotation" in the app; 2026-12-16, owner's design after a look at Centroid ProbeApp, Mach4, UCCNC,
ioSender, PathPilot): a "Stock rotation" strip under the Probe button shows the angle (or None)
with Clear and **Measure…**. Measure swaps the top panel for a guided measurement: four named
edge buttons around a picture (back / front edge = Y touches, left / right = X touches, so wide
and tall stock both work), probe block or workpiece, then **Touch 1** → jog along the edge →
**Touch 2** (`comm/routines/angle.py` `EdgeTouch`: one X- or Y-only touch, records the position,
sets nothing; block thickness and tool radius cancel). After a corner probe (X, Y and Z / X only / Y
only; `Probing.touches` keeps each axis's touch point), its touches are position 1 on the two
edges meeting at that corner (owner, 2026-12-17): Measure picks one of those edges, starts at
Touch 2 and draws 1 at the probed corner; "Position 1 / 2" buttons choose what Touch probes, so
1 can be probed again; only the two edges at that corner can be picked then. Only with the
same block / workpiece choice and tool diameter. Each Touch first shows the route animation
(X only / Y only at that end of the edge), like Probe. With Z set and the bit above the
top of what it touches, a Touch first goes down to `probe.block_depth` / `workpiece_depth` below
that top, like X, Y and Z (owner, 2026-12-17): a plain move, no Z probing; the bit is assumed
to be beside the edge, outside the workpiece / block ("Z down" in the animation). The angle is always confirmed (above
`probe.angle_warn`, 2°, the card is a warning). Stored like a work offset (`stock_rotation` in the
store, `ui/stock_rotation.py`): any new X or Y zero clears it, a new Z keeps it. Run re-checks the
loaded job with it and runs it turned about X0 Y0 (rewritten on the Pi, `comm/gcode/rotation.py`);
banner "Stock rotation accounted for: x°" with Clear (asks first); chip in the top bar.
Probing, the DRO (machine axes) and joystick jog ignore it; step jog on the Machine screen has
"Account for stock rotation" (off by default, reset when the angle changes). Setup → General →
Probe → Stock rotation turns the whole thing off (default on). Fake controller only.

**Spin the bit in reverse for X/Y probing** (ours, 2026-11-19; Setup → General → Probe,
`probe_reverse_spin`, `probe_reverse_rpm` default 6000): for X, Y and Z and Hole center, the bit turns
backwards (so it can't cut) **only during each X/Y search move** (coarse and fine). Spindle speed +
reverse (0x74, 0x72), wait until SPINDLE_CURRENT (0xD3) reports ≥ 90 % of the speed (×
spindle override; 20 s limit, else the routine fails before moving), search; the spindle-off (0x73)
goes out from the probe-contact event itself, before anything else. Never during the Z touch. The
bit coasts down while backing off; the routine waits for 0 rpm before its last move / setting X0 Y0.
Failure or abort also switches it off. Needs a VFD spindle (`comm.state.REVERSIBLE`: Redline,
Huanyang): the checkbox and Start refuse otherwise. Helpers on `comm.routines.Routine`
(`spin_ready`, `spin_stop`, `spun_down`). **Unverified on the machine**: that the controller accepts
spindle commands in system mode (RTS-X's tool change does, forward only) and that 0xD3 reports a
speed in reverse. Mind the probe clip's lead around a spinning bit. Fake controller only; air-cut test first.

## Files screen

Job files (`~/gcode`, same folder as RTS-X), USB stick (`/media/usb`, plus other mounts), Trash.
Folders, Up, sort A–Z / newest. Tap a file: the card shows size, lines, dimensions, time, tools
(computed in a thread) and Load / Delete (to trash, asks if "Confirm Prompt on Delete") / Copy to
job files (USB). Trash: Restore (to where it was), Delete forever, Empty trash. Trash lives in
`~/.local/share/gdeck/trash` with an index of where each file came from.

While the screen is shown it re-lists the folder about once a second (`logic.FolderWatch`), so files
from the upload page or the network share appear without leaving the screen. A file the share is
still writing (or the Mac holds a lock on), or that changed in the last 3 s (any other writer),
shows "copying… N so far" (⧗) and gets no Load button; Load re-checks when tapped
(`logic.copying`). A file dated in the future (Pi clock not set yet) doesn't count as copying.

## Tools screen

Tool in the spindle (name or number, diameter, length offset); Change tool (manual tool change
routine, same card as in a job) and Set tool number / Set diameter (no motion), per mode below.
Tool setter: Measure tool, Spindle reference (no tool in the spindle; keeps work Z), Reset offset.
Tool table (table mode only: number, optional name, optional diameter). Each tool shows how long
it has cut ("Cut 3 h 12 min": job running, spindle on, not paused or in a tool change; counted for
the tool in the spindle, saved every minute and at the end of a job) with Reset time (forum). Spindle on / off at a set RPM (not during a job). Outputs 0–3 with their labels,
tap to toggle, "(start-up)" marks the ones switched on at start-up.

## Manual tool changes (owner, 2026-11-16; `ui/tooling.py`)

No ATC in this version; the tool setter is supported. Setup > Tool > Manual Tool Changes:

- **When changing tools, ask for** (`tool_select`):
  - *Which tool, from the tool table* (default, as RTS-X). Tools can have a name, shown everywhere
    instead of "T3" (top bar, Tools, tool-change card, Run file card), and a diameter. Change tool
    on the Tools screen lists the table by name (+ "Other tool number…"). A program's `M6 T3` with
    T3 already in is skipped.
    Top bar (owner, 2026-12-17): every tracked field, like the rest of the UI:
    "T3  ·  1/4 downcut  ·  ⌀6.35 mm".
  - *Only the new bit's diameter*, from a list set right there (Add / edit / Delete, shown in display
    units, stored in mm). The card's "change" step shows one button per diameter; it always runs,
    even for the same diameter. Every M6 runs the change (tool numbers aren't tracked). Top bar:
    "⌀6.35 mm". Needs "Track tool diameter".
  - *Nothing*: every tool change just runs (move, "Done: new bit is in", measure). M6 without a T
    number is fine here (table mode stops the job, as before).
- **Track tool diameter** (`tool_track_diameter`): off hides diameters in the tool table; turning
  it off while in diameter mode switches to "Nothing".
  - **Use tool diameter for probing** (`tool_probe_diameter`): see the Probe screen.

## Setup screen

Redesigned 2026-11-23 (owner: "looks very similar to the stock UI"; colours must match the rest of
gDeck). A category rail on the left (Machine, Spindle, Tools, Probe, Jogging, I/O, Network,
Preferences, Parameters, Backup, Updates, Debug), one scrolling page each. Sections with a small grey header and hairline rows
(name + hint left, control right); green switches instead of checkboxes; segmented buttons or a list
of choices instead of radio buttons; values in the Machine screen's grey buttons, trailing zeros
trimmed. Machine = one axis table (X/Y/Z columns) for motion, travel and homing, with a min / s
switch; stepper-only rows (microstepping, currents, stall thresholds) hidden on external-driver
machines, as RTS-X. "Sent to controller" badges mark controller-held sections; a warning banner only
when disconnected. Backup = RTS-X's machine presets. Rendered and driven by
`ui/tests/render_settings.py`.

Besides the machine's settings:

| Tab | Added |
| --- | --- |
| General > Preferences | Show "Program complete" when a job ends; "Deeper final pass" button on the Run screen; "Restore rapid moves" box on the Files screen; Empty the trash after N days; G-code added to every job (start, before / after each tool change, end) |
| Machine | Homing (gDeck): "Re-homing: X and Y travel home together" (on by default) |
| Spindle | Spindle load (gDeck): pause the job on high load (off), load limit (90 %), raise the bit when it pauses (on) |
| Tool | Manual Tool Changes: track diameter, use it for probing, what a change asks for, diameter list |
| I/O | Outputs on at start-up (4 checkboxes) |
| Network | name, addresses, the upload page address; job-files share for the Mac (on/off, address); Wi-Fi scan / connect / forget (`sudo nmcli`, as RTS-X) |
| Joystick | gamepad detect, live test, use for jogging, stick axes (tap, push the stick) with reverse, dead zone, buttons (tap, press): slower, faster, only X / Y / Z while held |

**Parameters** (2026-12-02, owner: "hard-coded numbers should all be modifiable"): the numbers that
were constants in the routines and screens, one row each, grouped (Probing, Hole center, Homing,
Tool setter and tool change, Spindle, Load pause, G-code, Screens and files). Registry:
`comm/params.py` (key, default = the old value, unit, range, hint); only changed values are stored
(settings key `params`). Routines read them with `Routine.param(key)`; code without the store (G-code
layer, web API) reads the process-wide copy `ui/app.py` keeps current (`params.configure`). Left out on
purpose: unit conversions, USB / poll timings and buffer sizes, protocol numbers, flash addresses,
colours and drawing sizes, and the A-axis homing values (rotary is out of this version). To add one:
a `_p(...)` line in `comm/params.py` and `PARAMS.value(key, settings)` where the constant was.

Controller-held settings are sent as they change (`Machine.set_setting(key, value, axis)`) and read
back from the controller; gDeck-side settings stay in `~/.config/gdeck/settings.json`.
Setup → Tools → Tool setter → **Set up…** opens the tool setter setup (`ui/tools/setter_setup.py`
logic, `setter_screen.py` layout). Homed and idle only. Steps: jog
roughly over the setter → jog Z to a height the longest tool clears (saved as the start height) →
lower until the bit is just above the setter and center it (saved X/Y) → saved. Only the last
step saves; Cancel, or leaving by a nav tab, stops the jog and keeps the old position. Ours adds
Back, waits for a jog to stop before taking a position, and refuses a start height below the
"just above the setter" height. The wizard itself never moves the machine.
RapidChange and the A axis are hidden (see above).

## Web page (`ui/web/server.py`, `api.py`, `page.py`)

Web interface v2 (2026-11-25, owner's picks in `docs/web-ui.md`): live status with a top-view
toolpath, Hold / Abort (no Resume), "needs you" alerts with sound, a file manager over the job
files, and a JSON / Server-Sent Events API for Home Assistant. Nothing starts motion from the web;
anyone on the network can use it; alerts are a banner + beep in an open tab (no HTTPS). The
paragraph below is about the address and the port.

`http://<pi address>/` (port 80; Setup > Network shows it). The UI runs as `rtcnc`, which can't
listen below 1024, and ufw only lets in 22/8000/8080, so the server listens on 8000 and at start-up
makes sure `iptables -t nat PREROUTING --dport 80 -j REDIRECT --to-ports 8000` is there (`sudo -n`;
ufw needs no change). The factory image already has that rule: `/etc/iptables/rules.v4`, loaded at
boot by netfilter-persistent, for RTS-X's own web UI on 8000. So normally our check just finds it;
we only add it (not saved) if someone removed it. If that fails the page is
on `:8000` and Setup > Network says so. Drop or choose G-code files; "Load it on
the Run screen when it arrives" (remembered by the browser) loads the last uploaded file if no
program is running, otherwise it is only saved.

## Job-files share for the Mac (`ui/web/dav.py`, 2026-11-19)

Setup > Network > **Share the job files as a network drive** (off by default; on/off takes effect at
once). Shows `http://<pi address>/cnc/`. On the Mac: Finder > Go > Connect to Server (⌘K), type
it, Connect; the volume is called "cnc". No user name or password: anyone on the network can add,
rename and delete job files while it's on (same trust as the upload page). While it's on, the
Files screen (Job files) shows a one-line banner at the top with the address (2026-11-27).

**Why WebDAV, not SMB.** SMB would be the usual choice for Finder, but the factory image has no
Samba (dpkg list: no samba, smbd or ksmbd-tools; only the cifs *client* and avahi), and nothing on
the Pi runs apt. Samba would need ~25 bookworm arm64 .debs (~30 MB) shipped with gDeck and
installed with `sudo dpkg -i` at first use, a root daemon, and a new ufw rule for 445: a lasting OS
change outside `/home/rtcnc/rtcnc`, with stock RTS-X never asking for it. Finder mounts WebDAV
natively, so the share is stdlib Python on the upload page's own server: nothing installed, no
firewall change (it rides on 8000 / the existing 80 redirect), nothing running when our UI isn't.

How it behaves:
- Only `~/gcode` is shared. URL segments with `..`, NUL or separators are refused, and the resolved
  path (symlinks too) must stay inside the folder.
- Finder's dot files (`._name` AppleDouble, `.DS_Store`) go to `~/.local/share/gdeck/share-meta`
  at the same relative path, never into `~/gcode` (RTS-X would list `._part.nc` as a job).
- Uploads (Finder sends chunked PUTs) are written to a hidden `.<name>.gdeck-part` and renamed into
  place when complete; while that runs, or while Finder holds a LOCK on the file, the Files screen
  shows it as copying.
- Deleting or overwriting from the Mac moves the old file to the gDeck trash (restorable on the Pi).
- 200 MB of the SD card is kept free; bigger uploads get "507 Insufficient Storage".
- Methods: OPTIONS PROPFIND PROPPATCH GET (ranges) HEAD PUT DELETE MKCOL MOVE COPY LOCK UNLOCK.
  Locks are advisory. PROPPATCH (Finder's own metadata) is answered OK and not stored.
- Tested: `ui/tests/test_screens.py` (ShareTests, FolderWatchTests) through the real server, and
  once by hand with macOS's own WebDAV client (`mount_webdav`, what Finder uses) against a local
  server on a Mac: copy of a 6.6 MB file byte-identical, folder create, rename, delete to trash,
  `._` files kept out of the job folder. Not tested on the Pi or across a real network.

## Gamepad (`ui/gamepad.py`)

Layout: left stick X/Y, right stick Z (A with a rotary axis), L1/R1 slower/faster, X/Y/Z lock
buttons. Speed ∝ deflection up to the joystick top speed. Same rules as the touchscreen jog (nothing
moves during a job or routine); letting go or unplugging the pad stops.

## Unverified (needs the machine)

Written before the first runs on the machine, so some of these may be settled since. To confirm there:

- **Homing, probing, the tool setter and tool changes move the machine on their own. Air-cut test
  each with the spindle unplugged, hand on the E-stop.** Which IDENT hardware type the Redline
  reports decides whether homing uses home switches or the "homed" flag (`comm/controllers/rts/homing.py`).
- That the controller resumes a program when we leave system mode after an M6, and that CURRENT_LINE
  reports the N numbers we now put on streamed lines.
- That jogging / MDI are accepted in `SPINDLE_ERROR` and in `STARVED` after a job.
- That `0x30` outputs stay as set (and that E-stop really leaves them alone).
- Machine screen items from before: `0xBC` / `0xB2` / `0xBB` / `0xC2` decoding, jog speeds in G20,
  `0x80` settings replies, IDENT form, whether `0x82` changes survive a power cycle.
- The port 80 redirect: that `sudo -n iptables` works on the factory image and ufw lets the
  redirected traffic in.
- The job-files share from the owner's Mac to the Pi over the real network: Finder > Connect to
  Server with `http://<pi>/cnc/`, drag a job in, see it appear in Files, copy a big file (watch
  "copying" turn loadable), rename and delete from Finder (lands in the Pi's trash). Also that
  RTS-X's own file list (stock) shows nothing odd afterwards (no `._` files in `~/gcode`), and how
  fast Finder is on Wi-Fi.
- Touch gestures in the preview (rendered offscreen only; the Redline's G2Touch panel reports
  multi-touch, untested with GTK here). Gamepad: tested with synthetic events only.

## Run and test

```bash
python3 ui/tests/test_machine.py
```

```bash
python3 ui/tests/test_screens.py
```

```bash
python3 ui/tests/test_settings.py
```

```bash
/opt/homebrew/bin/python3.14 ui/tests/render_machine.py <out_dir>
```

```bash
/opt/homebrew/bin/python3.14 ui/tests/render_screens.py <out_dir>
```

```bash
/opt/homebrew/bin/python3.14 ui/tests/render_settings.py <out_dir>
```

```bash
/opt/homebrew/bin/python3.14 ui/tests/render_tooling.py <out_dir>
```

Desktop run: `GDECK_JOB_DIR=/tmp/jobs python3.14 -m ui.app --fake --settings-dir /tmp/x` (add
`--no-web` to skip the upload page; `GDECK_PRESETS_DIR=work/1.6.3/unpacked/RTS1/_internal/defaults`
for the Onefinity presets; `GDECK_HOST=redline-pi` for the Redline Pi's touch handling;
`--scale 0.4` shrinks it into a window that fits a laptop screen, `ui/desktop_scale.py`).
