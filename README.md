# gDeck

gDeck is a touchscreen app that runs a CNC router: jogging, probing, tool changes, job files, and a
live 3D view of the cut. It's built for a portrait touchscreen mounted at the machine, and it brings
features from industrial controls to hobby machines.

gDeck isn't tied to one machine. The screens, probing routines, and G-code tools don't depend on the
controller, and each supported controller firmware is a separate package. The first supported machine
is the Onefinity with the Redline controller. See [Supported controllers](#supported-controllers).

<p align="center">
  <img src="docs/img/run.png" width="31%" alt="Run screen with a job in progress and a 3D toolpath">
  <img src="docs/img/machine.png" width="31%" alt="Machine screen with positions and jog controls">
  <img src="docs/img/probe-route.png" width="31%" alt="Animated preview of a probing route">
</p>

<p align="center"><em>All screenshots show the real app running a sample job on its built-in simulated controller.</em></p>

## Advanced features

Many hobby CNC apps leave out these features, or need macros, add-ons, or a custom post processor to
get them. In gDeck, they're built in.

### Account for workpiece alignment

Your workpiece doesn't need to sit square on the table. Touch two points along any edge, and gDeck measures the angle and turns the whole job to
match, including the preview and the travel check. You don't need to reposition the workpiece or
change the file.

### See how hard the spindle worked

After a cut, color the toolpath by spindle load, from green to red, to find where the job pushed the
bit too hard. You can also set a load limit: when the load stays above it, gDeck pauses the job and
can raise the bit and stop the spindle. When you resume, the spindle returns to speed before the bit
goes back into the cut. These features need a spindle that reports its load.

<p align="center">
  <img src="docs/img/stock-rotation.png" width="31%" alt="Measured workpiece angle of 1.2 degrees">
  <img src="docs/img/spindle-load.png" width="31%" alt="Toolpath colored by spindle load">
  <img src="docs/img/travel-check.png" width="31%" alt="Warning that a job leaves the machine's travel">
</p>

### Catch a job that doesn't fit before it starts

When you load a file, gDeck compares it with the machine's travel, using your work zero and tool
length. If the job doesn't fit, gDeck names the axis, shows how far past the end it goes, and doesn't
let the job start.

### Keep the bit clear of your hold-down screws

If your bed has threaded holes, gDeck can draw them in the 3D preview. Tap a hole to mark a screw, and
gDeck checks the loaded job against the screw heads, using each bit's size, and warns you before the job
starts. You can also tap a hole to create a job that drills or bores it. For the hole file format, see
[Bed holes](docs/bed-holes.md).

### Finish a cut that didn't go all the way through

**Deeper final pass** creates a file that repeats only the lowest pass, deeper by the amount you enter.
It keeps the original tool, feeds, and lead-ins, so you don't need to go back to your CAM software. It
works with flat, constant-depth passes.

### Restore rapid moves

Fusion for Personal Use writes rapid moves as slow feed moves. gDeck finds the moves that can't be
cutting and runs them as rapids again. Your original file doesn't change.

### Return to the job around your clamps

When you jog away to change a bit between files, gDeck remembers the path. **Go to start** follows the
same path back, with heights corrected for the length of the new tool.

### Use G-code that your controller doesn't support

gDeck translates these features into moves that the controller understands, so they work even when the
firmware doesn't have them:

- **Drilling cycles:** `G73`, `G81`, `G82`, `G83`, `G85`, and `G89`
- **Offsets and rotation:** `G52`, `G68`, `G69`, `G10 L2`, and `G10 L20`
- **Variables and math:** `#1`, `#<depth>`, `[expressions]`, and functions such as `SIN` and `SQRT`

### Connect it to your shop

A JSON API and a live event stream let Home Assistant or your own scripts follow a job, send an alert
for a tool change, or switch an output while no job is running.

## All features

### Run jobs

- 3D preview that you can orbit, pan, and zoom by touch. Colors show the type of move, and finished
  cuts turn gray.
- Show each cut as wide as the bit, to see which material the job removes.
- Show your stock in the 3D preview. gDeck reads its size and zero position from the file's
  `STOCK/BLOCK` comment, or you can enter them. If a cut goes too far below the stock, gDeck warns you.
- Move the job on screen: drag it with its stock over the bed holes, and gDeck highlights the holes
  where a screw stays clear of every cut. Then use that position as the X and Y zero.
- Place the stock without probing: the bit moves to three points at the edges of the planned position,
  one tap at a time, and you slide the stock against it.
- Use your saved zeros for both: slide the job along a fence, and use the fence as the stop for its edge
  of the stock.
- Progress, time left, spindle speed and load, and feed and spindle overrides.
- `M0` pauses that show the message from your program on a full-screen card.
- Your own G-code at the start and end of every job, around tool changes, and after an abort. For
  example, raise a dust boot before each tool change.
- Options to run a job without the spindle or coolant for an air cut, and to delete a file after it runs.

### Probe

- X, Y, and Z from any of the four corners, or one axis at a time.
- A probe block, or the bit directly on a conductive workpiece.
- Hole center, or the center of a rod from the outside, with the measured diameter.
- Hole and rod center by hand, for wood and other materials that don't conduct: a guide has you mark
  four points where the bit just touches.
- An animation of the route before anything moves.
- The loaded tool's diameter, filled in from your tool list.

### Change tools

<p align="center">
  <img src="docs/img/tool-change.png" width="31%" alt="Guided tool change card">
  <img src="docs/img/tools.png" width="31%" alt="Tool list with cutting time">
  <img src="docs/img/files.png" width="31%" alt="Job files on the touchscreen">
</p>

- Guided manual tool changes for `M6`: gDeck moves to the change position, tells you which bit to
  install, measures it, and returns to the job.
- Tool setter support, with a setup wizard.
- A tool list with names and diameters. Tool numbers are optional.
- Cutting time for each tool, so that you know when a bit is due for replacement.

### Manage files

- Folders, USB sticks, and a trash that you can restore files from.
- A network drive for your job files that you can open from Finder on a Mac.
- A prompt to reload when a new version of the open file arrives.

### Watch from a browser

<p align="center">
  <img src="docs/img/web.png" width="62%" alt="Web page with live job status and toolpath">
</p>

- Live status, positions, spindle load, and toolpath on a phone or computer.
- An on-page alert and a sound when the machine needs you.
- Upload, organize, download, and restore job files.
- **Hold** and **Abort** for the running job. Nothing on the page can start motion.

### Jog and set up the machine

- Step or joystick jogging on the screen, and gamepad support with configurable buttons.
- Manual G-code entry (MDI) with a G-code keypad and history, plus 12 macros.
- Work offsets `G54` to `G59`, with zero, go to zero, and home for each axis.
- Saved zeros: name the X or Y zero of a fence or stop that always goes back to the same place, and
  set it again without probing.
- A checklist of what's left to do before you can cut.
- Parking near home before shutdown, optional homing at power-on, and automatic power-off when idle.
- About 45 adjustable parameters for probing, homing, drilling, and time limits.
- Help for any button when you press and hold it.

### Update gDeck

- Check for a new version and install it from **Setup** > **Updates**, with the release notes on screen.
- Choose stable releases or the newest development version.
- Go back to the version you had before. If a new version doesn't start, gDeck goes back by itself.

## Supported controllers

| Controller firmware | Status |
| --- | --- |
| RealTime CNC stock firmware (Onefinity Redline) | Supported. The default. |
| [RTS-CE](https://github.com/RealTime-CNC/rts-ce), RealTime CNC's open-source grblHAL firmware | Supported. Select it in **Setup** > **Preferences**. |
| Other grblHAL boards | Not available yet. gDeck includes a general grblHAL layer to build on. |

To use gDeck on another machine, its controller firmware needs a package in
[`comm/controllers/`](comm/controllers/). The package covers the connection, settings, and G-code that
are specific to that firmware. The rest of gDeck stays the same. For details, see the
[communication layer](docs/comm-layer.md).

gDeck doesn't support automatic tool changers, a rotary (A) axis, `G92`, or starting a job from the
middle of a file.

## Try it without a machine

gDeck includes a simulated controller, so you can explore the app on a computer. You need Python 3.11
or later, GTK 3, and PyGObject. From the root of this repository, run the following command:

```bash
python3 -m ui.app --fake --no-web --scale 0.4 --settings-dir /tmp/gdeck
```

## Install on an Onefinity Redline

There's no installer in this repository yet. gDeck is meant to run next to the stock RTS-X app without
changing it. After gDeck is installed, it can update itself from the
[releases](https://github.com/justneel/gdeck/releases).

## Learn more

| Topic | Where to look |
| --- | --- |
| The app and its screens | [`docs/custom-ui.md`](docs/custom-ui.md) |
| Web page and API | [`docs/web-ui.md`](docs/web-ui.md) |
| Controller packages and G-code translation | [`docs/comm-layer.md`](docs/comm-layer.md) |
| Switching the controller firmware | [`docs/controller-firmware.md`](docs/controller-firmware.md) |
| Releases and updates | [`docs/releases.md`](docs/releases.md) |
| Redline USB protocol | [`docs/protocol.md`](docs/protocol.md) |

## License

Copyright © 2026 Neel

gDeck is free software. You can redistribute it and change it under the terms of the
[GNU General Public License](LICENSE), version 3 or, at your option, any later version. gDeck comes with
no warranty.

The license doesn't cover RealTime CNC's software, which isn't part of this repository.

## Disclaimer

gDeck is experimental software. Use it at your own risk. The author isn't liable for any damages that
result from its use.

gDeck is an independent project. It isn't affiliated with or endorsed by Onefinity or RealTime CNC.
