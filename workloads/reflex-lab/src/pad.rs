//! A proposed reflex for an invented interrupt-to-report adapter. The
//! operator supplies a learned latency model and a framing obligation.
use crate::learn::{Delays, GAPS, LIMIT};
use crate::sim::{Clock, Device, Machine, Stop};

#[derive(Debug, PartialEq, Eq)]
pub enum Failure {
    Cpu(Stop),
    MissingOutput,
    Clock,
    RepairLimit,
}

impl From<Stop> for Failure {
    fn from(stop: Stop) -> Self {
        Self::Cpu(stop)
    }
}

pub const FORWARD: u8 = 8;
pub const CANCEL: u8 = 9;
const COMMAND: u64 = 40;
const EDGE: u64 = 0;
const COMPLETION: u64 = 1;
const BUDGET: u32 = 32;
// Status, received size, little-endian length prefix and HID report ID.
// A failed transfer can leave a perfectly plausible stale buffer.
pub const FIELDS: usize = 5;

#[derive(Debug, Clone, Copy)]
pub struct Model {
    delays: Delays,
    reply: [u8; FIELDS],
}

impl Model {
    // This experiment has one input type. Check framing before using any
    // part of the calibration observation as a parameter.
    pub fn from_sample(delays: Delays, reply: [u8; FIELDS]) -> Option<Self> {
        let [ok, received, low, high, id] = reply;
        (ok == 1
            && (3..=64).contains(&received)
            && received == low
            && high == 0
            && id != 0
            && delays.iter().all(|d| *d < LIMIT))
        .then_some(Self { delays, reply })
    }

    fn edge(&self, gap: usize) -> Pad {
        let mut clock = Clock::EMPTY;
        // The peripheral publishes first on a tie with the requested timer.
        clock.after(self.delays[gap] as u32, Event::Ready).unwrap();
        Pad {
            clock,
            gap: gap as u8,
            ready: false,
            reply: self.reply,
            command: None,
        }
    }
}

#[derive(Clone, Copy)]
enum Event {
    Ready,
    Timer,
}

#[derive(Clone, Copy)]
struct Pad {
    clock: Clock<Event, 2>,
    gap: u8,
    ready: bool,
    reply: [u8; FIELDS],
    command: Option<u8>,
}

impl Device for Pad {
    fn read(&mut self, offset: u64, width: usize) -> Option<u64> {
        match (width, offset) {
            (1, 0) => Some(self.gap.into()),
            (1, 1..=5) if self.ready => Some(self.reply[offset as usize - 1].into()),
            _ => None,
        }
    }

    fn write(&mut self, offset: u64, width: usize, value: u64) -> Option<()> {
        if offset != COMMAND || width != 1 || self.command.is_some() {
            return None;
        }
        let byte = value as u8;
        if !self.ready {
            if byte >= LIMIT {
                return None;
            }
            self.clock.after(byte as u32, Event::Timer)?;
        } else if !matches!(byte, FORWARD | CANCEL) {
            return None;
        }
        self.command = Some(byte);
        Some(())
    }
}

// All addresses enter via a0 (registers) and a1 (private table). a2 is
// zero on the edge and one on completion. No relocations or external calls.
const T0: u32 = 5;
const A0: u32 = 10;
const A2: u32 = 12;
const BREAK: u32 = 0x00100073;
const OUTPUT: u32 =
    ((COMMAND as u32 >> 5) << 25) | T0 << 20 | A0 << 15 | (COMMAND as u32 & 31) << 7 | 0x23; // sb t0,40(a0)

fn byte(offset: u32) -> u32 {
    offset << 20 | A0 << 15 | 4 << 12 | T0 << 7 | 3 // lbu t0,offset(a0)
}
fn addi(src: u32, n: i32) -> u32 {
    (n as u32) << 20 | src << 15 | T0 << 7 | 0x13
}
// Forward bnez within this short program, displacement in instructions.
fn branch(src: u32, words: u32) -> u32 {
    let d = 4 * words;
    (d >> 5) << 25 | src << 15 | 1 << 12 | (d & 31) << 7 | 0x63
}

pub const WORDS: usize = 6 + 3 * FIELDS + 6;

#[derive(Default, Clone, Copy)]
pub struct Proposal {
    pub delays: Delays,
    guards: u8,
}

