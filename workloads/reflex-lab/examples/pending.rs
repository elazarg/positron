//! Keep one interrupt pending after its predicted wake time was too early.
//! The same edge code indexes a second table by (ready << 3) | age.
#![cfg_attr(target_os = "none", no_std, no_main)]

use reflex_lab::learn::{Delays, LIMIT};
use reflex_lab::pad::{CANCEL, FORWARD, WORDS};
use reflex_lab::sim::{Device, Machine};

// READ uses the same output byte as FORWARD on completion.
const READ: u8 = FORWARD;

const LAST: u8 = LIMIT - 1;
const MAX_CHANGES: usize = 15; // eight busy times and at most seven later ready times
type Witness = [u8; 4]; // age, ready, proposed command, replacement

#[repr(C)]
struct Trial {
    code: [u32; WORDS],
    table: Delays,
    start: u8,
    slack: u8,
    reserved: [u8; 2],
    steps: u32,
    changes: u32,
    history: [Witness; MAX_CHANGES],
}

#[derive(Clone, Copy)]
struct Status {
    index: u8,
    command: Option<u8>,
}

impl Device for Status {
    fn read(&mut self, offset: u64, width: usize) -> Option<u64> {
        (offset == 0 && width == 1).then_some(self.index.into())
    }

    fn write(&mut self, offset: u64, width: usize, value: u64) -> Option<()> {
        if offset != 40 || width != 1 || self.command.is_some() {
            return None;
        }
        self.command = Some(value as u8);
        Some(())
    }
}

type World<'a> = Machine<'a, Status, 16>;

fn run(mut world: World<'_>, steps: &mut u32) -> Result<u8, ()> {
    let before = world.ram;
    *steps += world.interrupt(0, 32).map_err(|_| ())?;
    if before != world.ram {
        return Err(());
    }
    world.device.command.ok_or(())
}

// Start with a real negative observation. Each further poll partitions the
// remaining first-ready times. The earliest possible wake in the next batch
// is age + 1. One ready branch covers that whole batch, since the visible
// inputs are identical. The still-busy branch includes permanent silence.
fn check(trial: &mut Trial) -> Result<Option<Witness>, ()> {
    let mut pending = Machine::new(
        &trial.code,
        trial.table,
        Status {
            index: trial.start,
            command: None,
        },
    );
    loop {
        let age = pending.device.index;
        let command = run(pending, &mut trial.steps)?;
        if age == LAST {
            return Ok((command != CANCEL).then_some([age, 0, command, CANCEL]));
        }
        let latest = LAST.min(age + 1 + trial.slack);
        if command <= age || command > latest {
            return Ok(Some([age, 0, command, latest]));
        }
        pending.device.index = command;
        let mut ready = pending;
        ready.device.index |= LIMIT;
        let action = run(ready, &mut trial.steps)?;
        if action != READ {
            return Ok(Some([command, 1, action, READ]));
        }
    }
}

fn repair(trial: &mut Trial) -> Result<(), ()> {
    if trial.start > LAST || trial.slack > LAST {
        return Err(());
    }
    trial.steps = 0;
    trial.changes = 0;
    while let Some(witness) = check(trial)? {
        let [age, ready, _, replacement] = witness;
        *trial.history.get_mut(trial.changes as usize).ok_or(())? = witness;
        trial.changes += 1;
        trial.table[(age | ready << 3) as usize] = replacement;
    }
    Ok(())
}

#[cfg(target_os = "none")]
mod resident {
    use super::*;
    use core::arch::{asm, global_asm};

    global_asm!(
        ".section .text.entry",
        ".globl _lab_start",
        "_lab_start: call resume",
        ".globl _planned",
        "_planned: ebreak",
        "j _planned",
    );

    #[unsafe(no_mangle)]
    extern "C" fn resume(trial: &mut Trial) -> u64 {
        u64::from(repair(trial).is_ok())
    }

    #[panic_handler]
    fn panic(_: &core::panic::PanicInfo) -> ! {
        unsafe { asm!("ebreak", options(noreturn)) }
    }
}

#[cfg(not(target_os = "none"))]
fn main() {
    all_starts();
}

#[cfg(not(target_os = "none"))]
#[cfg_attr(test, test)]
fn all_starts() {
    use reflex_lab::pad::{Model, Proposal};
    let model = Model::from_sample([3; 16], [1, 32, 32, 0, 3]).unwrap();
    let code = Proposal::default().emit(&model);
    for start in 0..LIMIT {
        for slack in 0..LIMIT {
            let mut trial = Trial {
                code,
                table: [0; 16],
                start,
                slack,
                reserved: [0; 2],
                steps: 0,
                changes: 0,
                history: [[0; 4]; MAX_CHANGES],
            };
            repair(&mut trial).unwrap();
            let polls = (LAST - start).div_ceil(slack + 1);
            assert_eq!(trial.changes, 2 * u32::from(polls) + 1);
            for wake in start + 1..=LIMIT {
                let mut age = start;
                let mut count = 0;
                while age < wake && age < LAST {
                    let next = trial.table[age as usize];
                    assert!(next > age && next <= LAST);
                    age = next;
                    count += 1;
                }
                if age >= wake {
                    assert!(age - wake <= slack);
                    assert_eq!(trial.table[(age | LIMIT) as usize], READ);
                } else {
                    assert_eq!(count, polls);
                    assert_eq!(trial.table[age as usize], CANCEL);
                }
            }
        }
    }
}

#[test]
fn refuse_uninterpretable_callbacks() {
    let mut trial = Trial {
        code: [0; WORDS],
        table: [9; 16],
        start: 3,
        slack: 1,
        reserved: [0; 2],
        steps: 0,
        changes: 0,
        history: [[0; 4]; MAX_CHANGES],
    };
    for words in [
        [0x6f, 0, 0],                       // never returns
        [0x100073, 0, 0],                   // no command
        [0x00058023, 0x02050423, 0x100073], // update the retry table
        [0x02050423, 0x02050423, 0x100073], // two commands
    ] {
        trial.code[..3].copy_from_slice(&words);
        assert!(repair(&mut trial).is_err());
        assert_eq!(trial.changes, 0);
        assert_eq!(trial.table, [9; 16]);
    }
}
