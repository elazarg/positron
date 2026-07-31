OUTPUT_ARCH(riscv)
ENTRY(_stream_shell_start)

SECTIONS
{
    . = 0x80270000;
    .text : ALIGN(16) {
        KEEP(*(.text.entry))
        *(.text .text.*)
    }
    .rodata : ALIGN(16) { *(.rodata .rodata.*) }
    .data : ALIGN(16) { *(.data .data.*) }
    .bss : ALIGN(16) {
        __bss_start = .;
        *(.bss .bss.* COMMON)
        __bss_end = .;
    }
    /DISCARD/ : { *(.eh_frame*) *(.comment*) }
}
