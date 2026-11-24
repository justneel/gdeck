"""Multi-touch straight from the touchscreen's evdev device (Linux), for pinch-to-zoom.

Why: on the Redline (2026-11-24) GTK only ever receives the touchscreen as an emulated mouse
(button-press / motion from a "touchscreen" source; no touch events, so GtkGestureZoom never
fires), although the X server does get real multi-touch from it (xinput test-xi2). The panel
("wch.cn TouchScreen", 27c0:0859) also has a direct-touch evdev node with ABS_MT_* axes; rtcnc is
in the "input" group, so we read that, like ui/gamepad.py reads /dev/input/js*.

Touches are reported in screen pixels. The panel is landscape (X 0..16383 across its 1920 px
side, Y 0..9599 across 1080) and the display is turned left; the same transform as
rotate-touch.sh's matrix (0 -1 1 / 1 0 0): screen x = (1 - y/ymax) * width, y = x/xmax * height.

TouchState (no GTK, unit-tested) turns evdev events into {tracking id: (x, y)}; Touchscreen opens
the device and feeds it from a GLib watch. Listeners get on_touches(touches) after each frame.
"""
import glob
import os
import struct

EV_SYN, EV_ABS = 0x00, 0x03
SYN_REPORT = 0
ABS_MT_SLOT, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID = 0x2F, 0x35, 0x36, 0x39
EVENT = struct.Struct("llHHi")          # struct input_event on 64-bit Linux (timeval, type, code, value)
INPUT_PROP_DIRECT = 1


class TouchState:
    def __init__(self, xmax=16383, ymax=9599, width=1080, height=1920):
        self.xmax, self.ymax, self.width, self.height = xmax, ymax, width, height
        self.slot = 0
        self.slots = {}                  # slot -> [tracking id, raw x, raw y]

    def to_screen(self, rx, ry):
        return (1.0 - ry / self.ymax) * self.width, rx / self.xmax * self.height

    def feed(self, etype, code, value):
        """One evdev event. Returns the touches dict after a SYN_REPORT, else None."""
        if etype == EV_ABS:
            if code == ABS_MT_SLOT:
                self.slot = value
            elif code == ABS_MT_TRACKING_ID:
                if value < 0:
                    self.slots.pop(self.slot, None)
                else:
                    self.slots[self.slot] = [value, 0, 0]
            elif code in (ABS_MT_POSITION_X, ABS_MT_POSITION_Y):
                s = self.slots.setdefault(self.slot, [None, 0, 0])
                s[1 if code == ABS_MT_POSITION_X else 2] = value
        elif etype == EV_SYN and code == SYN_REPORT:
            return self.touches()
        return None

    def touches(self):
        return {s[0] if s[0] is not None else k: self.to_screen(s[1], s[2])
                for k, s in self.slots.items()}


def find_device():
    """The direct-touch (touchscreen) evdev node, or None."""
    for ev in sorted(glob.glob("/sys/class/input/event*")):
        try:
            props = int(open(os.path.join(ev, "device", "properties")).read().split()[0], 16)
        except (OSError, ValueError, IndexError):
            continue
        if props & (1 << INPUT_PROP_DIRECT):
            return "/dev/input/" + os.path.basename(ev)
    return None


class Touchscreen:
    """Reads the device in the GLib main loop; call add_listener(fn(touches))."""
    _instance = None

    @classmethod
    def get(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self.listeners = []
        self.state = None
        self.fd = None
        path = find_device()
        if path is None:
            return
        try:
            self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            self.fd = None
            return
        self.state = TouchState(*self._ranges())
        from gi.repository import GLib
        GLib.io_add_watch(self.fd, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_ERR | GLib.IO_HUP,
                          self._readable)

    def _ranges(self):
        import array
        import fcntl
        out = []
        for code in (ABS_MT_POSITION_X, ABS_MT_POSITION_Y):
            buf = array.array("i", [0] * 6)
            try:
                fcntl.ioctl(self.fd, 0x80184540 + code, buf)      # EVIOCGABS(code)
                out.append(buf[2] or 1)
            except OSError:
                out.append(16383 if code == ABS_MT_POSITION_X else 9599)
        return out[0], out[1], 1080, 1920

    def add_listener(self, fn):
        self.listeners.append(fn)

    def _readable(self, fd, cond):
        try:
            data = os.read(fd, EVENT.size * 64)
        except BlockingIOError:
            return True
        except OSError:
            return False
        for i in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _s, _us, etype, code, value = EVENT.unpack_from(data, i)
            touches = self.state.feed(etype, code, value)
            if touches is not None:
                for fn in list(self.listeners):
                    fn(touches)
        return True
