"""STM32 ROM DFU (DfuSe) client, stdlib only: libusb-1.0 through ctypes (the factory Pi image has
libusb-1.0-0 but no dfu-util). Same requests dfu-util sends (ST AN3156, DfuSe extensions):

  DNLOAD block 0 [0x21, addr]   set address pointer
  DNLOAD block 0 [0x41, addr]   erase the sector at addr
  DNLOAD block n>=2             write a chunk at pointer + (n-2) * transfer size
  UPLOAD block n>=2             read a chunk the same way
  GETSTATUS after every DNLOAD  (waits bwPollTimeout; the erase / write happens then)
  leave: set address, DNLOAD 0 bytes, GETSTATUS -> the ROM jumps to the address (manifest)

Used by launcher/stock_firmware.py to put RealTime's bootloader and firmware back after grblHAL.
The device side is the chip's ROM bootloader, so a failed or interrupted write can always be
redone (SW1 + USB, or grblHAL's $DFU).

`Device` talks to a transport with control(request_type, request, value, index, data_or_length):
LibusbTransport on the Pi / Mac, tests/fake in comm/tests/test_dfu.py.
"""
import ctypes
import ctypes.util
import struct
import time

VID, PID = 0x0483, 0xDF11

DNLOAD, UPLOAD, GETSTATUS, CLRSTATUS, GETSTATE, ABORT = 1, 2, 3, 4, 5, 6
OUT, IN = 0x21, 0xA1                        # class request, interface recipient

ST_IDLE, ST_DNLOAD_SYNC, ST_DNBUSY, ST_DNLOAD_IDLE = 2, 3, 4, 5
ST_MANIFEST_SYNC, ST_MANIFEST, ST_UPLOAD_IDLE, ST_ERROR = 6, 7, 9, 10

FLASH_BASE = 0x08000000
# STM32F401xC: 4 x 16 KB, 1 x 64 KB, 1 x 128 KB
SECTORS = [(0x08000000, 0x4000), (0x08004000, 0x4000), (0x08008000, 0x4000),
           (0x0800C000, 0x4000), (0x08010000, 0x10000), (0x08020000, 0x20000)]
FLASH_SIZE = 0x40000
XFER = 2048                                 # STM32 ROM DFU wTransferSize


class DfuError(Exception):
    pass


class Device:
    def __init__(self, transport, xfer=XFER, sleep=time.sleep):
        self.t = transport
        self.xfer = xfer
        self.sleep = sleep

    # ------------------------------------------------------------ basic requests

    def status(self):
        data = self.t.control(IN, GETSTATUS, 0, 0, 6)
        if len(data) < 6:
            raise DfuError("short GETSTATUS reply")
        st, poll, state = data[0], data[1] | data[2] << 8 | data[3] << 16, data[4]
        return st, poll, state

    def clear(self):
        self.t.control(OUT, CLRSTATUS, 0, 0, b"")

    def abort(self):
        self.t.control(OUT, ABORT, 0, 0, b"")

    def to_idle(self):
        """Back to dfuIDLE from whatever state a previous run left."""
        st, _poll, state = self.status()
        if state == ST_ERROR:
            self.clear()
        elif state != ST_IDLE:
            self.abort()
        st, _poll, state = self.status()
        if state != ST_IDLE:
            raise DfuError("device not idle (state %d, status %d)" % (state, st))

    def _dnload(self, block, data, what):
        self.t.control(OUT, DNLOAD, block, 0, bytes(data))
        for _ in range(2000):
            st, poll, state = self.status()
            if st != 0:
                raise DfuError("%s failed (status %d, state %d)" % (what, st, state))
            if state in (ST_DNLOAD_IDLE, ST_IDLE):
                return
            if state in (ST_MANIFEST, ST_MANIFEST_SYNC):
                return
            self.sleep(max(poll, 1) / 1000.0)
        raise DfuError("%s: device stayed busy" % what)

    def set_address(self, addr):
        self._dnload(0, b"\x21" + struct.pack("<I", addr), "set address 0x%08X" % addr)

    def erase_sector(self, addr):
        self._dnload(0, b"\x41" + struct.pack("<I", addr), "erase 0x%08X" % addr)

    # ------------------------------------------------------------ flash

    def read(self, addr, length, progress=None):
        self.to_idle()
        self.set_address(addr)
        self.abort()                        # leave dfuDNLOAD-IDLE before UPLOAD
        out = bytearray()
        block = 2
        while len(out) < length:
            n = min(self.xfer, length - len(out))
            chunk = self.t.control(IN, UPLOAD, block, 0, self.xfer)
            if not chunk:
                raise DfuError("read stopped at 0x%08X" % (addr + len(out)))
            out += bytes(chunk[:n])
            block += 1
            if progress:
                progress("read", len(out), length)
        self.abort()
        return bytes(out[:length])

    def erase(self, addr, length, progress=None):
        """Erase every sector that [addr, addr+length) touches."""
        self.to_idle()
        todo = [s for s, size in SECTORS if s < addr + length and s + size > addr]
        for i, s in enumerate(todo):
            self.erase_sector(s)
            if progress:
                progress("erase", i + 1, len(todo))

    def write(self, addr, data, progress=None):
        """Write `data` at `addr` (already erased). Chunks of the transfer size from one address
        pointer, as dfu-util does."""
        self.to_idle()
        self.set_address(addr)
        done = 0
        block = 2
        while done < len(data):
            chunk = data[done:done + self.xfer]
            self._dnload(block, chunk, "write at 0x%08X" % (addr + done))
            done += len(chunk)
            block += 1
            if progress:
                progress("write", done, len(data))
        self.abort()

    def program(self, addr, data, progress=None):
        """Erase, write and verify by reading back. Raises DfuError on any mismatch."""
        self.erase(addr, len(data), progress)
        self.write(addr, data, progress)
        back = self.read(addr, len(data), progress)
        if back != bytes(data):
            bad = next(i for i in range(len(data)) if back[i] != data[i])
            raise DfuError("verify failed at 0x%08X" % (addr + bad))

    def leave(self, addr=FLASH_BASE):
        """Start the program at addr (DfuSe "leave": set address, zero-length download)."""
        self.to_idle()
        self.set_address(addr)
        try:
            self.t.control(OUT, DNLOAD, 0, 0, b"")
            self.status()                   # the ROM resets here; the reply may never come
        except DfuError:
            pass


