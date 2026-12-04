"""The Redline's touchscreen computer: a Raspberry Pi (Debian 12) with a 15" portrait 1080 x 1920
panel, as shipped by RealTime CNC with stock RTS-X.

Touch: the panel ("wch.cn TouchScreen" 27c0:0859, or a G2Touch on some units) is landscape (X
0..16383 across its 1920 px side, Y 0..9599 across 1080) and the display is turned left, so its
input needs the matrix below (the same one stock RTS-X sets; launcher/rotate-touch.sh sets it at
start-up). If the panel drops off USB and comes back, X makes a new device without it
(ui/touch.py RotationWatchdog puts it back).

Power-off: the user (rtcnc) has passwordless sudo on the factory image; the same command stock
RTS-X uses.

Web: the UI runs as rtcnc, which can't listen below 1024, and ufw on the factory image only lets in
22, 8000 and 8080; the factory image already redirects 80 -> 8000 (/etc/iptables/rules.v4).
"""
NAME = "redline-pi"
SCREEN = (1080, 1920)
TOUCH_PANELS = ("wch.cn", "G2Touch Multi-Touch by G2TSP")
TOUCH_MATRIX = (0.0, -1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
TOUCH_ROTATION = "left"
SHUTDOWN = ("sudo", "-n", "/usr/bin/nohup", "/sbin/shutdown", "-h", "now")
WEB_PORT = 8000
WEB_PUBLIC_PORT = 80
