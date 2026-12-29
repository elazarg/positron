//! Plan calibration by carrying the remaining hypotheses down each
//! possible branch. No policy gets to use a hidden model identifier.
use super::model::{Belief, Model, Requirements, MODELS, QUESTIONS};

pub const STOP: u8 = QUESTIONS as u8;
pub const LIMIT: u8 = 4;
const SLOTS: usize = 512;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Choice {
    pub services: u16, // sum over controllers and contexts, at most 8192
    pub probes: u16,   // sum over controllers, at most 256
    pub question: u8,
}

#[derive(Clone, Copy)]
struct Entry {
    belief: Belief,
    left: u8,
    best: Choice,
}

pub struct Planner {
    rules: [Requirements; MODELS],
    replies: [[Belief; 4]; QUESTIONS],
    cache: [Entry; SLOTS],
    distinct: u32,
}

impl Planner {
    pub const EMPTY: Self = Self {
        rules: [Requirements::EMPTY; MODELS],
        replies: [[0; 4]; QUESTIONS],
        distinct: 0,
        cache: [Entry {
            belief: 0,
            left: 0,
            best: Choice {
                services: 0,
                probes: 0,
                question: 0,
            },
        }; SLOTS],
    };

    pub fn populate(&mut self, slack: u8) {
        self.cache.fill(Self::EMPTY.cache[0]);
        for (i, r) in self.rules.iter_mut().enumerate() {
            *r = Model(i as u8).requirements(slack);
        }
        for q in 0..QUESTIONS {
            let mut answers = [0; 4];
            for i in 0..MODELS {
                answers[Model(i as u8).predict(q as u8) as usize] |= 1 << i;
            }
            // Repeating an earlier experiment with the same predictions
            // cannot improve the score, even after conditioning.
            if !self.replies[..q].contains(&answers) {
                self.distinct |= 1 << q;
            }
            self.replies[q] = answers;
        }
    }

    pub fn condition(&self, live: Belief, question: u8, answer: u64) -> Belief {
        if answer >= 4 {
            return 0;
        }
        live & self.replies[question as usize][answer as usize]
    }

    pub fn driver(&self, mut live: Belief) -> (u16, u16) {
        let mut joint = Requirements::default();
        while live != 0 {
            joint.include(&self.rules[live.trailing_zeros() as usize]);
            live &= live - 1;
        }
        joint.minimum()
    }

    // Count possible machines after the next sample, ignoring the goal.
    pub fn identify(&self, live: Belief) -> u8 {
        let mut best = (live.count_ones().pow(2), STOP);
        for (q, replies) in self.replies.iter().enumerate() {
            let size = replies
                .iter()
                .map(|&r| (r & live).count_ones().pow(2))
                .sum();
            if size < best.0 {
                best = (size, q as u8);
            }
        }
        best.1
    }

    // Minimize service cost, then total probes, then probe number.
    // A cache collision only costs time. Check both keys before reuse.
    pub fn decide(&mut self, live: Belief, left: u8) -> Choice {
        let hash = (live ^ live.rotate_right(29)).wrapping_mul(0x9e3779b97f4a7c15);
        let slot = (hash >> (64 - SLOTS.trailing_zeros())) as usize;
        let cached = self.cache[slot];
        if cached.belief == live && cached.left == left {
            return cached.best;
        }
        let mut best = Choice {
            services: self.driver(live).0,
            probes: 0,
            question: STOP,
        };
        if left > 0 && live.count_ones() > 1 {
            let mut questions = self.distinct;
            while questions != 0 {
                let q = questions.trailing_zeros() as usize;
                questions &= questions - 1;
                let groups = self.replies[q].map(|r| r & live);
                if groups.contains(&live) {
                    continue;
                }
                let mut candidate = Choice {
                    services: 0,
                    probes: live.count_ones() as u16,
                    question: q as u8,
                };
                for group in groups.into_iter().filter(|g| *g != 0) {
                    let later = self.decide(group, left - 1);
                    candidate.services += later.services;
                    candidate.probes += later.probes;
                }
                best = best.min(candidate);
            }
        }
        self.cache[slot] = Entry {
            belief: live,
            left,
            best,
        };
        best
    }
}

#[derive(Debug, PartialEq, Eq)]
pub struct Selection {
    pub live: Belief,
    pub services: u16,
    pub table: u16,
}

impl Planner {
    pub fn learn(
        &mut self,
        budget: u8,
        identify: bool,
        mut observe: impl FnMut(u8, Belief) -> u64,
    ) -> Option<Selection> {
        if budget > LIMIT {
            return None;
        }
        let mut live = Belief::MAX;
        for left in (1..=budget).rev() {
            let q = if identify {
                self.identify(live)
            } else {
                self.decide(live, left).question
            };
            if q == STOP {
                break;
            }
            live = self.condition(live, q, observe(q, live));
            if live == 0 {
                return None;
            }
        }
        let (services, table) = self.driver(live);
        Some(Selection {
            live,
            services,
            table,
        })
    }
}
