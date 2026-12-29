//! Rehearse controllers whose next signal can depend on our last read.
#![cfg_attr(target_os = "none", no_std, no_main)]

mod handler;
mod machine;
mod plan;

use machine::Task;
use plan::Planner;

#[cfg(target_os = "none")]
mod resident {
    use super::*;
    use core::arch::{asm, global_asm};

    global_asm!(
        ".section .text.entry",
        ".globl _lab_start",
        "_lab_start: call effects",
        ".option push",
        ".option norvc",
        ".globl _ready",
        "_ready: ebreak",
        "ret",
        ".globl _observe",
        "_observe: ebreak",
        "ret",
        ".globl _selected",
        "_selected: ebreak",
        "ret",
        ".option pop",
    );

    extern "C" {
        fn _ready() -> u64;
        fn _observe(question: u64, known: u64, value: u64) -> u64;
        fn _selected(
            code: *const u32,
            known: u64,
            value: u64,
            table: u64,
            services: u64,
            witness: u64,
        );
    }

    #[unsafe(no_mangle)]
    extern "C" fn effects(slack: u64, feedback: u64) -> ! {
        assert!(slack <= 1 && feedback <= 1);
        let mut planner = Planner::new(Task {
            can_wait: slack == 1,
            feedback: feedback == 1,
        });
        planner.build();
        loop {
            // The immutable search results survive. Each call to learn
            // starts a new attachment with all seven fields unknown.
            let mode = unsafe { _ready() };
            assert!(mode < 16);
            let result = planner.learn((mode & 7) as u8, mode & 8 != 0, |q, live| unsafe {
                _observe(q.into(), live.known.into(), live.value.into())
            });
            if let Some(s) = result {
                unsafe {
                    _selected(
                        s.code.as_ptr(),
                        s.belief.known.into(),
                        s.belief.value.into(),
                        s.table.into(),
                        s.services.into(),
                        s.witness.into(),
                    )
                }
            } else {
                unsafe { _selected(core::ptr::null(), 0, 0, 0, 0, 0) }
            }
        }
    }

    #[panic_handler]
    fn panic(_: &core::panic::PanicInfo) -> ! {
        unsafe { asm!("ebreak", options(noreturn)) }
    }
}

#[cfg(not(target_os = "none"))]
fn main() {
    use machine::{Model, BITS, COUNT};
    use plan::{Belief, NO_WITNESS};
    let argument = std::env::args().nth(1);
    if argument.as_deref() == Some("--matrix") {
        // Independent tests compare all outcomes, including the unsafe
        // and non-minimal tables that are absent from a winning tree.
        use std::io::{self, Write};
        let mut out = io::BufWriter::new(io::stdout().lock());
        for can_wait in [false, true] {
            for feedback in [false, true] {
                let task = Task { can_wait, feedback };
                for m in 0..COUNT {
                    for t in 0..machine::TABLES {
                        let cost = Model(m).cost(task, t).unwrap_or(u32::MAX);
                        out.write_all(&(cost as u16).to_le_bytes()).unwrap();
                    }
                }
            }
        }
        out.flush().unwrap();
        return;
    }
    let example = argument.map(|s| {
        let m = s
            .parse::<u8>()
            .expect("expected a model number from 0 to 127");
        assert!(m < COUNT);
        Model(m)
    });
    if example.is_none() {
        println!("slack,feedback,intervene,budget,services,observations,reads,first");
    }
    for slack in 0..2 {
        for feedback in 0..2 {
            let mut planner = Planner::new(Task {
                can_wait: slack == 1,
                feedback: feedback == 1,
            });
            planner.build();
            for intervene in 0..2 {
                if let Some(m) = example {
                    println!("slack {slack}, feedback {feedback}, intervention {intervene}");
                    let s = planner
                        .learn(4, intervene == 1, |q, live| {
                            let value = m.predict(q);
                            println!(
                                "  {} possible, question {q} returned {value}",
                                COUNT >> live.known.count_ones()
                            );
                            value.into()
                        })
                        .unwrap();
                    assert!(s.belief.contains(m.0));
                    assert_eq!(handler::rehearse(&s.code), Some(s.table));
                    println!(
                        "  {} possible, table {:#05x}, group cost {}",
                        COUNT >> s.belief.known.count_ones(),
                        s.table,
                        s.services
                    );
                    if s.witness != NO_WITNESS {
                        let q = s.witness & 15;
                        println!(
                            "  Predicted wire at {q} and {} with a read is {} and {}",
                            q + 32,
                            s.witness >> 4,
                            1 - (s.witness >> 4)
                        );
                    }
                } else {
                    for budget in 0..=BITS as u8 {
                        let c = planner.decide(Belief::default(), budget, intervene == 1);
                        println!(
                            "{slack},{feedback},{intervene},{budget},{},{},{},{}",
                            c.services, c.observations, c.reads, c.question
                        );
                    }
                }
            }
        }
    }
}

#[cfg(test)]
mod tests;
