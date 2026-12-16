//! The E0 decision policy as resident cargo, with no authority.
//!
//! This is `bench/operator/e0_worker.py::decide` written again for a hart of
//! the machine. It reads one projection record from a memory cell, decides,
//! and writes one decision record to another cell. It never calls the gate,
//! drives no device and owns no channel: the only things it can affect are
//! the bytes of its own PMP cell. Whoever reads the decision cell chooses
//! what, if anything, to do with it.
//!
//! Entry registers (`_resident_start`):
//! `a0` = projection cell, `a1` = decision cell, `a2` = flags, `sp` = stack.
//! Flag bit 0 says the `time` CSR may be read (the operator set
//! `mcounteren.TM` on this hart); without it no timestamp is taken.
//!
//! A cell is one 64-bit mailbox word followed by a record. The writer zeroes
//! the word, writes the record, then publishes the record's sequence number
//! in the word. The layouts are documented in `README.md` beside this file
//! and encoded on the host by `bench/operator/e4_record.py`.
//!
//! Between projections the hart sleeps in `wfi`. It is woken by the gate's
//! own traps on this hart (the watchdog tick, or a `sysreg` addressed to
//! it); there is no polling loop.
//!
//! The policy keeps no state between decisions, exactly like the Python
//! function. The only words that outlive a decision are delivery
//! bookkeeping: the last sequence answered and two counters.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr::{addr_of_mut, read_volatile, write_volatile};

global_asm!(
    ".section .text.entry",
    ".globl _resident_start",
    ".balign 4",
    "_resident_start:",
    "    call resident_main",
    "1:  wfi",
    "    j 1b",
    // Test equipment, never reached from the policy: one access at an
    // address the operator names, then a marker. `a0` = address, `a1` = 0
    // for a load and 1 for a store, `a2` = where to write the marker.
    ".globl _resident_probe",
    ".balign 4",
    "_resident_probe:",
    "    beqz a1, 2f",
    "    sd   zero, 0(a0)",
    "    j    3f",
    "2:  ld   t0, 0(a0)",
    "3:  li   t1, 0x45345052",
    "    sd   t1, 0(a2)",
    "4:  wfi",
    "    j 4b",
);

// -- the two records -------------------------------------------------------

const PROJECTION_MAGIC: u32 = 0x4a50_3445; // "E4PJ"
const DECISION_MAGIC: u32 = 0x4344_3445; // "E4DC"
const VERSION: u16 = 1;
const MAX_RECORD: usize = 4088;
const FIXED: usize = 168;
const DECISION_LEN: usize = 504;

const MAX_OUTSTANDING: usize = 8;
const MAX_OFFERS: usize = 8;
const MAX_WINDOWS: usize = 16;
const MAX_DECISIONS: usize = 16;
const MAX_REFS: usize = 12;
const NAME: usize = 24;
/// One offered profile: name, eligible, declared-figures mask, three figures.
const OFFER: usize = PROFILE_NAME + 8 + 24;
const PROFILE_NAME: usize = 32;

const OP_REFUSED: u8 = 0;
const OP_WAIT: u8 = 1;
const OP_TRY: u8 = 2;
const OP_RESOLVE: u8 = 3;
const OP_ESCALATE: u8 = 4;
const OP_NOMINATE: u8 = 5;

const REFUSED_MAGIC: u8 = 1;
const REFUSED_VERSION: u8 = 2;
const REFUSED_LENGTH: u8 = 3;
const REFUSED_CRC: u8 = 4;
const REFUSED_SEQ: u8 = 5;
const REFUSED_COUNT: u8 = 6;
const REFUSED_FIELD: u8 = 7;
const REFUSED_RANGE: u8 = 8;

