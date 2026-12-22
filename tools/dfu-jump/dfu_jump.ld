/* 16 KB flash sector at 0x0800C000: a 1 KB header (added by gDeck), then the vectors at 0x0800C400 */
MEMORY { FLASH (rx) : ORIGIN = 0x0800C400, LENGTH = 15K }
SECTIONS {
  .text : { KEEP(*(.vectors)) *(.text*) *(.rodata*) } > FLASH
  /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment) *(.data*) *(.bss*) }
}
