/* A reflex is a blob the operator pokes wherever it likes.  0x8020_0000 is only
 * the address the M1 demonstration happens to choose; the code is written so the
 * only thing that has to be true is that its data follows its code, which is why
 * it addresses itself with `auipc` rather than with absolute symbols.
 */
ENTRY(_reflex)
LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x80200000;
SECTIONS
{
    . = LOAD_ADDR;
    .text : ALIGN(4) {
        KEEP(*(.text.reflex))
        KEEP(*(.text.caller))
        *(.text .text.*)
    }
    /* The counter sits at a *fixed* offset from the entry point, because the
     * reflex reaches it with `auipc` + a compile-time displacement and the
     * operator reads it with `peek` at entry+0x100.  Both halves of that deal are
     * written down here rather than left to the linker's packing. */
    . = LOAD_ADDR + 0x100;
    .data : ALIGN(8) { KEEP(*(.data.reflex)) *(.data .data.*) *(.rodata*) }
    _reflex_end = .;
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
