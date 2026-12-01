#!/usr/bin/env python3
"""DfuSe client (comm/controllers/dfu.py) against a simulated STM32 ROM DFU bootloader, and firmware
detection / stock image checks (comm/controllers/firmware.py): python3 comm/tests/test_dfu.py

Optional real-data check (skipped when absent; RealTime's files are never in the repo):
  a stock flash backup and RTS-X's fw/RTS-1.bin under work/
"""
import os
import struct
import sys
import unittest
import zlib

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from comm.controllers import dfu, firmware as F                  # noqa: E402
from comm.controllers.rts.fake import FakeController                 # noqa: E402
from comm.controllers.grblhal.fake import FakeGrbl                  # noqa: E402

BACKUP = os.path.join(ROOT, "work", "stock-flash.bin")
APP = os.path.join(ROOT, "work", "1.6.3", "unpacked", "RTS1", "_internal", "fw", "RTS-1.bin")


class FakeRomDfu:
    """STM32 ROM DFU as seen over control transfers: address pointer, sector erase, chunked
    download / upload, GETSTATUS state machine, leave."""

    def __init__(self):
        self.mem = bytearray(b"\x00" * dfu.FLASH_SIZE)     # "old" contents (not erased)
        self.state = dfu.ST_IDLE
        self.ptr = dfu.FLASH_BASE
        self.pending = None
        self.left = None
        self.log = []

    def control(self, rtype, req, value, index, data):
        if req == dfu.GETSTATUS:
            if self.pending:
                self.pending()
                self.pending = None
                self.state = dfu.ST_DNLOAD_IDLE
            return bytes([0, 1, 0, 0, self.state, 0])
        if req == dfu.ABORT:
            self.state = dfu.ST_IDLE
            return b""
        if req == dfu.CLRSTATUS:
            self.state = dfu.ST_IDLE
            return b""
        if req == dfu.DNLOAD:
            data = bytes(data)
            if value == 0 and not data:
                self.left = self.ptr
                self.state = dfu.ST_MANIFEST
                return b""
            if value == 0:
                cmd, addr = data[0], struct.unpack("<I", data[1:5])[0]
                if cmd == 0x21:
                    self.pending = lambda: setattr(self, "ptr", addr)
                elif cmd == 0x41:
                    def erase():
                        for s, size in dfu.SECTORS:
                            if s == addr:
                                o = s - dfu.FLASH_BASE
                                self.mem[o:o + size] = b"\xff" * size
                                self.log.append(("erase", s))
                    self.pending = erase
                self.state = dfu.ST_DNBUSY
                return b""
            off = self.ptr - dfu.FLASH_BASE + (value - 2) * dfu.XFER

            def write():
                for i, b in enumerate(data):
                    assert self.mem[off + i] == 0xFF, "write to unerased flash"
                    self.mem[off + i] = b
            self.pending = write
            self.state = dfu.ST_DNBUSY
            return b""
        if req == dfu.UPLOAD:
            off = self.ptr - dfu.FLASH_BASE + (value - 2) * dfu.XFER
            self.state = dfu.ST_UPLOAD_IDLE
            return bytes(self.mem[off:off + data])
        raise AssertionError("unexpected request %d" % req)


def fake_boot():
    b = bytearray(b"\xff" * F.BOOT_SIZE)
    struct.pack_into("<II", b, 0, 0x20010000, 0x080014D9)
    b[0x9D90:0x9D98] = b"RTS1BOOT"
    return bytes(b)


def fake_app(version=(1, 6, 3), size=0x8000):
    body = bytes((i * 7) & 0xFF for i in range(size - 0x12))
    hdr = struct.pack("<HHII3H", F.MAGIC, 1, len(body), zlib.crc32(body), *version)
    return hdr + body


