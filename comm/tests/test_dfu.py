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
from comm.controllers.rtsce.fake import FakeRtsce as FakeGrbl  # noqa: E402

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
            L.find_port = lambda *_: "/dev/ttyACM0"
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
            L.find_port = lambda *_: "/dev/ttyACM0"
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


# ------------------------------------------------------------------ stock -> grblHAL

GRBL = None


def fake_grbl_image(size=0x20000):
    img = bytearray(b"\x00" * size)                     # PlatformIO pads sector 1 with zeros
    struct.pack_into("<II", img, 0, 0x20010000, 0x08008001)
    img[0x9000:0x9000 + 18] = b"[FIRMWARE:grblHAL]"
    return bytes(img)


class FakeBootloader:
    """RealTime's bootloader: text commands over
    CDC, 2-byte answers, writes only 0x0800C000..0x0803FFFF in 16 KB blocks, boot check on *J."""

    def __init__(self):
        self.flash = bytearray(b"\xff" * 0x34000)
        self.rx = b""
        self.out = b""
        self.addr = None
        self.started = None

    def read(self):
        o, self.out = self.out, b""
        return o

    def close(self):
        pass

    def write(self, data):
        self.rx += data
        while self.rx:
            if self.rx[:1] == b"$":
                if b"\n" not in self.rx:
                    return
                line, _, self.rx = self.rx.partition(b"\n")
                if line.startswith(b"$I"):
                    self.out += b"RTS1BOOT\n"
            elif self.rx[:1] == b"*":
                if len(self.rx) < 2:
                    return
                c = self.rx[1:2]
                need = {b"A": 6, b"P": 2 + 0x4000, b"V": 2 + 0x4000}.get(c, 2)
                if len(self.rx) < need:
                    return
                body, self.rx = self.rx[2:need], self.rx[need:]
                self.command(c, body)
            else:
                self.rx = self.rx[1:]

    def command(self, c, body):
        off = (self.addr or 0) - 0x0800C000
        if c == b"e":
            self.flash[:] = b"\xff" * len(self.flash)
            self.out += b"*E"
        elif c == b"b":
            self.out += b"*B" if set(self.flash) == {0xFF} else b"*b"   # as the real one
        elif c == b"A":
            self.addr = struct.unpack(">I", body)[0]
            self.out += b"*A" if 0x0800C000 <= self.addr <= 0x0803FFFF else b"*a"
        elif c == b"P":
            assert set(self.flash[off:off + 0x4000]) == {0xFF}, "write to unerased flash"
            self.flash[off:off + 0x4000] = body
            self.out += b"*P"
        elif c == b"V":
            self.out += b"*V" if bytes(self.flash[off:off + 0x4000]) == body else b"*v"
        elif c == b"J":
            if self.valid():
                self.started = bytes(self.flash)

    def valid(self):
        magic, length, crc = struct.unpack_from("<H2xII", self.flash, 0)
        return magic == F.MAGIC and zlib.crc32(bytes(self.flash[0x12:0x12 + length])) == crc


