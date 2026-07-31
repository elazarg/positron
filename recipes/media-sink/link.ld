ENTRY(_media_sink_start)
LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x80230000;
SECTIONS
{
    . = LOAD_ADDR;
    .text : ALIGN(4) {
        KEEP(*(.text.entry))
        *(.text .text.*)
    }
    .rodata : ALIGN(8) { *(.rodata .rodata.*) }
    .data : ALIGN(8) { *(.data .data.*) }
    .bss : ALIGN(8) { *(.bss .bss.* COMMON) }
    _media_sink_end = .;
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
