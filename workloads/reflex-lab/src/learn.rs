//! Infer the first readable tick from isolated status samples. A longer
//! idle period may cost more wake time. Treat that as a retractable guess.
pub const GAPS: usize = 16;
pub const LIMIT: u8 = 8; // 0..7 are usable. 8 means "outside the window".
pub type Delays = [u8; GAPS];

#[derive(Clone, Copy)]
struct Bounds {
    low: Delays,
    high: Delays,
}

impl Bounds {
    fn ordered(mut self) -> Option<Self> {
        for i in 1..GAPS {
            self.low[i] = self.low[i].max(self.low[i - 1]);
        }
        for i in (0..GAPS - 1).rev() {
            self.high[i] = self.high[i].min(self.high[i + 1]);
        }
        (0..GAPS)
            .all(|i| self.low[i] <= self.high[i])
            .then_some(self)
    }

    // Split the unresolved (gap, tick) pairs. Under the tentative ordering
    // a "ready" also settles shorter gaps and a "pending" longer ones.
    fn split(&self) -> Option<(usize, u8)> {
        let mut best = None;
        let mut score = (0, 0);
        for gap in 0..GAPS {
            for tick in self.low[gap]..self.high[gap] {
                let ready: u16 = self.high[..=gap]
                    .iter()
                    .map(|h| h.saturating_sub(tick) as u16)
                    .sum();
                let pending: u16 = self.low[gap..]
                    .iter()
                    .map(|l| (tick + 1).saturating_sub(*l) as u16)
                    .sum();
                let cut = (ready.min(pending), ready + pending);
                if cut > score {
                    best = Some((gap, tick));
                    score = cut;
                }
            }
        }
        best
    }

    // Challenge inferred boundaries on the device, including the sample
    // immediately before readiness. Never count inference as observation.
    fn challenge(&self, inferred: &Self) -> Option<(usize, u8)> {
        for i in 0..GAPS {
            if self.high[i] > inferred.high[i] {
                return Some((i, inferred.high[i]));
            }
            if self.low[i] < inferred.low[i] {
                return Some((i, inferred.low[i] - 1));
            }
        }
        None
    }

    // First try extending the last plateau. Challenge the preceding tick
    // when that succeeds. On a miss, bisect just the remaining interval.
    fn predict(&self) -> Option<(usize, u8)> {
        let (gap, mid) = self.bisect()?;
        let guess = if gap == 0 { 0 } else { self.low[gap - 1] };
        let tick = if self.low[gap] == 0 && self.high[gap] == LIMIT {
            guess
        } else if self.low[gap] == 0 && self.high[gap] == guess {
            guess - 1
        } else {
            mid
        };
        Some((gap, tick))
    }

    fn bisect(&self) -> Option<(usize, u8)> {
        let i = (0..GAPS).find(|&i| self.low[i] < self.high[i])?;
        Some((i, (self.low[i] + self.high[i]) / 2))
    }
}

#[derive(Default, Debug, PartialEq, Eq)]
pub struct Learning {
    pub probes: u8,
    /// First measurement that contradicted the ordering, or zero.
    pub revision: u8,
    /// None if any idle bucket has no timely response.
    pub delays: Option<Delays>,
}

#[derive(Clone, Copy)]
pub enum Strategy {
    Split,
    Predict,
}

pub fn learn(strategy: Strategy, mut sample: impl FnMut(u8, u8) -> bool) -> Learning {
    let mut observed = Bounds {
        low: [0; GAPS],
        high: [LIMIT; GAPS],
    };
    let mut result = Learning::default();
    // Every sample eliminates at least one unmeasured pair from a finite
    // grid. Once the ordering fails, retain direct evidence and nothing else.
    loop {
        if observed.low.contains(&LIMIT) {
            return result;
        }
        let query = if matches!(strategy, Strategy::Predict) {
            if result.revision == 0 && observed.ordered().is_none() {
                result.revision = result.probes;
            }
            observed.predict()
        } else if result.revision == 0 {
            if let Some(model) = observed.ordered() {
                model.split().or_else(|| observed.challenge(&model))
            } else {
                result.revision = result.probes;
                observed.bisect()
            }
        } else {
            observed.bisect()
        };
        let Some((gap, tick)) = query else {
            result.delays = Some(observed.low);
            return result;
        };
        result.probes += 1;
        if sample(gap as u8, tick) {
            observed.high[gap] = tick;
        } else {
            observed.low[gap] = tick + 1;
        }
    }
}

/// Include the first and last gap in each constant-delay interval. A change
/// strictly inside an interval can escape this check.
pub fn boundaries(delays: &Delays) -> u64 {
    let mut mask = 1 | (1 << (GAPS - 1));
    for i in 1..GAPS {
        if delays[i - 1] != delays[i] {
            mask |= 3 << (i - 1);
        }
    }
    mask
}
