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
