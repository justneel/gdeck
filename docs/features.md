<!--
Forum-post draft. Keep it current: every session that adds, removes or tests a feature updates
this file. Status marks:
  ✅ tested on the owner's machine   🔶 used on the machine, not fully checked   ⬜ not run on a machine yet
Only the owner running it on the machine earns ✅. Emulator, fake controller and renders are ⬜.
-->

# gDeck: an alternative touchscreen app for the Onefinity Redline controller

gDeck is a new touchscreen app for the Redline HMI (the Raspberry Pi screen). It talks to the same
RealTime controller box over USB. It does **not** change the controller firmware or the stock
RTS-X app.

- **Installs next to stock RTS-X.** One update file (made from the official RTS-X update file)
  installs gDeck through the normal Settings → Software update → Update from file menu. Stock RTS-X
  stays byte-for-byte stock, including its own future updates.
- **Startup selector.** At boot you choose Stock RTS-X or gDeck. The last choice is preselected and
  starts by itself after a few seconds. You can switch back to stock at any time. Setup →
  Preferences can skip it and start gDeck straight away; Exit then offers it once at the next start.
- **Built for RTS-X 1.6.3** on the Redline HMI's factory Pi image.

> **Safety:** gDeck drives homing, probing, the tool setter and tool changes itself. Air-cut test
> everything with the spindle unplugged and a hand on the E-stop before cutting anything real.

Status marks: ✅ tested on my machine · 🔶 used on my machine, not fully checked · ⬜ not run on a machine yet

## Added in gDeck (not in stock)

### Running jobs

