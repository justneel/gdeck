"""grblHAL's G-code: nearly everything is native; only
the controller-neutral rewrites (G52) run in gDeck."""
import os

from ...gcode import GcodeLayer
from ...gcode import dialect as dialect_mod

PATH = os.path.join(os.path.dirname(__file__), "dialects", "grblhal.json")


def load():
    return dialect_mod.load(PATH)


def gcode_layer():
    return GcodeLayer(load())
