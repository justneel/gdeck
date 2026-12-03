# Ideas for gDeck from the Haas, Tormach and ShopSabre manuals

What three commercial machines do that gDeck doesn't yet, and what we could borrow. Automatic tool
changers and enclosures are left out on purpose. Written 2026-12-03. Nothing here is built.

**Sources read**

- Haas Mill NGC Operator's Manual 96-8210 rev R (June 2022, 544 pages), the manual for the VF-2. Read in full.
- Tormach 1100M Operator's Manual v1223A (305 pages, PathPilot), plus Tormach's knowledge base on
  probing, tool tables and start-line restore. Read in full except for installation, parts lists, and
  ATC and enclosure content.
- ShopSabre: WinCNC Controller Users Guide 3.1 rev 3.1.05 (181 pages; WinCNC is the control
  software on ShopSabre machines), supplied by the owner. Read in full. Also the vendor's product
  pages (IS-M, PRO, IS, 23) and PDX CNC's ShopSabre help articles. Laser, plasma (THC), knife,
  saw and digitizing-scanner content was skipped as not applicable.

**Size** is a rough guess at the work: **S** is a setting or a small screen change, **M** is a
new routine or card, **L** is a new screen or a subsystem. **Source** is H = Haas, T = Tormach,
S = ShopSabre.

## Top picks

These give the most for the effort on a wood router:

1. **Start from line with a safe lead-in** (T, H, S; M). It is already on the "not supported" list.
   All three scan the program up to that line to restore modal state, tool and offsets. Tormach
   then offers three entries: no preparation, a linear lead-in, or a Z-plunge lead-in from clearance
   height. WinCNC adds "skip to the next plunge", "force the tool change", and sets each output
   (dust collector, VFD) to what the skipped part of the file would have left it at.
2. **Tool-length breakage check at the tool setter** (H, T; S). On each re-measure, compare the new
   length with the stored one and stop if it moved more than a tolerance (Haas Setting 142, Tormach
   `G37 P`). This uses the tool setter we already have.
3. **Parts / cycle counters and cycle-time history** (H, T; S). This is M30 A/B counters that
   persist, plus this/last cycle time.
4. **Image and setup photo at M0/M1** (T, H; S–M). `M0 (op1_setup.jpg)` shows the picture on the
   M0 card. This extends the M0 card we have.
5. **Engraving G-code and text/serial-number engraving** (H, T; M). One line,
   `G47 P1 (SN ####)`, with a counter that persists.
6. **Pattern helpers**: bolt circle, arc and line (G70/G71/G72), and rotation, mirror and scale
   (G68/G101/G51) (H; M). These are rewrite extensions like our G52. Rotation pairs with "probe an
   edge angle".
7. **Wait on input / switch output from G-code** (T, H, S; S–M). M66 waits on an input, M64/M65 switch
   outputs, and an interlock blocks Start while an input (vacuum switch) is off.
8. **A job per user input, set in Setup** (S; S–M). WinCNC lets each input be Hold, Resume, Start,
   Abort, "block running and hold" or "run this macro", with your own message, and optionally
   "re-home X Y after it trips". This turns the 8 free user inputs into buttons and interlocks
   with no G-code.
9. **Output states per event, and "on only while cutting"** (S; S). Each output gets a state for
   start-up, exit, abort and hold, and can be set to follow motion (on only while the machine
   moves). Dust collector on only while cutting, off on abort.
10. **Home position check** (S; S). After homing, compare the new switch positions with the last
    ones and warn if they moved more than a tolerance: a slipped pulley, a loose switch, or a
    racked gantry.
11. **Spoilboard surface map** (S; M). Probe a grid on the spoilboard and correct Z at every XY, so
    a shallow V-carve or pocket depth is even across the bed.
12. **Servo load sensing hardware**. See the hardware section.

## Already in gDeck (no action)

These are found in the manuals and already in gDeck:

