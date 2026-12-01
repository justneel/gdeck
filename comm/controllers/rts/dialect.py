"""Stock RealTime firmware's G-code: its dialect file per firmware version, plus the extensions
that turn what it lacks into its own commands (G10 -> 0x13 / 0x18)."""
import os

from ...gcode import GcodeLayer
from ...gcode import dialect as dialect_mod
from . import g10_offsets

DIR = os.path.join(os.path.dirname(__file__), "dialects")
FIRMWARE = "1.6.3"
EXTENSIONS = [g10_offsets]


def load(firmware=FIRMWARE):
    return dialect_mod.load(os.path.join(DIR, "rts-%s.json" % firmware))


def versions():
    return sorted(n[4:-5] for n in os.listdir(DIR) if n.startswith("rts-") and n.endswith(".json"))


def gcode_layer(firmware=FIRMWARE):
    return GcodeLayer(load(firmware), extra_extensions=EXTENSIONS)
