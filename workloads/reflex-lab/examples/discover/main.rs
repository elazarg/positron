//! Choose experiments and synthesize a driver for an anonymous attachment.
#![cfg_attr(target_os = "none", no_std, no_main)]

mod model;
mod plan;
mod reflex;

use plan::Planner;

#[cfg(target_os = "none")]
mod resident {
    use super::*;
    use core::arch::{asm, global_asm};

    global_asm!(
        ".section .text.entry",
        ".globl _lab_start",
        "_lab_start: call discover",
        ".option push",
        ".option norvc",
        ".globl _observe",
        "_observe: ebreak",
        "ret",
        ".globl _selected",
        "_selected: ebreak",
        "j _selected",
        ".option pop",
    );

    extern "C" {
        fn _observe(question: u64, live: u64) -> u64;
        fn _selected(code: *const u32, live: u64, table: u64, services: u64) -> !;
    }

    #[unsafe(no_mangle)]
    extern "C" fn discover(slack: u64, budget: u64, identify: u64) -> ! {
        if slack <= 1 && budget <= plan::LIMIT.into() && identify <= 1 {
            let mut planner = Planner::EMPTY;
            planner.populate(slack as u8);
            let selected = planner.learn(budget as u8, identify == 1, |q, live| unsafe {
                _observe(q.into(), live)
            });
            if let Some(s) = selected {
                let code = reflex::emit(s.table);
                if reflex::check(&code, s.table) {
                    unsafe { _selected(code.as_ptr(), s.live, s.table.into(), s.services.into()) }
                }
            }
        }
        unsafe { _selected(core::ptr::null(), 0, 0, 0) }
    }

    #[panic_handler]
    fn panic(_: &core::panic::PanicInfo) -> ! {
        unsafe { asm!("ebreak", options(noreturn)) }
    }
}

// Run the same decision procedure against the internal models on a host.
// The separately implemented device lives in bench/reflex_lab.
#[cfg(not(target_os = "none"))]
fn main() {
    use model::{Model, MODELS};
    println!("slack,budget,policy,probes,services,ambiguous");
    for slack in 0..=1 {
        let mut planner = Planner::EMPTY;
        planner.populate(slack);
        for budget in 0..=plan::LIMIT {
            for identify in [false, true] {
                let policy = if identify { "identify" } else { "task" };
                let (mut probes, mut services, mut ambiguous) = (0, 0, 0);
                for i in 0..MODELS {
                    let result = planner
                        .learn(budget, identify, |q, _| {
                            probes += 1;
                            Model(i as u8).predict(q).into()
                        })
                        .unwrap();
                    assert_ne!(result.live & (1 << i), 0);
                    assert!(reflex::check(&reflex::emit(result.table), result.table));
                    // Every member of the same final group has the same
                    // transcript. Count the group's joint cost just once.
                    if result.live.trailing_zeros() as usize == i {
                        services += u32::from(result.services);
                    }
                    ambiguous += (result.live.count_ones() > 1) as u16;
                }
                println!("{slack},{budget},{policy},{probes},{services},{ambiguous}");
            }
        }
    }
}

#[cfg(test)]
mod tests;
