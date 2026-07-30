/* A fixed-address recipe, not a platform ABI. The operator reads every symbol
 * from the sidecar and may rebuild it at another address.
 */
ENTRY(_net_start)
LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x80220000;
SECTIONS
{
    . = LOAD_ADDR;
    .text : ALIGN(4) {
        KEEP(*(.text.entry))
        KEEP(*(.text.reflex))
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
    _net_end = .;
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
