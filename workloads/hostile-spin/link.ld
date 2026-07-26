/* hostile-spin — flat image at the start of RAM on QEMU `virt`.
 *
 * WHY a hand-written script: the mind loads this image by writing bytes at a
 * physical address (`poke`) and setting a pc (`run`).  There is no loader on
 * the machine, so the layout must be knowable from outside: one contiguous
 * image, entry first, nothing position-dependent that a relocator would have
 * had to fix up.  `.text.start` is KEEPed first so that
 * `load_addr == entry == &_start` — the sidecar says so, and this is what makes
 * that claim true.
 *
 * LOAD_ADDR defaults to the base of RAM on `virt` (0x8000_0000, confirmed from
 * the DTB, never assumed) and can be overridden at link time without editing
 * this file:
 *
 *     cargo rustc --release -- -C link-arg=--defsym=LOAD_ADDR=0x81000000
 *
 * Stacks: one 4 KiB stack per hart, carved out of the image tail and *not*
 * present in the file (no output section covers it), so the flat blob stays as
 * small as the code.  Hart n uses [_stack_top - (n+1)*4096, _stack_top - n*4096).
 */

ENTRY(_start)

STACK_SIZE = 4096;   /* keep in sync with main.rs (unused here: this workload never touches memory) */
HART_COUNT = 4;      /* QEMU virt is booted with -smp 4 (PLAN.md §0) */

LOAD_ADDR = DEFINED(LOAD_ADDR) ? LOAD_ADDR : 0x80000000;

SECTIONS
{
    . = LOAD_ADDR;

    .text : ALIGN(4) {
        KEEP(*(.text.start))
        *(.text .text.*)
    }

    .rodata : ALIGN(8) {
        *(.rodata .rodata.*)
        *(.srodata .srodata.*)
    }

    .data : ALIGN(8) {
        *(.data .data.*)
        *(.sdata .sdata.*)
    }

    .bss (NOLOAD) : ALIGN(8) {
        _bss_start = .;
        *(.bss .bss.*)
        *(.sbss .sbss.*)
        *(COMMON)
        . = ALIGN(8);
        _bss_end = .;
    }

    . = ALIGN(16);
    _stack_bottom = .;
    . = . + HART_COUNT * STACK_SIZE;
    _stack_top = .;
    _image_end = .;

    /DISCARD/ : {
        *(.eh_frame*)
        *(.comment)
        *(.note*)
    }
}
