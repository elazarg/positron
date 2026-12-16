//! The store: fixed slots on the disk, an index in RAM, and the write path.
//!
//! Layout (512-byte sectors, little-endian), the same as
//! `harness/devices/record_format.py`:
//!
//! ```text
//! sector 0          superblock
//! sector 1 + 4*i    slot i: three sectors of record, one sector of commit
//! ```
//!
//! A slot is committed when its commit sector holds a valid commit naming
//! this store and sequence `i + 1`. Nothing in this file creates a store:
//! a disk without a valid superblock is reported and left alone.

use super::blk::{Blk, Io, F_FLUSH, F_RO, SECTOR};
use super::sha256;

pub const ID_BYTES: usize = 16;
pub const MAX_PAYLOAD: usize = 1024;
pub const MAX_SLOTS: u32 = 1024;
pub const RECEIPT_BYTES: usize = 72;
const SLOT_SECTORS: u64 = 4;
const RECORD_SECTORS: usize = 3;
const RECORD_BYTES: usize = RECORD_SECTORS * SECTOR;
const HEADER_BYTES: usize = 96;
const VERSION: u32 = 1;

const SUPER_MAGIC: &[u8; 8] = b"PXRSTOR1";
const RECORD_MAGIC: &[u8; 8] = b"PXRREC1\0";
const COMMIT_MAGIC: &[u8; 8] = b"PXRCMT1\0";

// Reply statuses.
pub const OK: u8 = 0;
pub const DUPLICATE: u8 = 1;
pub const CONFLICT: u8 = 2;
pub const NOT_FOUND: u8 = 3;
pub const FULL: u8 = 4;
pub const NO_FLUSH: u8 = 5;
pub const READ_ONLY: u8 = 6;
pub const IN_DOUBT: u8 = 7;
pub const FAILED: u8 = 8;
pub const UNCERTAIN: u8 = 9;
pub const IO_ERROR: u8 = 13;
pub const QUARANTINED: u8 = 14;
pub const NO_STORE: u8 = 15;

// Store state flags.
pub const STATE_QUARANTINED: u32 = 1;
pub const STATE_NO_STORE: u32 = 2;
pub const STATE_NO_FLUSH: u32 = 4;
pub const STATE_DEVICE_LOST: u32 = 8;
pub const STATE_DEVICE_RO: u32 = 16;
pub const STATE_IN_DOUBT: u32 = 32;

const ENTRY_QUARANTINED: u32 = 1;

/// One id the store knows about. 64 bytes in the operator's index region.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Entry {
    id: [u8; ID_BYTES],
    digest: [u8; 32],
    len: u32,
    flags: u32,
    slot: u32,
    reserved: u32,
}

pub fn crc32(data: &[u8]) -> u32 {
    let mut crc = !0u32;
    for &byte in data {
        crc ^= byte as u32;
        for _ in 0..8 {
            crc = (crc >> 1) ^ (0xedb8_8320 & 0u32.wrapping_sub(crc & 1));
        }
    }
    !crc
}

fn u32_at(data: &[u8], at: usize) -> u32 {
    u32::from_le_bytes([data[at], data[at + 1], data[at + 2], data[at + 3]])
}

fn u64_at(data: &[u8], at: usize) -> u64 {
    let mut word = [0u8; 8];
    word.copy_from_slice(&data[at..at + 8]);
    u64::from_le_bytes(word)
}

fn slot_sector(slot: u32) -> u64 {
    1 + SLOT_SECTORS * slot as u64
}

fn commit_sector(slot: u32) -> u64 {
    slot_sector(slot) + RECORD_SECTORS as u64
}

/// The 96-byte header shared by a record and its commit.
struct Header {
    store_id: u64,
    seq: u64,
    id: [u8; ID_BYTES],
    len: u32,
    digest: [u8; 32],
    tail: [u8; 4],
    crc: [u8; 4],
}

fn parse_header(data: &[u8], magic: &[u8; 8]) -> Option<Header> {
    if data[..8] != magic[..] || u32_at(data, HEADER_BYTES - 4) != crc32(&data[..HEADER_BYTES - 4]) {
        return None;
    }
    let mut header = Header {
        store_id: u64_at(data, 8),
        seq: u64_at(data, 16),
        id: [0; ID_BYTES],
        len: u32_at(data, 40),
        digest: [0; 32],
        tail: [0; 4],
        crc: [0; 4],
    };
    header.id.copy_from_slice(&data[24..40]);
    header.digest.copy_from_slice(&data[48..80]);
    header.tail.copy_from_slice(&data[80..84]);
    header.crc.copy_from_slice(&data[HEADER_BYTES - 4..HEADER_BYTES]);
    Some(header)
}

