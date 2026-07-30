/* The first local world constructor, outside its 0x80400000 successor cell. */
ENTRY(_constructor0_start)
LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x80600000;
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
    _constructor0_end = .;
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
