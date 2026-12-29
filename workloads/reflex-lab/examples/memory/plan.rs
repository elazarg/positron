//! One handler input can stand for three different histories. Only
//! unanimous arrival predictions permit skipping on the other signal.
use super::handler::{emit, rehearse, Code};

const HISTORIES: usize = 9;
const MAPS: u32 = 1 << HISTORIES;
const STATES: usize = 5 * 5 * 5;
const COLUMNS: [usize; 3] = [1, 5, 25];
pub const STOP: u8 = 127;

// Derive the two outcomes at ticks 1 and 2 on a disposable slot.
// Service drains the slot even though its result is hidden.
pub fn history(q: u8) -> usize {
    let mut full = false;
    let mut pair = 0;
    for i in 0..2 {
        full |= q & (1 << i) != 0;
        pair *= 3;
        if q & (64 >> i) != 0 {
            pair += 1 + usize::from(full);
            full = false;
        }
    }
    pair
}

fn experiments() -> [u8; HISTORIES] {
    let mut result = [STOP; HISTORIES];
    for q in 0..STOP {
        if q & 0x1c == 4 {
            let h = history(q);
            result[h] = result[h].min(q);
        }
    }
    assert!(!result.contains(&STOP));
    result
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Belief {
    pub known: u16,
    pub value: u16,
}

impl Belief {
    // Per last outcome, 0..3 agreements so far, or 4 for a conflict.
    // Once both signals are possible, a third answer cannot help.
    fn index(self) -> usize {
        let mut index = 0;
        for (last, stride) in COLUMNS.into_iter().enumerate() {
            let known = self.known & (0b001001001 << last);
            let ones = known & self.value;
            let digit = if ones != 0 && ones != known {
                4
            } else {
                known.count_ones() as usize
            };
            index += digit * stride;
        }
        index
    }

    // A set bit in mask permits trusting the signal for this last outcome.
    // The response for older = skip fixes its polarity.
    fn table(self, mask: u8) -> u16 {
        let mut half = 0;
        for last in 0..3 {
            let bits = if mask & (1 << last) == 0 {
                3
            } else {
                1 << (self.value >> last & 1)
            };
            half |= bits << (2 * last);
        }
        half * 65 // same decisions in both clock phases
    }

    // Use the transitions measured in the interpreter. An unknown
    // arrival bit obliges the handler to request on both wire values.
    pub fn covers(self, table: u16) -> bool {
        (0..HISTORIES).all(|h| {
            let either = 1 << h;
            let required = if self.known & either == 0 {
                3
            } else {
                1 << u16::from(self.value & either != 0)
            };
            let bits = (required << (2 * (h % 3))) * 65;
            table & bits == bits
        })
    }
}

// A certified arrival always returns data. On quiet ticks, a fixed
// nine-bit map determines the next outcome. Flipping the polarity of
// every quiet bit in a column permutes these 512 equally weighted maps.
fn cost(mask: u8) -> u32 {
    let mut total = 0;
    for quiet in 0..MAPS {
        let mut paths = [0u16; HISTORIES];
        paths[0] = 2; // both starting phases
        let mut requests = 0;
        for tick in -2..=10 {
            let branch = (1..=8).contains(&tick);
            requests <<= u32::from(branch);
            let mut next = [0; HISTORIES];
            for (h, count) in paths.into_iter().enumerate() {
                let last = h % 3;
                let read = mask & (1 << last) == 0 || quiet & (1 << h) != 0;
                next[last * 3 + usize::from(read)] += count;
                if branch {
                    next[last * 3 + 2] += count;
                    requests += u32::from(count);
                }
                if read {
                    requests += u32::from(count);
                }
            }
            paths = next;
        }
        total += requests;
    }
    total
}

fn certified(index: usize) -> u8 {
    let mut mask = 0;
    for (i, stride) in COLUMNS.into_iter().enumerate() {
        if index / stride % 5 == 3 {
            mask |= 1 << i;
        }
    }
    mask
}

#[derive(Clone, Copy, Default, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Score {
    pub services: u32,
    pub observations: u16,
    pub reads: u16,
    pub question: u8,
}

// Normalize to 512 arrival maps, including at internal nodes. The
// largest sum before halving is 2 * 512 * 512 * 512 * 13 < 2^32.
impl Score {
    fn ask(q: u8, a: Self, b: Self) -> Self {
        Self {
            services: (a.services + b.services) / 2,
            observations: (a.observations + b.observations) / 2 + MAPS as u16,
            reads: (a.reads + b.reads) / 2 + (q >> 5).count_ones() as u16 * MAPS as u16,
            question: q,
        }
    }
}

