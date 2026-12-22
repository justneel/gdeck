#!/usr/bin/env python3
"""Runs comm/controllers/dfu_jump.py in the unicorn emulator (pip install unicorn): the program must
end up in the ROM bootloader (PC = its reset vector, MSP = its stack) with every interrupt source off
but interrupts enabled, USB disconnected, the clock back at HSI and system memory remapped. Not a
hardware test."""
import os
import struct
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_MEM_WRITE, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_MSP, UC_ARM_REG_PC, UC_ARM_REG_PRIMASK

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from comm.controllers.dfu_jump import CODE as img                                   # noqa: E402

uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
uc.mem_map(0x08000000, 0x40000)
uc.mem_write(0x0800C400, img)
uc.mem_map(0x20000000, 0x10000)
uc.mem_map(0x1FFF0000, 0x1000)
uc.mem_write(0x1FFF0000, struct.pack("<II", 0x20002000, 0x1FFF0A01))      # ROM vectors (fake)
for base in (0x40013000, 0x40023000, 0x50000000, 0xE000E000):
    uc.mem_map(base, 0x1000 if base != 0x50000000 else 0x1000)
uc.mem_map(0xE000E000 + 0x1000, 0x1000)       # SCB (0xE000ED00)
uc.mem_write(0x40023800, struct.pack("<I", 0x0003FF83))    # RCC_CR: HSI ready, HSE+PLL on
uc.mem_write(0x40023808, struct.pack("<I", 0x0000000A))    # CFGR: running from the PLL
writes = []
uc.hook_add(UC_HOOK_MEM_WRITE, lambda u, t, a, s, v, d: writes.append((a, v & 0xFFFFFFFF)))

def hsi_follows(u, addr, size, d):          # the clock switch takes effect when CFGR is written
    cfgr = struct.unpack("<I", bytes(u.mem_read(0x40023808, 4)))[0]
    u.mem_write(0x40023808, struct.pack("<I", cfgr & ~0xC))
uc.hook_add(UC_HOOK_CODE, hsi_follows, begin=0x0800C440, end=0x0800C540)

sp, reset = struct.unpack("<II", img[:8])
assert sp == 0x20010000 and reset & 1 and 0x0800C400 <= reset < 0x0800C400 + len(img), (hex(sp), hex(reset))
uc.reg_write(UC_ARM_REG_MSP, 0x20010000)
uc.emu_start(reset, 0x1FFF0A00, count=5000000)
pc = uc.reg_read(UC_ARM_REG_PC)
assert pc == 0x1FFF0A00, hex(pc)
assert uc.reg_read(UC_ARM_REG_MSP) == 0x20002000
assert uc.reg_read(UC_ARM_REG_PRIMASK) == 0, "interrupts are still masked: the ROM's USB needs them"
w = dict(writes)
assert w[0xE000E010] == 0                               # SysTick off
assert all(w[0xE000E180 + 4 * i] == 0xFFFFFFFF for i in range(8))     # interrupts disabled
assert all(w[0xE000E280 + 4 * i] == 0xFFFFFFFF for i in range(8))     # and not pending
assert w[0x40013800] == 1                               # SYSCFG_MEMRMP = system memory
assert w[0xE000ED08] == 0                               # VTOR = 0
cr = struct.unpack("<I", bytes(uc.mem_read(0x40023800, 4)))[0]
assert cr & (1 << 24 | 1 << 16) == 0, hex(cr)           # PLL and HSE off
assert (0x50000804, 0x2) in writes or any(a == 0x50000804 and v & 2 for a, v in writes)    # USB disconnect
assert not any(a >= 0x08000000 and a < 0x08040000 for a, _ in writes)  # never writes flash
assert not any(0x20000000 <= a < 0x20010000 for a, _ in writes)        # never uses RAM
print("ok: jumps to the ROM bootloader with SP %#x" % uc.reg_read(UC_ARM_REG_MSP))