fn write_header(out: &mut [u8], magic: &[u8; 8], store_id: u64, entry: &Entry, tail: &[u8; 4]) {
    out[..8].copy_from_slice(magic);
    out[8..16].copy_from_slice(&store_id.to_le_bytes());
    out[16..24].copy_from_slice(&(entry.slot as u64 + 1).to_le_bytes());
    out[24..40].copy_from_slice(&entry.id);
    out[40..44].copy_from_slice(&entry.len.to_le_bytes());
    out[44..48].fill(0);
    out[48..80].copy_from_slice(&entry.digest);
    out[80..84].copy_from_slice(tail);
    out[84..92].fill(0);
    let crc = crc32(&out[..HEADER_BYTES - 4]);
    out[HEADER_BYTES - 4..HEADER_BYTES].copy_from_slice(&crc.to_le_bytes());
}

pub struct Store {
    pub blk: Blk,
    pub state: u32,
    pub store_id: u64,
    pub slot_count: u32,
    pub tail: u32,
    pub committed: u32,
    pub anomalies: u32,
    index: &'static mut [Entry],
    count: usize,
    /// A read failed during recovery, so the index says nothing about the disk.
    unrecovered: bool,
    /// A record whose commit marker was issued and whose fate is not known.
    pending: Option<Entry>,
    /// The record area and commit sector of the put in hand, kept so that a
    /// write in doubt can be issued again from RAM.
    keep: &'static mut [u8],
}

impl Store {
    pub fn new(blk: Blk, index: &'static mut [Entry], keep: &'static mut [u8]) -> Store {
        Store {
            blk,
            state: 0,
            store_id: 0,
            slot_count: 0,
            tail: 0,
            committed: 0,
            anomalies: 0,
            index,
            count: 0,
            unrecovered: false,
            pending: None,
            keep,
        }
    }

    pub fn in_doubt(&self) -> bool {
        self.pending.is_some()
    }

    /// The state as reported to a client.
    pub fn reported_state(&self) -> u32 {
        let mut state = self.state;
        if self.blk.lost {
            state |= STATE_DEVICE_LOST;
        }
        if self.pending.is_some() {
            state |= STATE_IN_DOUBT;
        }
        state
    }

    fn find(&self, id: &[u8]) -> Option<usize> {
        self.index[..self.count].iter().position(|entry| entry.id[..] == *id)
    }

    fn insert(&mut self, entry: Entry) {
        if self.count < self.index.len() {
            self.index[self.count] = entry;
            self.count += 1;
        }
    }

    fn quarantine(&mut self, at: usize) {
        if self.index[at].flags & ENTRY_QUARANTINED == 0 {
            self.index[at].flags |= ENTRY_QUARANTINED;
            self.committed -= 1;
        }
    }

    /// A read failed during recovery. What the disk holds is unknown, which
    /// is different from a disk with no store or no records: forget the part
    /// that was read, give the device up for this boot and say so. This also
    /// bounds recovery to one request that times out.
    fn abandon_recovery(&mut self) {
        self.blk.lost = true;
        self.unrecovered = true;
        self.count = 0;
        self.committed = 0;
        self.anomalies = 0;
        self.tail = 0;
    }

