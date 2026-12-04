"""Any Linux computer with a portrait 1080 x 1920 screen, nothing to set up for its touch input."""
NAME = "generic"
SCREEN = (1080, 1920)
TOUCH_PANELS = ()
TOUCH_MATRIX = None
TOUCH_ROTATION = None
SHUTDOWN = ("sudo", "-n", "/usr/bin/nohup", "/sbin/shutdown", "-h", "now")
WEB_PORT = 8000
WEB_PUBLIC_PORT = 80
