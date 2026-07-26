ENTRY(_start)

SECTIONS
{
  . = 0x80000000;

  .text : {
    *(.text.start)
    *(.text .text.*)
  }

  . = ALIGN(8);
  .rodata : {
    *(.rodata .rodata.*)
    *(.srodata .srodata.*)
  }

  . = ALIGN(8);
  .data : {
    *(.data .data.*)
    *(.sdata .sdata.*)
  }

  . = ALIGN(8);
  .bss (NOLOAD) : {
    __bss_start = .;
    *(.sbss .sbss.*)
    *(.bss .bss.*)
    *(COMMON)
    __bss_end = .;
  }

  . = ALIGN(16);
  . += 4096;
  _stack_top = .;

  /DISCARD/ : { *(.eh_frame) *(.comment) *(.riscv.attributes) }
}
