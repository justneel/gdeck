"""Long-press help: what each button does, in a sentence or three (owner, 2026-11-24: "long
pressing any button should show a longer explanation").

help_for(label) finds the text for a button's label: exact first, then patterns for labels that
change (outputs "Dust: ON", "Done: T3 is in", "Reset X", jog arrows). Unknown buttons get GENERIC.
No GTK here; ui.widgets attaches the long press and shows the text.
"""
import re

GENERIC = ("No extra help for this button yet. Tap it to use it; anything that moves the machine "
           "or changes a setting asks first or says what it did.")

HELP = {
    # top bar / exit
    "Exit": "Shut the touchscreen down, or reboot it (the start-up selector shows after a "
            "reboot).",
    "Shut down": "Shuts the touchscreen computer down safely. Wait until the screen goes dark "
                 "before switching the machine off.",
    "Reboot": "Restarts the touchscreen computer. The start-up selector shows when it's back, where you can pick stock RTS-X or gDeck.",
    "Cancel": "Closes this without doing anything.",
    "Close": "Closes this.",
    "OK": "Closes this message.",
    "Dismiss": "Closes this. Anything still in error stays in error.",
    # machine screen
    "Home all": "Homes Z first (up to its switch), then X, then Y, so the machine knows where it "
                "is. Needed before soft limits, Zero, Go 0 and Park work. The machine moves: keep "
                "clear.",
    "Home": "Homes just this axis to its switch. The machine moves.",
    "Zero": "Makes the current position this axis's work zero (G10 L20). The job's 0 for this axis "
            "will be here. Nothing moves.",
    "Zero XY": "Makes the current X and Y position the work zero. Nothing moves.",
    "Zero all": "Makes the current X, Y and Z position the work zero. Nothing moves.",
    "Go 0": "Moves this axis to its work zero at rapid speed. Check the bit is clear of clamps "
            "first.",
    "Go to XY 0": "Raises nothing: moves X and Y to the work zero at rapid speed, at the current "
                  "height. Check the path is clear.",
    "Park": "Lifts Z to the top, then moves X and Y to the machine origin (out of the way).",
    "Spindle settings": "Opens Setup › Spindle: choose how the spindle is driven (VFD, manual, "
                        "on/off output, none).",
    "Step": "Jog in fixed steps: each tap of an arrow moves the step size below.",
    "Joystick": "Jog continuously: drag the round pad (X/Y) or the slider (Z); further out is "
                "faster; let go to stop.",
    "Stop": "Stops the current movement now (the jog, probe or routine).",
    "0.1": "Step size for the arrow buttons.",
    "1": "Step size for the arrow buttons.",
    "10": "Step size for the arrow buttons.",
    "100": "Step size for the arrow buttons.",
    "Slow": "Top speed for the joystick and gamepad.",
    "Medium": "Top speed for the joystick and gamepad.",
    "Fast": "Top speed for the joystick and gamepad.",
    "+ Add macro": "Adds a button that runs a G-code file (or typed G-code) when tapped.",
    "All macros": "Shows every macro button.",
    # run
    "Load file": "Pick another job file (Files screen). Cancel there brings you back with the "
                   "current file kept.",
    "Start": "Starts the loaded job from the beginning, after a last check. The machine moves and "
             "the spindle starts: keep clear.",
    "Hold": "Pauses the job: the machine decelerates and stops on the path. Start resumes it.",
    "Abort": "Stops the job now. It can't be resumed; start again from the beginning.",
    "Top": "Look straight down on the toolpath.",
    "Front": "Look at the toolpath from the front.",
    "3D": "Angled 3D view of the toolpath.",
    "Machine": "Zooms out to the whole machine's travel, with the job where it will really run "
               "(from the work zero).",
    "Fit": "Zooms to fit the job.",
    "Spindle load": "Colours the part already cut by how hard the spindle worked there: green for "
                    "10 % load or less, through yellow to red for 90 % or more (grey: no reading). Tap again for the normal "
                    "colours. The data stays until you load another file or start the next run.",
    "Expand": "Makes the preview bigger by hiding the file card and the feed / spindle overrides.",
    "Shrink": "Brings back the file card and the feed / spindle overrides.",
    "Reset": "Sets the feed and spindle overrides back to 100 %.",
    "+": "Raises the override by 10 %.",
    "−": "Lowers the override by 10 %.",
    "Continue": "Tell the machine you've done what it asked (e.g. switched the spindle) so the "
                "job carries on.",
    "Machine is clear: move": "The machine raises Z and moves to the tool change position. Tap "
                              "when hands and clamps are clear.",
    "Not in the list": "The bit you put in isn't one of your tools: it's recorded as unknown.",
    # probe
    "X, Y and Z": "Probe a corner: finds X, Y and Z and sets the work zero there.",
    "Z only": "Probe the top only: sets Z zero.",
    "Hole center": "Finds the centre of a hole in a conductive workpiece and sets X0 Y0 there.",
    "Probe block": "Probe using the touch plate / probe block placed on the corner.",
    "On the workpiece": "Probe directly on a conductive workpiece (metal), with the ground clip on "
                        "it. No block needed.",
    "Start probing": "Runs the probe sequence shown above. The machine moves slowly until the bit "
                     "touches. Probe clip on the bit first.",
    "Tool diameter…": "Set the bit's diameter for this probe (X/Y probing needs it).",
    "Hole diameter…": "Roughly how big the hole is, so the search moves far enough.",
    # tools
    "Change tool…": "Manual tool change: the machine raises Z and goes to the change position, "
                    "waits for you to swap the bit, then measures it on the tool setter.",
    "Set tool…": "Tell gDeck which tool is in the spindle now, without moving anything.",
    "Measure tool": "Measures the bit in the spindle on the tool setter and sets the tool length "
                    "offset. The machine moves.",
    "Spindle reference": "Measures the spindle nose on the tool setter with NO bit in. Tool "
                         "lengths are measured from it. Do this once, or after moving the setter.",
    "Reset offset": "Sets the tool length offset to 0.",
    "+ Add tool": "Adds a tool to your list (number, name and diameter, as tracked in Setup).",
    "Edit": "Changes this tool's number, name or diameter.",
    "Delete": "Removes this. You're asked first.",
    # files
    "Job files": "The G-code files on the touchscreen.",
    "USB stick": "Files on a plugged-in USB stick.",
    "Trash": "Deleted job files. Empty it, or restore a file.",
    "↑ Up": "Go up one folder.",
    "Load": "Loads this file on the Run screen.",
    "Restore": "Puts this file back where it was deleted from.",
    "Delete forever": "Deletes this file for good. It can't be restored.",
    "Empty trash": "Deletes everything in the trash for good.",
    "Copy to job files": "Copies this file from the USB stick to the touchscreen's job files.",
    # setup
    "Detect": "Looks for a plugged-in gamepad.",
    "Refresh": "Reads the network addresses again.",
    "Scan": "Lists the Wi-Fi networks in range.",
    "Copy to USB stick": "Copies gDeck's log and settings to the USB stick, in a gdeck-logs-<date> "
                         "folder, to send for troubleshooting.",
    "Restart gDeck": "Closes gDeck and starts it again (through the selector). Nothing moves.",
    "+ Add": "Adds an entry.",
    # keyboard / number pad
    "⌫": "Deletes the last character.",
    "C": "Clears the number.",
}