pub struct Planner {
    tests: [u8; HISTORIES],
    costs: [u32; 8],
    decisions: [[u8; STATES]; HISTORIES + 1],
    pub roots: [Score; HISTORIES + 1],
    pub revisions: [Score; HISTORIES + 1],
}

pub struct Selection {
    pub belief: Belief,
    pub original: u16,
    pub counterexample: u8,
    pub table: u16,
    pub services: u32,
    pub code: Code,
}

impl Planner {
    pub fn build() -> Self {
        let tests = experiments();
        let costs = core::array::from_fn(|m| cost(m as u8));
        let mut planner = Self {
            tests,
            costs,
            decisions: [[STOP; STATES]; HISTORIES + 1],
            roots: [Score::default(); HISTORIES + 1],
            revisions: [Score::default(); HISTORIES + 1],
        };
        let mut scores = [Score::default(); STATES];
        for left in 0..=HISTORIES {
            // All successors have larger indices. Their entries still
            // hold the optimum with one fewer observation available.
            for index in 0..STATES {
                let allowed = certified(index);
                let mut best = Score {
                    services: planner.cheapest(allowed, Belief::default()).0 * MAPS,
                    question: STOP,
                    ..Score::default()
                };
                if left != 0 {
                    for (last, stride) in COLUMNS.into_iter().enumerate() {
                        let n = index / stride % 5;
                        if n >= 3 {
                            continue;
                        }
                        // Within one column unasked histories are
                        // exchangeable. Try the least costly one first.
                        let q = tests[3 * n + last];
                        let same = scores[index + stride];
                        let other = if n == 0 {
                            same
                        } else {
                            scores[index + (4 - n) * stride]
                        };
                        best = best.min(Score::ask(q, same, other));
                    }
                }
                scores[index] = best;
                planner.decisions[left][index] = best.question;
            }
            planner.roots[left] = scores[0];
            if left + 3 <= HISTORIES {
                let mut score = scores[1 + 5 + 25];
                for &q in tests[..3].iter().rev() {
                    score = Score::ask(q, score, score);
                }
                planner.revisions[left + 3] = score;
            }
        }
        planner
    }

    fn cheapest(&self, allowed: u8, belief: Belief) -> (u32, u16) {
        (0..8)
            .filter(|&mask| mask & !allowed == 0)
            .map(|mask| (self.costs[mask as usize], belief.table(mask)))
            .min()
            .unwrap()
    }

    pub fn learn(
        &self,
        budget: usize,
        revise: bool,
        mut observe: impl FnMut(u8, Belief) -> u64,
    ) -> Option<Selection> {
        if budget > HISTORIES || (revise && budget < 3) {
            return None;
        }
        let mut belief = Belief::default();
        let mut original = 0;
        let mut counterexample = 0;
        for step in 0..budget {
            let q = if revise && step < 3 {
                self.tests[step]
            } else {
                self.decisions[budget - step][belief.index()]
            };
            if q == STOP {
                break;
            }
            let bit = 1 << history(q);
            if belief.known & bit != 0 {
                return None;
            }
            let reply = observe(q, belief);
            if reply > 1 {
                return None;
            }
            belief.known |= bit;
            belief.value |= bit * reply as u16;
            if revise && step == 2 {
                // Freeze the cheap one-step proposal. Subsequent tests
                // challenge its predictions before anything can run.
                let table = belief.table(7);
                original = rehearse(&emit(table))?;
                if original != table {
                    return None;
                }
            } else if original != 0 && counterexample == 0 {
                // Every probe ends with a ready packet. Would the
                // interpreted proposal have missed this observation?
                let key = 2 * (history(q) % 3) + reply as usize;
                if original & (1 << key) == 0 {
                    counterexample = q;
                }
            }
        }
        let (cost, table) = self.cheapest(certified(belief.index()), belief);
        let code = emit(table);
        let measured = rehearse(&code)?;
        if measured != table || !belief.covers(measured) {
            return None;
        }
        Some(Selection {
            belief,
            original,
            counterexample,
            table,
            services: cost * (MAPS >> belief.known.count_ones()),
            code,
        })
    }
}