impl Proposal {
    /// Emit only the comparisons learned from failing replies.
    pub fn emit(&self, model: &Model) -> [u32; WORDS] {
        let mut code = [0; WORDS];
        code[..6].copy_from_slice(&[
            branch(A2, 6),
            byte(0),
            0x00b282b3, // add t0,t0,a1
            0x0002c283, // lbu t0,0(t0)
            OUTPUT,
            BREAK,
        ]);
        let mut pc = 6;
        let cancel = 6 + 3 * self.guards.count_ones() + 3;
        for (i, expected) in model.reply.iter().enumerate() {
            if self.guards & (1 << i) != 0 {
                code[pc..pc + 3].copy_from_slice(&[
                    byte(1 + i as u32),
                    addi(T0, -(*expected as i32)),
                    branch(T0, cancel - pc as u32 - 2),
                ]);
                pc += 3;
            }
        }
        code[pc..pc + 6].copy_from_slice(&[
            addi(0, FORWARD.into()),
            OUTPUT,
            BREAK,
            addi(0, CANCEL.into()),
            OUTPUT,
            BREAK,
        ]);
        code
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
#[repr(C)]
pub struct Witness {
    pub gap: u8,
    /// Zero for timing. Otherwise the 1-based negative case index.
    /// In the repair loop this is also the damaged register.
    pub damage: u8,
    pub actual: u8,
    pub expected: u8,
}

#[derive(Debug, Default)]
pub struct Counts {
    pub instructions: u32,
    pub edges: u32,
    pub forks: u32,
}

type World<'a> = Machine<'a, Pad, GAPS>;
pub const SNAPSHOT_BYTES: usize = core::mem::size_of::<World>();

/// Return the first counterexample. A trap, missing effect or exhausted
/// instruction allowance aborts the search instead of repairing around it.
pub fn check(
    code: &[u32],
    table: Delays,
    model: &Model,
    counts: &mut Counts,
) -> Result<Option<Witness>, Failure> {
    check_cases(code, table, model, counts, 1, None)
}

/// Damage each field by XOR with a nonzero mask. Optionally change a
/// second field at a fixed distance around the five-byte prefix. Distances
/// one and two together exercise all ten distinct pairs.
pub fn check_cases(
    code: &[u32],
    table: Delays,
    model: &Model,
    counts: &mut Counts,
    mask: u8,
    distance: Option<usize>,
) -> Result<Option<Witness>, Failure> {
    assert_ne!(mask, 0);
    assert!(distance.is_none_or(|d| (1..FIELDS).contains(&d)));
    for (i, &latency) in model.delays.iter().enumerate() {
        let gap = i as u8;
        let mut edge = Machine::new(code, table, model.edge(i));
        counts.edges += 1;
        counts.instructions += edge.interrupt(EDGE, BUDGET)?;
        let pad = &mut edge.device;
        let delay = pad.command.take().ok_or(Failure::MissingOutput)?;
        if !matches!(pad.clock.pop(), Some(Event::Ready)) || delay != latency {
            return Ok(Some(Witness {
                gap,
                damage: 0,
                actual: delay,
                expected: latency,
            }));
        }
        pad.ready = true;

        // Copy a live snapshot, including the pending timer. Every branch
        // must have exactly one effect. None reaches an external device.
        for damage in 0..=FIELDS {
            let mut branch = edge;
            counts.forks += 1;
            let pad = &mut branch.device;
            if !matches!(pad.clock.pop(), Some(Event::Timer))
                || pad.clock.now() != u32::from(latency)
            {
                return Err(Failure::Clock);
            }
            let expected = if damage == 0 {
                FORWARD
            } else {
                pad.reply[damage - 1] ^= mask;
                if let Some(d) = distance {
                    pad.reply[(damage - 1 + d) % FIELDS] ^= mask;
                }
                CANCEL
            };
            counts.instructions += branch.interrupt(COMPLETION, BUDGET)?;
            let actual = branch.device.command.ok_or(Failure::MissingOutput)?;
            if actual != expected {
                return Ok(Some(Witness {
                    gap,
                    damage: damage as u8,
                    actual,
                    expected,
                }));
            }
        }
    }
    Ok(None)
}

pub const MAX_REPAIRS: usize = GAPS + FIELDS;

#[derive(Default)]
pub struct Search {
    // Preserve the actual tested words across the handoff.
    pub code: [u32; WORDS],
    pub candidate: Proposal,
    pub history: [Witness; MAX_REPAIRS],
    pub repairs: usize,
    pub counts: Counts,
}

pub fn repair(model: &Model) -> Result<Search, Failure> {
    let mut search = Search::default();
    for _ in 0..=MAX_REPAIRS {
        let p = &mut search.candidate;
        search.code = p.emit(model);
        let Some(w) = check(&search.code, p.delays, model, &mut search.counts)? else {
            return Ok(search);
        };
        if search.repairs == MAX_REPAIRS {
            break;
        }
        search.history[search.repairs] = w;
        search.repairs += 1;
        if w.damage == 0 {
            // Assume this plateau continues until a later edge disproves it.
            p.delays[w.gap as usize..].fill(w.expected);
        } else {
            p.guards |= 1 << (w.damage - 1);
        }
    }
    Err(Failure::RepairLimit)
}
