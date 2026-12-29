//! A replacement for the learner in the same S-mode cell. Reuse one
//! calibration while varying a proposed handler and the test inputs.
#![cfg_attr(target_os = "none", no_std, no_main)]

use reflex_lab::learn::Delays;
use reflex_lab::pad::{self, Counts, Model, FIELDS, WORDS};

#[repr(C)]
struct Trial {
    code: [u32; WORDS],
    table: Delays,
    observed: Delays,
    reply: [u8; FIELDS],
    reserved: [u8; 3],
    first_steps: u32,
    single_steps: u32,
    total_steps: u32,
    failed_pass: u32,
    witness: pad::Witness,
}

fn screen(trial: &mut Trial) -> Option<()> {
    let model = Model::from_sample(trial.observed, trial.reply)?;
    let mut counts = Counts::default();
    trial.failed_pass = 0;
    trial.witness = pad::Witness::default();
    for pass in 1..=10 {
        let (mask, distance) = match pass {
            1..=8 => (1 << (pass - 1), None),
            _ => (1, Some((pass - 8) as usize)),
        };
        let failure = pad::check_cases(
            &trial.code,
            trial.table,
            &model,
            &mut counts,
            mask,
            distance,
        )
        .ok()?;
        if pass == 1 {
            trial.first_steps = counts.instructions;
        }
        if pass <= 8 {
            trial.single_steps = counts.instructions;
        }
        if let Some(witness) = failure {
            trial.failed_pass = pass;
            trial.witness = witness;
            break;
        }
    }
    trial.total_steps = counts.instructions;
    Some(())
}

#[cfg(target_os = "none")]
mod resident {
    use super::*;
    use core::arch::{asm, global_asm};

    global_asm!(
        ".section .text.entry",
        ".globl _lab_start",
        "_lab_start: call run_trial",
        ".globl _screened",
        "_screened: ebreak",
        "j _screened",
    );

    #[unsafe(no_mangle)]
    extern "C" fn run_trial(trial: &mut Trial) -> u64 {
        u64::from(screen(trial).is_some())
    }

    #[panic_handler]
    fn panic(_: &core::panic::PanicInfo) -> ! {
        unsafe { asm!("ebreak", options(noreturn)) }
    }
}

// The same experiment can be checked without a gate on a development host.
#[cfg(not(target_os = "none"))]
fn main() {
    let reply = [1, 32, 32, 0, 3];
    let model = Model::from_sample([1; 16], reply).unwrap();
    let mut trial = Trial {
        code: pad::repair(&model).unwrap().code,
        table: [1; 16],
        observed: [1; 16],
        reply,
        reserved: [0; 3],
        first_steps: 0,
        single_steps: 0,
        total_steps: 0,
        failed_pass: 0,
        witness: pad::Witness::default(),
    };
    screen(&mut trial).unwrap();
    assert_eq!(trial.failed_pass, 0);
    assert_eq!(trial.single_steps, 8 * trial.first_steps);
    // A two-field fault sometimes reaches the cancel path earlier.
    assert!(trial.single_steps < trial.total_steps && trial.total_steps < 10 * trial.first_steps);
    trial.code[10] = 0x0012f293; // andi t0,t0,1 instead of testing received == 32
    screen(&mut trial).unwrap();
    assert_eq!((trial.failed_pass, trial.witness.damage), (2, 2));
    trial.table[0] = 0;
    screen(&mut trial).unwrap();
    assert_eq!((trial.failed_pass, trial.witness.damage), (1, 0));
}
