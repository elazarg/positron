//! Candidate machines. Bit zero of a source pattern is its earliest tick.
//! Each experiment starts empty. A tag is one plus its source tick.
pub const MODELS: usize = 64;
pub const QUESTIONS: usize = 32;
pub type Belief = u64;

#[derive(Clone, Copy)]
pub struct Model(pub u8);

impl Model {
    fn lag(self) -> u8 {
        1 + ((self.0 >> 4) & 1)
    }

    // The low nibble can describe any truth table, including a silent,
    // inverted or early notification. A newly readable item sets bit 1.
    fn wire(self, source: u8, t: u8) -> u8 {
        let input = (source >> t & 1) | ((source >> (t - self.lag()) & 1) << 1);
        self.0 >> input & 1
    }

    // First tag after waiting through t without a service.
    fn head(self, source: u8, t: u8) -> u8 {
        let available = source & ((1 << (t + 1 - self.lag())) - 1);
        if available == 0 {
            0
        } else if self.0 & 32 == 0 {
            1 + available.trailing_zeros() as u8
        } else {
            8 - available.leading_zeros() as u8
        }
    }

    pub fn predict(self, question: u8) -> u8 {
        if question < 16 {
            self.wire(question, 3)
        } else {
            self.head(question & 15, 3)
        }
    }

    // Cover every six-tick window and either phase. The action at tick 4
    // sees only three wire bits and the phase. An item becoming ready now
    // must be drained now or at tick 5. Ask the model whether this item
    // would still be there. Earlier items already have their own deadlines.
    pub fn requirements(self, slack: u8) -> Requirements {
        let mut r = Requirements::default();
        let at = 1 << (4 - self.lag());
        for source in 0..64 {
            let now = self.wire(source, 4) | self.wire(source, 3) << 1 | self.wire(source, 2) << 2;
            let next = ((now << 1) & 7) | self.wire(source, 5);
            let can_wait = slack == 1 && self.head(source & !(at - 1), 5) == 5 - self.lag();
            for phase in [0, 8] {
                let i = (now | phase) as usize;
                r.weight[i] += 1;
                if source & at != 0 {
                    let j = if can_wait {
                        (next | (phase ^ 8)) as usize
                    } else {
                        i
                    };
                    r.edges[i] |= 1 << j;
                    r.edges[j] |= 1 << i;
                }
            }
        }
        r
    }
}

// Vertex i means "service on input i". For every edge i--j we must
// include at least one endpoint. A loop forces a particular service.
// Weights count requests over all equally likely contexts.
#[derive(Default, Clone, Copy)]
pub struct Requirements {
    weight: [u16; 16],
    edges: [u16; 16],
}

impl Requirements {
    pub const EMPTY: Self = Self {
        weight: [0; 16],
        edges: [0; 16],
    };

    pub fn include(&mut self, other: &Self) {
        for i in 0..16 {
            self.weight[i] += other.weight[i];
            self.edges[i] |= other.edges[i];
        }
    }

    pub fn minimum(&self) -> (u16, u16) {
        let mut forced = 0;
        for i in 0..16 {
            forced |= self.edges[i] & (1 << i);
        }
        self.cover(forced)
    }

    // Exact minimum weighted vertex cover on at most sixteen inputs.
    // Either include i or include all its still-uncovered neighbors.
    fn cover(&self, table: u16) -> (u16, u16) {
        let mut cost = 0;
        for i in 0..16 {
            if table & (1 << i) != 0 {
                cost += self.weight[i];
            } else if self.edges[i] & !table != 0 {
                return self
                    .cover(table | (1 << i))
                    .min(self.cover(table | self.edges[i]));
            }
        }
        (cost, table)
    }
}
