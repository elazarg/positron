//! A freestanding operator experiment. Breakpoints exchange only one
//! question/answer at a time and finally the address of a result.
#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use reflex_lab::{learn, pad};

global_asm!(
    ".section .text.entry",
    ".globl _lab_start",
    ".balign 4",
    "_lab_start: call experiment",
    ".option push",
    ".option norvc",
    ".globl _sample",
    "_sample: ebreak",
    "ret",
    ".globl _capture",
    "_capture: ebreak",
    "ret",
    ".globl _review",
    "_review: ebreak",
    "ret",
    ".globl _finished",
    "_finished: ebreak",
    "j _finished",
    ".option pop",
);

extern "C" {
    fn _sample(gap: u64, tick: u64) -> u64;
    fn _capture(gap: u64, tick: u64) -> u64;
    fn _review(report: *const Report, requested: u64) -> u64;
    fn _finished(status: u64) -> !;
}

#[repr(C)]
struct Report {
    header: [u32; 8],
    ticks: u64,
    history: [pad::Witness; pad::MAX_REPAIRS],
    code: [u32; pad::WORDS],
    delays: learn::Delays,
}

fn now() -> u64 {
    let time;
    unsafe { asm!("rdtime {}", out(reg) time, options(nostack)) };
    time
}

#[unsafe(no_mangle)]
extern "C" fn experiment(options: u64, next_gap: u64) -> ! {
    let strategy = if options & 1 == 0 {
        learn::Strategy::Predict
    } else {
        learn::Strategy::Split
    };
    // An external check of the proposed timer can invalidate a successful
    // rehearsal. Relearn once with fresh evidence. Never retry indefinitely.
    for _ in 0..2 {
        let report = rehearse(strategy);
        let mut requested = 0;
        if report.header[0] == 0 {
            requested = 1 << (next_gap & 15);
            if options & 2 != 0 {
                requested |= learn::boundaries(&report.delays);
            }
        }
        // Low 16 bits say ready at the proposed time. High 16 say ready
        // one tick earlier. A valid boundary has exactly the low bit.
        let observed = unsafe { _review(&report, requested) };
        if report.header[0] != 0 || observed == requested {
            unsafe { _finished(report.header[0].into()) }
        }
    }
    unsafe { _finished(4) }
}

fn rehearse(strategy: learn::Strategy) -> Report {
    let fit = learn::learn(strategy, |gap, tick| unsafe {
        _sample(gap.into(), tick.into()) == 1
    });
    let mut report = Report {
        header: [
            1,
            fit.probes.into(),
            fit.revision.into(),
            0,
            0,
            0,
            0,
            pad::SNAPSHOT_BYTES as u32,
        ],
        ticks: 0,
        history: [pad::Witness::default(); pad::MAX_REPAIRS],
        code: [0; pad::WORDS],
        delays: [0; learn::GAPS],
    };
    if let Some(delays) = fit.delays {
        let observed = unsafe { _capture(0, delays[0].into()) }.to_le_bytes();
        let Some(model) =
            pad::Model::from_sample(delays, observed[..pad::FIELDS].try_into().unwrap())
        else {
            report.header[0] = 3;
            return report;
        };
        let start = now();
        match pad::repair(&model) {
            Ok(found) => {
                report.ticks = now().wrapping_sub(start);
                report.header[0] = 0;
                report.header[3] = found.repairs as u32;
                report.header[4] = found.counts.instructions;
                report.header[5] = found.counts.edges;
                report.header[6] = found.counts.forks;
                report.history = found.history;
                report.code = found.code;
                report.delays = found.candidate.delays;
            }
            Err(_) => report.header[0] = 2,
        }
    }
    report
}

#[panic_handler]
fn panic(_info: &PanicInfo) -> ! {
    unsafe { asm!("ebreak", options(noreturn)) }
}
