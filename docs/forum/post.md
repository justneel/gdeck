# gDeck: an alternative touchscreen app for the Redline controller (early preview)

Like many of you, I upgraded to the redline controller from my buildbotics, and quickly regretted it.  The hardware is the same as Masso or other controllers, but the software is really lacking.  After a year of not that many improvements, I decided to see what I could do to improve it myself.  Given that it's just a raspberry pi inside, I thought it wouldn't be too difficult.

So I started working on just the UI side of the redline controller.  This is just the screen with no changes to the actual control firmware that's connected to the motors.  In fact, the stock app isn't touched at all.  My system just installs on the side with a chooser at startup, so I can just go back to the old version if I want.

It's still very early, but I'm excited to share my progress.

## How it installs

- **Next to stock, not instead of it.** One update file installs through the normal
  *Settings → Software update → Update from file* menu. Stock RTS-X stays byte-for-byte stock,
  including its own future updates.
- **Startup selector.** At boot you pick *Stock RTS-X* or *gDeck*. 
- Built for **RTS-X 1.6.3** on the factory Pi image.

![Startup selector](img/00-selector.png)

## The main screen

Big readouts, zero / go-to-zero / home per axis, and step or joystick jogging. Before anything can
move it shows a short checklist of what's still missing (controller set up, E-stop, homed…) with a
one-tap fix.

![Machine screen](img/01-machine.png)
![Before you can cut checklist](img/02-before-you-cut.png)

## Running jobs

- **3D toolpath preview** you can orbit, pinch-zoom and pan. I tried to make the toolpath colors match more of fusion 360 with slow movements in red, medium in green, rapids in yellow, and the main feed in blue.  Also, the part already cut turns grey as it runs.
- **Guided manual tool changes** with a step list (raise, move, change, measure, back to the job),
  using your tool names instead of "T2".
- **M0 pauses show their message** full-screen (`M0 (MSG, Flip the board)`).
- Spindle load next to the speed, optional pause on high spindle load, run time kept after the job
  finishes, "delete file after it runs", and G-code you want added to every job (start, around tool
  changes, end: think dust boot up/down).

![Run screen with a job running](img/03-run.png)
![Manual tool change card](img/04-tool-change.png)

## Probing

- X/Y/Z from **any of the four corners**, with a probe block or **directly on a conductive
  workpiece**.
- **Hole center**: touches the walls of a hole, sets X0 Y0 at its center and reports the diameter (requires the stock to be conductive)
- Uses the loaded tool's diameter (asks if it doesn't know it), and can optionally spin the bit in
  reverse during X/Y moves on VFD spindles.

![Probe from any corner](img/06-probe-corner.png)
![Hole center probe](img/07-probe-hole.png)


## Tool changes

This was one of my biggest issues with the redline software.  It is made for the rapid ATC, which I don't have.  So whenever I needed to change some tool, I would have to go through their manual change and it just seemed burdonsome.  So for mine, you don't need to specifiy a tool number.  You can define a list of tools (or forgo it all together).  You can set the diameter of the tool which would then automatically be used when probing.

![Tools screen](img/08-tools.png)

## Files

- Better inferface for a touch screen.
- Job files with folders and a trash you can restore from.
- Option to auto delete files
- Optional **network drive** so your computer can drop files straight into the job folder.

![Files](img/09-files.png)

## Settings

I wanted a lot more customization of how things work on the UI, so settings allows to me change a lot more of the user interface.

- **Tools:** choose what you want to track (tool number, name, diameter, any mix or none) and
  whether probing uses the tool's diameter.
- **Preferences:** G-code that's added to every job (at the start, before and after each tool change,
  at the end), like Buildbotics' program start / tool change / end boxes.
- Switches to disable various popups (like the annoying "Program complete" popup... I know it's complete!)

![Setup → Tools](img/13-setup-tools.png)
![Setup → Preferences](img/14-setup-preferences.png)

## new G-code support

I'm working on adding functionality for gcodes that the firmware doesn't support on it's own.  When a program sends these gcodes, I convert them into a set of gcodes that the firmware would understand.

- **Drill cycles** G81, G82, G83 (peck), G73, G85, G89, drawn in the preview.
- **G52** local offsets (repeat a part at several spots in one file).
- **G10 L2 / L20** to set work offsets from G-code.

## Not supported yet (use stock for these)

RapidChange / ATC, rotary (A) axis as I don't have these

And this is only the Redline Pi, not the desktop versions of RTS-X.

## Where it's at

It runs on my machine: the selector, connecting, homing, jogging, running a job with hold/resume and tool changes all work.  I'm still trying to verify all the other things.

I'm also thinking of other cool things I could do.  One idea is to have a camera mounted on the frame and watch the workpiece.  If it detects the workpiece moving, pause the job.  That will be more complicated to implement.

What would you want to see in it? And what bugs you most about the stock app today?