# ------------------------------------------------------------------ libusb transport

class _Lib:
    _lib = None

    @classmethod
    def get(cls):
        if cls._lib is None:
            name = ctypes.util.find_library("usb-1.0")
            for cand in ([name] if name else []) + ["libusb-1.0.so.0", "/opt/homebrew/lib/libusb-1.0.dylib",
                                                    "/usr/local/lib/libusb-1.0.dylib"]:
                try:
                    cls._lib = ctypes.CDLL(cand)
                    break
                except OSError:
                    continue
            if cls._lib is None:
                raise DfuError("libusb-1.0 not found")
            lib = cls._lib
            lib.libusb_open_device_with_vid_pid.restype = ctypes.c_void_p
            lib.libusb_open_device_with_vid_pid.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16]
            lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
            lib.libusb_exit.argtypes = [ctypes.c_void_p]
            lib.libusb_close.argtypes = [ctypes.c_void_p]
            lib.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
            lib.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
            lib.libusb_set_interface_alt_setting.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
            lib.libusb_control_transfer.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8,
                                                    ctypes.c_uint16, ctypes.c_uint16, ctypes.c_char_p,
                                                    ctypes.c_uint16, ctypes.c_uint]
        return cls._lib


class LibusbTransport:
    """The first 0483:df11 device, interface 0, alt setting 0 (internal flash)."""

    def __init__(self, timeout_ms=5000):
        self.lib = _Lib.get()
        self.ctx = ctypes.c_void_p()
        if self.lib.libusb_init(ctypes.byref(self.ctx)) != 0:
            raise DfuError("libusb_init failed")
        self.h = self.lib.libusb_open_device_with_vid_pid(self.ctx, VID, PID)
        if not self.h:
            self.lib.libusb_exit(self.ctx)
            raise DfuError("no STM32 DFU device (0483:df11)")
        if self.lib.libusb_claim_interface(self.h, 0) != 0:
            self.close()
            raise DfuError("couldn't claim the DFU interface (permissions?)")
        self.lib.libusb_set_interface_alt_setting(self.h, 0, 0)
        self.timeout = timeout_ms

    def control(self, rtype, req, value, index, data_or_len):
        if isinstance(data_or_len, int):
            buf = ctypes.create_string_buffer(data_or_len)
            n = self.lib.libusb_control_transfer(self.h, rtype, req, value, index, buf,
                                                 data_or_len, self.timeout)
            if n < 0:
                raise DfuError("USB transfer failed (%d)" % n)
            return buf.raw[:n]
        data = bytes(data_or_len)
        buf = ctypes.create_string_buffer(data, len(data)) if data else None
        n = self.lib.libusb_control_transfer(self.h, rtype, req, value, index, buf, len(data),
                                             self.timeout)
        if n < 0:
            raise DfuError("USB transfer failed (%d)" % n)
        return b""

    def close(self):
        if self.h:
            try:
                self.lib.libusb_release_interface(self.h, 0)
            except Exception:
                pass
            self.lib.libusb_close(self.h)
            self.h = None
        if self.ctx:
            self.lib.libusb_exit(self.ctx)
            self.ctx = None


def present():
    """True if an STM32 ROM DFU device is plugged in (Linux: sysfs; elsewhere: try libusb)."""
    import glob
    import os
    for d in glob.glob("/sys/bus/usb/devices/*"):
        try:
            v = open(os.path.join(d, "idVendor")).read().strip()
            p = open(os.path.join(d, "idProduct")).read().strip()
        except OSError:
            continue
        if (v, p) == ("0483", "df11"):
            return True
    if glob.glob("/sys/bus/usb/devices/*"):
        return False
    try:
        LibusbTransport().close()
        return True
    except DfuError:
        return False
