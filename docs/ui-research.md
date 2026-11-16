# Custom UI: research and direction (2026-11-15)

What people like and dislike in other CNC front ends, and what our UI should do about it.
The sources are forum posts and blogs (Onefinity, Carbide3D and V1E forums, mycncuk, LinuxCNC forum).
That makes this anecdotal: a handful of vocal users, not a survey.

## What others do well

| Controller | What users praise | Take for us |
|---|---|---|
| **gSender** (Sienci) | Wizards for surfacing, squaring and probing; "Outline" (trace the job's bounding box before cutting); all settings in one place; nice stats page | Guided wizards, outline/frame, a single settings screen |
| **UGS** | Big touch-sized buttons; macros; "file assist" queue (runs several files and pauses between them so you can swap bits) | A job queue with tool-swap pauses |
| **CNCjs** | Macros; clean look; runs well headless on a Pi with a browser UI | A macro bar; a web remote |
| **Buildbotics** (old Onefinity) | Web UI from any browser; joypad jogging several axes at once. A Masso switcher said these were what they missed | A web remote; full joypad support |
| **Masso G3 Touch** | Called "more user friendly" than LinuxCNC; six fixed screens (F1–F6 or tabs along the bottom); toolpath preview on load | A small, fixed set of screens |
| **Probe Basic** (LinuxCNC) | "Has all the features": complete probing screens | A complete probing page (we already have corner and workpiece probing) |
| **UCCNC** | A clean UI and easy setup | — |

What people dislike elsewhere: Centroid Acorn looks "DOS era", UGS Classic looks dated, and Carbide Motion is too basic to grow with. **gSender felt sluggish on a Pi 4**, so keep our rendering cheap.

## Redline/RTS-X complaints (Onefinity forum)

- **M6 tool change gives no prompt.** The job just stops on the RUN screen, showing "Ready", and the user has to find the tool-change screen and work out which tool is needed.
- Tool changes break when `Txx M6` is on one line, so users have to edit their files by hand.
- The confirm popup sits mid-screen in a blue that blends into the jog screen, so it's easy to miss.
- Small touch targets in lists (Wi-Fi networks): one finger covers two rows.
- Inconsistent names: Joypad, Gamepad and Joystick all appear.
- Requests: custom joypad buttons, jog steps finer than 0.001", 3D probing / G38.2, a "go to WCS zero" button.
- The touchscreen loses its rotation or stops responding (EMI). Our patch 31 watchdog targets this.

## What we should do

1. **Let the machine state drive the screen.** On M6, a probe request, an alarm or the end of a job, jump to a full-screen step with the next action as the main button ("Insert T3 ¼" downcut → Measure → Resume"). This is the biggest gap in RTS-X.
2. **Use few, fixed screens** with tabs along the bottom: Run · Jog/Zero · Probe · Files · Tools · Settings. Show the DRO and state on every screen.
3. **Keep Start / Hold / Abort in the same place on every screen,** large and colour-coded, and nothing else in that spot. Also support physical buttons or the joypad for these. Industrial HMI guidance keeps cycle start and feed hold on hard buttons.
4. **Make touch targets glove-sized:** at least 60 px with 20 px gaps, and no dense lists. Use the portrait 1080×1920 layout throughout.
5. **Fix the G-code friction in `redline/gcode/`:** split `Txx M6`, and handle G92, variables and O-codes in the preprocessor. The user never edits files by hand.
6. **Borrow the best workflows:** outline/frame before cutting (gSender), a job queue with tool-swap pauses (UGS), a macro bar (CNCjs), wizards for surfacing and squaring (gSender).
7. **Make the joypad first-class:** remappable buttons, diagonal moves, jog speed and step sizes chosen from the pad.
8. **Later, a web remote** (ufw already allows 8000/8080) for uploading files and watching status from a laptop. Buildbotics users miss this.
9. **Use one name per concept,** a high-contrast theme, and modal confirms that dim everything behind them.

Suggested order: Run screen + state-driven tool change → Jog/Zero + joypad → Probe → Files/queue → wizards → web remote.

## Decisions so far (2026-11-15)

Target screen: the Redline HMI is 15", portrait 1080×1920 (~140 ppi), so screens can be denser than a phone UI.

**Machine (home) screen**: the screen at power-on.
- Top bar: state, work offset, units, current tool and its length, USB, Wi-Fi.
- When not ready: a "Before you can cut" checklist strip (connected, E-stop, spindle/VFD, homed), each with its fix. "Home all" is the main button. Nothing is hidden: unavailable buttons are greyed out with the reason.
- Position table: work and machine position, homed state in words, and labeled Zero / Go 0 / Home per axis. A row below has Zero XY, Zero all, Go to XY 0, Park and Home all.
- Jog has two modes behind a Step / Joystick toggle:
  - Step: arrows with diagonals, Stop in the center, a Z column, step sizes from Setup (one step per tap, no Continuous). No speed choice: steps use the jog feed from Setup.
  - Joystick (like RTS-X's analog mode): a draggable XY knob, Z and A sliders, speed proportional to how far you drag, top speed chosen with Slow / Medium / Fast, and releasing stops. The A slider is only active with a rotary axis.
- A macro row.
- Not on this screen: probe, spindle, file and preview, Start / Hold / Abort (those live on Run and Probe).
- No on-screen Abort here: the physical E-stop is the stop (owner's decision).

## Built (2026-11-15)

All six screens exist (`docs/custom-ui.md`). From "What we should do": 1 (state-driven cards: M6,
manual spindle, job end, errors), 2, 3 (Start / Hold / Abort fixed on Run), 4, 5 (`T M6` split, F
re-sent after M6), 7 (gamepad, remappable), 8 (web, upload only by the owner's choice), 9. Not yet:
6's outline/frame, job queue and surfacing/squaring wizards.
