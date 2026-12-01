"""G10 L2 / G10 L20: set work offsets (LinuxCNC semantics), which RTS firmware 1.6.3 lacks.

    G10 L2  P<n> X.. Y.. Z.. A..   set offset n (P0 = active, P1 = G54 .. P6 = G59) to the values
    G10 L20 P<n> X.. Y.. Z.. A..   set offset n so the current position reads the values

This is how the UI zeroes an axis or "touches off" (LinuxCNC Axis/gmoccapy send `G10 L20 P0 X0`).

How: waits for motion to finish (Sync), then per axis
    L20 on the active offset   -> 0x13 set axis position (what RTS-X's own DRO entry and probing use)
    L20 on another offset      -> 0x18 with offset = machine position - value (Z: also - tool
                                  offset, since the controller's work Z = MPOS - WCS Z - tool offset)
    L2                         -> 0x18 with the value
Values are converted to mm (both opcodes take mm). As in LinuxCNC, G91 doesn't affect G10.
Then asks the controller for its offsets again (0x17) so the display follows.

Unverified on hardware: that 0x13 changes the stored active offset (not a separate G92-like
offset), and that 0x18 uses LinuxCNC's sign (work = machine - offset). Air-cut test first.
Not supported: L1/L10/L11 (tool table), R (rotation).
"""
from ...gcode import actions as A
from ...gcode.block import GcodeError
from . import protocol

CLAIMS = {"G10"}
AXES = "XYZA"


def translate(block, state, dialect):
    if block.codes != ["G10"]:
        raise GcodeError("put G10 on a line of its own")
    words = dict(block.words)
    l = words.pop("L", None)
    p = words.pop("P", None)
    if l not in (2, 20):
        raise GcodeError(f"G10 L{l:g} is not supported (only L2 and L20)" if l is not None
                         else "G10 needs L2 or L20")
    if p is None or p != int(p) or not 0 <= p <= dialect.work_offsets:
        raise GcodeError(f"G10 P must be 0..{dialect.work_offsets}")
    extra = set(words) - set(AXES)
    if extra:
        raise GcodeError(f"G10 doesn't take {''.join(sorted(extra))}")
    if not words:
        raise GcodeError("G10 needs at least one axis word")
    index = state.wcs if p == 0 else int(p) - 1
    out = [A.Sync("G10 changes offsets")]
    for axis_letter, value in words.items():
        axis = AXES.index(axis_letter)
        mm = state.to_mm(axis_letter, value)
        name = f"G{54 + index}"
        if l == 20 and index == state.wcs:
            out.append(A.Command(f"set {axis_letter} position to {mm:g} mm ({name})",
                                 protocol.set_axis_position(axis, mm)))
        elif l == 20:
            out.append(A.Command(
                f"{name} {axis_letter} offset so position reads {mm:g} mm",
                lambda rt, axis=axis, mm=mm, index=index:
                    protocol.set_work_offset(index, axis, rt.mpos_mm[axis] - mm - (
                        getattr(rt, "tool_offset_mm", 0.0) if axis == 2 else 0.0))))
        else:
            out.append(A.Command(f"{name} {axis_letter} offset = {mm:g} mm",
                                 protocol.set_work_offset(index, axis, mm)))
    last = out[-1]
    out[-1] = A.Command(last.describe, last.frame, refresh_offsets=True)
    return out
