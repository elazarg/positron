//! Feedback on the notification wire. Each bit of a model is unknown
//! until an actual experiment rules out its other value.

pub const BITS: usize = 7;
pub const COUNT: u8 = 1 << BITS;
#[cfg(not(target_os = "none"))]
pub const TABLES: u16 = 1 << 12;
const SLOT: u8 = 1 << 6;

#[derive(Clone, Copy)]
pub struct Model(pub u8);

#[derive(Clone, Copy)]
pub struct Task {
    pub can_wait: bool,
    pub feedback: bool,
}

// The low two state bits describe the last service outcome. A waiting
// packet implies that the previous callback skipped service. Bit 2 is
// clock phase. Any packet not drained within one tick is already late.
const IDLE: u8 = 0;
const EMPTY: u8 = 1;
const DATA: u8 = 2;
const WAITING: u8 = 3;

impl Model {
    fn wire(self, previous: u8, arrival: u8) -> u8 {
        (self.0 >> (previous * 2 + arrival)) & 1
    }

    // At tick 2 only sources 0 and 1 have matured. A read drains both.
    // The final observation at tick 3 can also see source 2.
    pub fn predict(self, q: u8) -> u8 {
        let read = q & 32 != 0;
        let earlier = q & 3;
        let arrival = q >> 2 & 1;
        if q & 16 != 0 {
            let ready = if read { q & 4 } else { q & 7 };
            if ready == 0 {
                0
            } else if self.0 & SLOT == 0 {
                1 + ready.trailing_zeros() as u8
            } else {
                8 - ready.leading_zeros() as u8
            }
        } else {
            let outcome = if !read {
                IDLE
            } else if earlier == 0 {
                EMPTY
            } else {
                DATA
            };
            self.wire(outcome, arrival)
        }
    }

    fn advance(self, task: Task, table: u16, state: u8, arrival: u8) -> Option<u8> {
        let phase = state >> 2;
        let waiting = state & 3 == WAITING;
        if waiting && arrival != 0 && self.0 & SLOT != 0 {
            return None; // replacement precedes service
        }
        let previous = if waiting { IDLE } else { state & 3 };
        let bit = self.wire(previous, arrival);
        // Hiding a completion from the handler cannot change the device.
        let visible = if task.feedback {
            previous
        } else {
            previous.min(1)
        };
        let key = phase * 6 + visible * 2 + bit;
        let full = waiting || arrival != 0;
        let next = if table & (1 << key) != 0 {
            if full {
                DATA
            } else {
                EMPTY
            }
        } else if waiting || (full && !task.can_wait) {
            return None; // deadline
        } else if full {
            WAITING
        } else {
            IDLE
        };
        Some(next | ((phase ^ 1) << 2))
    }

    // Close the reachable graph under both possible arrivals. Once a
    // state repeats, its future choices have already been checked.
    fn graph(self, task: Task, table: u16) -> Option<[[u8; 2]; 8]> {
        let mut edges = [[0; 2]; 8];
        let mut seen = 0u8;
        let mut work = 0x11u8; // idle in either phase
        while work != 0 {
            let state = work.trailing_zeros() as u8;
            work &= work - 1;
            seen |= 1 << state;
            for arrival in 0..2 {
                let next = self.advance(task, table, state, arrival)?;
                edges[state as usize][arrival as usize] = next;
                work |= (1 << next) & !seen;
            }
        }
        Some(edges)
    }

    // Cost on all 512 primed streams. Count prefixes by state, doubling
    // the accumulated cost when a prefix has two possible continuations.
    pub fn cost(self, task: Task, table: u16) -> Option<u32> {
        let edges = self.graph(task, table)?;
        let mut paths = [1u16, 0, 0, 0, 1, 0, 0, 0];
        let mut cost = 0;
        for tick in -2..=10 {
            let branch = (1..=8).contains(&tick);
            let mut next = [0u16; 8];
            for (count, [quiet, arrival]) in paths.into_iter().zip(edges) {
                next[quiet as usize] += count;
                if branch {
                    next[arrival as usize] += count;
                }
            }
            cost <<= u32::from(branch);
            cost += u32::from(next[1] + next[2] + next[5] + next[6]);
            paths = next;
        }
        Some(cost)
    }
}
