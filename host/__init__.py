"""The computer gDeck runs on: its screen, touch panel, power-off command and web ports. Kept apart
from the machine (ui/settings, presets) and the controller (comm/controllers): the same machine can
be driven from a different computer, and the same computer can drive a different machine.

One module per kind of computer, each with the same names:

    NAME             profile name (GDECK_HOST)
    SCREEN           (width, height) in pixels; gDeck's layout is portrait 1080 x 1920
    TOUCH_PANELS     xinput device names of the touch panel ('' matches nothing); () = none to fix
    TOUCH_MATRIX     the 9-value "Coordinate Transformation Matrix" the panel needs, or None
    TOUCH_ROTATION   how the panel's raw axes map to the screen: "left" (panel landscape, display
                     turned left) or None (same orientation)
    SHUTDOWN         argv that powers the computer off
    WEB_PORT         port the web page listens on; WEB_PUBLIC_PORT the one people type (redirected
                     to WEB_PORT with iptables when they differ)

The installer chooses the profile with the GDECK_HOST environment variable (launcher/launch.sh
sets "redline-pi"); without it gDeck uses "generic".
"""
import importlib
import os

PROFILES = {"generic": "generic", "redline-pi": "redline_pi"}
DEFAULT = "generic"


def current():
    name = os.environ.get("GDECK_HOST") or DEFAULT
    return importlib.import_module("%s.%s" % (__name__, PROFILES.get(name, PROFILES[DEFAULT])))
