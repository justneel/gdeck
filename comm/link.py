"""Byte transport to the controller: USB CDC-ACM via termios (the Pi has no pyserial).

A link is anything with write(bytes) and read() -> bytes (non-blocking, b"" if nothing).
"""
import glob
import os
import select
import termios
import tty

VID, PID = "0483", "5740"


def find_port():
    """First /dev/ttyACM* whose USB IDs match the controller (also used by RealTime's pendant
    adapter and factory jig; the IDENT reply tells them apart)."""
    for dev in sorted(glob.glob("/sys/class/tty/ttyACM*")):
        usb = os.path.realpath(os.path.join(dev, "device", ".."))
        try:
            vid = open(os.path.join(usb, "idVendor")).read().strip()
            pid = open(os.path.join(usb, "idProduct")).read().strip()
        except OSError:
            continue
        if (vid, pid) == (VID, PID):
            return "/dev/" + os.path.basename(dev)
    return None


class SerialLink:
    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        tty.setraw(self.fd)
        attrs = termios.tcgetattr(self.fd)
        attrs[2] &= ~getattr(termios, "CRTSCTS", 0)
        attrs[0] &= ~(termios.IXON | termios.IXOFF)
        termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
        termios.tcflush(self.fd, termios.TCIOFLUSH)

    def write(self, data):
        view = memoryview(data)
        while view:
            try:
                n = os.write(self.fd, view)
            except BlockingIOError:
                select.select([], [self.fd], [], 0.1)
                continue
            view = view[n:]

    def read(self):
        try:
            return os.read(self.fd, 4096)
        except BlockingIOError:
            return b""

    def close(self):
        os.close(self.fd)


# Opcodes left out of the traffic log: the 10/s status polls and their replies.
_QUIET = {0xB0, 0xB1, 0xB2, 0xBA, 0xBC, 0xBF, 0xD2, 0xD3, 0xD8}


def _frames(data, host):
    """Split bytes into frames: host 01 LEN_lo LEN_hi OP .. FF, controller 01 LEN OP .. FF."""
    out, i = [], 0
    while i < len(data):
        if data[i] == 0x01 and i + 3 < len(data):
            n = data[i + 1] | (data[i + 2] << 8) if host else data[i + 1]
            if n >= 4 and i + n <= len(data) and data[i + n - 1] == 0xFF:
                out.append(bytes(data[i:i + n]))
                i += n
                continue
        out.append(bytes(data[i:i + 1]))
        i += 1
    return out


class TraceLink:
    """Wraps a link; while enabled() is true, prints every frame (except status polls) as
    "trace TX/RX <hex>" to stdout, i.e. gdeck/launcher.log (Setup > Debug > Log controller traffic)."""

    def __init__(self, link, enabled):
        self.link, self.enabled = link, enabled
        self._rx = b""

    def _log(self, tag, data, host):
        import time
        for f in _frames(data, host):
            op = f[3] if host and len(f) > 3 else f[2] if len(f) > 2 else None
            if op in _QUIET:
                continue
            print("%s trace %s %s" % (time.strftime("%H:%M:%S"), tag, f.hex(" ")), flush=True)

    def write(self, data):
        if self.enabled():
            self._log("TX", data, True)
        self.link.write(data)

    def read(self):
        data = self.link.read()
        if data and self.enabled():
            self._log("RX", data, False)
        return data

    def close(self):
        self.link.close()