    /// Rebuild the index and the deduplication state from valid commits.
    ///
    /// Reads only. Damage is counted and makes the store read-only:
    /// an uncommitted slot below a later commit, a commit with the wrong
    /// sequence, a commit whose record does not validate, an id committed
    /// twice. A commit for another store is treated as blank. A read that
    /// fails is not damage: see `abandon_recovery`.
    pub fn recover(&mut self) {
        if self.blk.features & F_FLUSH == 0 {
            self.state |= STATE_NO_FLUSH;
        }
        if self.blk.offered & F_RO != 0 {
            self.state |= STATE_DEVICE_RO;
        }
        if self.blk.read(0, 1) != Io::Ok {
            return self.abandon_recovery();
        }
        let block = self.blk.data();
        let slot_count = u32_at(block, 20);
        let store_id = u64_at(block, 24);
        if block[..8] != SUPER_MAGIC[..]
            || u32_at(block, 60) != crc32(&block[..60])
            || u32_at(block, 8) != VERSION
            || u32_at(block, 12) != SLOT_SECTORS as u32
            || u32_at(block, 16) != MAX_PAYLOAD as u32
            || slot_count == 0
            || slot_count > MAX_SLOTS
            || slot_count as usize > self.index.len()
            || 1 + SLOT_SECTORS * slot_count as u64 > self.blk.capacity
            || store_id == 0
        {
            self.state |= STATE_NO_STORE;
            return;
        }
        self.store_id = store_id;
        self.slot_count = slot_count;

        let mut empties = 0u32;
        let mut tail = 0u32;
        for slot in 0..slot_count {
            if self.blk.read(commit_sector(slot), 1) != Io::Ok {
                return self.abandon_recovery();
            }
            let commit = match parse_header(self.blk.data(), COMMIT_MAGIC) {
                Some(commit) if commit.store_id == store_id => commit,
                _ => {
                    empties += 1;
                    continue;
                }
            };
            self.anomalies += empties; // each uncommitted slot below this commit is a hole
            empties = 0;
            tail = slot + 1;
            if commit.seq != slot as u64 + 1 {
                self.anomalies += 1;
                continue;
            }
            let mut entry = Entry {
                id: commit.id,
                digest: commit.digest,
                len: commit.len,
                flags: 0,
                slot,
                reserved: 0,
            };
            let mut valid = commit.len as usize <= MAX_PAYLOAD;
            if valid {
                if self.blk.read(slot_sector(slot), RECORD_SECTORS) != Io::Ok {
                    return self.abandon_recovery();
                }
                valid = self.record_matches(&entry, Some(&commit.tail));
            }
            if !valid {
                self.anomalies += 1;
                entry.flags = ENTRY_QUARANTINED;
            }
            match self.find(&commit.id) {
                Some(at) => {
                    // The id is already bound: neither binding can be trusted.
                    if valid {
                        self.anomalies += if self.index[at].flags & ENTRY_QUARANTINED == 0 { 2 } else { 1 };
                    }
                    self.quarantine(at);
                }
                None => {
                    self.insert(entry);
                    if valid {
                        self.committed += 1;
                    }
                }
            }
        }
        self.tail = tail;
        if self.anomalies != 0 {
            self.state |= STATE_QUARANTINED;
        }
    }

    /// Does the record area in the data buffer hold exactly this entry?
    fn record_matches(&self, entry: &Entry, commit_tail: Option<&[u8; 4]>) -> bool {
        let area = self.blk.data();
        let Some(record) = parse_header(area, RECORD_MAGIC) else {
            return false;
        };
        record.store_id == self.store_id
            && record.seq == entry.slot as u64 + 1
            && record.id == entry.id
            && record.len == entry.len
            && record.digest == entry.digest
            && commit_tail.map_or(true, |tail| record.crc == *tail)
            && sha256::digest(&area[HEADER_BYTES..HEADER_BYTES + entry.len as usize]) == entry.digest
    }

    fn receipt(&self, entry: &Entry) -> [u8; RECEIPT_BYTES] {
        let mut out = [0u8; RECEIPT_BYTES];
        out[..16].copy_from_slice(&entry.id);
        out[16..24].copy_from_slice(&(entry.slot as u64 + 1).to_le_bytes());
        out[24..32].copy_from_slice(&self.store_id.to_le_bytes());
        out[32..36].copy_from_slice(&entry.len.to_le_bytes());
        out[40..72].copy_from_slice(&entry.digest);
        out
    }

    /// Returns the status and the number of body bytes written to `out`:
    /// the receipt followed by the record's exact bytes.
    pub fn get(&mut self, id: &[u8], out: &mut [u8]) -> (u8, usize) {
        if self.state & STATE_NO_STORE != 0 {
            return (NO_STORE, 0);
        }
        if self.pending.is_some_and(|pending| pending.id[..] == *id) {
            return (UNCERTAIN, 0);
        }
        let Some(at) = self.find(id) else {
            // Absence can be asserted only of a store that was read and found
            // whole. A damaged history may have lost the commit for this id.
            let status = if self.unrecovered {
                IO_ERROR
            } else if self.state & STATE_QUARANTINED != 0 {
                QUARANTINED
            } else {
                NOT_FOUND
            };
            return (status, 0);
        };
        let entry = self.index[at];
        if entry.flags & ENTRY_QUARANTINED != 0 {
            return (QUARANTINED, 0);
        }
        if self.blk.read(slot_sector(entry.slot), RECORD_SECTORS) != Io::Ok {
            return (IO_ERROR, 0);
        }
        if !self.record_matches(&entry, None) {
            // The bytes under a valid commit changed after recovery read them.
            self.quarantine(at);
            self.anomalies += 1;
            self.state |= STATE_QUARANTINED;
            return (QUARANTINED, 0);
        }
        let len = entry.len as usize;
        out[..RECEIPT_BYTES].copy_from_slice(&self.receipt(&entry));
        out[RECEIPT_BYTES..RECEIPT_BYTES + len]
            .copy_from_slice(&self.blk.data()[HEADER_BYTES..HEADER_BYTES + len]);
        (OK, RECEIPT_BYTES + len)
    }

