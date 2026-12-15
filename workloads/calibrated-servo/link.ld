ENTRY(_calibrated_start)
SECTIONS {
    . = 0x80510000;
    .text : ALIGN(4) {
        KEEP(*(.text.entry))
        KEEP(*(.text.reflex))
        KEEP(*(.text.planner))
        *(.text .text.*)
    }
    .data : ALIGN(8) { *(.rodata .rodata.*) *(.data .data.*) }
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
