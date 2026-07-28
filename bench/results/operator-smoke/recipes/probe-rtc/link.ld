/* A reflex is a flat image at whatever address the operator pokes it to.
 * LOAD_ADDR defaults here but can be overridden at link time without editing
 * this file:
 *
 *     cargo rustc --release -- -C link-arg=--defsym=LOAD_ADDR=0x80210000
 *
 * `.text.start` is KEEPed first so load_addr == entry == &_start.
 */

ENTRY(_start)
LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x80310000;

SECTIONS
{
    . = LOAD_ADDR;
    .text : ALIGN(4) {
        KEEP(*(.text.start))
        *(.text .text.*)
    }
    .rodata : ALIGN(8) { *(.rodata .rodata.*) }
    .data : ALIGN(8) { *(.data .data.*) }
    _end = .;
    /DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) }
}
