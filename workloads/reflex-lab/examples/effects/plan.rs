//! Derive the available experiments, then compare their downstream costs.
use super::handler;
use super::machine::{Model, Task, BITS, COUNT};

pub const STOP: u8 = 64;
pub const NO_WITNESS: u8 = 255;
const GROUPS: usize = 3usize.pow(BITS as u32);

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Belief {
    pub known: u8,
    pub value: u8,
}

impl Belief {
    fn with(self, bit: u8, answer: bool) -> Self {
        Self {
            known: self.known | bit,
            value: self.value | (bit * u8::from(answer)),
        }
    }

    pub fn contains(self, model: u8) -> bool {
        model & self.known == self.value
    }

    // Each field is zero, one or unknown.
    fn index(self) -> usize {
        let mut index = 0;
        for i in (0..BITS).rev() {
            let digit = if self.known & (1 << i) == 0 {
                2
            } else {
                (self.value >> i) & 1
            };
            index = 3 * index + digit as usize;
        }
        index
    }

    // Return the first pair on which all models predict the same change.
    // Bits 0..3 name the injections. Bit 4 is the predicted baseline.
    fn witness(self) -> u8 {
        let first = Model(self.value);
        for q in 0..16 {
            let before = first.predict(q);
            if before == first.predict(q | 32) {
                continue;
            }
            if (0..COUNT)
                .filter(|&m| self.contains(m))
                .all(|m| Model(m).predict(q) == before && Model(m).predict(q | 32) != before)
            {
                return q | (before << 4);
            }
        }
        NO_WITNESS
    }
}

#[derive(Clone, Copy)]
struct Probe {
    question: u8,
    replies: [u8; 2],
}

impl Probe {
    const NONE: Self = Self {
        question: STOP,
        replies: [0; 2],
    };

    fn reads(self) -> u16 {
        u16::from(self.question >> 4 & 1) + u16::from(self.question >> 5 & 1)
    }

    // For this interface a useful experiment resolves exactly one bit.
    // Check that property over all 128 predictions before compacting.
    fn derive() -> [Self; BITS] {
        let mut probes = [Self::NONE; BITS];
        for q in 0..STOP {
            let replies = [Model(0).predict(q), Model(COUNT - 1).predict(q)];
            let candidate = Self {
                question: q,
                replies,
            };
            if replies[0] == replies[1] {
                assert!((0..COUNT).all(|m| Model(m).predict(q) == replies[0]));
                continue;
            }
            let i = (0..BITS)
                .find(|&i| Model(1 << i).predict(q) != replies[0])
                .unwrap();
            assert!((0..COUNT).all(|m| Model(m).predict(q) == replies[(m >> i & 1) as usize]));
            let old = probes[i];
            if old.question == STOP || candidate.reads() < old.reads() {
                probes[i] = candidate;
            }
        }
        probes
    }
}

// One cell per partially specified model. A negative entry names the
// distance to the two more specific cells. Both are earlier in the array.
fn split(mut index: usize) -> i16 {
    let mut model = 0;
    let mut stride = 1;
    for i in 0..BITS {
        match index % 3 {
            2 => return -stride,
            1 => model |= 1 << i,
            _ => (),
        }
        index /= 3;
        stride *= 3;
    }
    model
}

pub struct Planner {
    // At most 128 * 512 * 13 = 851,968 requests. Pack the cost above
    // the twelve decision bits so unsigned comparison also breaks ties.
    best: [u32; GROUPS],
    probes: [Probe; BITS],
    task: Task,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Choice {
    pub services: u32,
    pub observations: u16,
    pub reads: u16,
    pub question: u8,
}

pub struct Selection {
    pub belief: Belief,
    pub table: u16,
    pub services: u32,
    pub witness: u8,
    pub code: handler::Code,
}

// One pair of bits per previous outcome, indexed by the wire. Most
// winners repeat the same six bits in both clock phases. With slack a
// queue can also wait through one phase, then service after a skip.
// This family is specific to these models, deadlines and tie-breaks.
// The host comparison checks it against every table in this domain.
fn candidates(task: Task) -> impl Iterator<Item = u16> {
    let start = if task.can_wait { 1 } else { 4 };
    let end = if task.feedback { 64 } else { 16 };
    (start..end)
        .filter(|half| half & 3 != 0)
        .map(|half| if half < 4 { half } else { half | (half << 6) })
}

impl Planner {
    pub const fn new(task: Task) -> Self {
        Self {
            best: [u32::MAX; GROUPS],
            probes: [Probe::NONE; BITS],
            task,
        }
    }