class Install(unittest.TestCase):
    def test_jump_image_is_what_the_bootloader_accepts(self):
        j = F.jump_image()
        self.assertEqual(len(j), 0x4000)
        F.check_app(j)                                    # magic, length, CRC-32 from 0x12
        sp, reset = struct.unpack_from("<II", j, 0x400)   # vector table at 0x0800C400
        self.assertEqual(sp, 0x20010000)
        self.assertTrue(reset & 1 and 0x0800C400 <= reset < 0x0800C400 + len(F.dfu_jump.CODE))

    def test_rtsce_image_kept_as_built(self):
        img = bytearray(fake_grbl_image())
        img[0x4000:0x4010] = b"\x01" * 16                  # RTS-CE has code in sector 1
        img += b"[RTS:board=RTS-2,image=rts-ce-rts2,board_ok="
        self.assertEqual(F.check_grblhal(bytes(img)), bytes(img))
        rts1 = bytes(img).replace(b"rts-ce-rts2", b"rts-ce-rts1")
        with self.assertRaises(F.FirmwareError):
            F.check_grblhal(rts1)

    def test_grblhal_image_checks_and_clears_the_settings_sector(self):
        img = F.check_grblhal(fake_grbl_image())
        self.assertEqual(set(img[0x4000:0x8000]), {0xFF})
        for bad in (b"\x00" * 100, fake_grbl_image().replace(b"[FIRMWARE:grblHAL]", b"[FIRMWARE:other ]"),
                    fake_boot() + fake_app()):
            with self.assertRaises(F.FirmwareError):
                F.check_grblhal(bad)

    def test_flash_through_bootloader(self):
        boot = FakeBootloader()
        F.flash_through_bootloader(boot, F.jump_image(), sleep=lambda s: None)
        self.assertEqual(bytes(boot.flash[:0x4000]), F.jump_image())
        self.assertEqual(boot.started, bytes(boot.flash))

    def test_flash_failure_is_reported_and_nothing_is_started(self):
        boot = FakeBootloader()
        orig = boot.command

        def bad_verify(c, body):
            orig(c, body)
            if c == b"V":
                boot.out = b"*v"
        boot.command = bad_verify
        with self.assertRaises(F.FirmwareError):
            F.flash_through_bootloader(boot, F.jump_image(), sleep=lambda s: None)
        self.assertIsNone(boot.started)

    def test_stock_to_grblhal_end_to_end(self):
        from comm import link as L
        stock = FakeController()
        boot = FakeBootloader()
        rom = FakeRomDfu()
        grbl = FakeGrbl()
        hw = {"state": "stock"}
        for o in (stock, grbl, rom):
            o.close = lambda: None

        class Stock:
            def read(self_):
                return stock.read()

            def write(self_, d):
                if b"BOOTLO@DER!" in d:
                    hw["state"] = "boot"
                else:
                    stock.write(d)

            def close(self_):
                pass

        def link(port):
            return {"stock": Stock(), "boot": boot, "grbl": grbl}[hw["state"]]

        def present():
            if hw["state"] == "boot" and boot.started:      # the jump image ran
                assert F.dfu_jump.CODE in boot.started
                hw["state"] = "rom"
            if hw["state"] == "rom" and rom.left is not None:
                hw["state"] = "grbl"
            return hw["state"] == "rom"

        saved = (L.find_port, L.SerialLink, dfu.present, dfu.LibusbTransport)
        try:
            L.find_port = lambda *_: None if present() else "/dev/ttyACM0"
            L.SerialLink = link
            dfu.present = present
            dfu.LibusbTransport = lambda: rom
            steps = []
            msg = F.install_grblhal(F.check_grblhal(fake_grbl_image()), fake_boot() + b"\xff" * 0x34000,
                                    progress=lambda s, d, t: steps.append(s), timeout=2.0,
                                    sleep=lambda s: None)
        finally:
            L.find_port, L.SerialLink, dfu.present, dfu.LibusbTransport = saved
        self.assertEqual(msg, "grblHAL installed")
        img = F.check_grblhal(fake_grbl_image())
        self.assertEqual(bytes(rom.mem[:len(img)]), img)
        self.assertEqual(rom.left, dfu.FLASH_BASE)
        for s in ("enter", "stub", "write", "check", "erase", "read", "start"):
            self.assertIn(s, steps)

    def test_refused_without_a_way_back(self):
        with self.assertRaises(F.FirmwareError):
            F.install_grblhal(F.check_grblhal(fake_grbl_image()), b"\x00" * 100, sleep=lambda s: None)

    def test_already_grblhal_is_left_alone(self):
        from comm import link as L
        grbl = FakeGrbl()
        grbl.close = lambda: None
        saved = (L.find_port, L.SerialLink, dfu.present)
        try:
            L.find_port = lambda *_: "/dev/ttyACM0"
            L.SerialLink = lambda port: grbl
            dfu.present = lambda: False
            msg = F.install_grblhal(F.check_grblhal(fake_grbl_image()), fake_boot() + b"\xff" * 0x34000,
                                    sleep=lambda s: None)
        finally:
            L.find_port, L.SerialLink, dfu.present = saved
        self.assertEqual(msg, "controller already runs grblHAL")


if __name__ == "__main__":
    unittest.main()
