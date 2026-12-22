# Redline (RealTime RTS-X) USB protocol

The USB protocol between the Redline touchscreen and the controller, as gDeck uses it
(`comm/controllers/rts/`). These notes are for controller firmware 1.6.3. They aren't official
documentation, and some details are unconfirmed: see "Open questions" at the end.

## Summary

- **Link:** USB CDC-ACM virtual COM port, VID `0x0483` / PID `0x5740` (STMicro's stock ID) →
  `/dev/ttyACM0`. Baud rate and flow control don't matter (no XON/XOFF, RTS/CTS, DSR/DTR).
- **Not Grbl.** Proprietary binary framing, but simple.
- **The controller parses G-code and plans motion.** The Pi streams G-code lines as text
  (opcode `0x41`) with ACK/NACK flow control. Pi-side G-code parsing is only for preview/estimates.
- The same USB ID is also used by RealTime's "RTS2 Programmer" factory jig and "MPG-1" pendant adapter.

## Framing

Host → controller (2-byte little-endian length = whole frame):
```
01 | LEN_lo LEN_hi | OPCODE | args... | FF        LEN = len(OPCODE+args) + 4
```
Controller → host (1-byte length = whole frame):
```
01 | LEN | TYPE | data... | FF
```
RTS-X drops RX frames that don't start with `01` or don't end with `FF` at the stated length.
Arguments use Python `struct` native order (little-endian on Pi and x86): `f` float32, `i` int32,
`I` uint32, `<h` int16. Text (G-code, file names) is ASCII, no terminator.

## Connect handshake

1. Open port, drain input.
2. Send IDENT: literal bytes `01 05 00 01 FF`.
3. Wait ~0.5 s. Running firmware answers with a framed `0x01` reply: `01 01 06 03` for 1.6.3 (see
   "Settings" for the first byte). A text reply starting `!I:Real Time Stepper` means old firmware.
   RTS-X 1.6.3 expects exactly firmware 1.6.3 and reflashes on any mismatch, **without asking**.
4. No proper reply → RTS-X sends plain text `$I\n`. Bootloader answers `RTS1BOOT`;
   `PROG2` = factory programmer; `MPG-1` = pendant adapter.
5. RTS-X then enables async status (`0x08`) and starts polling.

Firmware update: opcode `0xF0` with magic `BOOTLO@DER!`, or plain text `$B00TL0@DER!\n`. **Never send these.**

## Commands (host → controller)

The argument order hasn't been checked for every command. Units follow controller G20/G21 mode,
except `0x13` which RTS-X always sends in mm.

| Opcode | Command | Arguments |
| --- | --- | --- |
| `0x01` | IDENT | none |
| `0x03` | Abort | none |
| `0x04` | Feed hold | none |
| `0x05` | Cycle stop | none |
| `0x06` | Cycle start / resume | none |
| `0x07` | Motor driver reset | u8 driver: 0 X, 1 Y1, 2 Y2, 3 Z, 4 A (= `0xBE` bit numbering). RTS-X's "Closed-Loop Motor Error Detected" dialog sends it per motor. Clears the error without a power cycle; the controller also clears all homed flags (seen 2026-11-23) |
| `0x08` / `0x09` | Async status on / off | none |
| `0x0A` / `0x0B` | Enter / exit system mode | u8 mode (1 homing, 2 probing, 3 tool set, 4 tool change, 7 restore) / none |
| `0x0D` | Set axis homed flag | u8 axis, u8 state |
| `0x10` | Home axis | u8 axis |
| `0x11` | Zero axis (work) | u8 axis |
| `0x12` | Adjust stall threshold | u8 direction |
| `0x13` | **Set axis work position** (G92-like; used by RTS-X probing and DRO entry) | u8 axis (0 X, 1 Y, 2 Z, 3 A), f32 value in mm |
| `0x14` / `0x15` | Feed override up / down | none |
| `0x16` | Reset overrides | none |
| `0x17` | Request work offsets | none |
| `0x18` | Set work offset | u8 index, u8 axis, f32 value |
| `0x19` | Request current WCS | none |
| `0x1A` / `0x1B` | Spindle override up / down | none |
| `0x20` | Jog by distance | f32 x, y, z, a, speed |
| `0x21` | Continuous jog (velocity) | f32 x4 |
| `0x24` | Set jog speed | f32 |
| `0x25` | Move to machine position | f32 x, y, z, a, feed |
| `0x26` | Pendant jog | f32 x4 deltas |
| `0x30` | Set output | u8 output, u8 on/off |
| `0x40` | **MDI** | ASCII `>` + uppercased line, spaces removed (e.g. `>G53G0Z0`) |
| `0x41` | **Program line (streaming)** | ASCII G-code line, comments stripped |
| `0x51` / `0x52` | Set tool diameter / tool length offset | f32 |
| `0x60` / `0x61` | Start probe / start tool setter | none |
| `0x70`–`0x73` | Spindle release / forward / reverse / off | none |
| `0x74` | Spindle frequency | f32 |
| `0x77` | Spindle length offset | f32 (echoed back as `0xDA`; `0xDA` sent as a request is rejected with 253 "unsupported command" on fw 1.6.3, seen 2026-11-23) |
| `0x80` | Request all settings (JSON reply) | none |
| `0x81` | Request one setting | u8 number |
| `0x82` | Change setting | u8 number, u8 axis, i32 or f32 |
| `0x83` | Save settings to flash | none. **Not handled by firmware 1.6.3** |
| `0x90`–`0x98` | (Not handled by firmware 1.6.3.) On-board file storage: count, info, select (u32), start upload (name), chunk, finish, delete (name), open, run | as noted |
| `0xA5` | Request diagnostics watermarks | none |
| `0xB0`–`0xBF` | Status queries (reply type = same number) | none |
| `0xD0`–`0xD8` | Queries: tool dia, tool offset, spindle state/current/target, stream buffer, motor buffer, current line, machine position | none |
| `0xF0` | Jump to bootloader | magic text |
| `0xF1`, `0xF3`, `0xF4` | Factory: serial number, spindle enable, encoder select | various |

## Responses (controller → host)

| Type | Name | Contents |
| --- | --- | --- |
| `0x01` | IDENT | hardware type and version (see "Settings") |
| `0x02` | STATUS | full status record (not decoded) |
| `0xA0` | JSON | e.g. `{"msgType":"settings","parameter":"max_v","value":[...]}`; also offsets, homing telemetry, file count |
| `0xA1` | STATUS_CODE | u8 (below) |
| `0xA2` | ERROR_CODE | u8 (below) |
| `0xA3`–`0xA6` | File count, homing status, diag watermarks, error buffer | various |
| `0xB0` | STATUS_LITE | layout below |
| `0xB1` | OVERRIDES_LITE | u8 feed %, u8 spindle %. **Reply only** (pushed after each override change): sent as a request, the RTS-2 (fw 1.6.3) answers `0xA2` 253 "unsupported command" (seen 2026-11-23) |
| `0xB2` | WCS_OFFSETS_LITE | f32 x4 |
| `0xB3`–`0xC2` | distance mode, probe, tool setter, voltages, packet loss, inputs, temps, outputs, units, homed, jog speed idx, motor errors, home switches, tool select, current WCS | small records (not decoded) |
| `0xD0`–`0xDC` | tool dia, tool offset, spindle state/current/target, stream buf, motor buf, current line (i32), MPOS (f32 x4), tool set result, spindle offset, dwell timer, pause started | small records |

**STATUS_LITE (`0xB0`)**, offsets from the type byte: 0 `0xB0` · 1 u8 machine state · 2 u8 system mode ·
3–18 f32 x4 MPOS X,Y,Z,A · 19–22 f32 current feed · 23–26 f32 target feed · 27 u8 spindle on.
Payload byte 0 = machine state (list below, 0-based), byte 1 = system mode with
the **same numbers as the `0x0A` argument**: 0 none, 1 homing (right after `0x0A 01`), 5 distance move
(`0x20`), 6 velocity jog (`0x21`); 2 probing, 3 tool set, 4 tool change, 7 restore inferred. See
`comm.controllers.rts.protocol.SysMode`.

**Machine states:** TIMEOUT, IDLE, CYCLE, HOLD, STOPPING, STARVED, RESUME, ENTER_SYSTEM_CTRL,
SYSTEM_CTRL, MOTOR_ERROR, ESTOP, MDI_EXECUTING, SPINDLE_CHANGE, SPINDLE_DELAY, SPINDLE_USER_ON,
SPINDLE_USER_OFF, SPINDLE_SPINWAIT, SPINDLE_COMPLETE, TOOLCHANGE_START, RESTORE, SPINDLE_ERROR,
DWELL_START, DWELL.

**System modes:** IDLE, HOMING, PROBING, TOOL_SET, TOOL_CHANGE, JOG_DISTANCE, JOG_SPEED, RESTORE.

**Status codes (`0xA1`):** 1 settings saved · 16/17 probe fail/success · 18/19 tool set fail/success ·
20/21 tool change requested / spindle · 65 `A` planner ACK · 66 `B` planner NACK (buffer full, resend) ·
67 program end · 68/69/70 steppers started/stopped/error · 144–149 file write ready, write success,
write complete, delete success, read ready, target OK.

**Error codes (`0xA2`):** 2 invalid number format · 3 invalid negative value · 4 travel exceeded ·
5 invalid tool number · 6 unsupported G-code · 7 undefined feed rate · 8 axis command conflict ·
9 word repeated · 10 no axis words · 11 value missing · 12 axis word not allowed · 13 axis words
missing in plane · 14 invalid arc target · 15 invalid arc radius · 16 offsets missing in plane ·
249 homing error · 250 MDI failed · 251 invalid frequency · 252 invalid diameter ·
253 unsupported command · 254 machine not ready · 255 undefined error.

## Settings (`0x82`, JSON replies)

`0x82` payload: u8 setting number, u8 axis (0 X .. 3 A; 0 for non-axis settings), then int32 if the
setting is a whole number or on/off, float32 if it's a decimal number. The full list with types is in
`comm/controllers/rts/settings.py`:

| # | Setting | # | Setting |
| --- | --- | --- | --- |
| 2 | microsteps (factor, per axis) | 15 | spindle delay s |
| 3 | axis reversed 0/1 | 16 | tool change mode 0/1/2 |
| 4 | max velocity mm/min | 19 | tool setter enable |
| 5 | acceleration mm/min² | 20 / 21 | PWM frequency / PWM max S |
| 9 / 10 | min / max travel mm | 22 | rotary enable |
| 11 | resolution steps/mm | 25 / 26 | hold / run current 0-255 (= 0-5 A) |
| 13 | home position mm | 27 | stall threshold (sent before each homing phase) |
| 14 | spindle mode (255 none, 0 manual, 1 output, 2 Redline VFD, 3 PWM, 4 Huanyang) | 28 | input invert bitmask |

6/7/8 are the probe block sizes and 23 is the probe speed.
JSON replies (`0xA0`) with `"msgType":"settings"` carry `parameter` / `value`: `steps`, `max_v`,
`accel`, `min_travel`, `max_travel`, `home_pos`, `inverted`, `hold`, `run`, `microsteps` (factor) as
4-value lists; `spindle_mode`, `spindle_delay`, `pwm_freq`, `pwm_max`; also `junction`, `arc`,
`assigned_axis`, `home_v`, `probe`, `serial_num`, `axis_enable`, `probe_speed` (not used yet).
RTS-X never sends `0x80` or `0x83` itself.

The IDENT reply is `01 LEN 01 <b0> <0|1> .. FF`; the hardware type is **`b0 + 1`**: 1 = stepper
drivers with stall homing (microstepping, current and stall settings apply), 2 = external drivers with
**homing switches**. An RTS-2 sends `01 01 06 03` → type 2 and homes with switches (poll `0xBF`, never
write setting 27).

## How a job runs

1. Strip `( ... )` comments and anything after `;`. Track last `F` word for mid-file restarts.
2. Send `01 LEN LEN 41 <line> FF`.
3. `A1 41` ACK → next line. `A1 42` NACK → resend same line.
4. Pre-buffer the planner, then Cycle Start (`0x06`). STARVED → back to pre-buffering.
5. `M6` pauses streaming for the tool-change flow, then Cycle Start again.
6. Status code 67 = program end. Abort `0x03` and hold `0x04` act immediately.

Polling: STATUS_LITE every 100 ms; during jobs stream buffer / motor buffer / current line
(`0xD5`–`0xD7`) every 100–500 ms; diagnostics page polls voltages, inputs, temps every few seconds.

**Example** (841 lines, 824 G-code lines, Fusion post, S24000 M3, M8, many G18 arcs; feed override
raised to 200 % mid-job):
- RTS-X sent exactly the 824 code lines, in order, each as `N<1-based file line><line text>`
  (e.g. `N25G18G3X82.167Z1.524I-0.635K0F609.6`), text unchanged. Dropped: the 14 comment lines,
  2 blank lines and both `%` lines. Arcs are sent as arcs (no host-side segmenting).
- Start: `0x16` reset overrides → stream begins → after 68 lines accepted (~0.23 s) `0x06` cycle start.
  State goes SPINDLE_SPINWAIT (6.4 s spindle ramp, `0xD4` spindle target `5d c0`, outputs `0xBA`
  `08` → `0a`, bit 1 on) → CYCLE with `spindle_on` = 1.
- **NACK = buffer full, and RTS-X just retries at once**: 824 ACKs (`A1 41`) vs 46,611 NACKs
  (`A1 42`), one retry every ~3 ms for the whole job (reply latency median 1.5 ms, max 3.7 ms).
  `comm.controllers.rts.machine` waits `NACK_RETRY_S` (50 ms) instead.
- `0xD5` stream buffer = 2 bytes, `63 64` (99 of 100) while full; `0xD6` motor buffer `10 10`
  (16 of 16); `0xD7` current line = i32 N of the executing line (17 → 840). All three polled with
  every `0xB0` (~10/s) during the job.
- Feed override: each `0x14` adds 10 %, `0xB1` reports `[feed %, spindle %]` (`64 64` = 100/100 →
  `c8 64` = 200/100).
- Second job (1,378 code lines, mostly short 3D G1 segments at
  F1117.6, S18000): same result, all lines exact and in order (1,378 ACK, 16,241 NACK). The stream
  buffer stayed at 99 the whole cut and never starved; median actual feed in CYCLE 1118 mm/min, so the
  controller's look-ahead keeps full feed through the short segments. Spindle ramp 4.9 s up, 4.8 s down.
  A 0.1 s RESUME state appears just before `A1 43`.
- End: last line `N840M30` accepted 4.5 s before motion finished; CYCLE 152 s; then
  SPINDLE_SPINWAIT 6.3 s (spin-down, outputs back to `08`), `A1 43` program end, IDLE.

## Cancel, overrides, step jogs, zeroing, MDI

- **Pre-buffer rule:** RTS-X streams until the first NACK, then sends `0x06`. That was 68 lines in
  one job and 90 in another, so the controller's buffer is not a fixed line count (bytes or blocks).
- **Cancel during spin-up:** job started (90 lines buffered, `0x06`, SPINDLE_SPINWAIT), cancelled
  6 s later: RTS-X sends `0x05` + `0x03`, state is IDLE 0.1 s later, no `A1 43`. The restart sends
  the same lines again from `N9` and 90 are accepted again, so abort empties the controller's buffer.
- **Spindle target `0xD4` is a big-endian u16 RPM**: `5d c0` = 24000, `54 60` = 21600,
  `4b 00` = 19200, `41 a0` = 16800 (100 / 90 / 80 / 70 % of S24000).
- **Overrides:** `0x14` / `0x15` feed +10 / −10 %, `0x1A` / `0x1B` spindle +10 / −10 %; each answered
  by `0xB1` `[feed %, spindle %]`, spindle changes followed by a new `0xD4`. Seen: feed 80–150 %,
  spindle 70–100 %, all mid-job without disturbing the stream.
- **Outputs:** `0xBA` bit 1 comes on when CYCLE starts after the spindle wait and goes off at the
  end with M9, i.e. it follows M8/M9 (coolant output); bit 3 is an output that was turned on by hand.
- **Probe input during a job:** `0xB4` went 1 for ~0.25 s five times during cutting .
  The probe isn't armed in a job, so nothing happened; cause unknown (plate lead touching, noise).
- **Step jogs:** `0x20` with the step on one axis (or two, e.g. X+10 Y+10) and **feed 0**, which
  runs at the rapid rate (100 mm in 0.93 s), not the `0x24` jog speed. No `0x0A` needed: state
  goes SYSTEM_CTRL / mode 5, then `0xA1 69` and IDLE. No `0xA1 68` for these.
  **A step sent while the previous one is still moving is ignored with no reply** (7 of 33 taps
  lost, e.g. 7 × X+10 moved 60 mm). RTS-X doesn't queue or warn. Every lost tap arrived before
  the first IDLE status after the previous step; every tap sent after it moved. `comm.controllers.rts.machine`
  queues steps (`jog_by`, up to 20) and sends the next one after `0xA1 69` + IDLE; Stop clears the
  queue. It asks for `0xB0` right at
  `0xA1 69` instead of waiting for the 100 ms poll, and sends all taps queued meanwhile as **one**
  move. One stop between moves stays: the controller can't extend a running move. `comm.controllers.rts.fake` drops early steps the same way, so tests catch a regression.
- **Jog speed `0x24`** values from the slider: 500, 2500, 5000, 9525 mm/min (joystick only).
- **Zero axis `0x11 <axis>`:** the controller sets the active WCS offset for that axis to the
  current MPOS (Z: MPOS − tool offset, −94.295 − 35.15 = −129.445) and answers `0xB2` + `0xC2`.
  "Zero all" = four `0x11` (axes 0–3) in the same millisecond.
- **MDI:** `0x40` `>G0X10Y10` (as documented) → state MDI_EXECUTING → IDLE at work X10 Y10.

## How a tool change runs

Manual tool change started from RTS-X's Tools screen, tool setter enabled. Matches
`comm/routines/toolchange.py` + `toolset.py`.

1. `0xD8`, `0x0A 04` (tool change mode) → `0x25` Z to machine 0 → `0x73` spindle off.
2. `0x25` to the manual tool-change location (X 23.3, Y 0, Z 0 here). RTS-X waits for the user
   (21 s here: change the bit, press OK).
3. `0x25` XY to the tool setter location (X 23.256, Y 0, at Z 0) → `0x25` Z to the setter's Z (−100).
4. Coarse: `0x0A 03` (tool set mode, nested), `0x61` (arm setter), `0x25` Z to −160 at 500.
   Trip → `0xD9` TOOLSET_RESULT f32 machine Z (−115.845) + `0xA1 69` + `0xA1 19` (toolset success).
5. `0x25` Z to result + 2 → fine: `0x0A 03`, `0x61`, `0x25` Z −160 at 100 → `0xD9` −115.800.
   Coarse vs. fine: 0.045 mm.
6. `0x25` Z to 0 (stays over the setter; no return to the work position outside a program) →
   `0xB2`, `0xD8` → **`0x52` tool offset = spindle reference + reading = 158.04 + (−115.80) = 42.24**
   (the reference is what RTS-X sent with `0x77` at connect; previous tool offset 35.29, so the new
   bit sticks out 6.95 mm more) → `0x0B`. The WCS Z offset is not touched: work Z = MPOS − WCS Z −
   tool offset, so the work zero stays on the stock.

## How probing runs (Probe XYZ)

The Pi drives every step; the controller only
executes one probe move at a time and reports touch / no touch. Each search is
"enter probe mode → arm probe → move".

Commands used:

| Opcode | Arguments | When |
| --- | --- | --- |
| `0x0A` `02` | mode 2 | before every search move |
| `0xD8` | none | before each step, to get a fresh MPOS |
| `0x51` | f32 mm | once at start (Probe Z sends 6.35 if tool diameter is 0) |
| `0x60` | none | right before each search move |
| `0x25` | f32 X, Y, Z, A, feed | repositioning, and coarse searches toward the travel limit |
| `0x20` | f32 X, Y, Z, A, speed | fine searches (2.5 mm) |
| `0x13` | u8 axis, f32 mm | set Z, X, Y to the probed value |

Sequence (r = tool radius; "coarse" uses the `probe_coarse` speed, "fine" uses `probe_fine`;
block sizes come from the `probe_dimensions` setting, or `probe_rotary_offsets` in rotary modes):

1. Start: `0x0A 02`, `0xD8`, `0x51` (tool diameter).
2. Z: `0x0A 02`, `0x60`, `0x25` toward Z's `axis_max_travel` (coarse) → `0x25` Z +2 →
   `0x0A 02`, `0x60`, `0x20` Z −2.5 (fine) → `0x13` axis 2 = block Z size.
   Probe Z stops here and returns to start height.
3. X: `0x25` Z +5 → `0x25` X +20 + r → `0x25` Z −10 → `0x0A 02`, `0x60`, `0x25` toward X's
   `axis_min_travel` (coarse) → `0x25` X +2 → `0x0A 02`, `0x60`, `0x20` X −2.5 (fine) →
   `0x13` axis 0 = block X size + r (rotary XYZ: −offset + r).
4. Y: `0x25` X +5 → `0x25` Z +10 → `0x25` X −15 − tool diameter, Y +20 + r → `0x25` Z −10 →
   coarse search toward Y's `axis_min_travel` → back off Y +2 → fine Y −2.5 →
   `0x13` axis 1 = block Y size + r.
5. Finish: `0x25` Y +5 → `0x25` back to the starting Z height.

So the block sits on the workpiece's front-left corner and the probe touches the block's top,
right (+X) face and back (+Y) face. gDeck mirrors the directions and offset signs for the other
corners (`comm/routines/probing.py`). A missed coarse search runs to the axis travel limit. When the
run ends (success or failure), send `0x0B` (exit system mode).

Replies to wait for:
- `0xA1` status 17 / 16: probe success / fail.
- `0xA1` status 68 / 69: steppers started / stopped; each step waits for 69.
- MPOS from the `0xD8` reply or the 100 ms `0xB0` STATUS_LITE.
- `0xB0` machine state: IDLE required to start; the Z step checks for SYSTEM_CTRL.

Example frame, set Z to 15.0 mm: `01 0A 00 13 02 00 00 70 41 FF`.

**Example values** (one Probe XYZ and one Probe Z):
- Z travel limit on this machine is `max_travel` Z = **−160** (stored negative), so the Z coarse
  search is `0x25` to Z −160, i.e. down. X / Y coarse targets are `min_travel` = 0.
- Feeds: coarse 250, fine 100 (mm/min); repositioning `0x25` moves carry feed 0 (controller default).
- `0x51` 6.35 (tool diameter) at start; block 54 × 54 × 15 (`probe` setting) → `0x13` Z 15.0,
  X and Y 57.17 (54 + 3.175).
- A touch ends with `0xA1 69` (steppers stopped) immediately followed by `0xA1 17` (probe success).
  `0xB4` (probe input) goes 1 on contact, 0 when it lifts; it also shows a hand-tapped probe.
- After every `0x13` the controller sends all nine work offsets as `0xA0` JSON
  (`{"msgType":"offsets","index":0..8,"value":[x,y,z,a]}`), then `0xB2` and `0xC2`.
- Work Z includes the tool length offset sent at connect with `0x52` (35.29 here):
  WCS Z = touch MPOS Z − 15.0 − 35.29 (−113.750 → −164.040).
- Repeatability: coarse vs. fine touch differed by 0.005–0.025 mm (Z), 0.016 (X), 0.005 (Y).
- In the Y step, the repositioning targets drift slightly from the arithmetic above (the
  "X −15 − tool diameter, Y +20 + r" move also changed Z by −0.94 mm, and the next one moved
  X +0.16 / Y −0.17); the coarse Y search sent X 360.000 / Z −117.91 while the tool was at
  X 360.032 / Z ≈ −119.7, and neither axis moved. Cause not known (RTS-X reading MPOS mid-move?).
  It doesn't affect the result, which comes from the touch position.

## A session: power on, home, jog, E-stop

- **Connect** (RTS-X start): `0x09` async off → raw `$I\n` → `0x01` IDENT, reply framed
  `0x01` `01 01 06 03` (firmware 1.6.3) → `0x52` tool diameter, `0x77` spindle length offset,
  `0xB2`–`0xBC` / `0xD0`–`0xD4` / `0x17` / `0x19` queries, `0x08` async on, `0x81 58`, `0x74 0.0`,
  then 39 × `0x82` (all settings, each echoed as an `0xA0` JSON `settings` message).
- **`0x82` order:** u8 setting number, u8 axis, 4-byte value. `17 00 | 00 00 7a 44` =
  setting 23, axis 0, f32 1000.0, echoed as `probe_speed 1000.000`; `0e 00 | 02 00 00 00` = int 2.
- **Polling:** `0xB0` every 100 ms (about 10/s both ways) the whole time; `0xA0` / `0xD3` (spindle
  current) arrive unasked.
- **Machine ready:** state 20 (SPINDLE_ERROR) until `0xD2` spindle state goes 0 → 1
  (the VFD started answering); then IDLE. RTS-X then sends `0x05` cycle stop,
  `0x03` abort, `0x40` MDI `>G54` (same as after an E-stop; `comm.controllers.rts.machine` does this too).
- **Output:** `0x30 03 01` (output 3 on) → reply `0xBA 08` = outputs bitmask (bit 3).
- **Homing is run by the Pi**, axis by axis (Z, X, Y), in system mode:
  1. `0x0A 01` (twice), state → SYSTEM_CTRL, mode 1.
  2. Per axis: `0x10 <axis>` then `0x20` fast seek (Z +165, X/Y −841 mm, feed 2000) → `0xA1 69`
     steppers stopped (switch hit) → `0x20` back-off 5 mm (feed 0) → `0x10 <axis>` + `0x20` slow
     re-touch 15 mm at feed 200 → `0xA1 69`. Mode is 5 while moving, 0 between moves.
  Never send `0x21` during this: it switches the controller to velocity-jog mode (mode 6) and the
  homing run fails with `0xA2` 249 "homing error"; the queued `0x20` seek then keeps running as a
  plain move that no switch stops (2026-11-23: Z ran ~128 mm into its top stop until a motor error).
  On any error during a routine, send `0x05` + `0x03` at once.
  3. `0x0B`. `0xBF` (home switches bitmask) and `0xBC` (homed flags, u8 × 4: Z, then X, then Y set)
     are polled along the way; the controller sends `0xA4` (13 bytes, byte 0 = axis being homed)
     about 4/s while homing (homing telemetry).
- **Joystick jog:** `0x24` f32 2500 (jog speed), then `0x21` every 40 ms with f32 × 4 axis
  velocities in −1..1, ending with all zeros. State SYSTEM_CTRL, mode 6, while moving; IDLE after.
- **Motor error (crash), stock RTS-X, 2026-11-23:** X homing seek with the X switch removed → X hit
  the end: `0xBE 01` (X), state → 9 MOTOR_ERROR, motion stops (RTS-X sends nothing). Tap Reset
  in the dialog → `0x07 00` → `0xBE 00`, `0xBC` all 0, state IDLE. No power cycle needed. A Z
  crash is `0xBE 08` and needs `0x07 03`; without it the Z servo stays faulted (commanded moves are
  reported done, but Z doesn't move).
- **Step jog past the travel (gDeck, 2026-11-23):** `0x20` Z +1 at Z machine 0 (top) → `0xA2` 4
  "travel exceeded" + `0xA6` text `+G1Z1.000F2500.000`, then state SYSTEM_CTRL mode 5 **forever**
  (no STEPPERS_STOPPED). RTS-X never gets there, because it clamps each step of a homed axis to
  [min travel, max travel] before sending. gDeck does the same, and on a rejected step drops the
  queue and sends `0x0B`. Also seen: the mode byte can stay 5 after the state is back to IDLE, so
  "jogging" = SYSTEM_CTRL **and** mode 5/6.
- **Status pushes when the host goes quiet (2026-11-24):** after a session that homed the machine,
  the controller pushes `0xB0` STATUS_LITE every ~242 ms (state byte sometimes 0 = TIMEOUT) whenever
  it has had no command for ~2 s; any command pauses them ~2.2 s (the tick already due still comes,
  ~0.2 s later). `0x09` doesn't stop them for good. After a power-up they're off. RTS-X's connect
  (`0x09`, 0.5 s, `$I`, read) reads a push as the `$I` reply and gives up ("No controller detected",
  no `0x01` sent): stock RTS-X started after gDeck had homed never connected. Fix:
  `launcher/hold_controller.py` sends `0x09` every 0.5 s from just before stock starts until RTS1
  has the port open (tested on the machine: connected at once). Arming condition not pinned down
  (homing in gDeck in both failures; a session without homing switched fine).
- **E-stop:** state → 10 (ESTOP); RTS-X sends `0x05` + `0x03`. On release the controller sends
  `0xBE` (motor errors bitmask) `08 08 08 00 02 04 08 00`, state → IDLE, and RTS-X repeats `0x05`,
  `0x03`, `0x40 >G54`. It doesn't re-home by itself.

## Open questions

- Full STATUS (`0x02`) record and the small `0xB3`–`0xDC` records.
- Whether firmware accepts `G38.x` in program lines.
- `0x18`'s argument order.
- Does a probing `0x25` move only the axis that searches (the Y search's X/Z targets were ignored)?
- Whether the controller accepts jogs while in SPINDLE_ERROR (gDeck allows them); what `0xB3`
  (0/1), `0xA4` bytes 1-12 and the `0xBE` bit order mean.
- What `0x80` returns. (`0x82` changes do **not** survive: after power-up the controller holds
  firmware defaults until the screen pushes its settings; see `comm/controllers/rts/settings.py`.)
