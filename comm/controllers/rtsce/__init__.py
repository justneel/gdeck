"""RealTime's RTS-CE: their open-source grblHAL firmware for the RTS-1 / RTS-2
(github.com/RealTime-CNC/rts-ce, GPLv3+). Generic grblHAL
(comm/controllers/grblhal/) plus what this firmware does its own way:

  - its dialect: no #parameters / expressions on the controller (built without NGC), so gDeck
    works them out as on stock; no M7, M67, M68. A build reporting EXPR (the owner's
    1.0.0-gdeck1, github.com/justneel/rts-ce) runs them itself: the layer switches at connect
  - the tool setter is its own grblHAL probe: G38 ... P1 (GrblMachine picks it from $I's PROBES=)
  - OUT0-OUT3 are aux outputs P0-P3
  - $RTS board report; no servo driver alarms in RealTime's 1.0.0 (so no motor errors to show);
    the -gdeck builds raise alarm 17 and answer $SDS like generic grblHAL
  - $I carries [PLUGIN:RTS-CE vX.Y.Z]: anything else on the port blocks motion

Built from the source only: nothing here has run against a controller with RTS-CE.
"""
from ..grblhal import (SLOW_HOME_FROM_PARK, SLOW_HOME_NOTE, SLOW_HOME_LIMIT_TEXT,  # noqa: F401
                       CONNECT_KEYS, slow_home_limit_s, trace_lines, connect_plan, home_ends)
from .. import grblhal as _base

NAME = "rtsce"
LABEL = "RTS-CE"
HINT = ("RealTime's open-source grblHAL firmware (installed with SW1 + USB, see RealTime's "
        "INSTALLING.md). Must match what's on the controller.")
USB_IDS = (("0483", "5740"),)      # RTSCE_USB_VID / _PID in its cmake/defines.list
# RTS-CE drives one spindle at a time, chosen with its $395: PWM, on/off on OUT0, Redline VFD.
# The mode is kept by gDeck; $395 on the controller must match it.
SPINDLE_MODES = (("None: ignore spindle commands in G-code", 255),
                 ("Manual: you switch it on and off when asked", 0),
                 ("On/off with output 0", 1),
                 ("Redline VFD (RS-485)", 2),
                 ("PWM (laser or spindle)", 3))
PLUGIN = "RTS-CE"                  # $I: [PLUGIN:RTS-CE v1.0.0]


def machine_class():
    from .machine import RtsceMachine
    return RtsceMachine


def fake_link():
    """RealTime's 1.0.0; GDECK_FAKE_RTSCE=gdeck: the owner's 1.0.0-gdeck1 (NGC, servo alarms)."""
    import os
    from .fake import FakeRtsce
    return FakeRtsce(gdeck_build=os.environ.get("GDECK_FAKE_RTSCE") == "gdeck")


def find_port():
    return _base.find_port(USB_IDS)


def gcode_layer():
    from .dialect import gcode_layer
    return gcode_layer()