    // Compute once before receiving any observations. Stream one policy
    // at a time through all beliefs instead of saving a model/policy grid.
    pub fn build(&mut self) {
        self.search(candidates(self.task));
    }

    #[inline(never)]
    fn search(&mut self, tables: impl Iterator<Item = u16>) {
        self.probes = Probe::derive();
        let mut costs = [0u32; GROUPS];
        for table in tables {
            // With few tables, recompute the split and save 2,187 i16s.
            for i in 0..GROUPS {
                let s = split(i);
                let cost = if s >= 0 {
                    Model(s as u8).cost(self.task, table).unwrap_or(u32::MAX)
                } else {
                    let d = (-s) as usize;
                    costs[i - d].saturating_add(costs[i - 2 * d])
                };
                costs[i] = cost;
                if cost != u32::MAX {
                    self.best[i] = self.best[i].min((cost << 12) | u32::from(table));
                }
            }
        }
        // Polling every tick is always an available solution.
        assert!(!self.best.contains(&u32::MAX));
    }

    #[cfg(not(target_os = "none"))]
    pub fn compare(task: Task) -> [usize; 6] {
        use super::machine::TABLES;
        // The old search omitted unreachable bits for hidden completions.
        // Include even those tables in the reference and compare both cost
        // and exact winning instructions (ties go to the lower table).
        let mut reference = Self::new(task);
        reference.search(0..TABLES);
        let mut compact = Self::new(task);
        compact.build();
        let mut repeated = Self::new(task);
        repeated.search(candidates(Task {
            can_wait: false,
            ..task
        }));
        let mut winners = std::collections::BTreeSet::new();
        let mut changed = 0;
        let mut costlier = 0;
        for (i, &entry) in reference.best.iter().enumerate() {
            assert_eq!(compact.best[i], entry, "mismatch at belief {i}");
            winners.insert(entry & 4095);
            changed += usize::from(repeated.best[i] != entry);
            costlier += usize::from(repeated.best[i] >> 12 > entry >> 12);
        }
        [
            GROUPS,
            if task.feedback { TABLES as usize } else { 256 },
            candidates(task).count(),
            winners.len(),
            changed,
            costlier,
        ]
    }

    pub fn decide(&self, live: Belief, left: u8, intervene: bool) -> Choice {
        let mut best = Choice {
            services: self.best[live.index()] >> 12,
            observations: 0,
            reads: 0,
            question: STOP,
        };
        if left == 0 {
            return best;
        }
        let size = u16::from(COUNT) >> live.known.count_ones();
        for (i, &probe) in self.probes.iter().enumerate() {
            let bit = 1 << i;
            if live.known & bit != 0
                || probe.question == STOP
                || (!intervene && probe.question >= 32)
            {
                continue;
            }
            let a = self.decide(live.with(bit, false), left - 1, intervene);
            let b = self.decide(live.with(bit, true), left - 1, intervene);
            best = best.min(Choice {
                services: a.services + b.services,
                observations: a.observations + b.observations + size,
                reads: a.reads + b.reads + size * probe.reads(),
                question: probe.question,
            });
        }
        best
    }

    pub fn learn(
        &self,
        budget: u8,
        intervene: bool,
        mut observe: impl FnMut(u8, Belief) -> u64,
    ) -> Option<Selection> {
        if budget > BITS as u8 {
            return None;
        }
        let mut live = Belief::default();
        for left in (1..=budget).rev() {
            let q = self.decide(live, left, intervene).question;
            if q == STOP {
                break;
            }
            let i = self.probes.iter().position(|p| p.question == q)?;
            let reply = observe(q, live);
            let value = self.probes[i]
                .replies
                .iter()
                .position(|&v| u64::from(v) == reply)?;
            live = live.with(1 << i, value == 1);
        }
        let result = self.best[live.index()];
        let table = (result & 4095) as u16;
        let code = handler::emit(table);
        let measured = handler::rehearse(&code)?;
        if measured != table {
            return None;
        }
        // Use the measured decisions in the model, including each
        // decision's effect on the next notification and completion.
        let mut services = 0;
        for m in (0..COUNT).filter(|&m| live.contains(m)) {
            services += Model(m).cost(self.task, measured)?;
        }
        if services != result >> 12 {
            return None;
        }
        Some(Selection {
            belief: live,
            table,
            services,
            witness: live.witness(),
            code,
        })
    }
}
