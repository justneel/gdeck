# gDeck

A touchscreen app that runs a CNC router: jogging, probing, tool changes, job files and a live 3D view.
The first supported machine is the **Onefinity with the Redline controller**, where gDeck installs next
to the stock RTS-X app. "Redline" means the controller hardware; the software is only called gDeck.

- The **controller box** (RTS-1 / RTS-2) parses G-code and plans motion itself. The **touchscreen** is a
  Raspberry Pi that talks to it over USB serial.
- Package `comm/`, Pi install folder `gdeck/`, config `~/.config/gdeck`, environment variables `GDECK_*`.

## What doesn't belong in this repo

- **RealTime CNC's files** (app, firmware, update files, flash backups) are copyrighted. Never commit
  them (see `.gitignore`). Scripts take the official update file as an input path.
- **Analysis of RealTime's software** doesn't belong here either: not in files, commit messages, pull
  requests or issues. The only exception is `docs/protocol.md`, the USB protocol gDeck needs.
- Private details of one machine or network (addresses, accounts, serial numbers). Use
  `CLAUDE.local.md` and `tools/pi.local`, which are git-ignored.

## Feature list

`README.md` is the public feature list. Update it in the same change whenever a feature is added,
removed or changed. No test status, dates or development notes in it. Its screenshots (`docs/img/`) come
from `python3 ui/tests/render_readme.py docs/img`; render them again when a screen it shows changes.

## Layout

- `comm/`: communication layer (stdlib only, Python 3.11). See `docs/comm-layer.md`.
  - Controller-neutral: `comm/gcode/` (parsing, modal state, G-code to G-code rewrites, toolpath),
    `comm/routines/` (G-code only), `comm/state.py` (gDeck's states and names), `comm/link.py`,
    `comm/params.py` (Setup → Parameters).
  - `comm/controllers/<name>/`: one package per controller: `rts` (stock firmware), `rtsce` (RealTime's
    open-source RTS-CE, on top of `grblhal`). `grblhal` is generic grblHAL and knows no board. The
    registry is `comm/controllers/__init__.py`. A new controller = a package + one registry line.
  - `comm/controllers/firmware.py`, `dfu.py`: which firmware is on the controller, and putting the stock
    one back.
- `ui/`: the touchscreen app (GTK 3, the Pi's system Python 3.11, no extra packages). See
  `docs/custom-ui.md`. The web page and API are in `ui/web/` (`docs/web-ui.md`).
- `host/`: the computer gDeck runs on (screen, touch panel, power-off, web ports), one profile per kind,
  chosen by `GDECK_HOST`.
- `launcher/`: startup selector (Stock RTS-X / gDeck), cron runner, one-time settings import, uninstall.
  See `launcher/README.md`.
- `tools/build_injector.py`: turns an official update file or an installed `RTS1/` folder into one that
  also installs gDeck, with the official files byte-identical. Read `docs/install.md` first.
- `tools/dfu-jump/`: source, build script and emulator test of `comm/controllers/dfu_jump.py`, the small
  program that installs grblHAL without the controller's SW1 button.
- `tools/pi.sh`: deploy to a Pi over SSH and drive gDeck there (`ui/remote.py`).
- `docs/protocol.md`: USB protocol between the touchscreen and the stock firmware.
- `docs/bed-holes.md`, `examples/bed-holes/`: the hole file.

## Design decisions

- **Outside `comm/controllers/` and `host/`, nothing knows Onefinity, Redline or RTS-X.** `ui/`,
  `comm/gcode/`, `comm/routines/` and `comm/state.py` use the controller registry's face and dialect
  flags. The only machine list in `ui/` is the presets (`ui/settings/presets.py`). Install and update
  code stays out of `ui/`.
- **The UI sends G-code** (LinuxCNC style: zero = `G10 L20 P0 X0`). Only jog, home, hold, start, abort and
  overrides go straight to the controller. Stock's package translates what its firmware doesn't take.
- **Every G-code check uses the selected controller's layer** (files, preview, macros, job G-code, MDI,
  jobs): a file can pass on one controller and fail on another.
- **gDeck's settings are its own.** It never reads RTS-X's files. The installer copies RTS-X's settings
  once at the first start (`launcher/import_stock.py`). The stock controller forgets its settings at
  power-off, so gDeck pushes them on every connect. Motion stays off until they're confirmed.
- **Stock RTS-X stays fully stock**, including its own updates.
- **RTS-CE replaces RealTime's bootloader.** Choosing Stock at the selector must restore RealTime's
  bootloader and firmware before RTS-X starts.
- Logic goes in non-GTK modules, so it's unit-tested; GTK files only lay out. Controller polling runs on
  its own thread (`ui/mainlock.py`, one lock). Screen code must never wait in a loop for the machine.
- New tunable numbers go in `comm/params.py`, not in constants.
- The web page can hold and abort a job. Nothing on it can start motion.
- Buttons: negative on the left, positive on the right and green.
- Not supported: automatic tool changers and a rotary (A) axis (hidden by `ui/features.py`), `G92`, and
  starting a job from the middle of a file.
- "Account for workpiece alignment" in the docs is called "stock rotation" in the app and code.

## Safety rules

- Test tools never send motion, settings, file-write or bootloader commands on their own.
- Anything that changes motion or offsets gets an air cut with the spindle unplugged before real use.
- Keep a path back to stock: the official update file reinstalls through the same menu, and the official
  SD-card image is the last resort.
- Don't claim that something works on the machine unless it ran there. A fake controller isn't hardware.

## Tests

Run each file by itself, for example `python3 comm/tests/test_comm.py`. The files are
`comm/tests/test_*.py`, `launcher/tests/test_*.py` and `ui/tests/test_*.py`. The UI tests need GTK 3 and
PyGObject. The `render_*.py` scripts draw the real screens offscreen as PNG files.
