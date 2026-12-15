#![no_std]
#![no_main]

use core::sync::atomic::{
    AtomicU64,
    Ordering::{Relaxed, Release},
};

const N: usize = 32;
const BUDGET: usize = 4096;
type Layout = [[u8; 2]; N];

// A processed tile still needs its original saved iff it has an unprocessed
// reader. Try free writes first. Otherwise prefer closing live ranges to
// opening new ones. The stack tracks unexplored siblings for backtracking.
fn search(graph: &Layout) -> Option<[u8; N]> {
    let mut readers = [0u32; N];
    for (i, pair) in graph.iter().enumerate() {
        for &src in pair {
            readers[src as usize] |= 1 << i;
        }
    }
    let mut order = [0u8; N];
    let mut alternatives = [0u32; N];
    let mut frontier = [0u32; N + 1];
    let mut depth = 0;
    let mut pending = u32::MAX;
    alternatives[0] = pending;
    for _ in 0..BUDGET {
        let mut choices = alternatives[depth];
        let mut best = None;
        let mut best_key = (true, u32::MAX, u32::MAX, u32::MAX);
        while choices != 0 {
            let i = choices.trailing_zeros() as usize;
            choices &= choices - 1;
            let after = pending ^ (1 << i);
            let mut next = frontier[depth];
            let [x, y] = graph[i].map(usize::from);
            let near = next & ((1 << x) | (1 << y));
            for src in [x, y] {
                if readers[src] & after == 0 {
                    next &= !(1 << src);
                }
            }
            let users = readers[i] & after;
            if users != 0 {
                next |= 1 << i;
            }
            if next.count_ones() > 2 {
                continue;
            }
            let key = (
                users != 0,
                next.count_ones(),
                2 - near.count_ones(),
                users.count_ones(),
            );
            if key < best_key {
                best = Some((i, next));
                best_key = key;
            }
        }
        if let Some((i, next)) = best {
            order[depth] = i as u8;
            alternatives[depth] &= !(1 << i);
            pending &= !(1 << i);
            depth += 1;
            if pending == 0 {
                return Some(order);
            }
            alternatives[depth] = pending;
            frontier[depth] = next;
        } else {
            depth = depth.checked_sub(1)?;
            pending |= 1 << order[depth];
        }
    }
    None
}

#[repr(C)]
struct Proposal {
    revision: AtomicU64,
    tiles: [AtomicU64; 4],
}

#[no_mangle]
#[link_section = ".text.entry"]
unsafe extern "C" fn _start(mail: *const u8, count: usize, revision: u64) -> ! {
    for i in 0..count {
        let graph = &*mail.cast::<Layout>().add(i);
        if let Some(order) = search(graph) {
            let proposal = &*mail.add(1024).cast::<Proposal>().add(i);
            for (cell, chunk) in proposal.tiles.iter().zip(order.chunks_exact(8)) {
                cell.store(u64::from_le_bytes(chunk.try_into().unwrap()), Relaxed);
            }
            proposal.revision.store(revision, Release);
        }
    }
    idle()
}

fn idle() -> ! {
    loop {
        core::hint::spin_loop();
    }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    idle()
}
