ENTRY(_relay_start)
SECTIONS {
    . = 0x80400000;
    .text : ALIGN(4) {
        KEEP(*(.text.entry))
        *(.text .text.*)
    }
    .data : ALIGN(8) { *(.rodata .rodata.*) *(.data .data.*) }
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
