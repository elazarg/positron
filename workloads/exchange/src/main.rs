//! Trusted stream endpoints. The planner on a separate hart receives indices only.
#![no_std]
#![no_main]

mod plan;
use core::arch::{asm, global_asm};
use core::sync::atomic::{
    AtomicU64,
    Ordering::{Acquire, Relaxed, Release},
};
use plan::{compile, Layout, Order, Plan, N, SLOTS};

const WORDS: usize = 64;
const MAX: usize = 8;
const RESERVE: *mut u64 = 0x80900000 as *mut _;
const MAIL: usize = 0x80414000;
type Cell = AtomicU64;

#[repr(C)]
struct Stats {
    full: Cell,
    inplace: Cell,
    saves: Cell,
    peak: Cell,
    admitted: Cell,
    refused: Cell,
    order: [Cell; 4],
}

#[repr(C)]
struct Stream {
    ready: Cell,
    done: Cell,
    verified: Cell,
    error: Cell,
    limit: Cell,
    count: Cell,
    seed: Cell,
    certified: Cell,
    producer_satp: Cell,
    consumer_satp: Cell,
    layouts: [Layout; MAX],
    stats: [Stats; MAX],
}

// Only the mailbox can be modified by the guest planner. The consumer copies
// each proposed permutation ONCE, then validates and uses the private copy.
#[repr(C)]
struct Inbox {
    stamp: Cell,
    order: [Cell; 4],
}

fn idle() -> ! {
    loop {
        core::hint::spin_loop();
    }
}

fn satp() -> u64 {
    let mode;
    unsafe { asm!("csrr {}, satp", out(reg) mode, options(nomem, nostack)) }
    mode
}

fn source(key: u64, i: usize, j: usize) -> u64 {
    let x = key ^ ((i * WORDS + j) as u64).wrapping_mul(0xd6e8feb86659fd93);
    x.rotate_left(23).wrapping_add(x >> 7)
}

// Pure two-input operation. Each destination can read either or both of its
// own original words, with the same lane index in every source tile.
fn mix(a: u64, b: u64, dst: usize) -> u64 {
    a.rotate_left(11) ^ b.wrapping_add(dst as u64)
}

#[no_mangle]
#[link_section = ".text.entry"]
unsafe extern "C" fn _produce(s: &Stream, frame: *mut u64) -> ! {
    s.producer_satp.store(satp(), Release);
    let mut ticket = 0;
    loop {
        let limit = s.limit.load(Acquire);
        if limit != 0 && ticket >= limit {
            core::hint::spin_loop();
            continue;
        }
        let layout = &s.layouts[ticket as usize % s.count.load(Relaxed) as usize];
        ticket += 1;
        let key = ticket.wrapping_mul(0x9e3779b97f4a7c15) ^ s.seed.load(Relaxed);
        for i in 0..N {
            for j in 0..WORDS {
                frame.add(i * WORDS + j).write(source(key, i, j));
            }
        }
        s.ready.store(ticket, Release);
        while s.done.load(Acquire) != ticket {
            core::hint::spin_loop();
        }
        // Recompute expected values without allocating another frame.
        for (d, &[a, b]) in layout.iter().enumerate() {
            for j in 0..WORDS {
                let expected = mix(source(key, a.into(), j), source(key, b.into(), j), d);
                if frame.add(d * WORDS + j).read() != expected {
                    s.error.store(ticket, Release);
                    idle();
                }
            }
        }
        s.verified.store(ticket, Release);
    }
}

