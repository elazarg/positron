/* A reflex is a blob the operator pokes wherever it likes.  0x80210000 is only
 * the address the M1 demonstration happens to choose.
 *
 * The config block sits at a *fixed* offset from the entry point, because the
 * reflex reaches it with `auipc` + a compile-time displacement and the operator
 * fills it in with `poke` before routing anything. Both halves of that deal are
 * written down here rather than left to the linker's packing.
 */
ENTRY(_rtc_reflex)
LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x80210000;
SECTIONS
{
    . = LOAD_ADDR;
    .text : ALIGN(4) {
        KEEP(*(.text.reflex))
        KEEP(*(.text.idle))
        *(.text .text.*)
    }
    . = LOAD_ADDR + 0x100;
    .data : ALIGN(8) { KEEP(*(.data.reflex)) *(.data .data.*) *(.rodata*) }
    _rtc_end = .;
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
