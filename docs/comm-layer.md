# Communication layer (`comm/`)

What our custom UI uses to talk to the controller. Python 3.11 stdlib only (the Pi's system Python;
no pyserial, so the link uses termios). It drives the owner's real controller (stock firmware since
2026-11-23); the automated tests use a fake one (`comm/controllers/rts/fake.py`).

## Layout (2026-12-01)

```
comm/
  state.py          gDeck's machine states / modes / axis names (all controllers map onto these)
  params.py         Setup > Parameters: the routines' distances / speeds / time limits (defaults =
                    the old constants); value(key, settings), or the process-wide copy
  link.py           USB serial transport: find_port(usb_ids), SerialLink, TraceLink (debug log)
  gcode/            controller-neutral G-code: parse, modal state, preprocess, toolpath,
                    G-code -> G-code rewrites (drill cycles, G52) in extensions/
  routines/         probing, hole / rod center, tool setter, tool change, retract: G-code only
  controllers/
    __init__.py     registry: get(name), gcode_layer(name); the face every controller has
                    (USB_IDS / find_port, connect_plan, SPINDLE_MODES, home_ends, trace_lines, ...)
    rts/            stock RealTime firmware: machine, protocol, fake, settings, dialects/,
                    g10_offsets (G10 -> opcodes), routine_gcode (routine lines -> opcodes), homing
    grblhal/        generic grblHAL: machine, protocol, fake, settings, trace, dialects/
    dfu.py, firmware.py   STM32 ROM DFU client; switching firmware (stock restore)
```

Each controller's `gcode_layer()` is `comm.gcode.GcodeLayer(its dialect, its own extensions)`.
Every check of G-code goes through the selected controller's layer: the connected machine's
`machine.gcode`, or `ui/controller.py` from the Setup > Preferences > Controller firmware setting
when nothing is connected (file info, preview, macros, job G-code, the web page). So the same file
can pass on grblHAL (native `#` variables, G38, G92) and fail on stock firmware.

**Nothing outside `comm/controllers/` knows which controller or machine it is** (owner,
2026-12-03). The UI, `comm/gcode/`, `comm/routines/` and `comm/state.py` use the registry's face
only; firmware quirks are dialect flags (`split_t_m6`, `feed_after_m6`), and routines take Z's top
and bottom from the travel settings (`Routine.z_top()`, +Z up). The computer gDeck runs on (screen,
touch panel, power-off, web ports) is `host/` (`host/__init__.py`), chosen with `GDECK_HOST`; the
Redline installer sets `redline-pi`.

## Two rules

1. **All G-code knowledge lives in `comm/gcode/`** (controller-neutral) **and in each controller's
   own translation** (`comm/controllers/<name>/`). Nothing else parses or writes G-code.
2. **The UI speaks G-code** wherever LinuxCNC's UIs do. The G-code layer turns it into native lines
   or opcodes. Only the things that aren't G-code in LinuxCNC either go straight to opcodes.

```
UI ──G-code──▶ Machine.mdi() / Machine.run()
                   │
                   ▼
        comm.gcode.GcodeLayer          parse → modal state → native?  ──yes──▶ Line("G0X10")
                   │                                              │
                   │                                              no
                   │                                              ▼
                   │                          extensions/<feature>.py ──▶ Sync, Command(opcode) ...
                   ▼
        Machine executor  ── Line → 0x40 (MDI) / 0x41 (stream, ACK/NACK)
                          ── Sync → wait until motion done   ── Command → raw opcode frame
UI ──real-time──▶ Machine.cycle_start/feed_hold/abort/jog_*/home/overrides ──▶ opcode
```

## UI action → what it sends

Modelled on LinuxCNC (Axis/gmoccapy send these as MDI).

