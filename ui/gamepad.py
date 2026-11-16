"""Gamepad jogging (RTS-X Gamepad, which uses pygame; here the Linux joystick API /dev/input/js*,
stdlib only). Without GTK; the app feeds it from a GLib fd watch.

What the pad does (RTS-X's defaults, remappable in Setup > Joystick):
  - left stick: X and Y; right stick up/down: Z (left/right: A with a rotary axis); speed is
    proportional to how far the stick is pushed, up to the joystick top speed (Slow/Medium/Fast);
  - L1 / R1: top speed down / up (the same remembered setting as the touchscreen joystick);
  - X / Y / Z lock buttons: while held, only that axis moves.
Letting go stops. The jog rules are the touchscreen's (MachinePanel): nothing moves while a program
or routine runs, and an unplugged pad stops the jog.

Event format (linux/joystick.h): u32 time ms, s16 value, u8 type (1 button, 2 axis, 0x80 init),
u8 number.
"""
import glob
import os
import struct

EVENT = struct.Struct("<IhBB")
JS_BUTTON, JS_AXIS, JS_INIT = 0x01, 0x02, 0x80
DEFAULTS = {
    "enabled": True,
    "deadzone": 0.15,
    "axes": {"x": 0, "y": 1, "z": 4, "a": 3},          # js axis numbers
    "invert": {"x": False, "y": True, "z": True, "a": False},   # js: up is negative
    "buttons": {"slower": 4, "faster": 5, "lock_x": 2, "lock_y": 3, "lock_z": 1},
}
ACTIONS = (("slower", "Slower (L1)"), ("faster", "Faster (R1)"), ("lock_x", "Only X while held"),
           ("lock_y", "Only Y while held"), ("lock_z", "Only Z while held"))


def devices():
    return sorted(glob.glob("/dev/input/js*"))


def config(store):
    cfg = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    saved = store.get("pad_config") or {}
    for k, v in saved.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    return cfg


class Gamepad:
    def __init__(self, panel, store):
        self.panel, self.store = panel, store
        self.axes = {}           # js axis -> -1..1
        self.buttons = {}        # js button -> bool
        self.fd = None
        self.path = None
        self.last = (0.0, 0.0, 0.0, 0.0)
        self.learn = None        # ('axis'|'button', key) while Setup waits for a move / press

    # ------------------------------------------------------------ device

    def open(self, path=None):
        path = path or (devices() or [None])[0]
        if not path:
            return False
        try:
            self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            self.fd = None
            return False
        self.path = path
        return True

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.fd, self.path = None, None
        self.axes, self.buttons = {}, {}
        self._stop()

    def name(self):
        if self.fd is None:
            return None
        try:
            import fcntl
            buf = bytearray(128)
            fcntl.ioctl(self.fd, 0x80806a13, buf)        # JSIOCGNAME(128)
            return buf.split(b"\0", 1)[0].decode(errors="replace") or self.path
        except OSError:
            return self.path

    def read(self):
        """Drain the fd; returns False if the pad went away (then it is closed and jog stopped)."""
        if self.fd is None:
            return False
        try:
            data = os.read(self.fd, EVENT.size * 64)
        except BlockingIOError:
            return True
        except OSError:
            self.close()
            return False
        if not data:
            self.close()
            return False
        for i in range(0, len(data) - EVENT.size + 1, EVENT.size):
            self.feed(*EVENT.unpack_from(data, i))
        return True

    # ------------------------------------------------------------ events

    def feed(self, _time, value, kind, number):
        init = kind & JS_INIT
        kind &= ~JS_INIT
        cfg = config(self.store)
        if kind == JS_AXIS:
            self.axes[number] = max(-1.0, min(1.0, value / 32767.0))
            if self.learn and self.learn[0] == "axis" and not init and abs(self.axes[number]) > 0.6:
                self._assign("axes", self.learn[1], number)
                return
        elif kind == JS_BUTTON:
            down = bool(value)
            was = self.buttons.get(number, False)
            self.buttons[number] = down
            if init:
                return
            if self.learn and self.learn[0] == "button" and down:
                self._assign("buttons", self.learn[1], number)
                return
            if down and not was and cfg["enabled"]:
                b = cfg["buttons"]
                lvl = self.panel.speed_level
                if number == b.get("slower") and lvl > 0:
                    self.panel.set_speed_level(lvl - 1)
                elif number == b.get("faster") and lvl < 2:
                    self.panel.set_speed_level(lvl + 1)
        if not init:
            self.update()

    def _assign(self, group, key, number):
        saved = dict(self.store.get("pad_config") or {})
        g = dict(saved.get(group) or {})
        g[key] = number
        saved[group] = g
        self.store.set("pad_config", saved)
        self.learn = None

    def deflection(self):
        """(x, y, z, a) after dead zone, inversion and axis locks."""
        cfg = config(self.store)
        dz = float(cfg["deadzone"])
        out = []
        for key in "xyza":
            n = cfg["axes"].get(key)
            v = self.axes.get(n, 0.0) if n is not None else 0.0
            if cfg["invert"].get(key):
                v = -v
            if abs(v) < dz:
                v = 0.0
            else:
                v = (abs(v) - dz) / (1 - dz) * (1 if v > 0 else -1)
            out.append(round(v, 3))
        locks = [k for k in "xyz" if self.buttons.get(cfg["buttons"].get("lock_" + k), False)]
        if locks:
            out = [v if "xyza"[i] in locks else 0.0 for i, v in enumerate(out)]
        return tuple(out)

    def update(self):
        cfg = config(self.store)
        d = self.deflection() if cfg["enabled"] and self.learn is None else (0.0,) * 4
        if d == self.last:
            return
        self.last = d
        if any(d):
            self.panel.stick(*d)          # refusals (job running, not idle) are silent here
        else:
            self._stop()

    def _stop(self):
        self.last = (0.0,) * 4
        self.panel.stop()
