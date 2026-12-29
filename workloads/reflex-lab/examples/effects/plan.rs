//! Derive the available experiments, then compare their downstream costs.
use super::handler;
use super::machine::{Model, Task, BITS, COUNT, TABLES};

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
    #[inline(never)]
    pub fn build(&mut self) {
        self.probes = Probe::derive();
        let splits: [i16; GROUPS] = core::array::from_fn(split);
        let mut costs = [0u32; GROUPS];
        for table in 0..TABLES {
            // With completions hidden these four bits are unreachable.
            // Leaving them clear gives the first table in each tie.
            if !self.task.feedback && table & 0xc30 != 0 {
                continue;
            }
            for (i, &s) in splits.iter().enumerate() {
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
