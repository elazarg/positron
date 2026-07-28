// probe-rtc — a diagnostic, not a reflex meant to stay installed.
//
// Purpose: settle, from the CPU's own perspective (not the mind's `peek`
// round-trip), whether arming the goldfish-rtc alarm (google,goldfish-rtc at
// 0x101000, PLIC source 11) ever asserts its PLIC pending bit. Several
// mind-side attempts (via plain `poke`/`peek` over the port) armed the alarm
// with a deadline verified to be in the past by a wide margin, yet
// `peek 0xc001000 4` (the PLIC pending-bits word for sources 0-31) always
// read back zero. This program removes the port round-trip from the loop
// entirely: it arms the alarm and then busy-polls the PLIC pending register
// with ordinary S-mode loads for several seconds, recording what it saw.
//
// Layout (all offsets from RTC base 0x101000, per the standard
// google,goldfish-rtc register map used by the AOSP driver and QEMU's model):
//   0x00 TIME_LOW   0x04 TIME_HIGH   0x08 ALARM_LOW   0x0c ALARM_HIGH
//   0x10 IRQ_ENABLED  0x18 ALARM_STATUS
#![no_std]
#![no_main]

use core::arch::global_asm;

global_asm!(
    ".section .text.start",
    ".globl _start",
    "_start:",
    // ---- arm the alarm for time+2s ----
    "li    t0, 0x101000",
    "lwu   t1, 0(t0)",      // t1 = TIME_LOW
    "lwu   t2, 4(t0)",      // t2 = TIME_HIGH
    "li    t3, 2000000000", // +2s in ns
    "add   t1, t1, t3",     // t1 = TIME_LOW + 2e9 (may carry past bit 31)
    "srli  t4, t1, 32",
    "add   t2, t2, t4",     // t2 = new ALARM_HIGH
    "sw    t1, 8(t0)",      // ALARM_LOW  (low 32 bits of t1)
    "sw    t2, 12(t0)",     // ALARM_HIGH
    "li    t5, 1",
    "sw    t5, 16(t0)",     // IRQ_ENABLED = 1
    // ---- busy-poll PLIC pending[0..31] and RTC ALARM_STATUS for ~4s ----
    "li    t0, 0x200bff8",  // CLINT mtime MMIO
    "ld    t1, 0(t0)",      // start
    "li    t2, 40000000",   // 4s at 10 MHz timebase
    "add   t2, t1, t2",     // deadline
    "probe_loop:",
    "li    t3, 0xc001000",
    "lw    t4, 0(t3)",      // PLIC pending word for sources 0-31
    "li    t5, 0x101018",
    "lw    t6, 0(t5)",      // RTC ALARM_STATUS (best-effort)
    "bnez  t4, probe_found",
    "li    t0, 0x200bff8",
    "ld    t1, 0(t0)",
    "blt   t1, t2, probe_loop",
    // timeout: never observed a pending bit
    "la    t0, results",
    "sw    t4, 0(t0)",
    "sw    t6, 4(t0)",
    "sw    zero, 8(t0)",
    "j     probe_done",
    "probe_found:",
    "la    t0, results",
    "sw    t4, 0(t0)",
    "sw    t6, 4(t0)",
    "li    t1, 1",
    "sw    t1, 8(t0)",
    "probe_done:",
    "probe_halt:",
    "wfi",
    "j     probe_halt",
    "",
    ".section .data",
    ".align 3",
    ".globl results",
    // results[0]=last PLIC pending word, results[4]=last ALARM_STATUS,
    // results[8]=1 if a pending bit was ever observed, else 0.
    "results: .word 0, 0, 0",
);

#[panic_handler]
fn on_panic(_: &core::panic::PanicInfo) -> ! {
    loop {}
}