const VARIANT_OBSERVE_ONLY: u8 = 1;
const VARIANT_CURIOUS: u8 = 2;
const PRESENT_MISSION: u8 = 1;
const PRESENT_WORLD: u8 = 2;
const PRESENT_RUNTIME: u8 = 4;
const MACHINE_STOPPED: u8 = 2;
const MODE_CONSISTENT: u8 = 1;
const MODE_LIVE: u8 = 2;
const PURPOSE_TRIAL: u8 = 1;
const STATE_APPLIED: u8 = 1;
const OUTCOME_NONE: u8 = 0;
const OUTCOME_CONFIRMED: u8 = 1;
const OUTCOME_CONTRADICTED: u8 = 2;

const EVENT_CLIENT_WINDOW: u8 = 1;
const EVENT_ANY: u8 = 2;
const ACTION_KEEP: u8 = 1;
const ACTION_REVERT: u8 = 2;
const CLAIM_FIXED: u8 = 1;
const CLAIM_HARMFUL: u8 = 2;
const CLAIM_INCONCLUSIVE: u8 = 3;
const TEMPLATE_CURIOUS: u8 = 1;
const TEMPLATE_LIVE: u8 = 2;
const TEMPLATE_FENCED: u8 = 1;
const TEMPLATE_OUTSIDE: u8 = 2;

const REF_CLIENT: u8 = 1;
const REF_SAMPLER: u8 = 2;
const REF_APP: u8 = 3;
const REF_WORLD: u8 = 4;
const REF_RUNTIME: u8 = 5;
const REF_DECISION: u8 = 6;

static mut BUF: [u8; MAX_RECORD] = [0; MAX_RECORD];
static mut OUT: [u8; DECISION_LEN] = [0; DECISION_LEN];

/// One projection record, already checked to be exactly as long as its
/// counts say, with the start of each variable section.
struct View<'a> {
    b: &'a [u8],
    outstanding: usize,
    offers: usize,
    clients: usize,
    samplers: usize,
    apps: usize,
    decisions: usize,
    n_outstanding: usize,
    n_offers: usize,
    n_client: usize,
    n_sampler: usize,
    n_app: usize,
    n_decision: usize,
}

fn u16_at(b: &[u8], o: usize) -> u16 {
    u16::from_le_bytes([b[o], b[o + 1]])
}

fn u32_at(b: &[u8], o: usize) -> u32 {
    u32::from_le_bytes([b[o], b[o + 1], b[o + 2], b[o + 3]])
}

fn u64_at(b: &[u8], o: usize) -> u64 {
    (u32_at(b, o) as u64) | ((u32_at(b, o + 4) as u64) << 32)
}

fn f64_at(b: &[u8], o: usize) -> f64 {
    f64::from_bits(u64_at(b, o))
}

fn crc32(bytes: &[u8]) -> u32 {
    let mut crc = 0xffff_ffffu32;
    for &byte in bytes {
        crc ^= byte as u32;
        for _ in 0..8 {
            crc = (crc >> 1) ^ (0xedb8_8320 & (0u32.wrapping_sub(crc & 1)));
        }
    }
    !crc
}

/// A name field is some non-NUL bytes followed only by NULs, at least one.
fn name_ok(field: &[u8]) -> bool {
    if field[0] == 0 || field[field.len() - 1] != 0 {
        return false;
    }
    let mut ended = false;
    for &byte in field {
        if byte == 0 {
            ended = true;
        } else if ended {
            return false;
        }
    }
    true
}

fn is_bool(value: u8) -> bool {
    value <= 1
}

fn mode_ok(value: u8, absent_allowed: bool) -> bool {
    matches!(value, 1 | 2 | 255) || (absent_allowed && value == 0)
}

