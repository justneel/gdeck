"""Multi-touch straight from the touchscreen's evdev device (Linux), for pinch-to-zoom.

Why: GTK may only receive a touchscreen as an emulated mouse (button-press / motion from a
"touchscreen" source; no touch events, so GtkGestureZoom never fires), although the X server gets
real multi-touch from it. The panel's direct-touch evdev node has ABS_MT_* axes; we read that, like
ui/gamepad.py reads /dev/input/js* (the user must be in the "input" group).

Touches are reported in screen pixels, mapped with the computer's profile (host/): SCREEN and
TOUCH_ROTATION ("left": panel landscape, display turned left: screen x = (1 - y/ymax) * width,
y = x/xmax * height).

TouchState (no GTK, unit-tested) turns evdev events into {tracking id: (x, y)}; Touchscreen opens
the device and feeds it from a GLib watch. Listeners get on_touches(touches) after each frame.

Reconnects: if the panel drops off USB and comes back, X makes a new input device without the
profile's TOUCH_MATRIX (taps land elsewhere) and our evdev node goes away. RotationWatchdog
re-applies the matrix within CHECK_S whenever a panel device has lost it, and Touchscreen reopens
the evdev node.
"""
import glob
import os
import re
import struct
import subprocess
import sys
import threading
import time

import host

EV_SYN, EV_ABS = 0x00, 0x03
SYN_REPORT = 0
ABS_MT_SLOT, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID = 0x2F, 0x35, 0x36, 0x39
EVENT = struct.Struct("llHHi")          # struct input_event on 64-bit Linux (timeval, type, code, value)
INPUT_PROP_DIRECT = 1


class TouchState:
    def __init__(self, xmax=16383, ymax=9599, width=1080, height=1920, rotation="left"):
        self.xmax, self.ymax, self.width, self.height = xmax, ymax, width, height
        self.rotation = rotation
        self.slot = 0
        self.slots = {}                  # slot -> [tracking id, raw x, raw y]

    def to_screen(self, rx, ry):
        if self.rotation == "left":
            return (1.0 - ry / self.ymax) * self.width, rx / self.xmax * self.height
        return rx / self.xmax * self.width, ry / self.ymax * self.height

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


CHECK_S = 2.0

# The touch panel's xinput names and the matrix it needs (host profile).
PANELS = tuple(host.current().TOUCH_PANELS)
ROTATED = list(host.current().TOUCH_MATRIX or ())
MATRIX_PROP = "Coordinate Transformation Matrix"


def panel_ids(xinput_list):
    """Pointer device ids of the touch panel in `xinput --list` output."""
    ids = []
    for line in xinput_list.splitlines():
        if any(p in line for p in PANELS) and "pointer" in line:
            m = re.search(r"\bid=(\d+)", line)
            if m:
                ids.append(m.group(1))
    return ids


def parse_matrix(list_props):
    """The 9 matrix values in `xinput list-props <id>` output, or None."""
    for line in list_props.splitlines():
        if MATRIX_PROP in line and ":" in line:
            try:
                vals = [float(x) for x in line.split(":", 1)[1].replace(",", " ").split()]
            except ValueError:
                return None
            return vals if len(vals) == 9 else None
    return None


def is_rotated(matrix):
    return matrix is not None and all(abs(a - b) < 1e-3 for a, b in zip(matrix, ROTATED))


def _xinput(*args):
    return subprocess.run(("xinput",) + args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=5).stdout.decode("utf-8", "replace")


class RotationWatchdog:
    """Keeps the panel's touch input rotated while gDeck runs. check_once() is one pass (tests pass
    a fake `run`); start() runs it every CHECK_S in a daemon thread (xinput blocks, so not in GTK)."""

    def __init__(self, run=_xinput, log=None):
        self.run = run
        self.log = log or (lambda msg: print("touch: " + msg, file=sys.stderr))

    def check_once(self):
        """Returns the device ids it re-rotated."""
        fixed = []
        for dev in panel_ids(self.run("--list")):
            if is_rotated(parse_matrix(self.run("list-props", dev))):
                continue
            self.run("set-prop", dev, "--type=float", MATRIX_PROP, *("%g" % v for v in ROTATED))
            ok = is_rotated(parse_matrix(self.run("list-props", dev)))
            self.log("device %s had lost its rotation; re-applied (%s)" % (dev, "ok" if ok else "FAILED"))
            fixed.append(dev)
        return fixed

    def _loop(self):
        failures = 0
        while True:
            try:
                self.check_once()
                failures = 0
            except FileNotFoundError:
                self.log("xinput not found; rotation watchdog stopped")
                return
            except Exception as e:      # never take the UI down
                failures += 1
                if failures in (1, 10, 100):
                    self.log("rotation check failed (%d): %r" % (failures, e))
            time.sleep(CHECK_S)

    @classmethod
    def start(cls):
        """Starts the watchdog on an X display when the computer's profile has a panel matrix to
        keep; otherwise (a desktop, or nothing to fix) does nothing. Returns it or None."""
        if not sys.platform.startswith("linux") or not os.environ.get("DISPLAY") \
                or not PANELS or not ROTATED:
            return None
        w = cls()
        threading.Thread(target=w._loop, name="touch-rotation", daemon=True).start()
        return w


class Touchscreen:
    """Reads the device in the GLib main loop; call add_listener(fn(touches)). Reopens the device
    when it comes back after a disconnect (or appears late)."""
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
        self._open()
        if os.path.isdir("/sys/class/input"):
            from gi.repository import GLib
            GLib.timeout_add(int(CHECK_S * 1000), self._reopen)

    def _open(self):
        path = find_device()
        if path is None:
            return False
        try:
            self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            self.fd = None
            return False
        self.state = TouchState(*self._ranges())
        from gi.repository import GLib
        GLib.io_add_watch(self.fd, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_ERR | GLib.IO_HUP,
                          self._readable)
        return True

    def _reopen(self):
        if self.fd is None:
            self._open()
        return True

    def _lost(self):
        """Device gone (unplugged / re-enumerated): close it, drop held fingers; _reopen retries."""
        try:
            os.close(self.fd)
        except (OSError, TypeError):
            pass
        self.fd = None
        self.state = None
        for fn in list(self.listeners):
            fn({})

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
        w, h = host.current().SCREEN
        return out[0], out[1], w, h, host.current().TOUCH_ROTATION

    def add_listener(self, fn):
        self.listeners.append(fn)

    def _readable(self, fd, cond):
        if fd != self.fd:
            return False
        try:
            data = os.read(fd, EVENT.size * 64)
        except BlockingIOError:
            return True
        except OSError:
            self._lost()
            return False
        if not data:
            self._lost()
            return False
        for i in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _s, _us, etype, code, value = EVENT.unpack_from(data, i)
            touches = self.state.feed(etype, code, value)
            if touches is not None:
                for fn in list(self.listeners):
                    fn(touches)
        return True
