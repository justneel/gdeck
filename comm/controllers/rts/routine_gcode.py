"""G-code from gDeck's routines (comm/routines) -> stock controller frames.

The routines (probing, hole center, tool setter, tool change, load retract, homing moves) speak
G-code, like the rest of gDeck. Firmware that runs G-code itself (grblHAL) gets the lines as they
are. RealTime's firmware runs these steps in "system mode" with opcodes, the way RTS-X does
(docs/comm-layer.md "Pi-driven routines"), so for stock each line maps to the frames RTS-X sends:

  G53 G0 X Y Z [A]            0x25 move to machine position, feed 0 (the controller's rapid)
  G53 G1 X Y Z [A] F          0x25 with that feed
  G91 G0 / G1 X Y Z [A] [F]   0x20 move by a distance (speed 0 = the controller's default)
  G90                          nothing (routine moves are absolute unless G91 is on the line)
  G38.2 / G38.3 X Y Z F        arm the probe (0x60) or tool setter (0x61), then 0x25 to the
                               target in machine coordinates (work + offsets); stock stops on
                               contact and reports PROBE / TOOLSET success or fail
  G91 G38.x ... F              arm, then 0x20
  G10 L20 P0 <axis><value>     0x13 set the axis' work position
  G43.1 Z                      0x52 tool length offset
  M3 / M4 S                    0x74 speed, then 0x71 forward / 0x72 reverse
  M5                           0x73

Anything else is refused: a routine line that can't be translated must never be skipped silently.
The probe input (probe or tool setter) isn't G-code; the routine picks it with
Machine.select_probe().
"""
from ...gcode.block import GcodeError, parse
from . import protocol as P

AXES = "XYZA"


def frames(line, mpos, work_offset, tool_offset, probe_input="probe"):
    """One routine line -> [frame bytes]. mpos: current machine position (4, mm); work_offset:
    the controller's active work offset (4, mm); tool_offset: mm. Raises GcodeError."""
    b = parse(line)
    codes, w = set(b.codes), b.words
    if b.empty or codes == {"G90"}:
        return []
    feed = float(w.get("F", 0.0))
    relative = "G91" in codes
    probe = next((c for c in codes if c.startswith("G38")), None)

    def target(absolute_machine):
        out = []
        for i, a in enumerate(AXES):
            if a not in w:
                out.append(0.0 if relative else float(mpos[i]))
            elif relative or absolute_machine:
                out.append(float(w[a]))
            else:                                   # work coordinates -> machine
                off = float((work_offset or (0.0,) * 4)[i])
                if a == "Z":
                    off += float(tool_offset or 0.0)
                out.append(float(w[a]) + off)
        return out

    if probe:
        arm = P.toolset_start() if probe_input == "toolsetter" else P.probe_start()
        if relative:
            return [arm, P.jog_distance(*target(False), feed)]
        return [arm, P.move_machine(*target(False), feed)]
    if "G53" in codes and codes & {"G0", "G1"}:
        return [P.move_machine(*target(True), feed if "G1" in codes else 0.0)]
    if relative and codes & {"G0", "G1"}:
        return [P.jog_distance(*target(False), feed if "G1" in codes else 0.0)]
    if "G10" in codes and w.get("L") == 20 and w.get("P", 0) == 0:
        axes = [a for a in AXES if a in w]
        if len(axes) != 1:
            raise GcodeError("routine G10 L20 needs exactly one axis: %s" % line)
        return [P.set_axis_position(AXES.index(axes[0]), float(w[axes[0]]))]
    if "G43.1" in codes:
        return [P.set_tool_offset(float(w.get("Z", 0.0)))]
    if codes & {"M3", "M4"}:
        out = [P.spindle_frequency(float(w["S"]))] if "S" in w else []
        return out + [P.spindle_reverse() if "M4" in codes else P.spindle_forward()]
    if codes == {"M5"}:
        return [P.spindle_off()]
    raise GcodeError("not a routine line stock firmware can run: %s" % line)