    /// Store `payload` under `id`, answering exactly once through `answer`.
    pub fn put<F: FnMut(u8, &[u8])>(&mut self, id: &[u8], payload: &[u8], mut answer: F) {
        if self.state & STATE_NO_STORE != 0 {
            return answer(NO_STORE, &[]);
        }
        let digest = sha256::digest(payload);
        let mut settled = false;
        loop {
            if let Some(at) = self.find(id) {
                let entry = self.index[at];
                if entry.flags & ENTRY_QUARANTINED != 0 {
                    return answer(QUARANTINED, &[]);
                }
                let same = entry.digest == digest && entry.len as usize == payload.len();
                return answer(if same { DUPLICATE } else { CONFLICT }, &self.receipt(&entry));
            }
            if self.blk.lost {
                return answer(IO_ERROR, &[]);
            }
            if self.state & (STATE_QUARANTINED | STATE_DEVICE_RO) != 0 {
                return answer(READ_ONLY, &[]);
            }
            if self.state & STATE_NO_FLUSH != 0 {
                return answer(NO_FLUSH, &[]);
            }
            let Some(pending) = self.pending else {
                break;
            };
            // One bounded attempt to settle the write that is in doubt, then
            // look the id up again: it may be the very record just settled.
            if settled || self.commit(pending, true, &mut answer).0 != OK {
                let mine = pending.id[..] == *id;
                return answer(if mine { UNCERTAIN } else { IN_DOUBT }, &[]);
            }
            settled = true;
        }
        if self.tail >= self.slot_count {
            return answer(FULL, &[]);
        }
        let mut entry = Entry {
            id: [0; ID_BYTES],
            digest,
            len: payload.len() as u32,
            flags: 0,
            slot: self.tail,
            reserved: 0,
        };
        entry.id.copy_from_slice(id);

        let (record, commit) = self.keep.split_at_mut(RECORD_BYTES);
        record.fill(0);
        write_header(record, RECORD_MAGIC, self.store_id, &entry, &[0; 4]);
        record[HEADER_BYTES..HEADER_BYTES + payload.len()].copy_from_slice(payload);
        let mut record_crc = [0u8; 4];
        record_crc.copy_from_slice(&record[HEADER_BYTES - 4..HEADER_BYTES]);
        commit[..SECTOR].fill(0);
        write_header(commit, COMMIT_MAGIC, self.store_id, &entry, &record_crc);

        let (status, answered) = self.commit(entry, false, &mut answer);
        if answered {
            return;
        }
        if status == OK {
            answer(OK, &self.receipt(&entry));
        } else {
            answer(status, &[]);
        }
    }

    /// Record, flush, commit marker, flush, checking every completion.
    ///
    /// FAILED means no commit marker was issued for the slot, so the record
    /// cannot appear committed. From the commit marker on, any failure leaves
    /// the outcome unknown and the record stays in doubt. Settling a record
    /// already in doubt therefore never ends in FAILED.
    ///
    /// The second value says whether the receipt has already been released,
    /// which only the deliberately defective build does.
    fn commit<F: FnMut(u8, &[u8])>(&mut self, entry: Entry, settling: bool, answer: &mut F) -> (u8, bool) {
        let early_failure = if settling { UNCERTAIN } else { FAILED };
        self.blk.data()[..RECORD_BYTES].copy_from_slice(&self.keep[..RECORD_BYTES]);
        if self.blk.write(slot_sector(entry.slot), RECORD_SECTORS) != Io::Ok {
            return (early_failure, false);
        }
        if self.blk.flush() != Io::Ok {
            return (early_failure, false);
        }
        self.blk.data()[..SECTOR].copy_from_slice(&self.keep[RECORD_BYTES..RECORD_BYTES + SECTOR]);
        if self.blk.write(commit_sector(entry.slot), 1) != Io::Ok {
            self.pending = Some(entry);
            return (UNCERTAIN, false);
        }
        let mut answered = false;
        if crate::ACK_BEFORE_SECOND_FLUSH && !settling {
            answer(OK, &self.receipt(&entry));
            answered = true;
        }
        if self.blk.flush() != Io::Ok {
            self.pending = Some(entry);
            return (UNCERTAIN, answered);
        }
        self.pending = None;
        self.insert(entry);
        self.committed += 1;
        self.tail = entry.slot + 1;
        (OK, answered)
    }
}