- Spindle load display and load history.
- Pause on high load with retract (Haas "Tool Overload → Feedhold").
- MDI with history.
- Probing: any corner, hole centre.
- Tool setter and wizard.
- Job G-code blocks.
- Travel check.
- M0 message card.
- Drill cycles.
- G52 and G10 L2/L20.
- Park near home.
- Auto power-off after idle (Haas Setting 1).
- Network share and web status.
- Parameters table.
- Preview with machine travel box.

## Software features

### Running a job

| Idea | Source | Size | Notes for the Redline |
| --- | --- | --- | --- |
| Start from line with modal scan + lead-in choice (none / linear / Z plunge from clearance) | T, H | M | Already planned. Haas refuses inside cutter comp; we'd refuse inside a drill cycle and arcs mid-way. |
| Run–Stop–Jog–Continue: hold, jog away (clear chips, check cut), Continue returns to the hold point at slow rapid, Z last | H | M | Needs the hold position remembered and a return move before resume. |
| Single block (one move per tap) | T, H | S–M | Stock has no single-block opcode seen; gDeck would stream one line, wait for idle. |
| Optional stop M1 toggle (stop only when "M1 break" is on) | T, H | S | Treat M1 as M0 only when enabled. |
| Block delete `/` toggle | H | S | Rewrite: drop lines starting with `/` when on. |
| Rapid override (5 / 25 / 50 / 100 %) and a Tormach-style "maxvel" cap for prove-out | H, T | M | No rapid-override opcode seen on stock; could rewrite G0 as G1 at a % of max rate. grblHAL has rapid override natively. |
| Overrides reset rules: reset to 100 % at end of job / tool change (settings) | H | S | Haas Settings 83, 87, 88. |
| "Safe run" / first-run mode: slower rapids and feed capped until the operator lifts it | H | M | Pair with the travel check. |
| Feed / spindle override disabled for a section (`M48/M49`, `M50/M51`) | T | S | Useful in probing macros. |
| Hold-to-run (release = feed hold) for a first test of a new file | H | S | Haas Setting 103. |
| Jog wheel / gamepad steps through the program, reversing = hold | H | M | Haas Setting 104. We have gamepad support. |
| Spindle speed variation to kill chatter (`M138 P±rpm E seconds`) | H | S | VFD over Modbus only; sends periodic speed changes. |
| Distance-to-go and active modal codes on the Run screen | H, T | S | Status panel. |
| Program extents shown with the toolpath, jog moves drawn in another colour | T | S | Preview already has a travel box. |
| Sleep then warm up: `M95 (hh:mm)` long dwell | H | S | Low priority. |
| Spindle warm-up routine (spin up in steps over N min); offered again after X hours idle | H, T | S | On the "not supported" list today; Haas 109/357 re-offers after idle. |
| Power off at end of job (with 15 s cancel) | H | S | We have power-off on idle; add "at end of job". |
| Restart options: restore Z height, skip to the next plunge, always do the tool change, set outputs as the skipped part left them, wait for Enter, recent-files list | S | M | WinCNC restart dialog and `restart=` setting. Folds into start-from-line. |
| Job list: load a saved list of files; run one, the list comes back with done ones starred | S | S–M | "Surface, then part A, then part B" without a composer. |
| Array: repeat the file in R rows × C columns at an X / Y pitch (`L10`) | S | S | Rewrite extension; one sheet of identical parts. |
| Simulate: run the file without motion for run time, extents and errors | S | S | We have preview and travel check; add a time estimate if not shown. |
| Acceleration % for the job (`L7`) | S | S | Gentler on a light machine for a long finishing pass. Needs a controller setting push; stock firmware support unknown. |
| Slow-down near the end of each cut move (`L42 D P`: last D mm at P % less feed) | S | S | Sharper inside corners; a rewrite that splits each G1. |
| Rapid presets as buttons (5 / 25 / 50 / 75 / 100 %) | S | S | Same rapid-override caveat as above. |
| Feed override value turns red above 100 %, blue below | S | S | Cheap cue on the Run screen. |
| Commands run at file start, end, abort and error | S | — | Job G-code blocks already do this; WinCNC also has "on error". |
| Lock an axis (`L300`: moves to it are ignored) | S | S | Engrave a flat sheet at fixed Z for a test, or air-cut XY only. |
| Recall position from before the last job (`L401`) | S | S | "Go back to where I was before I hit Start." |

