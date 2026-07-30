/* A batch checksum worker contained inside M3's first 64 KiB PMP cell. */
ENTRY(_checksum_start)
LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x80400000;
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
    _checksum_end = .;
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