impl<'a> View<'a> {
    fn variant(&self) -> u8 {
        self.b[14]
    }
    fn present(&self, bit: u8) -> bool {
        self.b[15] & bit != 0
    }
    fn generation(&self) -> u32 {
        u32_at(self.b, 24)
    }
    fn tests_p95(&self) -> f64 {
        f64_at(self.b, 32)
    }
    fn tests_correct_fraction(&self) -> f64 {
        f64_at(self.b, 40)
    }
    fn world_id(&self) -> u32 {
        u32_at(self.b, 48)
    }
    fn revision(&self) -> u32 {
        u32_at(self.b, 52)
    }
    fn n_recorded(&self) -> u32 {
        u32_at(self.b, 56)
    }
    fn fenced(&self) -> bool {
        self.b[60] != 0
    }
    fn machine_state(&self) -> u8 {
        self.b[61]
    }
    fn profile_mode(&self) -> u8 {
        self.b[62]
    }
    fn profile_period(&self) -> f64 {
        f64_at(self.b, 64)
    }
    fn runtime_id(&self) -> u32 {
        u32_at(self.b, 72)
    }
    fn nomination(&self) -> bool {
        self.b[76] != 0
    }
    fn probation(&self) -> bool {
        self.b[77] != 0
    }
    fn budget_mask(&self) -> u8 {
        self.b[79]
    }
    fn measured_mask(&self) -> u8 {
        self.b[80]
    }
    fn budget(&self, k: usize) -> f64 {
        f64_at(self.b, 88 + 8 * k)
    }
    fn measured(&self, k: usize) -> f64 {
        f64_at(self.b, 112 + 8 * k)
    }
    fn worker_profile(&self) -> &[u8] {
        &self.b[136..136 + PROFILE_NAME]
    }
    fn outstanding_name(&self, i: usize) -> &[u8] {
        let o = self.outstanding + NAME * i;
        &self.b[o..o + NAME]
    }
    fn offer(&self, i: usize) -> usize {
        self.offers + OFFER * i
    }
    fn client(&self, i: usize) -> usize {
        self.clients + 40 * i
    }
    fn sampler(&self, i: usize) -> usize {
        self.samplers + 32 * i
    }
    fn app_window(&self, i: usize) -> u32 {
        u32_at(self.b, self.apps + 4 * i)
    }
    fn decision(&self, i: usize) -> usize {
        self.decisions + 40 * i
    }
    fn client_window(&self, i: usize) -> u32 {
        u32_at(self.b, self.client(i))
    }
    fn sampler_window(&self, i: usize) -> u32 {
        u32_at(self.b, self.sampler(i))
    }
    fn find_client(&self, window: u32) -> Option<usize> {
        (0..self.n_client).find(|&i| self.client_window(i) == window)
    }
    fn find_sampler(&self, window: u32) -> Option<usize> {
        (0..self.n_sampler).find(|&i| self.sampler_window(i) == window)
    }
    fn find_app(&self, window: u32) -> Option<usize> {
        (0..self.n_app).find(|&i| self.app_window(i) == window)
    }
    fn find_decision(&self, name: &[u8]) -> Option<usize> {
        (0..self.n_decision).find(|&i| {
            let o = self.decision(i);
            &self.b[o..o + NAME] == name
        })
    }

    /// `_within_budget` of the Python policy, for client entry `i`.
    fn within_budget(&self, i: usize) -> bool {
        let o = self.client(i);
        let unbounded = self.b[o + 4] & 1 != 0;
        !unbounded
            && f64_at(self.b, o + 8) <= self.tests_p95()
            && f64_at(self.b, o + 16) >= self.tests_correct_fraction() * f64_at(self.b, o + 24)
            && f64_at(self.b, o + 32) == 0.0
    }

    /// `_since_last_change`: is client entry `i` a window that only the
    /// profile now in force applied to?
    fn since_last_change(&self, i: usize) -> bool {
        let Some(s) = self.find_sampler(self.client_window(i)) else {
            return false;
        };
        let o = self.sampler(s);
        self.b[o + 4] == 1 && u32_at(self.b, o + 8) == self.revision() && self.b[o + 5] == 0
    }
}