| Feature | Status |
| --- | --- |
| 3D preview with touch: drag to orbit, pinch to zoom, two fingers to pan, double-tap to fit | ✅ pinch · ⬜ rest |
| Preview colours moves by speed (main feed, medium, slow plunges, rapids); the part already cut turns grey; deeper cuts drawn darker; close passes drawn thinner so they stay apart; G18/G19 arcs drawn as arcs; machine travel box shown (the "Work Z0: … above the lowest the bit can reach" note was removed, owner 2026-12-14) | ⬜ |
| While a job runs, the preview redraws at most once a second and draws only the newly cut part (not the whole job each time), so it can't hold back the G-code stream (a full redraw on every status update made the controller run out of lines and pause; seen on the machine 2026-12-03) | ⬜ |
| The controller is polled and the G-code streamed on gDeck's own thread (`ui/mainlock.py`), so a busy screen can't make the machine pause mid-job or stop it being polled (a screen that never goes idle hands the lock to the poll thread after every GTK event, 2026-12-17); screen code and event handlers still run one at a time with the controller code (one lock). On the machine 2026-12-17: polling keeps going with the stock-rotation checkbox shown (it hung before the fix); a job with a busy screen not checked | 🔶 |
| **Go to start** (Run screen, bottom right of the 3D view, before the job starts; gone once it runs): G0 to where the file's first cutting move starts (work coordinates, tool offset included). Z first when that lifts the bit, last when it lowers it; the button becomes Stop while it moves; same checks as Start (homed, idle, job inside the travel); refused when the file doesn't set X, Y and Z before its first cut. Asks first when Setup → Preferences asks before go-to-zero moves. Fake controller only | ⬜ |
| **Go to start back along the jog path** (between files, or after probing before the first job): after a job ends, a probe finishes or X/Y is zeroed with Zero, gDeck records how you then move the bit (jogs, joystick, gamepad, MDI; not its own tool-change, tool-setter or Go to start moves). Go to start then reads "Go to start via jog path": it goes up to the top of Z if the bit isn't where you last jogged it (as a tool change left it there), back through your jog path's corners newest first, then to the job's start; Z first where that lifts the bit, last where it lowers it; heights allow for the new tool's length, so a longer bit clears a clamp at the same height. Dropped by homing, a job start, or once followed to the end (a Stop part way keeps it). Setup → Preferences → "Go to start: back along the jog path" (on by default). Fake controller only | ⬜ |
| Travel check: from the moment a file loads, the Run screen says which axis would leave the machine's travel from the current work zero and tool offset (and by how much), and Start refuses the job | ⬜ |
| **Bed holes and screws** (hole file `~/.config/gdeck/holes.json`, loaded in Setup → Preferences → Bed holes from the job folder or a USB stick; format and example in `docs/bed-holes.md`, `examples/bed-holes/`): the bed's threaded holes, in machine coordinates (grids with gaps, or single holes; hole size, screw head diameter and height), drawn in the Run screen's 3D view (Hide / Show holes) wherever the work zero is. Tap a hole: **Screw in** / Remove screw / Remove all screws. Marked screws are drawn as their heads, and the loaded job is checked against them: any move (cuts and rapids) whose bit comes within the head radius + bit radius + "Clearance from the screw head" (Setup → Parameters → Bed holes, 2 mm) beside a head, or that clearance above it, is listed in red with its line and the screw turns red; Start asks first (a warning, not a refusal). The bit size is per tool (the T of the last M6, from the tool list); a bit of unknown size is checked without its width and the warning says so. Heads sit on the workpiece: Z0 on the stock top (default) or on the bed with a stock thickness. Moves from a start the program hasn't set (its first move) aren't checked. **Drill / bore…** on a hole: makes `drill-X…-Y….ngc` / `bore-…` in the job folder from the current work zero (Z0 = top of the material, stock rotation accounted for) and loads it: pecks when the bit is the hole's size, a helix and a full circle at the depth when the hole is bigger; one card with an mm / in switch (remembered): bit, hole diameter, depth, feeds, rpm, pecks, pitch and safe height all shown and typed in that unit; the feeds and the rest are kept in Setup → Parameters → Bed holes for the next hole | ⬜ |
| "Delete file after it runs" (only after a normal finish; goes to the trash) | ⬜ |
| Setting to turn off the "Program complete" popup | ⬜ |
| Starting a job with the bit below Z zero asks first (warning in the Start job question, even if the question is turned off) | ⬜ |
| Hold while the spindle is spinning up cancels the job (the controller ignores a hold there and would run the buffered moves) | ⬜ |
| Abort sends cycle stop + abort like RTS-X, so it works while the spindle is spinning up (a bare abort did nothing there, 2026-12-01) | ⬜ |
| G-code after an abort (Setup > Preferences > "After an abort"; default `M9`, dust collector off): runs once the machine is idle, since an abort skips the program's own M9 / end G-code. Edit or clear it like the other job G-code | ⬜ |
| Setting (Setup → Preferences → "Before starting a job", on by default) to start a job without the "Start job?" question; a job with warnings (e.g. tool changes without a tool setter) still asks | ⬜ |
| Debug switches for air cuts: run a job without M3/M4 (spindle) and/or M8/M9 (coolant/outputs); log controller traffic | ⬜ |
| G-code added to every job: at the start, before and after every tool change (e.g. dust boot up / down), at the end; modes it changes are put back. Typed with the MDI keys (Enter per line) or loaded from a file, once or always re-read | ⬜ |
| Spindle load (%) next to the spindle speed while a job runs | ⬜ |
| Spindle load history in the 3D preview (Load button): the cuts already run take the colour of the highest load on their line, green (10 % or less) through yellow to red (90 % or more), with a scale; grey where there was no reading; the data is kept in memory after the run until another file is loaded or the next run starts | ⬜ |
| Pause the job when the spindle load stays above a limit (off by default); optionally raise the bit and stop the spindle while paused, then Resume spins up and goes back into the cut | ⬜ |
| The job's run time stays on the Run screen after it finishes ("finished in …") | ⬜ |
| **Deeper final pass** (Run screen button): when a cutout didn't quite go through, makes a new file `<name>-deeper.ngc` that repeats only the lowest pass, the amount you type deeper (you pick millimetres or inches each time), with the program's own tool, spindle, feeds, lead-in / lead-out, coolant and retracts; loads it so you can check it in the preview. Reads Fusion-style passes (ramped lead-in, one pass per stepdown); refuses incremental (G91) programs, passes it can't lower safely, and passes that aren't flat (3D / parallel / spiral toolpaths: less than half the pass's XY travel at its lowest Z); warns if the pass has tabs (they get cut deeper too). Can be turned off (Setup → Preferences → "Deeper final pass" button, on by default). Checked on a Fusion 360 cutout file against the fake controller only | ⬜ |
| **Restore rapid moves** (Files → "Restore rapid moves" box when loading; starts at the last choice): for Fusion 360 for Personal Use files, whose rapids are written as slow G1 moves. Moves that can't be cutting become G0 again: straight-up moves always; drops and retract-height links (up, across, down) only at least 1 mm (Setup → Parameters) above the program's highest cut and plunge start. Never arcs, combined XY+Z moves, moves at an unknown Z, G91, homing, probing or canned cycles; programs with variables are loaded as written. Line for line, so line numbers still match. The Run screen shows the changed version (rapids drawn as rapids in the 3D view, "Rapids restored: N moves … faster" in the file card) and runs it; the file isn't changed. Separate from the G-code translation layer. Can be turned off (Setup → Preferences, on by default). Checked on the owner's Fusion file turned into a Personal Use one (G0 → G1): 356 of 535 rapids back, none that Fusion wrote as feed; fake controller only | ⬜ |

### Probing

| Feature | Status |
| --- | --- |
| Probe X/Y/Z from any of the four corners | ⬜ |
| After a probe, the Probe screen shows how far each probed axis's position moved (Z only: just Z) | ⬜ |
| Every probe run ends with Z raised to 10 mm (Setup → Parameters) above the touched surface: Z zero on a workpiece, the top of the probe block on a block (before 2026-12-14 a block thicker than 10 mm got no lift); never lowered, not past the top limit. An X, Y and Z run then moves at that height over the corner of the faces it touched: X0 Y0 on a workpiece, the block's tip on a block (e.g. X54 Y50 for a 54 × 50 block from front left; 2026-12-20, after X0 Y0 on a block didn't work on the machine; also in the route animation) | ⬜ |
| X only / Y only with Z not set (Z work offset 0): ends with Z lifted 10 mm from where the bit is, not to the top | ⬜ |
| Probe directly on a conductive workpiece (no probe block) | ⬜ |
| Probe one axis only (X only / Y only): bit placed beside the edge (or the block), no Z touch, only that axis is set | ⬜ |
| X, Y and Z / X only / Y only picked from a drop-down right under the button | ⬜ |
| Probe (was Start probing) shows a 3D animation of the route: tool diameter, the touch-down ring, where each touch happens (block or workpiece); its Probe button starts probing. Its title names the method ("Probe with the block" / "Probe directly on the workpiece" / "Probe the hole center"); on the block the workpiece is wood with grain, the block overhangs the corner by its lip (the hidden corner dashed) and shows the circle engraved where the bit touches down; probing directly on the workpiece draws it as metal. The Probe screen's top views (corner picker, stock-rotation edge) use the same style: wood grain or brushed metal, the block overhanging the edge it hooks over (that edge dashed under it) and its engraved circle under the bit | ⬜ |
| Hole center (in the X, Y and Z drop-down; the drop-down button picks what it shows on the first tap and opens the list on the next): touches the walls of a hole, sets X0 Y0 at its center and reports the diameter | ⬜ |
| **Stock rotation** (Probe → Stock rotation → Measure stock rotation): pick the back / front edge (Y touches) or left / right edge (X touches), probe block or workpiece, Touch 1, jog along the edge, Touch 2. After an X, Y and Z / X only / Y only probe from a corner, that probe's touch is position 1 on the two edges at the corner: Measure starts on one of them at Touch 2, with 1 drawn at the probed corner, and only those two edges can be picked (same source and tool only); Position 1 / 2 buttons pick which one Touch probes, so 1 can be probed again. Each Touch first shows the route animation, like Probe. With Z set and the bit above the top of what it touches (the workpiece, or the block's top), a Touch first goes straight down to the X, Y and Z run's touch depth (Setup → Parameters), as X, Y and Z does: no Z probing, the bit is assumed to be beside the edge. Shown as "Z down" in the animation. Always asks to confirm the angle; above 2° (Setup → Parameters) the dialog is a warning ("Use x° anyway"). Jobs on the Run screen are then turned by it about X0 Y0 (G-code rewritten on the Pi, preview and travel check included; "Stock rotation accounted for: x°" with Clear + confirmation; a chip in the top bar). Any new X or Y zero clears it (Zero, X/Y probing, homing's work-zero clear, an offset changed from MDI), a new Z keeps it. Kept over a restart with the work offset: the offset is only compared once X and Y are homed, and the "cleared" notice waits while auto-home is counting down or about to. Probing, the DRO and joystick jog ignore it; step jog on the Machine screen has "Account for stock rotation" (off by default). Setup → General → Probe can turn it off (on by default). On the machine 2026-12-17: measured (0.349°) and step-jogged with "Account for stock rotation" ticked; jobs turned by it not run yet | 🔶 |
| Probe back-off (Z, X, Y, hole center) is never more than the bit travelled before it touched (a 2 mm back-off after 1 mm of travel is 1 mm), and never less than Setup → Parameters → Probing → "Smallest back-off" (0.2 mm). Fake controller only | ⬜ |
| Setup → Parameters → Probing → "Back-off speed" (the back-off before the slow touch in Z, X, Y and hole center) and "Speed of the moves after the touch" (in a hole the moves back to the start and to the center; the back-off after X / Y is set): each a feed move, 0 (default) = the controller's rapid, as before. Never changes the controller's rapid rate. The lifts and the final raise stay rapid. Fake controller only | ⬜ |
| Probing never guesses the tool diameter: every probe that touches a side (X, Y, XYZ, hole) asks for it at Start when the loaded tool has none; **Z only never asks** (straight down; the controller gets RTS-X's 6.35 mm, 2026-12-14); the loaded tool's diameter (or an unknown tool's entered one) is also sent to the controller at every connect, because it forgets it at power-off and answers "invalid diameter". Fake controller only | ⬜ |
| Spin the bit in reverse during X/Y probe moves only (VFD spindles), off the instant it touches (hidden for now, `ui/features.py` PROBE_SPIN) | ⬜ |
| Use the loaded tool's diameter for probing; asks for it if missing | ⬜ |

### Tools and tool changes

| Feature | Status |
| --- | --- |
| Tool tracking switches (number, name, diameter, any mix or none): tool entry asks only for what's tracked; without numbers every M6 asks which tool from your list went in | 🔶 |
| Tool change asks once ("machine will move") and not at all when the gantry is already at the change position; there it first shows only the animation card, and 5 s later (Setup → Parameters) asks which tool went in (one vertical list, in the Tools screen's order; a looping 3D animation of the old bit dropping out and the new one rising in sits at the top of the card), then measures it | ⬜ |
| Tool names (shown everywhere instead of "T3") and diameters in the tool list | 🔶 |
| Unknown tool: picking "Unknown tool" at a change (or Tools → Set current tool) shows "Unknown tool" in the top bar, not "no tool"; when diameters are tracked it first offers a diameter picker (skippable) and then shows e.g. "Unknown 1/4\" tool", which X/Y probing can use. A failed change also leaves "Unknown tool". Fake controller only | ⬜ |
| Top bar shows the loaded tool with every tracked field, like the Tools list and tool-change card: "T3  ·  downcut  ·  ⌀6.35 mm" (or "no diameter"), in the unit the diameter was entered in. Fake controller only | ⬜ |
| Text entry (tool names etc.) has a cursor: ◀ ▶ buttons and a tap in the text move it, keys insert there and ⌫ deletes before it. Logic unit-tested; the on-screen tap mapping not yet seen on a screen | ⬜ |
| Diameters from a picker of standard sizes (mm or inch fractions) or typed in; each tool shows its size in the unit it was entered in | 🔶 |
| Without tool numbers: reorder the tool list Android-style (long-press or drag ≡: the row lifts, the gap follows the finger, edge scroll) | ✅ |
| Cutting time per tool (job running, spindle on), shown in the tool list with Reset time for a new or sharpened bit | ⬜ |

### Files and network

| Feature | Status |
| --- | --- |
| Network drive for job files: Finder → Connect to Server `http://<pi>/cnc/` (WebDAV, nothing to install on the Pi; off by default; the Files screen shows the address while it is on; mounts and lists from a Mac on the real Pi, 2026-12-01; copying files not yet tried; free space isn't shown in Finder because macOS hangs 90 s on that property; typing `http://guest:guest@<pi>/cnc/` skips Finder's "Connect As" dialog, the server ignores the login) | 🔶 |
| Web page `http://<pi>/`: live job status (progress, time left, feed, spindle speed and load, positions) with a top-view toolpath that greys out as it cuts | ⬜ |
| Web page: Hold and Abort a running job (nothing on the page starts motion; not an E-stop) | ⬜ |
| Web page: "needs you" banner and beep for a tool change (again after a minute), M0 pause, error, E-stop, job finished | ⬜ |
| Web page: job files with folders, rename, move, multi-select, delete to the trash and restore, folder uploads, download, file details, load on the touchscreen | ⬜ |
| A new version of the loaded file (uploaded through the web page or the network share, or replaced any other way) while no job runs: a popup asks "Load the new version?" (once the copy has finished; declining isn't asked again for that version; never during a job) | ⬜ |
| Home Assistant / script API: `/api/status` (incl. outputs and inputs), `/api/events` (Server-Sent Events), outputs switchable while no job runs | ⬜ |
| Trash with restore; empties itself after N days | ⬜ |

### Machine, jogging and setup

| Feature | Status |
| --- | --- |
| Own settings, separate from stock (2026-12-03): the first start copies stock RTS-X's settings (and tool offset, spindle reference, Onefinity presets) once; after that a change in either app stays in that app. Until the machine settings are confirmed (that copy, or Setup → Machine → "Settings are right") motion stays off | ⬜ |
| Home all: option to keep the previous work zero | ⬜ |
| Re-homing: X and Y travel home together, then each homes as usual (Setup → Machine; only when the machine is still homed) | ⬜ |
| Exit → one card, Cancel / Shut down (green, right; no Reboot, no second question, owner 2026-12-03) | ⬜ |
| Setup → Preferences → Power → "Show the launcher at power-on" (on by default; only when installed with the launcher): off = gDeck starts at power-on without the selector. The selector still shows if gDeck isn't installed or the last start failed | ⬜ |
| Exit → "Show the launcher at the next start" (only while the launcher is turned off; off by default, not remembered): Shut down asks the selector to show once at the next power-on | ⬜ |
| Exit → "Park near home first" (remembered, only once homed): before Shut down, moves to 5 mm from each X/Y/Z home end (a failed park shuts down anyway, without the quick homing next time); the next homing after power-on starts with its slow pass there, and homes at full speed if an axis isn't found within 15 mm | ⬜ |
| Home by itself after a parked shutdown (Setup → Preferences → Power, off by default): at power-on, once the VFD answers, a 7 s countdown with Cancel / Home now, then Home all at the slow speed only; stock: only the 15 mm slow pass per axis; grblHAL: `$H` with the seek speed slowed to the slow speed, stopped after a time limit (30 s with the defaults). An axis not where it was parked stops the homing instead of a fast seek | ⬜ |
| Turn off when not used (Setup → Preferences → Power, on by default, 30 min adjustable): after that long with no taps, gamepad or uploads and the machine still (never during a job, routine or with the spindle on), a 30 s countdown shows; unless Cancel is tapped the touchscreen shuts down (never parks) | ⬜ |
| Jogging and homing still work when the spindle isn't answering (a job start warns) | ⬜ |
| Outputs that switch on at start-up | 🔶 (VFD power on output 3) |
| Gamepad: choose the stick axes and reverse them, dead zone, and which buttons do slower / faster / X only / Y only / Z only | ⬜ |
| Long-press any button for help | 🔶 |
| Setup redesigned: category list, one page each, axis table; stepper-only rows hidden on external-driver machines | 🔶 |
| Setup → Debug: live controller state, copy logs to USB, restart | ⬜ |
| Setup → Parameters: a table of ~46 numbers that were fixed in the code (probe back-offs and search distances, homing overtravel / back-off / slow-pass distance, X+Y-together clearance, tool setter back-off, load-pause retract height and feed, G73 / G83 peck clearance, spindle and move time limits, power-off countdown, ...). Defaults are the old values; each shows its default, changed ones are orange; range and "back-off less than search" checks; reset per group or all. Lengths in the machine's units | ⬜ |

### G-code

| Feature | Status |
| --- | --- |
| G10 L2 / G10 L20 to set work offsets from G-code | ⬜ |
| Drill cycles G81, G82, G83 (peck), G73 (chip break), G85, G89 with G98 / G99 and G80, drawn in the preview | ⬜ |
| G52 local offset (repeat a part at several places in one file) | ⬜ |
| G68 / G69 coordinate rotation (XY plane, R in degrees about X Y); combines with a measured stock rotation; G10 / G92 refused while rotated; not in MDI | ⬜ |
| M0 pause with its message on a full-screen card (`M0 (MSG, Flip the board)` or a comment line just above) | ⬜ |
| Comments with brackets inside them, like Fusion's `(ROUGHING (3))` | ⬜ |
| Variables and maths on stock firmware: LinuxCNC-style `#1`, `#<depth>`, `[expressions]`, functions (`SIN`, `SQRT`, `ROUND`, ...), in files, job G-code and MDI. Worked out before the job when possible; a line that reads the machine's current position (`#<_z>`, `#5420`-`#5423`, `#<_abs_x>`) or the active work offset waits for the moves before it, reads the controller, then runs (the job pauses briefly there). Values don't carry over between programs. No O-codes (subroutines, loops, if) yet | ⬜ |

## Controller firmware (grblHAL, in progress)

| Feature | Status |
| --- | --- |
| Setting to choose the controller firmware: stock or RTS-CE (Setup → Preferences → Controller); takes effect at the next connect | ⬜ |
| **RealTime's RTS-CE** (their open-source grblHAL, 1.0.0): everything gDeck does on grblHAL, with the tool setter as its own probe input (`G38 … P1`), outputs OUT0–OUT3, `#` variables and expressions worked out by gDeck as on stock (RTS-CE has none; lines reading the machine wait for the moves before them), and a check that the controller really runs RTS-CE. No servo alarms on RealTime's 1.0.0 (it doesn't read them); M7, M67, M68 refused. Written from RTS-CE's source, fake controller only | ⬜ |
| **RTS-CE-gDeck**, the owner's RTS-CE build (`justneel/rts-ce`, 1.0.0-gdeck2, RealTime's 1.0.0 plus three changes): RTS-2 servo driver alarms raise alarm 17 naming the driver (gDeck's motor error dialog with per-motor reset, as on stock); grblHAL's own `#` variables, expressions and O-code `if`/`else` (gDeck sees `EXPR` in `$I` and sends them as written; grblHAL runs loops and subroutines only from a file on the controller, not from a USB stream); a fix for RTS-CE's USB serial, which garbled about 2% of the controller's lines; and (gdeck4, built, not flashed yet) a fix for the I/O expander dropping out until a power cycle, which turned the VFD off (I2C at 100 kHz like stock, bus reset on any error, expander set up again if it loses its registers). Flashed on the owner's RTS-2 and gDeck connects (2026-12-14); after the fix 870 report lines and 1000 G-code lines went through clean. Alarms, variables and motion not run yet | 🔶 |
| grblHAL controllers: an alarm raised before gDeck connected is recognized (the alarm code is in grblHAL's status, `$10`) or, without a code, reset and unlocked once, instead of leaving gDeck on "controller error"; outputs show as on only once the controller accepts the M64, and ones refused during an alarm are sent again when it ends. On the owner's RTS-2 (2026-12-14): E-stop held while gDeck started → E-stop shown, release → Idle with settings pushed; VFD power output on at connect | ✅ |
| Tap feedback on every button: an Android-style ripple grows from where the finger touched, stays while it's held, then fades (`ui/ripple.py`, one hook for all buttons). On the Pi with a synthetic press (2026-12-14); not tried with a finger yet | ⬜ |
| grblHAL: homing a single axis (`$HZ`, …) marks only that axis homed, from the controller's per-axis homed report. RTS-CE-gDeck on the RTS-2 (2026-12-14): Z, X, Y one at a time, then Home all from the screen, owner watching | ✅ |
| Motor error dialog: "Reset all" next to Dismiss (one soft reset on grblHAL, a reset per motor on stock), besides the per-motor Reset buttons, and a "Reset sent at …" note after a tap. RTS-CE-gDeck on the RTS-2 (2026-12-14), with a driver fault faked by inverting X's input (`$745`) and with a real stall (X driven into wood): dialog names X (or, if the driver's alarm already cleared and the message was missed, offers Reset all for every motor), owner's Reset all + Home all back to Ready; stock not tried | ✅ |
| RTS-CE: Setup → Spindle's type and Maximum RPM are sent to the controller (`$395`, `$30`) on every connect and when changed; a new spindle type restarts the controller once (RTS-CE switches spindles only at start-up). Set the owner's controller to the Redline VFD at 24000 RPM (2026-12-14); spindle not run yet | 🔶 |
| Starting stock RTS-X with grblHAL on the controller puts RealTime's bootloader and firmware back first (over USB, no button; needs the stock flash backup on the Pi). The restore itself (`launcher/stock_firmware.py`) ran on the owner's RTS-2 from RTS-CE-gDeck (2026-12-14, started by hand after `$DFU`, not from the selector): stock 1.6.3 back, gDeck connected as stock | 🔶 |
| Remote control over SSH for test sessions (`ui/remote.py`, off unless `~/.config/gdeck/remote_control` exists): status, controller console (`$` lines), MDI, homing, jogging, pressing on-screen buttons, screenshots, traffic and event log; everything goes through gDeck's normal checks. `tools/pi.sh` deploys and drives it from a Mac. Used on the Pi 2026-12-14 (deploy, console, status, firmware install); homing, jogging and button presses not used yet | 🔶 |
| Installing grblHAL on the controller without the button: a tiny image flashed through RealTime's bootloader jumps to the chip's USB bootloader, grblHAL is written there (asked for with a flag file; needs the stock backup on the Pi). **Doesn't work on the owner's RTS-2** (2026-12-14): the jump image runs but the chip's USB bootloader never shows up on the Pi; the first install needs SW1 held at power-up. Updating a controller that already runs RTS-CE works without the button (`$DFU`, then gDeck's DFU client on the Pi) | 🔶 |

## Same as stock (rebuilt in gDeck)

| Feature | Status |
| --- | --- |
| Startup selector, gDeck starts and connects to the controller | ✅ |
| Touch input rotated for the portrait screen | 🔶 |
| Touch stays rotated (and pinch keeps working) if the touch panel reconnects while gDeck runs; stock RTS-X only re-rotates on E-stop | ⬜ |
| Switching from gDeck back to stock RTS-X without "No controller detected" | 🔶 |
| Step jogging (clamped to travel like stock, quick taps merged) | 🔶 |
| Home all (switch homing, same moves as stock's) | ✅ (first try crashed Z; fixed, homed fine on 4 days since) |
| Motor error dialog with per-axis reset | 🔶 |
| Motor error dialog waits until the alarm mask has stopped changing (1.5 s, 3.5 s just after a Reset, 8 s at most) before it opens or changes: after a Reset the drivers pulse their alarm lines for about a second, and each pulse used to open another dialog with its own Reset (owner's wood-crash test on stock, 2026-12-14) | ⬜ |
| Stock: driver alarms also checked by asking the controller for the motor error mask twice a second (owner, 2026-12-14: a loose Y plug lit the driver's red light, the controller never went to its motor-error state and sent nothing, so no dialog). Tried 2026-12-14: unplugging a Y motor plug raised the dialog naming Y2 and it cleared when plugged back (the controller stayed IDLE and kept its home flags). A running job is feed-held when a driver alarm appears, and Resume is refused while it lasts (fake controller only); the dialog's "cleared" text only says to home again if the controller forgot its home position | 🔶 |
| Zero / Go to zero / Park per axis, work offsets G54–G59 | ⬜ |
| Run: start, hold/resume, abort; feed and spindle overrides | 🔶 job run spindle off, hold/resume ×2 (2026-11-27) · ⬜ abort, overrides, spindle on |
| Every job start (Start, start from a line, final pass) sets the feed and spindle overrides back to 100 % | ⬜ |
| Manual tool change (M6) with the tool setter; measure tool, spindle reference | 🔶 a tool change completed (2026-11-24) · ⬜ the rest |
| Tool setter setup (Setup → Tools → Set up…): jog over the setter, set the start height, lower and center; saves X, Y and start Z like stock's wizard, plus Back, waits for jogs to stop, refuses a start height below the setter | ⬜ |
| Probe block X/Y/Z and Z only | ⬜ |
| 12 macros (gDeck keeps its own; stock's aren't imported); typed with the MDI keys (Enter per line) or loaded from a file, once or always re-read | ⬜ |
| MDI: type one G-code line and run it (G-code keypad or full keyboard, Stop, last 20 lines to resend); idle and homed only | 🔶 |
| Gamepad jogging, stock's button layout by default | ⬜ |
| Spindle on/off, outputs 0–3 with labels | ⬜ |
| Every RTS-X 1.6.3 setting, machine presets, Wi-Fi scan / connect / forget | ⬜ |
| E-stop handling like stock | ⬜ |
| E-stop pressed: the state pill (top left) reads "E-stop" and blinks red | ⬜ |
| Not homed (and nothing else wrong): the state pill reads "Not homed"; tapping it on any screen asks to Home all | ⬜ |

## Not supported (use stock RTS-X for these)

- **RapidChange / Easy ATC.** Jobs with tool changes are refused when the tool change mode is set
  to RapidChange.
- **Rotary (A) axis.**
- **Start from line / jump to line** (hidden; modal state isn't restored yet), and **restoring a
  job** after a power loss or communication error.
- **Spindle warm-up button.**
- **USB camera.**
- **Starting a job, jogging, homing or settings from the web.** gDeck's web page watches the job,
  manages files and can Hold or Abort; everything that starts motion stays on the touchscreen.
- **G92.** Not supported, same as stock today.
- **Updates.** gDeck doesn't update itself or RTS-X; stock RTS-X still installs its own updates.
- Only the Redline HMI's Pi image (not the Windows / Mac / Linux desktop versions of RTS-X).