PATTERNS = [
    (r"^(.+): (ON|off|\?)(  \(start-up\))?$",
     "Switches this controller output on or off (e.g. dust collector, VFD power). \"start-up\" "
     "means it's switched on whenever gDeck connects (Setup › I/O)."),
    (r"^Done: ", "Tap once the new bit is in and tightened. Then the machine measures it (if there's "
                 "a tool setter) and carries on."),
    (r"^Reset (X|Y1|Y2|Z|A)$", "Clears this motor's error (closed-loop drive) so it can move again. "
                               "Check the axis is free first. You'll need to home again."),
    (r"^[XYZA][+−]$", "Jogs this axis one step (Step) in that direction."),
    (r"^[↖↗↙↘]$", "Jogs diagonally, one step in X and Y."),
    (r"^(T\d+|⌀)", "Picks this tool."),
    (r"^ATC\d$", "Selects which ATC rack's settings are shown."),
    (r"^\d+ rpm$", "Spindle speed."),
    (r"^(Machine|Spindle|Tools|Probe|Jogging|I/O|Network|Preferences|Backup|Debug|Run|Files|Setup)$",
     "Opens this section."),
]


def clean(label):
    """Drop icons and extra spaces: "▶  Start" -> "Start", "⌂  Home all" -> "Home all"."""
    return re.sub(r"^[▶❚■⌂\s]+", "", label or "").strip()


def help_for(label):
    text = clean(label)
    if text in HELP:
        return HELP[text]
    for pat, msg in PATTERNS:
        if re.search(pat, text):
            return msg
    return GENERIC