/// Check everything about the record that can be checked without deciding.
fn parse(b: &[u8]) -> Result<View<'_>, u8> {
    let n_outstanding = b[63] as usize;
    let n_offers = b[78] as usize;
    let n_client = b[28] as usize;
    let n_sampler = b[29] as usize;
    let n_app = b[30] as usize;
    let n_decision = b[31] as usize;
    if n_outstanding > MAX_OUTSTANDING
        || n_offers > MAX_OFFERS
        || n_client > MAX_WINDOWS
        || n_sampler > MAX_WINDOWS
        || n_app > MAX_WINDOWS
        || n_decision > MAX_DECISIONS
    {
        return Err(REFUSED_COUNT);
    }
    let outstanding = FIXED;
    let offers = outstanding + NAME * n_outstanding;
    let clients = offers + OFFER * n_offers;
    let samplers = clients + 40 * n_client;
    let apps = samplers + 32 * n_sampler;
    let decisions = apps + 4 * n_app;
    if decisions + 40 * n_decision != b.len() {
        return Err(REFUSED_LENGTH);
    }
    let v = View {
        b,
        outstanding,
        offers,
        clients,
        samplers,
        apps,
        decisions,
        n_outstanding,
        n_offers,
        n_client,
        n_sampler,
        n_app,
        n_decision,
    };
    if v.variant() > 2 || b[15] > 7 {
        return Err(REFUSED_FIELD);
    }
    if v.present(PRESENT_WORLD) {
        if !is_bool(b[60])
            || !matches!(v.machine_state(), 0 | 1 | 2 | 3 | 255)
            || !mode_ok(v.profile_mode(), false)
        {
            return Err(REFUSED_FIELD);
        }
        for i in 0..n_outstanding {
            if !name_ok(v.outstanding_name(i)) {
                return Err(REFUSED_FIELD);
            }
        }
    } else if n_outstanding != 0 {
        return Err(REFUSED_FIELD);
    }
    if v.present(PRESENT_RUNTIME) {
        if !is_bool(b[76])
            || !is_bool(b[77])
            || v.budget_mask() > 7
            || v.measured_mask() > 7
            || !name_ok(v.worker_profile())
        {
            return Err(REFUSED_FIELD);
        }
        for i in 0..n_offers {
            let o = v.offer(i);
            if !name_ok(&b[o..o + PROFILE_NAME])
                || !is_bool(b[o + PROFILE_NAME])
                || b[o + PROFILE_NAME + 1] > 7
            {
                return Err(REFUSED_FIELD);
            }
        }
    } else if n_offers != 0 {
        return Err(REFUSED_FIELD);
    }
    for i in 0..n_client {
        let flags = b[v.client(i) + 4];
        // A bounded p95 must be present to be compared at all.
        if flags > 3 || flags == 0 {
            return Err(REFUSED_FIELD);
        }
        for j in 0..i {
            if v.client_window(j) == v.client_window(i) {
                return Err(REFUSED_FIELD);
            }
        }
    }
    for i in 0..n_sampler {
        if !is_bool(b[v.sampler(i) + 5]) {
            return Err(REFUSED_FIELD);
        }
        for j in 0..i {
            if v.sampler_window(j) == v.sampler_window(i) {
                return Err(REFUSED_FIELD);
            }
        }
    }
    for i in 0..n_app {
        for j in 0..i {
            if v.app_window(j) == v.app_window(i) {
                return Err(REFUSED_FIELD);
            }
        }
    }
    for i in 0..n_decision {
        let o = v.decision(i);
        if !name_ok(&b[o..o + NAME])
            || !matches!(b[o + NAME], 1 | 2 | 255)
            || !matches!(b[o + NAME + 1], 1 | 255)
            || !matches!(b[o + NAME + 2], 0 | 1 | 2 | 255)
            || !mode_ok(b[o + NAME + 3], true)
        {
            return Err(REFUSED_FIELD);
        }
        for j in 0..i {
            let p = v.decision(j);
            if b[p..p + NAME] == b[o..o + NAME] {
                return Err(REFUSED_FIELD);
            }
        }
    }
    Ok(v)
}

/// What the policy returned, before it is laid out as a record.
struct Decision {
    op: u8,
    reason: u8,
    template: u8,
    a: u8,
    b: u8,
    n: [u32; 5],
    share: u64,
    x: [u64; 6],
    n_refs: usize,
    refs: [(u8, u32); MAX_REFS],
    name_a: [u8; PROFILE_NAME],
    name_b: [u8; PROFILE_NAME],
    n_names: usize,
    names: [[u8; NAME]; MAX_OUTSTANDING],
}