| UI action | Sent as | Firmware 1.6.3 |
| --- | --- | --- |
| Zero axis / touch off to a value | `G10 L20 P0 X0` | extension → `0x13` |
| Edit a work offset | `G10 L2 P<n> X..` | extension → `0x18` |
| Select WCS | `G54`..`G59` | native (MDI) |
| Go to work / machine origin | `G90 G0 X0 Y0`, `G53 G0 Z0` | native (RTS-X does the same) |
| Units | `G20` / `G21` | native |
| Spindle | `M3 S<rpm>` / `M4` / `M5` | native |
| Coolant / outputs | `M7` `M8` `M9`, `M64/M65 P<n>` | native |
| Probe | `G38.2 ...` | **not yet**: rejected until an extension exists |
| Run a program | each line through the layer, whole file checked first | native + extensions |
| Cycle start / feed hold / abort | not G-code (LinuxCNC: `auto(RUN)`, `pause`, `abort`) | `0x06` `0x04` `0x03` |
| Jog, home, feed/spindle override | not G-code (LinuxCNC: `jog`, `home`, `feedrate`) | `0x20`/`0x21` + `0x24` speed, `0x10`, `0x14`-`0x1B` |

## Removing a custom feature when RealTime adds it

`comm/controllers/rts/dialects/rts-<firmware>.json` lists what the firmware does natively. An extension only
runs for claimed codes that are **not** in `native`. When a firmware release adds, say, G10:

1. Copy the newest dialect file to `rts-<new>.json`, add `"G10"` (and its words, e.g. `"L"`) to it.
2. The `g10_offsets` extension is no longer used on that firmware; lines go to the controller as is.
   (`NativeWins` tests in `comm/tests/test_comm.py` cover this rule.)
3. Once no supported firmware needs it, delete `comm/controllers/rts/g10_offsets.py` and its entry in
   `EXTENSIONS` (`comm/controllers/rts/dialect.py`).

`<controller>.gcode_layer().describe()` reports which extensions are active for that firmware.

## Adding a feature

A feature that is plain G-code rewriting (works for every controller): a module in
`comm/gcode/extensions/`, listed in `MODULES`. A feature that needs one controller's own commands:
a module in that controller's package, listed in its `EXTENSIONS`. Either way: `CLAIMS = {...}`,
`translate(block, state, dialect)` returning actions, a docstring (what, how, differences from
LinuxCNC, what's unverified), and tests. If it moves the machine or changes offsets: air-cut test with the spindle
unplugged before real use.

**Rewriting extensions** (`REWRITE = True`; `comm/gcode/preprocess.py`, 2026-11-25): instead of
actions, `rewrite(block, track, dialect)` returns plain G-code lines that replace a program line
before translation; `continues(block, track)` takes later lines too (modal codes like drill cycles)
and `post(block, track)` may change every outgoing line (G52). `track` follows units, distance mode,
plane, work offset, feed and the position (program coordinates, mm). `GcodeLayer.expand(lines,
macros)` runs this and also adds the job G-code (start / before and after each M6 / end, modes put
back after each block); `translate_program` and the toolpath (preview, travel check) both use it.
Each produced line keeps its file line number (`N` on the wire), and errors in job G-code say which
block and line. Rewriting extensions refuse MDI. Now: `canned_cycles` (G73 G81 G82 G83 G85 G89, G80,
G98 / G99) and `g52_local_offset` (G52).

`#` parameters and `[expressions]` (2026-12-05, `comm/gcode/ngc.py`, firmware without NGC only:
grblHAL gets them as written): `expand` works each line out in order before rewriting, so the
preview, drill cycles and G10 see plain numbers. A line that reads the machine (current position,
active work offset) becomes a Src with `deferred`; `translate_program` preflights it with 0 for the
unknown values and emits `actions.Deferred`. The executor, on reaching it, waits until everything
before has finished (`sync`), asks for WCS_OFFSETS_LITE + STATUS_LITE again, then resolves and
translates the line with the modal state of that point and splices the result into the queue. A
line that only reads parameters set by earlier run-time lines resolves without waiting. Run-time
lines can't be drill cycles or run under G52. A resolve error stops the job (cycle stop + abort,
`error` event with `code=None`). MDI keeps its own parameters (`GcodeLayer.mdi_params`).