### Tools

| Idea | Source | Size | Notes |
| --- | --- | --- | --- |
| Tool-length change tolerance: alarm if a re-measured tool differs from stored by > X (broken / pulled-out bit) | H, T | S | Haas Setting 142, Tormach `G37 H P`. Uses our tool setter. |
| Tool life / usage per tool: cut time, number of jobs, max load seen, warning at N % of a life you set | H | M | We already track cutting time per tool and spindle load; store them per tool. |
| Per-tool load limit and action (alarm / hold / beep / auto-reduce feed) | H | M | Extends the load pause to per tool. Haas "Autofeed": step feed down while overloaded, up after (Settings 264-266). |
| Per-tool max RPM | H | S | Clamp S for small bits. |
| Tool description keywords → feeds & speeds suggestion (flutes, diameter, material, coating) with chip-load / SFM readout | T | M–L | Tormach parses "Dia:.25 2FL CRB". Wood needs a different table; could be a calculator only. |
| Tool table CSV import / export | T | S | |
| Tool-length display turns orange when the loaded offset doesn't match the tool | T | S | Cheap mistake catcher. |
| "Set tool + apply length" one button | T | S | Probably already how our tool change card works. |
| Spoilboard-referenced tool length: measure once to the spoilboard, then only set material thickness | S | S | WinCNC M37 + G92. Avoids re-zeroing Z for each sheet. |
| Shift all tool lengths after resurfacing the spoilboard (`M37.3`) | S | S | One number after surfacing, instead of re-measuring every tool. |
| Per-tool max spindle current | S | S | WinCNC tool library field; the same idea as the per-tool load limit above. |

### Probing and setup

| Idea | Source | Size | Notes |
| --- | --- | --- | --- |
| Probe an edge angle → work rotation (G68 / G10 L2 R) so a crooked board is cut square | H, T | M | Needs rotation in our G-code rewrite. |
| Boss / pocket / slot centre (X only, Y only, both), rectangular boss | T, H | M | We have hole centre. Haas G136: centre between two touches. |
| Probe sanity: stop if the probe trips where it shouldn't, or doesn't trip | H | S | Haas M78/M79. Partly already true in our routines? Worth checking. |
| Probe input LED + "press the tip" polarity check in Setup | T | S | We show inputs in Debug; a probe test button is clearer. |
| Second home / user positions set by jogging + "Set", with a crash warning | H, T | S | Tormach "Set G30". We have Park; make positions user-settable. |
| User soft limits (shrink travel to protect a fixture, spoilboard depth limit) | H, S | M | ShopSabre sets the lower soft limit from a tool-height routine. Protects the spoilboard. |
| More work offsets (G54.1 P1–500 / G154) | T, H | S–M | Stock firmware: check how many it stores before promising. |
| Nudge zero (`G92.2 Z-0.25`: "cut 0.25 mm deeper" without re-zeroing) | S | S | A button on the Run screen after a pass that didn't go through. |
| Zero at the corner where two probed edges meet (`G92.4`, four stored points) | S | M | Works on a board that isn't square to the axes; pairs with rotation. |
| Rotate the job to a line through two stored points (`G52.1`) | S | M | Same goal as "probe an edge angle". |
| Named stored positions (16 characters), set by jogging; `G53 P#` moves there | S | S | Fixture corners, a tool-change spot, a dust-shoe service spot. |
| Spoilboard surface map: probe an XY grid, correct Z everywhere | S | M | WinCNC L610–L615 and `surfacemap=`. Needs a conductive probe plate or a touch probe; corrections applied in the rewrite (split long moves). |
| Axis straightness map (correct one axis by position along another) | S | M–L | WinCNC L600–L606. Low priority on a belt/screw hobby frame. |
| Table protection: lowest Z set from the tool measure, so a bit can't go below the spoilboard surface | S | S | WinCNC boundaries; the same as the "spoilboard depth limit" above. |
| Gantry squaring offset at homing (second Y motor offset after the switch) | S | S | WinCNC per-gantry value. Depends on what the stock homing allows. |
| Home position check with tolerance (`g28check`, `g28checktol`) | S | S | Warn and ask before accepting new home positions. |
| Require homing before jog (`g28req`) | S | S | We already refuse motion before settings sync; homing-before-jog is a setting. |