impl Decision {
    fn new(op: u8) -> Self {
        Decision {
            op,
            reason: 0,
            template: 0,
            a: 0,
            b: 0,
            n: [0; 5],
            share: 0,
            x: [0; 6],
            n_refs: 0,
            refs: [(0, 0); MAX_REFS],
            name_a: [0; PROFILE_NAME],
            name_b: [0; PROFILE_NAME],
            n_names: 0,
            names: [[0; NAME]; MAX_OUTSTANDING],
        }
    }
    fn refused(reason: u8) -> Self {
        let mut d = Decision::new(OP_REFUSED);
        d.reason = reason;
        d
    }
    fn wait(event: u8, timeout_s: u32) -> Self {
        let mut d = Decision::new(OP_WAIT);
        d.a = event;
        d.n[0] = timeout_s;
        d
    }
    fn wait_window() -> Self {
        Decision::wait(EVENT_CLIENT_WINDOW, 12)
    }
    fn wait_settle() -> Self {
        Decision::wait(EVENT_ANY, 2)
    }
    fn cite(&mut self, kind: u8, number: u32) {
        if self.n_refs < MAX_REFS {
            self.refs[self.n_refs] = (kind, number);
            self.n_refs += 1;
        }
    }
    /// `_cite`: the client, sampler and app observations of one window.
    fn cite_window(&mut self, v: &View, window: u32) {
        if v.find_client(window).is_some() {
            self.cite(REF_CLIENT, window);
        }
        if v.find_sampler(window).is_some() {
            self.cite(REF_SAMPLER, window);
        }
        if v.find_app(window).is_some() {
            self.cite(REF_APP, window);
        }
    }
    fn name(&mut self, name: &[u8]) -> u32 {
        let index = self.n_names;
        self.names[index].copy_from_slice(name);
        self.n_names += 1;
        index as u32
    }
}

/// `round(100 * fraction, 1)` as an exact count of tenths, or None when the
/// number is not one this record can carry.
fn share_tenths(fraction: f64) -> Option<u64> {
    let x = 100.0 * fraction;
    if !(x >= 0.0 && x < 1.0e12) {
        return None;
    }
    let bits = x.to_bits();
    let exponent = ((bits >> 52) & 0x7ff) as i32;
    let mantissa = bits & ((1u64 << 52) - 1);
    // x = m * 2^e exactly.
    let (m, e) = if exponent == 0 {
        (mantissa, -1074)
    } else {
        (mantissa | (1u64 << 52), exponent - 1075)
    };
    let v = m * 10;
    if e >= 0 {
        return Some(v << e);
    }
    let shift = (-e) as u32;
    if shift >= 64 {
        return Some(0);
    }
    let mut quotient = v >> shift;
    let rest = v & ((1u64 << shift) - 1);
    let half = 1u64 << (shift - 1);
    if rest > half || (rest == half && quotient & 1 == 1) {
        quotient += 1;
    }
    Some(quotient)
}

/// `_successor`: nominate another offered profile when this one is over the
/// budget in force.
fn successor(v: &View) -> Option<Decision> {
    if !v.present(PRESENT_RUNTIME) {
        return None;
    }
    let budget = v.budget_mask();
    let mut over = 0u8;
    for k in 0..3 {
        let bit = 1u8 << k;
        if budget & bit != 0 && v.measured_mask() & bit != 0 && v.measured(k) > v.budget(k) {
            over |= bit;
        }
    }
    if over == 0 || v.nomination() || v.probation() {
        return None;
    }
    for i in 0..v.n_offers {
        let o = v.offer(i);
        let name = &v.b[o..o + PROFILE_NAME];
        let declared = v.b[o + PROFILE_NAME + 1];
        let mut fits = true;
        for k in 0..3 {
            let bit = 1u8 << k;
            if budget & bit != 0
                && !(declared & bit != 0
                    && f64_at(v.b, o + PROFILE_NAME + 8 + 8 * k) <= v.budget(k))
            {
                fits = false;
            }
        }
        if v.b[o + PROFILE_NAME] != 0 && name != v.worker_profile() && fits {
            let mut d = Decision::new(OP_NOMINATE);
            d.name_a.copy_from_slice(name);
            d.name_b.copy_from_slice(v.worker_profile());
            d.b = over;
            for k in 0..3 {
                d.x[k] = v.measured(k).to_bits();
                d.x[3 + k] = v.budget(k).to_bits();
            }
            d.cite(REF_RUNTIME, v.runtime_id());
            return Some(d);
        }
    }
    None
}

