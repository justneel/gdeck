/* Tiny program that does one thing: jump to the STM32's ROM DFU (USB) bootloader.
 *
 * gDeck runs it on the controller to install grblHAL without the SW1 button: grblHAL is written over
 * the whole flash, and only the chip's ROM DFU can do that. See comm/controllers/firmware.py.
 *
 * Linked at 0x0800C400. No library, no startup file, no RAM variables.
 *
 * The jump (ST AN2606, STM32F401: system memory at 0x1FFF0000, with its vector table there):
 * everything that was enabled is switched off first, the USB device is disconnected so the host sees a
 * fresh device, the clock goes back to the reset state (HSI), SYSCFG remaps system memory to address 0
 * (the ROM code expects that), interrupts are enabled again, then MSP and PC are loaded from system
 * memory.
 *
 * Copyright (C) 2026 Neel. SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <stdint.h>

#define REG(a) (*(volatile uint32_t *)(a))

#define SYSTICK_CTRL   REG(0xE000E010)
#define NVIC_ICER(i)   REG(0xE000E180 + 4 * (i))
#define NVIC_ICPR(i)   REG(0xE000E280 + 4 * (i))
#define SCB_VTOR       REG(0xE000ED08)

#define RCC_CR         REG(0x40023800)
#define RCC_PLLCFGR    REG(0x40023804)
#define RCC_CFGR       REG(0x40023808)
#define RCC_CIR        REG(0x4002380C)
#define RCC_AHB2RSTR   REG(0x40023814)
#define RCC_AHB2ENR    REG(0x40023834)
#define RCC_APB2ENR    REG(0x40023844)

#define OTG_FS_DCTL    REG(0x50000804)
#define SYSCFG_MEMRMP  REG(0x40013800)

#define SYSTEM_MEMORY  0x1FFF0000u

static void delay(volatile uint32_t n) { while (n--) ; }

void reset_handler(void) __attribute__((noreturn));

void reset_handler(void)
{
    __asm volatile ("cpsid i");

    SYSTICK_CTRL = 0;
    for (int i = 0; i < 8; i++) {
        NVIC_ICER(i) = 0xFFFFFFFFu;
        NVIC_ICPR(i) = 0xFFFFFFFFu;
    }

    /* Drop off the USB bus (soft disconnect), long enough for the host to notice, then reset
       the whole OTG FS core. */
    RCC_AHB2ENR |= 1u << 7;                 /* OTGFSEN */
    OTG_FS_DCTL |= 1u << 1;                 /* SDIS */
    delay(400000);
    RCC_AHB2RSTR |= 1u << 7;
    RCC_AHB2RSTR &= ~(1u << 7);

    /* Clocks back to the reset state: HSI, no PLL, no HSE. */
    RCC_CR |= 1u;                           /* HSION */
    while (!(RCC_CR & (1u << 1))) ;         /* HSIRDY */
    RCC_CFGR = 0;
    while (RCC_CFGR & (3u << 2)) ;          /* SWS = HSI */
    RCC_CR &= ~((1u << 24) | (1u << 19) | (1u << 16));   /* PLLON, CSSON, HSEON */
    RCC_PLLCFGR = 0x24003010u;
    RCC_CIR = 0;

    RCC_APB2ENR |= 1u << 14;                /* SYSCFGEN */
    SYSCFG_MEMRMP = 1;                      /* system memory at 0x00000000 */
    SCB_VTOR = 0;

    /* The ROM's USB code runs on interrupts, and it doesn't clear the mask itself. Every source is off
       in the NVIC, so nothing can fire before the jump. */
    __asm volatile ("cpsie i");

    uint32_t sp = REG(SYSTEM_MEMORY);
    uint32_t pc = REG(SYSTEM_MEMORY + 4);
    __asm volatile ("msr msp, %0\n bx %1" : : "r" (sp), "r" (pc));
    for (;;) ;
}

__attribute__((section(".vectors"), used))
const uint32_t vectors[16] = {
    0x20010000u,                            /* initial SP: top of the 64 KB RAM */
    (uint32_t)reset_handler,                /* reset (bit 0 set by the toolchain) */
    (uint32_t)reset_handler, (uint32_t)reset_handler, (uint32_t)reset_handler,
    (uint32_t)reset_handler, (uint32_t)reset_handler, 0, 0, 0, 0,
    (uint32_t)reset_handler, (uint32_t)reset_handler, 0,
    (uint32_t)reset_handler, (uint32_t)reset_handler,
};
