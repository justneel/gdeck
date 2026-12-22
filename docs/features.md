# gDeck features

gDeck is a touchscreen app for CNC machines. This page lists what it does. For an overview with
screenshots, see the [main page](../README.md).

Most features work the same on every supported controller. The exceptions are noted.

## Run jobs

| Feature | What it does |
| --- | --- |
| 3D preview | Shows the toolpath and the machine's travel. Drag to orbit, pinch to zoom, use two fingers to pan, and double-tap to fit. |
| Move colors | Colors show main feeds, medium feeds, slow plunges, and rapids. Deeper cuts are darker, and finished cuts turn gray. |
| Travel check | Compares the job with the machine's travel when you load a file. If the job doesn't fit, shows which axis goes too far and doesn't let the job start. |
| Go to start | Moves to where the first cut starts. Raises Z first, or lowers it last, depending on the bit's height. |
| Go to start via jog path | Returns along the path that you jogged, to avoid clamps. Heights allow for the length of the new tool. |
| Deeper final pass | Creates a file that repeats the lowest pass, deeper by the amount that you enter. For flat, constant-depth passes. |
| Restore rapid moves | Turns slow feed moves that can't be cutting back into rapids, for files from Fusion for Personal Use. Doesn't change your file. |
| Spindle load | Shows the load while a job runs. After the job, colors the toolpath by load. Needs a spindle that reports its load. |
| Pause on high load | Pauses the job when the load stays above a limit. Can also raise the bit and stop the spindle until you resume. |
| Job G-code | Adds your G-code at the start and end of every job, before and after tool changes, and after an abort. |
| Overrides | Adjusts feed and spindle speed during a job. Each job starts at 100%. |
| Air cut options | Runs a job without the spindle, the coolant outputs, or both. |
| Confirmations | Asks before a job starts and shows a message when it completes. You can turn off both. |
| Delete after running | Moves the file to the trash after the job finishes normally. |

## Probe

| Feature | What it does |
| --- | --- |
| Corner probing | Sets X, Y, and Z from any of the four corners. |
| Single axis | Sets only X, only Y, or only Z. |
| Probe block or workpiece | Uses a probe block, or touches the bit directly to a conductive workpiece. |
| Hole center | Touches the walls of a hole, sets X0 Y0 at the center, and shows the diameter. The workpiece must be conductive. |
| Account for workpiece alignment | Measures the workpiece's angle with two touches on one edge, then turns jobs to match. In the app, this feature is labeled **Stock rotation**. |
| Route animation | Shows where the bit goes and where it touches before anything moves. |
| Tool diameter | Uses the loaded tool's diameter, and asks for it if it's missing. |
| Result | Shows how far each axis's zero moved. |

## Tools

| Feature | What it does |
| --- | --- |
| Guided tool change | For `M6`, moves to the change position, shows which tool to install, measures it, and returns to the job. |
| Tool setter | Measures tool length. A wizard helps you set the position. |
| Tool list | Stores names, diameters, and numbers. You choose which of these to track. |
| Tool order | Lets you drag tools into any order when you don't use tool numbers. |
| Cutting time | Adds up the time that each tool spends cutting. Reset it when you replace or sharpen a bit. |
| Spindle and outputs | Shows the spindle state and switches the outputs. You can name each output and have it turn on at startup. |

## Files

| Feature | What it does |
| --- | --- |
| Job files | Browses folders and USB sticks, and shows each file's size, run time, and tools. |
| Trash | Keeps deleted files so that you can restore them, and empties itself after the number of days that you set. |
| Network drive | Shares the job files over WebDAV, so that you can open them from Finder on a Mac. Off by default. There's no password, so anyone on your network can change the files. |
| Reload prompt | Asks whether to load the new version when the open file changes. |

## Web page

| Feature | What it does |
| --- | --- |
| Live status | Shows progress, time left, feed, spindle speed and load, positions, and a top view of the toolpath. |
| Alerts | Shows a banner and plays a sound for a tool change, a pause, an error, an E-stop, or a finished job. |
| Hold and Abort | Stops a running job. Nothing on the page can start motion. |
| File manager | Uploads, downloads, renames, moves, deletes, and restores files and folders. |
| API | Provides status at `/api/status` and live events at `/api/events`, for Home Assistant and scripts. Can switch outputs while no job runs. |

## Machine and jogging

| Feature | What it does |
| --- | --- |
| Step and joystick jogging | Moves by a set distance, or at a speed that depends on how far you drag. |
| Gamepad | Jogs with a gamepad. You choose the sticks, directions, dead zone, and buttons. |
| Work offsets | Supports `G54` to `G59`, with zero, go to zero, and home for each axis. |
| MDI | Runs one line of G-code, with a G-code keypad and the last 20 lines. |
| Macros | Stores 12 macros that you type or load from a file. |
| Readiness checklist | Shows what's left to do before you can cut. |
| Motor errors | Names the motor that has an error and lets you reset it, on controllers that report motor alarms. |

## Setup and power

| Feature | What it does |
| --- | --- |
| Machine settings | Sets up axes, travel, homing, spindle, tool setter, inputs, and outputs. Motion stays off until you confirm the settings. |
| Parameters | Adjusts about 45 distances, speeds, and time limits that the built-in routines use. |
| Wi-Fi | Finds, joins, and forgets networks. |
| Park before shutdown | Moves close to home before power-off, so that the next homing is shorter. |
| Home at power-on | Homes at slow speed after a parked shutdown, with a countdown that you can cancel. Off by default. |
| Turn off when idle | Shuts down the touchscreen after a set time without use, but never during a job. |
| Button help | Explains a button when you press and hold it. |

## G-code

gDeck translates the following G-code when the controller's firmware doesn't support it.

| G-code | What it does |
| --- | --- |
| `G10 L2`, `G10 L20` | Set work offsets. |
| `G52` | Sets a local offset, to repeat a part in several places. |
| `G68`, `G69` | Turn coordinates in the XY plane, and cancel the turn. |
| `G73`, `G81`, `G82`, `G83`, `G85`, `G89` | Run drilling cycles, with `G98`, `G99`, and `G80`. |
| `M0` with a message | Pauses and shows the message on the screen. |
| `#1`, `#<name>`, `[expressions]` | Use variables, math, and functions such as `SIN`, `SQRT`, and `ROUND`. |

## Controllers

- **RealTime CNC stock firmware:** The default, used on the Onefinity Redline.
- **RTS-CE:** RealTime CNC's open-source grblHAL firmware. Select it in **Setup** > **Preferences**.

On the Redline, gDeck installs next to the stock RTS-X app, and you choose which one to use at startup.
The first time that gDeck starts, it copies your settings from RTS-X.

## Not supported

- Automatic tool changers
- Rotary (A) axis
- Starting a job from a chosen line, or resuming one after a power loss
- `G92`
- Subroutines and loops in G-code
- Spindle warm-up
- USB cameras
- Starting a job, jogging, or homing from the web page