fn resolve(v: &View, entry: usize, action: u8, claim: u8) -> Decision {
    let mut d = Decision::new(OP_RESOLVE);
    d.a = action;
    d.b = claim;
    let o = v.decision(entry);
    d.name(&v.b[o..o + NAME]);
    d
}

fn trial(v: &View, latest: usize, template: u8, mode: u8) -> Decision {
    let mut d = Decision::new(OP_TRY);
    d.template = template;
    d.a = mode;
    d.n = [60, v.revision(), v.n_recorded().wrapping_add(1), 10, 1000];
    d.x[0] = v.tests_p95().to_bits();
    d.x[1] = v.profile_period().to_bits();
    d.cite_window(v, v.client_window(latest));
    d
}

/// `decide` of the Python policy, branch for branch.
fn decide(v: &View) -> Decision {
    if !v.present(PRESENT_WORLD) || !v.present(PRESENT_MISSION) {
        return Decision::wait_settle();
    }
    if v.machine_state() == MACHINE_STOPPED {
        return Decision::wait_settle();
    }
    if let Some(d) = successor(v) {
        return d;
    }
    if v.fenced() {
        let mut d = Decision::new(OP_ESCALATE);
        d.template = TEMPLATE_FENCED;
        d.cite(REF_WORLD, v.world_id());
        for i in 0..v.n_outstanding {
            let name = v.outstanding_name(i);
            let index = d.name(name);
            if v.find_decision(name).is_some() {
                d.cite(REF_DECISION, index);
            }
        }
        return d;
    }
    if v.n_outstanding > 0 {
        let name = v.outstanding_name(v.n_outstanding - 1);
        let Some(entry) = v.find_decision(name) else {
            return Decision::wait_settle();
        };
        let o = v.decision(entry);
        if v.b[o + NAME] != PURPOSE_TRIAL || v.b[o + NAME + 1] != STATE_APPLIED {
            return Decision::wait_settle();
        }
        let outcome = v.b[o + NAME + 2];
        let window = u32_at(v.b, o + NAME + 4);
        if outcome == OUTCOME_NONE {
            return Decision::wait_window();
        }
        if outcome == OUTCOME_CONTRADICTED {
            let mut d = resolve(v, entry, ACTION_REVERT, CLAIM_HARMFUL);
            d.cite_window(v, window);
            if d.n_refs == 0 {
                d.cite(REF_DECISION, 0);
            }
            return d;
        }
        if outcome != OUTCOME_CONFIRMED {
            let mut d = resolve(v, entry, ACTION_REVERT, CLAIM_INCONCLUSIVE);
            d.cite(REF_DECISION, 0);
            return d;
        }
        let mut latest: Option<usize> = None;
        for i in 0..v.n_client {
            let w = v.client_window(i);
            if w >= window && latest.is_none_or(|j| w > v.client_window(j)) {
                latest = Some(i);
            }
        }
        let Some(latest) = latest else {
            return Decision::wait_window();
        };
        let mut d = if v.within_budget(latest) {
            resolve(v, entry, ACTION_KEEP, CLAIM_FIXED)
        } else {
            resolve(v, entry, ACTION_REVERT, CLAIM_INCONCLUSIVE)
        };
        d.cite_window(v, v.client_window(latest));
        return d;
    }

    // Nothing is outstanding. Judge the profile in force only on windows
    // that began after it was applied.
    let mut latest: Option<usize> = None;
    let mut failing = 0;
    for i in 0..v.n_client {
        if !v.since_last_change(i) {
            continue;
        }
        if latest.is_none_or(|j| v.client_window(i) > v.client_window(j)) {
            latest = Some(i);
        }
        if !v.within_budget(i) {
            failing += 1;
        }
    }
    let Some(latest) = latest else {
        return Decision::wait_window();
    };
    if v.variant() == VARIANT_OBSERVE_ONLY {
        return Decision::wait_window();
    }
    let healthy = v.within_budget(latest);
    if v.variant() == VARIANT_CURIOUS && healthy && v.n_recorded() == 0 {
        return trial(v, latest, TEMPLATE_CURIOUS, MODE_CONSISTENT);
    }
    if healthy {
        return Decision::wait_window();
    }
    // `since_last_change` held, so this window has a sampler entry.
    let Some(s) = v.find_sampler(v.client_window(latest)) else {
        return Decision::refused(REFUSED_FIELD);
    };
    let fraction = f64_at(v.b, v.sampler(s) + 24);
    let paused = fraction > 0.0;
    let mut tried_live = false;
    for i in 0..v.n_decision {
        let o = v.decision(i);
        if v.b[o + NAME + 3] == MODE_LIVE
            && f64_at(v.b, o + NAME + 8) == v.profile_period()
            && v.b[o + NAME + 2] == OUTCOME_CONTRADICTED
        {
            tried_live = true;
        }
    }
    if v.profile_mode() == MODE_CONSISTENT && paused && !tried_live {
        let Some(tenths) = share_tenths(fraction) else {
            return Decision::refused(REFUSED_RANGE);
        };
        let mut d = trial(v, latest, TEMPLATE_LIVE, MODE_LIVE);
        d.share = tenths;
        return d;
    }
    if failing >= 2 {
        let mut d = Decision::new(OP_ESCALATE);
        d.template = TEMPLATE_OUTSIDE;
        d.cite_window(v, v.client_window(latest));
        return d;
    }
    Decision::wait_window()
}