### G-code extensions (rewrite in `comm/gcode/preprocess.py`)

| Idea | Source | Size |
| --- | --- | --- |
| G47 text engraving, single-stroke font, angle, height, depth; serial-number mode with stored counter | H, T | M |
| G70 / G71 / G72 bolt circle, arc and line patterns around the active drill cycle | H | S |
| G68 / G69 rotation, G51 / G50 scale, G101 / G100 mirror (applied before the preview) | H | M |
| G73 / G83 variable peck (first peck I, reduce J, minimum K) and extra chip-clear height | H | S |
| G12 / G13 circular pocket, G150 pocket from an outline | H | M |
| Corner rounding / chamfer on a move (`,R` / `,C`) | H | M |
| M66 wait on input (rise / fall / high / low, timeout); M64 / M65 switch outputs | T, H | S–M |
| M109-style prompt: ask a Y/N or number on screen, store in a variable (grblHAL / variables) | H | M |
| `#3000` programmable alarm, `#3006` stop with message | H | S |
| Cycle counters as variables (#5650–5653) and `G10 L99` | T | S |
| Prompts: `G5` Yes/No box, `G5.1` ask a number into a register, `G4` wait for Enter with a message | S | S–M |
| Run-next-line-if: input on/off, output on/off, value in range (`M17.1`, `M18.1`, `L113`) | S | M |
| `M98` sub-program call to another file; `M99.1` abort from G-code | S | S–M |
| Arc fitting: turn runs of tiny G1 segments into G2/G3 (`g08`) | S | M |
| Drop blocks that start with a set character (`skipchars=`) | S | S |
| Max-parameter guard: refuse a file whose feed or speed exceeds a limit (`maxparam=`) | S | S |

### Files, editing, screens

| Idea | Source | Size | Notes |
| --- | --- | --- | --- |
| Recent files (last 5) on the Run screen | T | S | |
| Find in program (text, FEED, SPEED, TOOL), jump between hits | T, H | S | |
| Start line shown green, current line orange in the G-code list | T | S | |
| Job composer: a job is an ordered list of steps (files or simple operations); reorder, duplicate, remove | T | L | Tormach "Conv. Edit". Good for "surface, then cut A, then cut B". |
| Conversational: facing / surfacing (spoilboard), rectangle / circle pocket, profile, drill pattern, engrave text, DXF import | T, H, S | L each | Surfacing the spoilboard is the one woodworkers would use most. |
| Calculators (feed / chip load, unit conversion) | H, T | S | |
| Screen capture to a file | H | S | Handy for forum posts. |
| Error report zip (logs + settings + version) to USB | H | S | We have "copy logs to USB"; add settings. |
| Full settings backup / restore (tool table, offsets, gDeck settings, macros) | H, T | S–M | |
| Built-in help: tap-and-hold shows what a control does | T, H | M | Tormach tooltips. |
| Alarm history with time, persistent operator notes | H | S | |
| Phone upload (Haas Drop) | H | — | Our web upload page covers it. |
| Remote view of the screen (VNC) | H | M | We have the web status page; a screenshot endpoint may be enough. |
| Dropbox-style folder sync | T | M | WebDAV covers most of it. |
| User buttons that run a G-code line or macro, and buttons that toggle outputs | S | S | We have macros; this is placing them as buttons on the main screen. |
| Material outline drawn in the preview (origin, width, height) | S | S | WinCNC `L502`. Shows whether the job fits the board. |
| Per-input configuration: Hold / Resume / Start / Abort / block-and-hold / run macro, custom message, re-home axes if tripped | S | S–M | WinCNC `signal=` and `enab=`. Uses the 8 user inputs. |
| Per-output configuration: state at start-up, exit, abort and hold; "on only while moving" | S | S | WinCNC `auxout=` (S, E, X, W, T2). Dust collector off on abort, on only while cutting. |

### Machine care

| Idea | Source | Size |
| --- | --- | --- |
| Hour meters: power-on, motion, spindle, cutting time (persistent) | H | S |
| Maintenance reminders by hours or calendar (clean rails/screws, check belts / V-wheels, check squareness, spindle bearings) | T, H | S |
| Diagnostics page: live inputs, limit / home switches, driver alarms, motor supply voltage, board temperature | T, H | S–M |
| Crash-recovery checklist card after a driver alarm (check bit, collet, re-home) | S | S |
| Spindle current alarms: low (bit broke / belt off) and high, from an analog reading (`ad=`) | S | S |
| Backlash compensation per axis | S | M |

The controller already reports the diagnostics data (`0xB3`–`0xC2`: voltages, inputs, temperatures).

## Hardware add-ons (small, no enclosure / ATC)

### Servo / motor load sensing (your CT idea)

What the controller can see today:

- **Encoders:** not read by the controller. The closed loop runs inside the drivers.
- **Drivers:** the controller gets **one alarm line per driver**.
- **Analog inputs:** none you can use. The only ADC inputs are the motor supply sense (E-stop) and
  one low-voltage rail.
- **Load data:** none. Nothing about load comes back over USB, and the servo drivers themselves
  don't publish load (owner checked).

So axis load has to be measured outside the controller and the drivers, and read on the Pi:

1. **DC current sensor on each driver's supply input.** Use a shunt + INA226 / INA228 power monitor,
   or a Hall sensor such as the ACS723.
   - **Reading it:** the INA parts sit on I²C and the Pi reads them directly. Up to 4 on one bus by
     address, so X, Y1, Y2 and Z fit.
   - **What it measures:** power drawn per axis. A jam, a dragging Y side or a dull bit on a heavy
     cut shows as a rise against the same move's normal value.
   - **Caveat:** if the drivers run a fixed current regardless of load, the signal is weaker. Many
     closed-loop drivers do lower the current at light load, but this needs checking on ours.
2. **Clamp-on CT (as you suggested).** CTs only measure AC. The drivers run on DC, and the motor
   phase currents are near-DC at low speed, so a CT on the servo wiring will read poorly or
   not at all. CTs are the right tool on **AC** loads: the dust collector, the router/VFD mains
   feed, or the whole machine.

What gDeck would do with it:

- **Live display:** a load bar per axis.
- **Load map:** a per-axis colour map in the 3D preview, like the spindle load history.
- **Crash detection:** hold if load stays above N × the normal value for that move type (Haas Safe
  Run does crash detection with back-off).
- **Racking check:** a Y1 vs Y2 imbalance warning, which points at a racking or dragging gantry.

Reading the sensors needs I²C turned on in the Pi's `config.txt`. gDeck could then read
`/dev/i2c-1` with the standard library only, keeping the "no extra packages" rule.

### Other small add-ons

| Add-on | Source | Wiring / where it lands | What gDeck does with it |
| --- | --- | --- | --- |
| Accelerometer on the spindle mount (e.g. ADXL345 / LIS3DH, I²C to the Pi) | H (hazardous vibration sensor, max vibration per tool) | Pi I²C | Hold on a hit (crash), chatter warning, vibration logged per tool and per line in the preview. |
| Stack light / beacon (green running, yellow hold / M0 waiting, red alarm) | H | Free output 0 or 2. Whether they can drive a lamp directly is unknown: check the output type and rating. | Status at a glance across the shop. Also usable as a buzzer at M0 / job end (Haas Setting 39). |
| Foot pedal or big button: Hold / Resume, or Start | H (M70 pedals) | One of the 8 user inputs | Hands-free during clamping or tool changes. |
| Vacuum pressure switch on the vacuum table | H (M90 / Setting 276 / 389), S (vacuum zones) | User input | Block Start and hold the job if the vacuum drops. |
| Vacuum zone valves (solenoids) | S | Outputs; only 2 are free | Turn zones on from the job / a button. |
| CT on the dust collector's AC feed | — | CT → ADC on the Pi (I²C ADS1115) | Confirm the collector is really running when output 1 is on; warn if not. |
| Mains / machine power monitor (smart plug with energy readout, or CT on the feed) | H (mains voltage icon) | Home Assistant or Pi | Energy per job, brown-out warning. |
| Temperature sensors (DS18B20, 1-wire on the Pi) on the spindle body / VFD heatsink | H (overheat icons) | Pi 1-wire | Warn on hot spindle; log with the job. |
| USB camera over the bed | T | Pi USB | E-stop "dashcam" (keep the last 30 s), setup photos at M0, snapshot in the web UI. Pi load needs checking. |
| Laser crosshair on the spindle | S | Output, or just always-on | Zeroing without the probe; gDeck stores the laser→spindle offset. |
| Pop-up reference pins / fixed fence | S | Mechanical (or an output) | Fixed G54 per fixture; pairs with more work offsets. |
| Wireless pendant / jog wheel | S, T, H | RealTime's MPG-1 exists, gamepad already supported. WinCNC supports the XHC WHB04 / PHB04B wireless MPG (USB dongle). | Support the XHC pendant on the Pi over USB: cheap, has an LCD with positions. |
| Spindle current signal (CT on the VFD's output, or the VFD's 0–10 V load output) | S (`ad=`) | Pi ADC (ADS1115) | Only for VFDs without Modbus load; ours already reports load. |
| UPS HAT on the Pi | — | Pi | On power loss, save the last line and offsets for a later "start from line". |

## Not worth it / not applicable

These came up in the manuals but don't fit gDeck:

- Coolant / P-Cool and through-spindle coolant.
- Chip conveyors.
- Pallets, robots and APL.
- 5-axis TCPC / DWO / tilted planes.
- Rigid tapping.
- Broaching.
- Spindle orient.
- Thermal / warm-up compensation (no encoders to compensate on our machine).
- Cutter comp 3D.
- MTConnect-style machine data port (our HA API covers it).
- Dropbox sync and auto-update over the internet (WebDAV + injector cover it).

## Sources

- [Haas Mill NGC Operator's Manual, 2022 (PDF)](https://haascnc.com/content/dam/haascnc/en/service/manual/operator/english---mill-ngc---operator's-manual---2022.pdf)
- [Tormach 1100M Operator's Manual 1223A (PDF)](https://tormach.com/media/asset/u/m/um10540_1100m_1223a_web.pdf)
- [ShopSabre product pages](https://www.shopsabre.com/cnc-routers/pro-series/) (also [IS-M](https://www.shopsabre.com/cnc-routers/is-m-series/), [IS](https://www.shopsabre.com/cnc-routers/industrial-series-series/), [23](https://www.shopsabre.com/cnc-routers/shopsabre-23/))
- PDX CNC ShopSabre help:
  - [soft limits](https://help.pdxcnc.com/article/458-soft-ss)
  - [lower soft limit](https://help.pdxcnc.com/article/427-setting-lower-soft-limit-in-wincnc-for-shopsabre)
  - [work coordinates](https://help.pdxcnc.com/article/423-multiple-work-coordinate-systems-in-wincnc)
  - [crash recovery](https://help.pdxcnc.com/article/418-recover-shopsabre-cnc-from-a-crash)
- WinCNC Controller Users Guide 3.1 rev 3.1.05 (`WinManual_3.1r5.pdf`, owner's copy; not in the repo).
