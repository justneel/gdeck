"""Byte transport to the controller: USB CDC-ACM via termios (the Pi has no pyserial).

A link is anything with write(bytes) and read() -> bytes (non-blocking, b"" if nothing).
"""
import glob
import os
import select
import termios
import tty

def find_port(usb_ids):
    """First /dev/ttyACM* or /dev/ttyUSB* whose USB (vendor, product) IDs (hex strings) are in
    `usb_ids`. Each controller package gives its own (comm/controllers/<name>/find_port)."""
    usb_ids = {(v.lower(), p.lower()) for v, p in usb_ids}
    for dev in sorted(glob.glob("/sys/class/tty/ttyACM*") + glob.glob("/sys/class/tty/ttyUSB*")):
        usb = os.path.realpath(os.path.join(dev, "device", ".."))
        try:
            vid = open(os.path.join(usb, "idVendor")).read().strip()
            pid = open(os.path.join(usb, "idProduct")).read().strip()
        except OSError:
            continue
        if (vid.lower(), pid.lower()) in usb_ids:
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


class TraceLink:
    """Wraps a link; while enabled() is true, prints the traffic as "trace TX/RX <text>" to stdout,
    i.e. gdeck/launcher.log (Setup > Debug > Log controller traffic). trace_lines(data, outgoing)
    -> [str] is the controller's own (comm/controllers/<name>/trace_lines): it splits its traffic
    into messages and leaves out the frequent status polls."""

    def __init__(self, link, enabled, trace_lines):
        self.link, self.enabled, self.trace_lines = link, enabled, trace_lines

    def _log(self, tag, data, outgoing):
        import time
        for text in self.trace_lines(data, outgoing):
            print("%s trace %s %s" % (time.strftime("%H:%M:%S"), tag, text), flush=True)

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