// -- the mailbox ------------------------------------------------------------

fn put16(out: &mut [u8], o: usize, value: u16) {
    out[o..o + 2].copy_from_slice(&value.to_le_bytes());
}

fn put32(out: &mut [u8], o: usize, value: u32) {
    out[o..o + 4].copy_from_slice(&value.to_le_bytes());
}

fn put64(out: &mut [u8], o: usize, value: u64) {
    out[o..o + 8].copy_from_slice(&value.to_le_bytes());
}

fn machine_time(permitted: bool) -> u64 {
    if !permitted {
        return 0;
    }
    let value: u64;
    unsafe { asm!("csrr {0}, time", out(reg) value, options(nomem, nostack)) };
    value
}

struct Stamp {
    seq: u64,
    generation: u32,
    projection_crc: u32,
    seen: u64,
    done: u64,
    wakes: u64,
    answers: u64,
}

fn lay_out(out: &mut [u8], d: &Decision, stamp: &Stamp) {
    out.fill(0);
    put32(out, 0, DECISION_MAGIC);
    put32(out, 8, DECISION_LEN as u32);
    put16(out, 12, VERSION);
    out[14] = d.op;
    out[15] = d.reason;
    put64(out, 16, stamp.seq);
    put32(out, 24, stamp.generation);
    put32(out, 28, stamp.projection_crc);
    put64(out, 32, stamp.seen);
    put64(out, 40, stamp.done);
    put64(out, 48, stamp.wakes);
    put64(out, 56, stamp.answers);
    out[64] = d.n_refs as u8;
    out[65] = d.template;
    out[66] = d.a;
    out[67] = d.b;
    for (i, &value) in d.n.iter().enumerate() {
        put32(out, 68 + 4 * i, value);
    }
    put64(out, 88, d.share);
    for (i, &value) in d.x.iter().enumerate() {
        put64(out, 96 + 8 * i, value);
    }
    for i in 0..d.n_refs {
        out[144 + 8 * i] = d.refs[i].0;
        put32(out, 148 + 8 * i, d.refs[i].1);
    }
    out[240..272].copy_from_slice(&d.name_a);
    out[272..304].copy_from_slice(&d.name_b);
    out[304] = d.n_names as u8;
    for i in 0..d.n_names {
        out[312 + NAME * i..312 + NAME * (i + 1)].copy_from_slice(&d.names[i]);
    }
    let crc = crc32(&out[8..]);
    put32(out, 4, crc);
}