Planned: G92 / G92.1 (owner reports firmware G92 doesn't work), G38.2 probing (Pi-driven), G43
tool length, O-word subroutines / loops / if (`ngc.py` refuses them).

## Controller settings

Not G-code (LinuxCNC keeps these in INI/HAL, not MDI either). `Machine.set_setting(key, value,
axis=None)` takes a gDeck store key and the store's value; each controller maps it (stock: `0x82`
with `settings.KEY_NUM` / `to_wire`; grblHAL: the `$` lines that change). Refused while busy or
moving. `Machine.stepper_drivers` says whether stepper-only settings apply. Stock: `Machine.request_settings()` sends `0x80` (also on
`start()`); JSON `settings` replies land in `Machine.controller_settings` and as
`on_event("setting", key=, value=)` with our store's key names. IDENT's hardware type goes to
`Machine.hardware`. Numbers, enums and JSON names: `comm/controllers/rts/settings.py`. The Settings screen is the
only user: `docs/custom-ui.md`.

## Executor behaviour (`comm/controllers/rts/machine.py`)

- Single-threaded: the UI calls `poll()` every ~10 ms. STATUS_LITE is requested every 100 ms.
- MDI and jobs need state IDLE; `run()` translates the whole program first and refuses it with every
  error listed (nothing sent).
- Streaming: one `0x41` line at a time, wait ACK, resend on NACK; Cycle Start after `PREBUFFER` lines
  or before a Sync; STARVED mid-stream → buffer again, Cycle Start again (as RTS-X).
- `Sync` (before an offset change): Cycle Start if needed, then wait for two consecutive IDLE/STARVED
  reports; then the opcode commands run; streaming resumes.
- `Deferred` (a `#` parameter line that reads the machine): like Sync, then fresh position +
  offset replies (2 s limit), then resolved into lines / commands.
- A controller error code stops sending and reports the line.

## Status the UI reads

`Machine.status` (STATUS_LITE every 100 ms: state, system mode, machine position in mm), plus every
500 ms `Machine.homed` (`0xBC`, per axis) and `Machine.work_offset` (`0xB2`, active offset, mm). Work
position = machine position - offset. UNITS_LITE and CURRENT_WCS update `Machine.modal` when no job
runs. Decoding: `docs/protocol.md`. Events: `offsets`, `homed`, `done` (`job=` 'mdi' or
'program').

## Pi-driven routines (`comm/routines/`)

On the stock firmware, homing, probing, tool setting and manual tool changes run on the Pi: gDeck
puts the controller in a system mode (`0x0A`), moves it step by step (`0x25` move to machine position,
`0x20` move by a distance) and reads back STEPPERS_STARTED / STOPPED, probe and tool setter status codes, home
switches (`0xBF`) and machine position (`0xD8`), with a timeout per step.

| Module | Notes |
| --- | --- |
| `probing.py` | Z / XYZ from any corner, block or workpiece; no rotary modes |
| `hole.py` | Hole center: X, Y, X wall touches inside a hole, sets X0 Y0 at its center |
| `rod.py` | Rod center from the outside: touches the top, then X, Y, X sides; sets X0 Y0 at its center |
| `center.py` | Center from points marked by hand: circle fit, and setting X0 Y0 there without moving |
| `toolset.py` | tool length (0x52) or spindle reference (0x77, keeps work Z) |
| `toolchange.py` | two user waits (`waiting`: clear / change); skips measuring without a tool setter |

Homing isn't here: each controller has its own (`machine.homing_routine()`). On stock it's
`comm/controllers/rts/homing.py`: Z, X, Y (A), where switch hardware checks the
switches and stepper hardware the homed flag, with a timeout per move. grblHAL homes itself (`$H`).

**They speak G-code** (2026-11-30), like the rest of gDeck: `Machine.routine_gcode(line)` with
`G53 G0/G1` (machine-position moves), `G91 G0/G1` (relative), `G38.3` (probing; the routine picks
the probe or tool setter input with `select_probe()`), `G10 L20 P0`, `G43.1`, `M3/M4/M5`. On stock,
`comm/controllers/rts/routine_gcode.py` turns each line into exactly the frames RTS-X sends in system mode
(0x25 / 0x20, 0x60 / 0x61 + move, 0x13, 0x52, 0x74 + 0x71 / 0x72, 0x73; the frames were checked
byte for byte against the pre-change recordings of every test). grblHAL runs the lines as written.
What has no G-code stays a Machine call: `routine_mode()` (system mode), `select_probe()`,
`request_position()`, `refresh_spindle()` / `refresh_offsets()` / `refresh_tool_offset()`,
`set_spindle_reference()`, `set_tool_diameter()`. Homing's switch handling (stock only; grblHAL
homes with `$H`) still sends its own frames.

