# Keep the measured control.c slot. The linker checks every USB symbol.
.include "initial.s"
.text
.org 0x95f,0xcc
.bss
.p2align 4
.org 0x15b0,0
.section .rdata,"dr"
.p2align 2
.org 28,0
