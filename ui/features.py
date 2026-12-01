"""What this version of the UI leaves out (owner's decision, 2026-11-16).

The first version supports neither RapidChange ATC nor a rotary (A) axis. Both switches hide the
related screens and settings and keep the machine code from using them; the stored settings
(imported from RTS-X) are left alone, so Stock RTS-X still sees them. Turning a switch back on
needs the missing parts first: RapidChange ATC jobs and setup wizard, rotary probing.
"""
ATC = False       # RapidChange ATC: tool change mode, Easy ATC settings, ATC jobs
ROTARY = False    # A axis: positions, jog, homing, gamepad, Motor > A Axis, rotary presets/probing
PROBE_SPIN = False  # reverse spin while probing X/Y: hidden for now (2026-12-01), code kept
