# Custom UI (`ui/`)

Our touchscreen app, started by the launcher's "Custom UI" choice (`rcnc/ui/run.sh`). GTK 3 on the
Pi's system Python 3.11 (no extra packages), full screen, portrait 1080×1920. Talks to the controller
only through `redline/` (`docs/comm-layer.md`). Status 2026-11-15: Machine (home) screen + Settings
screen, tested headless and rendered offscreen against the fake controller; **not run on the Pi yet**.

```
ui/
  app.py              window, pages, Exit menu, controller connection (polls every 10 ms)
  navbar.py           bottom nav: Machine, Run, Probe, Files, Tools, Setup, icons drawn with cairo
                      (no icon theme needed on the Pi); placeholder page for screens not built yet
  widgets.py          CSS, number pad, keyboard, message/confirm popups (overlays in the window)
  run.sh              launcher entry point: cd rcnc/ && python3 -m ui.app
  settings/
    store.py          ~/.config/rcnc/settings.json: RTS-X's keys, units and defaults
    rtsx_import.py    reads RTS-X.conf (QSettings INI, @Variant blobs) without Qt, read-only
    editor.py         what each control does: checks, unit conversion, which 0x82 it sends (no GTK)
    presets.py        Load Defaults: RealTime's preset files, read from the installed RTS1/
    screen.py         the GTK screen (layout only)
  machine/
    logic.py          Machine screen behaviour: readiness, positions, zero/go/park, jogging (no GTK)
    screen.py         the GTK screen (layout, step pad, drag joystick and sliders)
  tests/              test_settings.py, test_machine.py (headless); render_settings.py,
                      render_machine.py (GTK offscreen, PNGs)
```

## Navigation

A bar of six tabs along the bottom of every screen: **Machine** (home), **Run**, **Probe**, **Files**,
**Tools**, **Setup** (the Settings screen). The selected tab is lighter with a green top edge. Run, Probe,
Files and Tools are placeholders ("Not built yet") for now. Switching away from Machine stops any jog.

## Machine screen (home)

The screen the UI opens on. Design and the reasons for it: `docs/ui-research.md`.

- **Top bar:** state (Ready / Not ready / Jogging / E-stop ...), work offset and units, connection, Exit
  (back to the selector, or reboot).
- **Before you can cut:** shown until everything is OK. Checks: controller connected, E-stop released,
  motors OK, spindle answering (VFD), machine homed. Failed checks say how to fix them.
- **Positions:** work and machine position per axis (A only with a rotary axis). Work = machine minus
  the active offset (`0xB2`), "?" until that axis is homed (`0xBC`), as RTS-X shows it.
  Zero = `G10 L20 P0 X0`, Go 0 = `G90 G0 X0`, Park = `G53 G0 Z0` then `G53 G0 X0 Y0`. These need the
  machine homed and idle; the confirm prompts follow the Preferences settings.
- **Jog, Step mode:** arrows with diagonals, Stop in the middle, Z column (A with rotary). Step sizes
  are the jog distances from Settings; each tap moves one step. Speed: Settings jog speed 2.
- **Jog, Joystick mode:** like RTS-X's analog jog. Drag the XY stick or the Z / A sliders; deflection
  is sent as a -1..1 fraction (`0x21`) of the top speed (`0x24`): Slow / Medium / Fast = Settings jog
  speeds 1-3. Letting go sends zero. Moves only start when the stick is touched on the pad itself.
- Before homing, jogging works but every jog is capped at Slow.
- **Macros** section under the jog area: placeholder buttons (Macro 1-3, + Add) for now; each says
  macros aren't hooked up yet.
- **Not done yet:** homing (RTS-X homes with its own Pi-side routine; the Home
  buttons say so), macros behind the Macros button, the current tool in the top bar.

## Settings screen

Same tabs and fields as RTS-X 1.6.3, same validation messages:

| Tab | Fields | Where it lives |
| --- | --- | --- |
| General > Preferences | confirm prompts (origin, WCS zero, delete), power-up units | Pi |
| General > Probe | XYZ and rotary probe speeds, block dimensions | Pi |
| General > Jogging | 4 jog speeds, metric and imperial jog distances | Pi |
| I/O | input invert (8) | controller (`0x82` #28) |
| I/O | output labels (4) | Pi |
| Tool > General | tool change mode, tool setter enable | controller (#16, #19) |
| Tool > General | tool setter position and speeds, manual change position | Pi |
| Tool > Easy ATC | ATC 1-4: slot X/Y, heights, feed, RPMs, sensor input, third strike | Pi |
| Spindle | mode, delay, PWM frequency / max | controller (#14, #15, #20, #21) |
| Motor (X/Y/Z/A) | reversed, microstepping, resolution, velocity, acceleration, travel, home position, currents, rotary enable | controller |
| Motor (X/Y/Z/A) | homing speeds, stall thresholds | Pi (used when homing) |
| Defaults | 9 Onefinity presets | both |

- **Controller-held settings** are sent with `0x82` the moment they change (as RTS-X) and are read
  back from the controller's JSON replies, which overwrite our copy. Both UIs see the same values.
  Editing them needs a connected, idle controller; otherwise the controls are greyed out.
- **Pi-side settings** are ours alone. On first start they are copied from RTS-X's
  `~/.config/RealTime CNC/RTS-X.conf`; after that the two UIs keep separate copies. RTS-X's file is
  never written.
- Values are stored in mm (and mm/min, mm/min²); shown in the controller's G20/G21 units like RTS-X.
  Motor "Toggle Time Units" switches per-minute / per-second.
- Microstepping, driver currents and stall thresholds show only when IDENT reports stepper hardware.
- Load Defaults asks first, checks the whole preset file before sending anything (RTS-X sends axis
  by axis and can stop halfway), and skips stepper-only settings on other hardware.

Not here yet: RTS-X's **Network** and **Joystick** tabs, and the **tool setter / RapidChange setup
wizards** (they move the machine; they need the jog and probing screens first).

## Unverified (needs the machine)

- Machine screen: that `0xBC` / `0xB2` / `0xBB` / `0xC2` replies decode as RTS-X reads them; that the
  controller allows jogging before homing; jog speeds in G20; how often RTS-X polls offsets / homed.
- **Jogging, zero, go-to and park move the machine: air-cut test with the spindle unplugged first, and
  check that letting go of the joystick (or the screen losing the touch) stops it.**

- That the controller answers `0x80` with the JSON settings, and in what shape (`TODO(hw)` in
  `redline/settings.py`). Until it does, the Motor tab shows our stored copy.
- Which IDENT form firmware 1.6.3 sends (text or binary with hardware type).
- Whether `0x82` changes survive a power cycle (RTS-X never sends `0x83`).
- **Any change to motor settings or a preset changes how the machine moves: home it and air-cut test
  with the spindle unplugged before real use.**

## Run and test

```bash
python3 ui/tests/test_settings.py
```

```bash
python3 ui/tests/test_machine.py
```

```bash
/opt/homebrew/bin/python3.14 ui/tests/render_machine.py <out_dir>
```

```bash
/opt/homebrew/bin/python3.14 ui/tests/render_settings.py <out_dir>
```

The render script drives the screen offscreen with the fake controller (number pad, keyboard, a
refused value, a preset, offline mode) and saves a PNG per tab. It uses `work/` (factory RTS-X.conf,
unpacked RTS1 presets) when present. Desktop run: `python3.14 -m ui.app --fake --settings-dir /tmp/x`
(needs `RCNC_RTS1_DIR=work/1.6.3/unpacked/RTS1` for presets).
