"""Which firmware is on the controller, and putting the stock one back.

grblHAL replaces RealTime's bootloader (docs/install.md). Stock RTS-X can only update its
firmware through that bootloader, so before stock RTS-X starts, the launcher calls
restore_stock() when grblHAL is on the controller: grblHAL's $DFU jumps to the chip's ROM DFU
bootloader, then the whole flash is written over USB:

  0x08000000  RealTime's bootloader: the first 48 KB of a full flash backup made before grblHAL
              was installed (STOCK_BACKUP; RealTime's code, never in this repo)
  0x0800C000  the installed RTS-X's fw/RTS-1.bin (1 KB header + firmware), so RTS-X finds the
              version it expects and doesn't reflash

Both parts are checked before anything is erased (bootloader vectors and "RTS1BOOT"; firmware
magic 0x33ED and CRC-32). The write is verified by reading it back. If anything fails the ROM
DFU bootloader is still there: run it again, or SW1 + USB from a computer.
"""
import os
import struct
import time
import zlib

from .. import link as L
from . import dfu
from .rts import protocol as P

CONF = os.path.join(os.path.expanduser("~"), ".config", "gdeck")
STOCK_BACKUP = os.path.join(CONF, "firmware", "stock-flash.bin")      # full 256 KB
RTSX_FIRMWARE = "/home/rtcnc/rtcnc/RTS1/_internal/fw/RTS-1.bin"
BOOT_SIZE = 0xC000
APP_ADDR = 0x0800C000
MAGIC = 0x33ED


class FirmwareError(Exception):
    pass


# ------------------------------------------------------------------ images

def check_bootloader(boot):
    if len(boot) < BOOT_SIZE:
        raise FirmwareError("bootloader backup is too short (%d bytes)" % len(boot))
    boot = boot[:BOOT_SIZE]
    sp, reset = struct.unpack_from("<II", boot, 0)
    if not (0x20000000 < sp <= 0x20010000) or not (0x08000000 <= (reset & ~1) < 0x08000000 + BOOT_SIZE):
        raise FirmwareError("bootloader backup doesn't start with RealTime's bootloader")
    if b"RTS1BOOT" not in boot:
        raise FirmwareError("bootloader backup isn't RealTime's bootloader (no RTS1BOOT)")
    return boot


def check_app(app):
    """RealTime's firmware file: header magic, length and CRC-32 from 0x12 (what the bootloader
    checks before starting it)."""
    if len(app) < 0x400 + 8:
        raise FirmwareError("firmware file too short")
    magic, length, crc = struct.unpack_from("<H2xII", app, 0)
    if magic != MAGIC:
        raise FirmwareError("firmware file has no RealTime header")
    if 0x12 + length > len(app) or zlib.crc32(app[0x12:0x12 + length]) != crc:
        raise FirmwareError("firmware file CRC doesn't match its header")
    if APP_ADDR + len(app) > dfu.FLASH_BASE + dfu.FLASH_SIZE:
        raise FirmwareError("firmware file too large")
    return app


def app_version(app):
    return struct.unpack_from("<3H", app, 12)


def stock_image(boot, app):
    """Bootloader + firmware as one image from 0x08000000 (gap filled with 0xFF)."""
    boot, app = check_bootloader(boot), check_app(app)
    return boot + app


def backup_is_full(data):
    return len(data) == dfu.FLASH_SIZE


# ------------------------------------------------------------------ detection

def detect(link, wait=0.6, sleep=time.sleep):
    """'grblhal' | 'stock' | 'bootloader' (RealTime's, no valid firmware) | None (no answer).
    Same order as RTS-X: stock's IDENT frame first, then "$I" as text (RealTime's bootloader
    answers RTS1BOOT, grblHAL [VER:...]; grblHAL ignores the IDENT bytes as a bad line)."""
    link.write(P.ident())
    data = _collect(link, wait, sleep)
    if b"Real Time" in data or _has_ident_frame(data):
        return "stock"
    link.write(b"\n$I\n")
    data += _collect(link, wait, sleep)
    if b"[VER:" in data or b"Grbl" in data:
        return "grblhal"
    if b"RTS1BOOT" in data:
        return "bootloader"
    return None


def _collect(link, wait, sleep):
    out = b""
    end = time.monotonic() + wait
    while time.monotonic() < end:
        out += link.read()
        sleep(0.05)
    return out + link.read()


def _has_ident_frame(data):
    reader = P.FrameReader()
    return any(kind == P.Reply.IDENT for kind, _ in reader.feed(data))


# ------------------------------------------------------------------ restore

def restore_stock(image, port=None, progress=None, timeout=15.0, sleep=time.sleep):
    """grblHAL on the controller -> RealTime's bootloader + firmware. `image` from stock_image().
    Returns a short description. Raises FirmwareError."""
    progress = progress or (lambda *a: None)
    if not dfu.present():
        port = port or L.find_port()
        if not port:
            raise FirmwareError("no controller on USB")
        link = L.SerialLink(port)
        try:
            kind = detect(link, sleep=sleep)
            if kind != "grblhal":
                return "controller already runs %s firmware" % (kind or "unknown")
            progress("dfu", 0, 1)
            link.write(b"$DFU\n")
            _collect(link, 0.3, sleep)     # let it read the line before the port goes away
        finally:
            link.close()
        end = time.monotonic() + timeout
        while not dfu.present():
            if time.monotonic() > end:
                raise FirmwareError("the controller didn't enter its USB bootloader")
            sleep(0.2)
    t = dfu.LibusbTransport()
    try:
        dev = dfu.Device(t, sleep=sleep)
        dev.program(dfu.FLASH_BASE, image, progress)
        progress("start", 1, 1)
        dev.leave(dfu.FLASH_BASE)
    except dfu.DfuError as e:
        raise FirmwareError(str(e)) from None
    finally:
        t.close()
    return "stock firmware %d.%d.%d restored" % app_version(image[BOOT_SIZE:])
