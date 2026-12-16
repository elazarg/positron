/* The resident decision worker: code, constants and private state in one
   image that fits the low part of a 64 KiB PMP cell. The projection cell,
   the decision cell and the stack are other parts of the same cell, named by
   the entry registers. */
ENTRY(_resident_start)
LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x81900000;
SECTIONS
{
    . = LOAD_ADDR;
    .text : ALIGN(4) {
        KEEP(*(.text.entry))
        *(.text .text.*)
    }
    .data : ALIGN(8) {
        *(.rodata .rodata.*)
        *(.srodata .srodata.*)
        *(.data .data.*)
        *(.sdata .sdata.*)
    }
    .bss : ALIGN(8) {
        __bss_start = .;
        *(.bss .bss.*)
        *(.sbss .sbss.*)
        *(COMMON)
        __bss_end = .;
    }
    _resident_end = .;
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
