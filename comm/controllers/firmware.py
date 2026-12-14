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
from . import dfu, dfu_jump
from .rts import USB_IDS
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
        port = port or L.find_port(USB_IDS)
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


# ------------------------------------------------------------------ stock -> grblHAL
#
# RealTime's bootloader only writes 0x0800C000 and up, and grblHAL has to replace the bootloader
# (docs/install.md). So the way in without SW1 is a tiny image (dfu_jump.py) that RealTime's
# own bootloader accepts and starts, and that jumps to the chip's ROM DFU; grblHAL is then written
# over everything over DFU. A failed or interrupted write leaves the ROM DFU reachable the same
# way as ever (SW1 + USB); installing is refused unless the way back (stock backup) is in order.

JUMP_BLOCK = 0x4000                          # the bootloader writes 16 KB blocks
SECTOR1 = (0x4000, 0x8000)                   # grblHAL's settings sector (old bootloader code on stock)


def jump_image():
    """RealTime header + the jump code + 0xFF up to one 16 KB block, flashed at 0x0800C000.
    Header as RealTime's bootloader checks it: magic, version 1, length from 0x12, CRC-32 of that,
    firmware version 0.0.1."""
    if len(dfu_jump.CODE) > JUMP_BLOCK - 0x400:
        raise FirmwareError("jump image too large")
    img = bytearray(b"\xFF" * JUMP_BLOCK)
    img[0x400:0x400 + len(dfu_jump.CODE)] = dfu_jump.CODE
    length = JUMP_BLOCK - 0x12
    struct.pack_into("<HHII3H", img, 0, MAGIC, 1, length, zlib.crc32(bytes(img[0x12:])), 0, 0, 1)
    return bytes(img)


def check_grblhal(image):
    """A grblHAL build as written at 0x08000000. One that keeps
    its settings in flash: sector 1 (its settings) is set to 0xFF: on stock it holds the old bootloader's code, and the
    PlatformIO build pads it with zeros. RTS-CE (rts-ce-rts2.bin): unchanged, its settings are in the EEPROM and sector 1 is code."""
    if not 0x8000 < len(image) <= dfu.FLASH_SIZE:
        raise FirmwareError("the grblHAL image has an odd size (%d bytes)" % len(image))
    sp, reset = struct.unpack_from("<II", image, 0)
    if not (0x20000000 < sp <= 0x20010000) or not (0x08000000 <= (reset & ~1) < 0x08000000 + len(image)):
        raise FirmwareError("the grblHAL image has no valid vector table")
    if struct.unpack_from("<H", image, BOOT_SIZE)[0] == MAGIC and image[:BOOT_SIZE].count(b"RTS1BOOT"):
        raise FirmwareError("that is RealTime's flash, not a grblHAL image")
    if b"[FIRMWARE:grblHAL]" not in image:
        raise FirmwareError("the image isn't a grblHAL build")
    if b"rts-ce-rts1" in image and b"rts-ce-rts2" not in image:
        raise FirmwareError("that is RTS-CE for the RTS-1; this controller needs rts-ce-rts2.bin")
    if b"rts-ce-rts2" in image:
        # RTS-CE keeps its settings in the I2C EEPROM and has program code in sector 1: as built.
        return image
    a, b = SECTOR1
    return image[:a] + b"\xFF" * (b - a) + image[b:]


def _reply(link, good, bad, timeout, sleep):
    """Wait for the bootloader's two-byte answer ('*' + letter)."""
    got = b""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got += link.read()
        for token, ok in ((good, True), (bad, False)):
            if token in got:
                return ok
        sleep(0.01)
    raise FirmwareError("the bootloader didn't answer (%r)" % got[-20:])


def _drain(link):
    while link.read():
        pass


