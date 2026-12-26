# Bed holes

gDeck can know where the threaded holes in your spoilboard or table are, show them in the Run
screen's 3D view, warn when a job would run into a screw you put in one, and make a small job that
drills or bores one of them. Code: `comm/gcode/bedholes.py` (file, clash check, drill / bore
G-code), `ui/bedholes.py` (screen side), `ui/run/` (preview, card, warning).

## The hole file

One JSON file per table. Copy it to the job folder or a USB stick, then Setup → Preferences → Bed
holes → Load… (it's checked, then copied to `~/.config/gdeck/holes.json`). To share your layout,
give someone your file: if their table is the same and mounted in the same place, it works as is.

All positions are **machine coordinates in mm** (what the Machine screen shows as the machine
position after homing), so the holes stay put whatever the work zero is.

```json
{
  "name": "50 mm grid, M6",
  "defaults": {"hole_d": 6.0, "thread": "M6", "head_d": 13.0, "head_h": 3.0},
  "grids": [
    {"origin": [151.17, 180.0], "pitch": 50, "cols": [0, 1, 4, 5, 6, 9, 10], "rows": 10}
  ],
  "holes": [
    {"x": 412.5, "y": 30.0, "head_d": 16.0}
  ]
}
```

| Key | Meaning |
| --- | --- |
| `name` | Shown in Setup |
| `defaults` | `hole_d` hole diameter, `head_d` / `head_h` screw head diameter and height, `thread` a label. Any grid or hole can override any of them |
| `grids[].origin` | `[x, y]` of the hole at column 0, row 0 |
| `grids[].pitch` | Distance between holes: one number, or `[x, y]`. Negative to go towards -X / -Y |
| `grids[].cols`, `rows` | A count (`10` = steps 0 to 9), or a list of steps for a grid with gaps (`[0, 1, 4, 5, 6]`) |
| `holes[]` | Single holes: `x`, `y` and any overrides |

Example: `examples/bed-holes/50mm-grid.json` (the owner's table: 7 × 10 holes on a 50 mm grid, two
150 mm gaps between the column groups).

## Screws and the clash check

Tap a hole in the Run screen's preview → Screw in. A marked screw is a column from far below up to
the top of its head. Heads sit on the workpiece, so the head's top is `head_h` above the stock top:
with Z0 on the stock top (the default) that's work Z = `head_h`; with Z0 on the bed (Setup), the
stock thickness + `head_h`. If the loaded file's stock is known (its `STOCK/BLOCK` comment, or Stock…
on the Run screen), the top of that stock is used instead of the Setup values.

A move clashes when the bit (a cylinder of the tool's radius, its tip at the move's Z) comes
closer than **head radius + bit radius + clearance** to the hole's centre while the tip is lower
than **head top + clearance**. Clearance: Setup → Parameters → Bed holes → "Clearance from the screw
head" (2 mm). Cuts and rapids both count. The bit for each move is the tool of the last M6 in the
file (its diameter from the tool list), or the tool in the spindle before the first M6. A bit with
no diameter is checked as 0 wide, and the warning says so. The file's first move starts from
wherever the bit is, which gDeck doesn't know, so it isn't checked.

The result is a red warning on the Run screen (line number, tool, which screw), the screw drawn red,
and the Start question repeats it. It doesn't block the job. It's worked out again when the work
zero, the screws or the tool sizes change.

## Move the job over the holes

Run → Move job slides the job and its stock over the holes on screen. Holes where a screw fits are
green: the head is all on the stock, and no move clashes with it by the rule above. This needs the
stock's size and the diameter of every bit that cuts. Tap a hole to mark a screw, then use the position
as the X / Y zero. The machine doesn't move, so put the real stock where the preview shows it: Run → Place stock uses the
bit as a stop to slide it against.

## Drill / bore

Tap a hole → Drill / bore…: one card with an **mm / in** switch at the top (the last choice is
remembered). Every value on it shows and is typed in that unit:

- bit diameter (the tool in the spindle's, if known), hole diameter (the file's), depth below Z0:
  this job only;
- feed, plunge feed, spindle speed, peck depth, bore depth per turn, safe height: "saved", i.e.
  they are the Setup → Parameters → Bed holes values, so a change is kept for the next hole.

Same size as the bit: drilled with pecks. Bigger: a helix down and a full circle at the depth.
Wider bit than hole: refused. Make job writes `drill-X…-Y….ngc` / `bore-X…-Y….ngc` to the job folder
for the **current work zero** (and stock rotation) and loads it, so you see it in the preview
before Start. If the stock is known, the job carries it, so the Run screen warns when the hole goes
further below the stock than Setup → Parameters → Stock allows.
