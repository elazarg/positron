/* Static HTTP policy loaded beside, not linked into, the NIC recipe. */
ENTRY(_http_start)
LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x80240000;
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
    _http_end = .;
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
