//! Transfer a user register file between a hart and its external provider.
#![no_main]
#![no_std]

use core::arch::global_asm;
use core::panic::PanicInfo;

// One supervisor-only mailbox per hart. While state = 1 only the hart may
// touch the frame. State 2 returns it to the operator after any routed trap.
// The desktop QEMU target includes D. Save FP state even for integer syscalls.
global_asm!(
    r#"
    .section .text.entry
    .option arch, +d
    .globl _relay_start
    .balign 4
_relay_start:
    mv sp, a0
    li t0, 0x6000
    csrs sstatus, t0
    j wait_for_frame

    .globl _relay_trap
    .balign 4
_relay_trap:
    csrrw sp, sscratch, sp
    .irp n,1,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
        sd x\n, (32+8*\n)(sp)
    .endr
    csrr t0, sscratch
    sd t0, 48(sp)
    csrr t0, sepc
    sd t0, 8(sp)
    csrr t0, scause
    sd t0, 16(sp)
    .irp n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
        fsd f\n, (288+8*\n)(sp)
    .endr
    frcsr t0
    sd t0, 544(sp)
    li t0, 2
    fence rw,w
    sd t0, 0(sp)

wait_for_frame:
    li t1, 1
1:  ld t0, 0(sp)
    bne t0, t1, 1b
    fence r,rw
    ld t0, 24(sp)
    csrw satp, t0
    sfence.vma
    # External shared-RAM loads bypass TCG's translated-code invalidation.
    # Republish the freshly loaded window through CPU stores before entry.
    ld t0, 552(sp)
    ld t1, 560(sp)
    bgeu t0, t1, 3f
2:  ld t2, 0(t0)
    sd t2, 0(t0)
    addi t0, t0, 8
    bltu t0, t1, 2b
3:
    fence.i
    ld t0, 8(sp)
    csrw sepc, t0
    li t0, 0x100
    csrc sstatus, t0
    csrw sscratch, sp
    ld t0, 544(sp)
    fscsr t0
    .irp n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
        fld f\n, (288+8*\n)(sp)
    .endr
    .irp n,1,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
        ld x\n, (32+8*\n)(sp)
    .endr
    ld sp, 48(sp)
    sret
"#
);

#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    loop {
        core::hint::spin_loop();
    }
}