unsafe fn transform(frame: *mut u64, layout: &Layout, plan: Option<&Plan>) {
    let mut scratch = [[0u64; WORDS]; SLOTS];
    if let Some(plan) = plan {
        let tmp = scratch.as_mut_ptr().cast::<u64>();
        let pointers: [*mut u64; N + SLOTS] = core::array::from_fn(|i| {
            if i < N {
                frame.add(i * WORDS)
            } else {
                tmp.add((i - N) * WORDS)
            }
        });
        for step in plan.steps {
            let out = frame.add(step.dst as usize * WORDS);
            for j in 0..WORDS {
                let a = pointers[step.left as usize].add(j).read();
                let b = pointers[step.right as usize].add(j).read();
                // A dying operand and the saved tile may occupy the same slot.
                if step.save != 0 {
                    pointers[step.save as usize].add(j).write(out.add(j).read());
                }
                out.add(j).write(mix(a, b, step.dst as usize));
            }
        }
    } else {
        frame.copy_to_nonoverlapping(RESERVE, N * WORDS);
        for (dst, &[a, b]) in layout.iter().enumerate() {
            for j in 0..WORDS {
                let x = RESERVE.add(a as usize * WORDS + j).read();
                let y = RESERVE.add(b as usize * WORDS + j).read();
                frame.add(dst * WORDS + j).write(mix(x, y, dst));
            }
        }
    }
}

fn consider(current: &mut Option<Plan>, layout: &Layout, order: Order, stats: &Stats) -> bool {
    if let Some(new) = compile(layout, order) {
        if current.is_none_or(|p| (new.copies, new.peak) < (p.copies, p.peak)) {
            for (i, chunk) in order.chunks_exact(8).enumerate() {
                stats.order[i].store(u64::from_le_bytes(chunk.try_into().unwrap()), Relaxed);
            }
            stats.peak.store(new.peak as u64, Relaxed);
            *current = Some(new);
            return true;
        }
    }
    false
}

#[no_mangle]
#[link_section = ".text.aux"]
unsafe extern "C" fn _consume(s: &Stream, frame: *mut u64) -> ! {
    s.consumer_satp.store(satp(), Release);
    let count = s.count.load(Relaxed) as usize;
    let mut plans = [None; MAX];
    let mut last = [0u64; MAX];
    let mut certified = 0;
    for (k, plan) in plans[..count].iter_mut().enumerate() {
        let stats = &s.stats[k];
        for order in [
            core::array::from_fn(|i| i as u8),
            core::array::from_fn(|i| (N - i - 1) as u8),
        ] {
            consider(plan, &s.layouts[k], order, stats);
        }
        if plan.is_some() {
            certified |= 1 << k;
        }
    }
    s.certified.store(certified, Release);
    let mut ticket = 0;
    loop {
        while s.ready.load(Acquire) != ticket + 1 {
            core::hint::spin_loop();
        }
        let k = ticket as usize % count;
        let stats = &s.stats[k];
        let inbox = &*((MAIL + 1024) as *const Inbox).add(k);
        let stamp = inbox.stamp.load(Acquire);
        if stamp != last[k] {
            last[k] = stamp;
            let mut order = [0u8; N];
            for (i, word) in inbox.order.iter().enumerate() {
                order[i * 8..i * 8 + 8].copy_from_slice(&word.load(Relaxed).to_le_bytes());
            }
            if consider(&mut plans[k], &s.layouts[k], order, stats) {
                stats.admitted.fetch_add(1, Relaxed);
                certified |= 1 << k;
                s.certified.store(certified, Release);
            } else {
                stats.refused.fetch_add(1, Relaxed);
            }
        }
        transform(frame, &s.layouts[k], plans[k].as_ref());
        if let Some(plan) = &plans[k] {
            stats.inplace.fetch_add(1, Relaxed);
            stats.saves.fetch_add(plan.copies as u64, Relaxed);
        } else {
            stats.full.fetch_add(1, Relaxed);
        }
        ticket += 1;
        s.done.store(ticket, Release);
    }
}

// A separate memory tenant writes the entire relinquished range continuously.
#[no_mangle]
#[link_section = ".text.aux"]
unsafe extern "C" fn _tenant(progress: &Cell) -> ! {
    let mut epoch = 0u64;
    loop {
        epoch += 1;
        for i in 0..N * WORDS {
            RESERVE.add(i).write_volatile(epoch ^ i as u64);
        }
        progress.store(epoch, Release);
    }
}

global_asm!(
    r#"
    .section .text.aux,"ax"
    .balign 4
    .global _probe
_probe:
    sd a1, 0(a0)
    j .
"#
);

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    idle()
}
