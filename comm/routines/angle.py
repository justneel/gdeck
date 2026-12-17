"""Stock rotation: two touches on one edge of the stock, and the angle between them.

EdgeTouch is one X-only / Y-only probe (comm/routines/probing.py, same moves and settings) that
records where the bit touched instead of setting a work offset. The user runs it twice on the
same edge: the first touch near one end, then jogs (and, with the probe block, slides the block
along the edge) to near the other end for the second. edge_angle() turns the two touch points
into the stock's rotation.

The probe block's thickness and the bit's radius are the same for both touches, so they cancel:
only the line through the two touch points matters. Touches go along the machine's X or Y axis;
a stock rotation already set is ignored (and replaced by the new one).

Edges (top view, +X right, +Y back): "front" / "back" are touched moving in Y, "left" / "right"
moving in X. Angles are degrees, counter-clockwise positive seen from above, like G68 R.
MOVES THE MACHINE: air-cut test with the spindle unplugged before real use.
"""
import math

from .probing import CORNERS, Probing, Z_ONLY_DIAMETER

EDGES = ("back", "left", "right", "front")
EDGE_NAMES = {"front": "front edge", "back": "back edge", "left": "left edge", "right": "right edge"}
# edge -> (probing mode, corner whose X / Y half picks the side): the corner's direction into the
# workpiece points at the edge from outside it (probing.CORNERS).
EDGE_PLAN = {"left": ("X", "FL"), "right": ("X", "FR"), "front": ("Y", "FL"), "back": ("Y", "BL")}


def corner_edges(corner):
    """The two edges that meet at a probing corner ('FL', 'BR', ...): {'X': left / right edge,
    'Y': front / back edge}. A corner probe's X touch is on the first, its Y touch on the second."""
    ix, iy, _ = CORNERS[corner]
    return {"X": "left" if ix > 0 else "right", "Y": "front" if iy > 0 else "back"}


def edge_axis(edge):
    """'X' if the edge is touched moving in X (left / right), else 'Y'."""
    return EDGE_PLAN[edge][0]


def edge_angle(edge, p1, p2):
    """Rotation of the stock in degrees from two touch points (machine X, Y in mm) on `edge`, and
    their distance along the edge (mm). Front / back edges run along X, left / right along Y.
    Raises ValueError when the touches are too close together to tell."""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    if edge_axis(edge) == "Y":                  # edge runs along X
        if dx < 0:
            dx, dy = -dx, -dy
        along = dx
        deg = math.degrees(math.atan2(dy, dx))
    else:                                       # edge runs along Y
        if dy < 0:
            dx, dy = -dx, -dy
        along = dy
        deg = math.degrees(math.atan2(-dx, dy))
    if along < 1.0:
        raise ValueError("The two touches are only %.1f mm apart along the edge. Move to the other "
                         "end of the edge before the second touch." % max(0.0, along))
    return deg, math.hypot(dx, dy)


class EdgeTouch(Probing):
    """One touch on `edge` ('front' / 'back' / 'left' / 'right'), probe block or workpiece.
    After it finishes, `touch` is the machine position (X, Y, Z) where the bit touched."""

    def __init__(self, settings, edge, source="block", tool_diameter=0.0, reverse_rpm=0,
                 corner=None):
        """corner: the corner at the end of the edge this touch is near (for the picture; the
        moves only depend on the edge). Must be one of the edge's two corners."""
        mode, default = EDGE_PLAN[edge]
        if corner is None:
            corner = default
        elif corner_edges(corner)[mode] != edge:
            raise ValueError("Corner %s isn't on the %s." % (corner, EDGE_NAMES[edge]))
        super().__init__(settings, mode, source, corner,
                         tool_diameter if tool_diameter and tool_diameter > 0 else Z_ONLY_DIAMETER,
                         reverse_rpm=reverse_rpm)
        self.edge = edge
        self.touch = None
        self.lower_first = True     # above the surface: down first, like X, Y and Z (2026-12-17)

    def set_axis(self, axis, value):
        """Called where Probing would set the work offset: keep the touch point instead."""
        self.touch = tuple(float(v) for v in self.mpos[:3])

    def summary(self):
        return "Touched the %s." % EDGE_NAMES[self.edge]
