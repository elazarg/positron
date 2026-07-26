/* The gate's memory map.
 *
 * WHY hand-written: the gate is loaded by QEMU's ELF loader (`-bios none
 * -kernel gate.elf`) straight at the RISC-V reset vector's jump target, with no
 * firmware in front of it.  Everything about the layout must therefore be
 * decided here and be *nameable from outside*: `__gate_start` and `__gate_end`
 * are the range PMP denies to S/U mode (DESIGN.md §4, "its range is locked with
 * PMP"), and the same two numbers go out in `hello` so the mind can plan a
 * memory map around a base it did not choose.
 *
 * 0x8000_0000 is the base of RAM on QEMU `virt`.  It is a platform constant of
 * the same kind as the UART address (see src/platform.rs and anti-requirement
 * §9.6): the gate must exist somewhere before it can be told anything.
 *
 * The per-hart stacks are reserved by advancing the location counter without an
 * output section, so they cost nothing in the file but are inside
 * [__gate_start, __gate_end) and therefore inside the PMP-protected range.  A
 * workload that could scribble on a gate stack would own the machine.
 */

ENTRY(_start)

STACK_SIZE = 4096;   /* keep in sync with STACK_SHIFT in src/main.rs */
MAX_HARTS  = 8;      /* keep in sync with platform::MAX_HARTS */

SECTIONS
{
    . = 0x80000000;
    __gate_start = .;

    .text : ALIGN(4) {
        KEEP(*(.text.start))
        *(.text .text.*)
    }

    .rodata : ALIGN(8) {
        *(.rodata .rodata.*)
        *(.srodata .srodata.*)
    }

    /* .data.boot holds the one flag secondary harts poll before the boot hart
     * has zeroed .bss.  It must be *loaded* data, not .bss, or the harts would
     * be reading the very memory that is about to be cleared under them. */
    .data : ALIGN(8) {
        KEEP(*(.data.boot))
        *(.data .data.*)
        *(.sdata .sdata.*)
    }

    .bss (NOLOAD) : ALIGN(8) {
        __bss_start = .;
        *(.bss .bss.*)
        *(.sbss .sbss.*)
        *(COMMON)
        . = ALIGN(8);
        __bss_end = .;
    }

    . = ALIGN(16);
    __stack_bottom = .;
    . = . + MAX_HARTS * STACK_SIZE;
    __stack_top = .;

    /* PMP TOR entries compare address bits [XLEN-1:2]; page alignment costs a
     * few KiB and makes the protected range trivially describable to the mind. */
    . = ALIGN(4096);
    __gate_end = .;

    /DISCARD/ : {
        *(.eh_frame*)
        *(.comment)
        *(.note*)
    }
}