class Dfu(unittest.TestCase):
    def test_program_erases_writes_verifies_and_leaves(self):
        dev = FakeRomDfu()
        d = dfu.Device(dev, sleep=lambda s: None)
        img = F.stock_image(fake_boot(), fake_app())
        d.program(dfu.FLASH_BASE, img)
        self.assertEqual(bytes(dev.mem[:len(img)]), img)
        # Every sector the image touches was erased, none beyond it.
        self.assertEqual([a for k, a in dev.log], [s for s, _ in dfu.SECTORS[:5]])
        d.leave()
        self.assertEqual(dev.left, dfu.FLASH_BASE)

    def test_read(self):
        dev = FakeRomDfu()
        dev.mem[0x100:0x104] = b"abcd"
        self.assertEqual(dfu.Device(dev).read(dfu.FLASH_BASE + 0x100, 4), b"abcd")

    def test_verify_failure_is_reported(self):
        dev = FakeRomDfu()
        orig = dev.control

        def flaky(rtype, req, value, index, data):
            out = orig(rtype, req, value, index, data)
            if req == dfu.UPLOAD and value == 2:
                out = b"X" + out[1:]
            return out
        dev2 = type("T", (), {"control": staticmethod(flaky)})()
        with self.assertRaises(dfu.DfuError):
            dfu.Device(dev2, sleep=lambda s: None).program(dfu.FLASH_BASE, b"\x01" * 4096)


class Images(unittest.TestCase):
    def test_bad_parts_refused_before_anything_is_erased(self):
        with self.assertRaises(F.FirmwareError):
            F.stock_image(b"\x00" * F.BOOT_SIZE, fake_app())          # not a bootloader
        app = bytearray(fake_app())
        app[100] ^= 1
        with self.assertRaises(F.FirmwareError):
            F.stock_image(fake_boot(), bytes(app))                    # CRC mismatch
        self.assertEqual(F.app_version(fake_app((1, 7, 11))), (1, 7, 11))

    @unittest.skipUnless(os.path.exists(BACKUP) and os.path.exists(APP), "no stock backup / RTS-X files")
    def test_real_image_equals_the_factory_flash(self):
        with open(BACKUP, "rb") as f, open(APP, "rb") as g:
            backup, app = f.read(), g.read()
        self.assertEqual(F.stock_image(backup, app), backup)


class Restore(unittest.TestCase):
    def test_grblhal_to_stock(self):
        from comm import link as L
        grbl = FakeGrbl()
        rom = FakeRomDfu()
        grbl.close = lambda: None
        saved = (L.find_port, L.SerialLink, dfu.present, dfu.LibusbTransport)
        try:
            L.find_port = lambda: "/dev/ttyACM0"
            L.SerialLink = lambda port: grbl
            dfu.present = lambda: grbl.entered_dfu
            rom.close = lambda: None
            dfu.LibusbTransport = lambda: rom
            img = F.stock_image(fake_boot(), fake_app())
            steps = []
            msg = F.restore_stock(img, progress=lambda s, d, t: steps.append(s),
                                  sleep=lambda s: None)
        finally:
            L.find_port, L.SerialLink, dfu.present, dfu.LibusbTransport = saved
        self.assertIn("$DFU", grbl.rx)
        self.assertEqual(bytes(rom.mem[:len(img)]), img)
        self.assertEqual(rom.left, dfu.FLASH_BASE)
        self.assertEqual(msg, "stock firmware 1.6.3 restored")
        self.assertEqual([s for s in ("dfu", "erase", "write", "read", "start") if s in steps],
                         ["dfu", "erase", "write", "read", "start"])

    def test_stock_controller_is_left_alone(self):
        from comm import link as L
        ctl = FakeController()
        ctl.close = lambda: None
        saved = (L.find_port, L.SerialLink, dfu.present)
        try:
            L.find_port = lambda: "/dev/ttyACM0"
            L.SerialLink = lambda port: ctl
            dfu.present = lambda: False
            msg = F.restore_stock(b"", sleep=lambda s: None)
        finally:
            L.find_port, L.SerialLink, dfu.present = saved
        self.assertEqual(msg, "controller already runs stock firmware")


class Detect(unittest.TestCase):
    def test_grblhal(self):
        self.assertEqual(F.detect(FakeGrbl(), wait=0.05, sleep=lambda s: None), "grblhal")

    def test_stock(self):
        self.assertEqual(F.detect(FakeController(), wait=0.05, sleep=lambda s: None), "stock")

    def test_bootloader(self):
        class Boot:
            def __init__(self):
                self.out = b""

            def write(self, d):
                if b"$I" in d:
                    self.out += b"RTS1BOOT\n"

            def read(self):
                o, self.out = self.out, b""
                return o
        self.assertEqual(F.detect(Boot(), wait=0.05, sleep=lambda s: None), "bootloader")


if __name__ == "__main__":
    unittest.main()