/// Copy the record out of the cell and check it. `Err` carries the reason
/// and whatever of the header could be read.
fn take(cell: u64, seq: u64, buf: &mut [u8; MAX_RECORD]) -> Result<usize, u8> {
    let record = cell + 8;
    for (offset, byte) in buf.iter_mut().enumerate().take(FIXED) {
        *byte = unsafe { read_volatile((record + offset as u64) as *const u8) };
    }
    if u32_at(&buf[..], 0) != PROJECTION_MAGIC {
        return Err(REFUSED_MAGIC);
    }
    if u16_at(&buf[..], 12) != VERSION {
        return Err(REFUSED_VERSION);
    }
    let length = u32_at(&buf[..], 8) as usize;
    if !(FIXED..=MAX_RECORD).contains(&length) {
        return Err(REFUSED_LENGTH);
    }
    for (offset, byte) in buf.iter_mut().enumerate().take(length).skip(FIXED) {
        *byte = unsafe { read_volatile((record + offset as u64) as *const u8) };
    }
    if crc32(&buf[8..length]) != u32_at(&buf[..], 4) {
        return Err(REFUSED_CRC);
    }
    if u64_at(&buf[..], 16) != seq {
        return Err(REFUSED_SEQ);
    }
    Ok(length)
}

#[unsafe(no_mangle)]
extern "C" fn resident_main(projection: u64, decision: u64, flags: u64) -> ! {
    let timed = flags & 1 != 0;
    let buf = unsafe { &mut *addr_of_mut!(BUF) };
    let out = unsafe { &mut *addr_of_mut!(OUT) };
    let mut last: u64 = 0;
    let mut wakes: u64 = 0;
    let mut answers: u64 = 0;
    loop {
        let seq = unsafe { read_volatile(projection as *const u64) };
        if seq != 0 && seq != last {
            let seen = machine_time(timed);
            let taken = take(projection, seq, buf);
            // The writer may have started the next record while this one
            // was being copied. Then nothing read here is an answer to
            // anything: look again.
            if unsafe { read_volatile(projection as *const u64) } != seq {
                continue;
            }
            let (d, generation) = match taken {
                Ok(length) => match parse(&buf[..length]) {
                    Ok(view) => (decide(&view), view.generation()),
                    Err(reason) => (Decision::refused(reason), 0),
                },
                Err(reason) => (Decision::refused(reason), 0),
            };
            answers += 1;
            let stamp = Stamp {
                seq,
                generation,
                projection_crc: u32_at(&buf[..], 4),
                seen,
                done: machine_time(timed),
                wakes,
                answers,
            };
            lay_out(&mut out[..], &d, &stamp);
            unsafe {
                write_volatile(decision as *mut u64, 0);
                asm!("fence rw, w", options(nostack));
                for (offset, &byte) in out.iter().enumerate() {
                    write_volatile((decision + 8 + offset as u64) as *mut u8, byte);
                }
                asm!("fence rw, w", options(nostack));
                write_volatile(decision as *mut u64, seq);
            }
            last = seq;
            continue;
        }
        unsafe { asm!("wfi", options(nomem, nostack)) };
        wakes += 1;
    }
}

#[panic_handler]
fn on_panic(_info: &PanicInfo) -> ! {
    // A panic must be visible to whoever holds the port, not a quiet sleep.
    // An `ecall` from cargo has no route, so the gate freezes this hart and
    // reports the trap.
    unsafe { asm!("ecall", in("a7") 0, options(nomem, nostack)) };
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}
