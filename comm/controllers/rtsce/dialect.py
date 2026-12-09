"""RTS-CE's G-code (dialects/rtsce-1.0.0.json): grblHAL's, without NGC, M7, M67 and M68."""
import os

from ...gcode import GcodeLayer
from ...gcode import dialect as dialect_mod

PATH = os.path.join(os.path.dirname(__file__), "dialects", "rtsce-1.0.0.json")


def load():
    return dialect_mod.load(PATH)


def gcode_layer():
    return GcodeLayer(load())
