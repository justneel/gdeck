"""Modal state the G-code layer tracks while translating (LinuxCNC interpreter-style).

Updated from every block that passes through, native or extension, so extensions can convert
units and resolve "the active work offset" the same way the controller will.
"""
from dataclasses import dataclass, replace

WCS_CODES = ["G54", "G55", "G56", "G57", "G58", "G59"]


@dataclass
class ModalState:
    units: str = "mm"            # 'mm' (G21) or 'in' (G20)
    distance: str = "abs"        # 'abs' (G90) or 'inc' (G91)
    wcs: int = 0                 # 0 = G54
    plane: str = "XY"            # G17/G18/G19
    feed_mode: str = "per_min"   # G94 / G93
    feed: float = None           # last F word (program units)
    tool: int = None             # last T word

    def copy(self):
        return replace(self)

    def to_mm(self, axis, value):
        """Linear axes follow G20/G21; A is degrees."""
        return value * 25.4 if self.units == "in" and axis in "XYZ" else value

    def apply(self, block):
        if "F" in block.words:
            self.feed = block.words["F"]
        if "T" in block.words:
            self.tool = int(block.words["T"])
        for c in block.codes:
            if c == "G20":
                self.units = "in"
            elif c == "G21":
                self.units = "mm"
            elif c == "G90":
                self.distance = "abs"
            elif c == "G91":
                self.distance = "inc"
            elif c in WCS_CODES:
                self.wcs = WCS_CODES.index(c)
            elif c in ("G17", "G18", "G19"):
                self.plane = {"G17": "XY", "G18": "XZ", "G19": "YZ"}[c]
            elif c == "G93":
                self.feed_mode = "inverse"
            elif c == "G94":
                self.feed_mode = "per_min"