def flash_through_bootloader(link, image, progress=None, sleep=time.sleep):
    """RTS-X's own flashing sequence: erase the app area, blank check,
    then 16 KB blocks with *A <addr> / *P <data>, the same with *V to verify; *J then starts the
    image. `image` goes to 0x0800C000 and is a multiple of 16 KB. Answers are '*' + a letter,
    upper case for success (the blank check too: *B = blank), 2 s timeouts like RTS-X (erase longer)."""
    progress = progress or (lambda *a: None)
    if len(image) % JUMP_BLOCK:
        raise FirmwareError("image is not a multiple of 16 KB")
    _drain(link)
    link.write(b"*e")
    if not _reply(link, b"*E", b"\x00never", 15, sleep):
        raise FirmwareError("erase failed")
    link.write(b"*b")
    # Blank: "*B", not blank: "*b" (the first run on the board, 2026-12-14, failed here with the
    # two swapped).
    if not _reply(link, b"*B", b"*b", 5, sleep):
        raise FirmwareError("the app area isn't blank after erase")
    blocks = len(image) // JUMP_BLOCK
    for step, cmd, good, bad in (("write", b"*P", b"*P", b"*p"), ("check", b"*V", b"*V", b"*v")):
        for i in range(blocks):
            addr = APP_ADDR + i * JUMP_BLOCK
            link.write(b"*A" + struct.pack(">I", addr))
            if not _reply(link, b"*A", b"*a", 3, sleep):
                raise FirmwareError("the bootloader refused address 0x%08X" % addr)
            link.write(cmd + image[i * JUMP_BLOCK:(i + 1) * JUMP_BLOCK])
            if not _reply(link, good, bad, 5, sleep):
                raise FirmwareError("%s failed at 0x%08X" % (step, addr))
            progress(step, i + 1, blocks)
    link.write(b"*J")


def install_grblhal(grbl_image, backup, port=None, progress=None, timeout=20.0, sleep=time.sleep):
    """Stock (or RealTime's bootloader, or a controller already in ROM DFU) -> grblHAL.
    `grbl_image` from check_grblhal(), `backup` = the stock flash backup (way back, checked here).
    Returns a short description. Raises FirmwareError."""
    progress = progress or (lambda *a: None)
    check_bootloader(backup)
    if not dfu.present():
        port = port or L.find_port(USB_IDS)
        if not port:
            raise FirmwareError("no controller on USB")
        link = L.SerialLink(port)
        try:
            kind = detect(link, sleep=sleep)
            if kind == "grblhal":
                return "controller already runs grblHAL"
            if kind == "stock":
                progress("enter", 0, 1)
                # What RTS-X sends for a firmware update: the text form and the 0xF0 frame.
                link.write(b"$B00TL0@DER!\n")
                link.write(P.frame(0xF0, b"BOOTLO@DER!"))
            elif kind != "bootloader":
                raise FirmwareError("the controller didn't answer as stock RTS-X firmware")
        finally:
            link.close()
        if kind == "stock":
            link = _wait_bootloader(timeout, sleep)
        else:
            link = L.SerialLink(port)
        try:
            progress("stub", 0, 1)
            flash_through_bootloader(link, jump_image(), progress, sleep)
        finally:
            link.close()
        end = time.monotonic() + timeout
        while not dfu.present():
            if time.monotonic() > end:
                raise FirmwareError("the controller didn't enter its USB bootloader (it may need "
                                    "SW1 + USB: docs/install.md)")
            sleep(0.2)
    t = dfu.LibusbTransport()
    try:
        dev = dfu.Device(t, sleep=sleep)
        dev.program(dfu.FLASH_BASE, grbl_image, progress)
        progress("start", 1, 1)
        dev.leave(dfu.FLASH_BASE)
    except dfu.DfuError as e:
        raise FirmwareError(str(e)) from None
    finally:
        t.close()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        sleep(0.5)
        p = L.find_port(USB_IDS)
        if p:
            link = L.SerialLink(p)
            try:
                if detect(link, sleep=sleep) == "grblhal":
                    return "grblHAL installed"
            finally:
                link.close()
    raise FirmwareError("grblHAL was written but the controller didn't answer as grblHAL")


def _wait_bootloader(timeout, sleep):
    """Open the port once RealTime's bootloader shows up (the app resets into it)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        sleep(0.3)
        p = L.find_port(USB_IDS)
        if not p:
            continue
        link = L.SerialLink(p)
        if detect(link, sleep=sleep) == "bootloader":
            return link
        link.close()
    raise FirmwareError("the controller didn't restart into RealTime's bootloader")
