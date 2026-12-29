//! Ask only for distinctions that change the smallest usable read.
pub const ALL: u16 = 0x1ff;
pub const BLOCK: u16 = 512;
pub const MAX: u16 = 8 * BLOCK;

// Bits 0..3 accept and charge multiples of 1, 2, 4 or 8 blocks.
// Bits 4..7 accept the same multiples without charging. Bit 8 always refuses.
fn split(live: u16, blocks: u16) -> [u16; 3] {
    let charged = (blocks << 1) - 1;
    let quiet = charged << 4;
    [live & !(quiet | charged), live & quiet, live & charged]
}

pub fn rounded(size: u16, unit: u16) -> u16 {
    size.div_ceil(BLOCK * unit) * unit
}

fn agreed(live: u16, size: u16) -> bool {
    let charged = live & 15;
    if charged == 0 {
        return true;
    }
    // Powers of two divide one another. Equal rounded sizes at the
    // two extremes imply equality for every intermediate alignment.
    live == charged
        && rounded(size, charged & charged.wrapping_neg()) == rounded(size, 1 << charged.ilog2())
}

#[derive(Default, PartialEq, Eq, PartialOrd, Ord)]
struct Cost {
    depth: u16,
    probes: u16,
    blocks: u16,
    question: u16,
}

fn best(live: u16, size: u16) -> Cost {
    if agreed(live, size) {
        return Cost::default();
    }
    let count = live.count_ones() as u16;
    let mut best_cost = Cost {
        depth: u16::MAX,
        ..Cost::default()
    };
    for question in [1, 2, 4, 8] {
        let groups = split(live, question);
        if groups.contains(&live) {
            continue;
        }
        let mut cost = Cost {
            depth: 1,
            probes: count,
            blocks: count * question,
            question,
        };
        for group in groups {
            if group != 0 {
                let child = best(group, size);
                cost.depth = cost.depth.max(child.depth + 1);
                cost.probes += child.probes;
                cost.blocks += child.blocks;
            }
        }
        best_cost = best_cost.min(cost);
    }
    best_cost
}

pub fn learn(size: u16, mut live: u16, mut observe: impl FnMut(u16, u16) -> u64) -> u16 {
    if size == 0 || size > MAX || live & !ALL != 0 {
        return 0;
    }
    while live != 0 {
        let q = best(live, size).question;
        if q == 0 {
            break;
        }
        let reply = observe(q, live);
        if reply > 2 {
            return 0;
        }
        live = split(live, q)[reply as usize];
    }
    live
}

/// A check on the granted revision can itself be the experiment. Try
/// the cheapest remaining span. Only a rejection can justify a larger one.
/// The three successors distinguish rejection, quiet and charged replies.
pub fn attempt(size: u16, live: u16) -> Option<(u16, [u16; 3])> {
    if size == 0 || size > MAX || live & !ALL != 0 || live & 15 == 0 {
        return None;
    }
    let span = rounded(size, 1 << live.trailing_zeros());
    // A six-block read tests divisibility by two, not by four or eight.
    let groups = split(live, 1 << span.trailing_zeros());
    Some((1 << groups[2].ilog2(), groups))
}