`Machine.run_routine(r)` starts one (idle required, except the M6 tool change during a job);
`Machine.poll()` steps it every 100 ms; it ends with `routine_done(name, ok, message)` and leaves
system mode (`0x0B`). `Machine.abort()` aborts it. All of them move the machine: air-cut test first.

## Other Machine additions (2026-11-15)

- Listeners (`add_listener`) besides `on_event`; events added: `state`, `outputs`, `home_switches`,
  `mpos`, `tool_select`, `toolset_result`, `toolchange_request`, `probe`, `toolset`, `steppers`,
  `routine_start`, `routine_done`.
- Streamed lines carry `N<source line>` like RTS-X's preprocessed files; `current_line` (0xD7) is
  polled during a program.
- `feed_hold()` / `resume()`: while held, streaming never sends Cycle Start.
- `set_jog_speed(force=True)` re-sends 0x24 even if unchanged; jog and 0x24 are refused while a
  program or routine runs.
- `MANUAL_OK` states (IDLE, SPINDLE_ERROR, STARVED with no job) allow MDI, jogging and routines:
  the spindle not answering doesn't block moving the axes (owner's decision).
- Outputs (`set_output`, 0x30 / 0xBA), spindle on/off/release (0x70-0x74), tool offset (0x52),
  overrides (0xB1), spindle state / speed (0xD2 / 0xD3).
- M0 (2026-11-25): an acked M0 line is remembered; PAUSE_STARTED (`0xDC`), or STARVED with such an
  M0 outstanding, sets `m0_pause` = (line, message from `Program.messages`) and emits `m0_pause`.
  Streaming then never sends Cycle Start and a pending Sync doesn't count as drained; `resume()`
  clears it (emits `m0_resume`). TODO(hw): the real controller's state at M0 (RTS-X expects STARVED
  or HOLD) and that PAUSE_STARTED comes for streamed lines.
- `spindle["load"]`: % from SPINDLE_CURRENT (`0xD3`) bytes 2-3 (|torque| / 10, as RTS-X).
- G-code layer: `T3 M6` is sent as `T3` then `M6`; the last F word is re-sent after an M6 (RTS-X
  does this); `comm/gcode/toolpath.py` builds the preview / size / time estimate.

## Unverified (TODO(hw) in the code)

- That `0x13` changes the stored active offset and `0x18` uses LinuxCNC's sign convention.
- "Drained" detection, prebuffer size, MDI completion (may finish early for an MDI that never leaves IDLE).
- MPOS units when the controller is in G20; decoding of the units (`0xBB`) and current WCS (`0xC2`) replies,
  so `Machine.modal` starts as G21 / G54 instead of reading the controller.
- `start_line > 1` doesn't yet replay modal state (units, WCS, feed, spindle) before the first line.

## grblHAL backend (`comm/controllers/grblhal/`, `comm/controllers/rtsce/`)

`comm/controllers/grblhal/` is grblHAL on any board and knows no board: no USB IDs, outputs from
aux port 0, faulted motors from grblHAL's `$SDS` (`[MOTORFAULT:…]`). It isn't in the registry by
itself (no generic board tried yet). `comm/controllers/rtsce/` (setting value `rtsce`) is
RealTime's RTS-CE: its dialect without NGC (gDeck works out `#` lines, as on stock), the tool setter as grblHAL probe `P1` (from `$I`'s `PROBES=`, generic), outputs from aux
port 0, a `$I` check for `[PLUGIN:RTS-CE …]` and its `$RTS` report. `GrblMachine` has the same interface as `Machine` (the
setting Setup → Preferences → Controller firmware picks one at connect). Text protocol with Grbl
character-counting streaming, real-time bytes for hold / resume / overrides / jog cancel, and the
grblHAL dialect (`controllers/grblhal/dialects/grblhal.json`), so G10 / G38 / G92 / drill cycles are native.

## Tests

```bash
python3 comm/tests/test_comm.py
```

```bash
python3 comm/tests/test_grbl.py
```

```bash
python3 comm/tests/test_rtsce.py
```

```bash
python3 comm/tests/test_params.py
```

```bash
python3 comm/tests/test_dfu.py
```

```bash
python3 comm/tests/test_preprocess.py
```
