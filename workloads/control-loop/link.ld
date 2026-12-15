ENTRY(_commit_loop)
SECTIONS {
    . = 0x80400000;
    .text : ALIGN(4) {
        KEEP(*(.text.entry))
        KEEP(*(.text.reflex))
        KEEP(*(.text.planner))
        *(.text .text.*)
    }
    .data : ALIGN(8) { *(.rodata .rodata.*) *(.data .data.*) }
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
