/* Native command shell loaded beside, not linked into, the NIC recipe. */
ENTRY(_shell_start)
LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x80250000;
SECTIONS
{
    . = LOAD_ADDR;
    .text : ALIGN(4) {
        KEEP(*(.text.entry))
        *(.text .text.*)
    }
    .data : ALIGN(8) {
        *(.rodata .rodata.*)
        *(.data .data.*)
    }
    .bss : ALIGN(8) {
        __bss_start = .;
        *(.bss .bss.*)
        *(COMMON)
        __bss_end = .;
    }
    _shell_end = .;
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
