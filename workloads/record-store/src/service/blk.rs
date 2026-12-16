//! A legacy virtio-mmio block driver with one queue and one request in flight.
//!
//! The application is the only owner of this queue. It polls for completion,
//! checks the status byte of every request, negotiates flush and nothing
//! else, and gives a request a bounded time. A request that does not complete
//! is abandoned by resetting the device and building the queue again, once.
//! If that fails the device is lost and every later request says so.
//!
//! PMP does not constrain the device: it writes wherever these descriptors
//! point. The descriptors only ever name the three buffers the operator gave
//! this application.

use core::arch::asm;
use core::ptr::{read_volatile, write_volatile};

const MAGIC: usize = 0x000;
const VERSION: usize = 0x004;
const DEVICE_ID: usize = 0x008;
const DEVICE_FEATURES: usize = 0x010;
const DEVICE_FEATURES_SEL: usize = 0x014;
const DRIVER_FEATURES: usize = 0x020;
const DRIVER_FEATURES_SEL: usize = 0x024;
const GUEST_PAGE_SIZE: usize = 0x028;
const QUEUE_SEL: usize = 0x030;
const QUEUE_NUM_MAX: usize = 0x034;
const QUEUE_NUM: usize = 0x038;
const QUEUE_ALIGN: usize = 0x03c;
const QUEUE_PFN: usize = 0x040;
const QUEUE_NOTIFY: usize = 0x050;
const INTERRUPT_STATUS: usize = 0x060;
const INTERRUPT_ACK: usize = 0x064;
const STATUS: usize = 0x070;
const CONFIG: usize = 0x100;

const VIRTIO_MAGIC: u32 = 0x7472_6976;
const DEVICE_BLOCK: u32 = 2;
const S_ACKNOWLEDGE: u32 = 1;
const S_DRIVER: u32 = 2;
const S_DRIVER_OK: u32 = 4;
const S_FAILED: u32 = 128;

pub const F_RO: u32 = 1 << 5;
pub const F_FLUSH: u32 = 1 << 9;

const D_NEXT: u16 = 1;
const D_WRITE: u16 = 2;
const AVAIL_NO_INTERRUPT: u16 = 1;
const QUEUE_SIZE: usize = 8;
const QUEUE_BYTES: usize = 8192;

const T_IN: u32 = 0;
const T_OUT: u32 = 1;
const T_FLUSH: u32 = 4;

pub const SECTOR: usize = 512;
/// Largest transfer: one slot of the record store.
pub const DATA_BYTES: usize = 4 * SECTOR;

/// Offsets inside the operator's buffer region.
const HEADER_AT: u64 = 0;
const STATUS_AT: u64 = 64;
pub const DATA_AT: u64 = 4096;

/// A status the device never writes: still there means it never answered.
const NO_STATUS: u8 = 0xff;

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Io {
    /// The device completed the request and reported success.
    Ok,
    /// The device completed the request and reported failure.
    Error,
    /// No usable completion. The device was reset; it may now be lost.
    Timeout,
}

pub struct Blk {
    mmio: u64,
    queue: u64,
    buffers: u64,
    clock: u64,
    timeout_ticks: u64,
    avail_idx: u16,
    last_used: u16,
    /// Features the device offered and the subset this driver accepted.
    pub offered: u32,
    pub features: u32,
    pub capacity: u64,
    pub lost: bool,
    pub requests: u64,
    pub flushes: u64,
    pub resets: u64,
}

#[inline]
unsafe fn r32(base: u64, off: usize) -> u32 {
    read_volatile((base as usize + off) as *const u32)
}

#[inline]
unsafe fn w32(base: u64, off: usize, value: u32) {
    write_volatile((base as usize + off) as *mut u32, value)
}

#[inline]
fn io_fence() {
    unsafe { asm!("fence iorw, iorw", options(nostack)) }
}

/// Find the one block device among the slots the operator listed.
///
/// Errors are startup codes: 3 none, 4 a block device this driver cannot
/// speak to, 5 more than one.
pub unsafe fn discover(slots: &[u64; 8]) -> Result<u64, u64> {
    let mut found = 0u64;
    for &base in slots {
        if base == 0 || r32(base, MAGIC) != VIRTIO_MAGIC || r32(base, DEVICE_ID) != DEVICE_BLOCK {
            continue;
        }
        if r32(base, VERSION) != 1 {
            return Err(4);
        }
        if found != 0 {
            return Err(5);
        }
        found = base;
    }
    if found == 0 {
        Err(3)
    } else {
        Ok(found)
    }
}

impl Blk {
    pub fn new(mmio: u64, queue: u64, buffers: u64, clock: u64, timeout_ticks: u64) -> Blk {
        Blk {
            mmio,
            queue,
            buffers,
            clock,
            timeout_ticks,
            avail_idx: 0,
            last_used: 0,
            offered: 0,
            features: 0,
            capacity: 0,
            lost: false,
            requests: 0,
            flushes: 0,
            resets: 0,
        }
    }

    fn avail(&self) -> u64 {
        self.queue + (16 * QUEUE_SIZE) as u64
    }

    fn used(&self) -> u64 {
        (self.avail() + (6 + 2 * QUEUE_SIZE) as u64 + 4095) & !4095
    }

    pub fn data(&self) -> &'static mut [u8] {
        unsafe { core::slice::from_raw_parts_mut((self.buffers + DATA_AT) as *mut u8, DATA_BYTES) }
    }

    /// Reset, negotiate flush only, install the queue and go live.
    pub unsafe fn start(&mut self) -> bool {
        let m = self.mmio;
        w32(m, STATUS, 0);
        w32(m, STATUS, S_ACKNOWLEDGE);
        w32(m, STATUS, S_ACKNOWLEDGE | S_DRIVER);
        w32(m, DEVICE_FEATURES_SEL, 0);
        self.offered = r32(m, DEVICE_FEATURES);
        self.features = self.offered & F_FLUSH;
        w32(m, DRIVER_FEATURES_SEL, 0);
        w32(m, DRIVER_FEATURES, self.features);
        w32(m, GUEST_PAGE_SIZE, 4096);
        w32(m, QUEUE_SEL, 0);
        if self.queue & 4095 != 0 || r32(m, QUEUE_NUM_MAX) < QUEUE_SIZE as u32 {
            w32(m, STATUS, S_FAILED);
            return false;
        }
        w32(m, QUEUE_NUM, QUEUE_SIZE as u32);
        w32(m, QUEUE_ALIGN, 4096);
        let mut off = 0;
        while off < QUEUE_BYTES {
            write_volatile((self.queue + off as u64) as *mut u64, 0);
            off += 8;
        }
        // Completion is polled; an interrupt would have nowhere to go.
        write_volatile(self.avail() as *mut u16, AVAIL_NO_INTERRUPT);
        self.avail_idx = 0;
        self.last_used = 0;
        io_fence();
        w32(m, QUEUE_PFN, (self.queue >> 12) as u32);
        w32(m, STATUS, S_ACKNOWLEDGE | S_DRIVER | S_DRIVER_OK);
        let status = r32(m, STATUS);
        if status & S_FAILED != 0 || status & S_DRIVER_OK == 0 {
            return false;
        }
        self.capacity = r32(m, CONFIG) as u64 | ((r32(m, CONFIG + 4) as u64) << 32);
        true
    }

    fn now(&self) -> u64 {
        unsafe { read_volatile(self.clock as *const u64) }
    }

    unsafe fn describe(&self, id: usize, addr: u64, len: u32, flags: u16, next: u16) {
        let slot = self.queue + (16 * id) as u64;
        write_volatile(slot as *mut u64, addr);
        write_volatile((slot + 8) as *mut u32, len);
        write_volatile((slot + 12) as *mut u16, flags);
        write_volatile((slot + 14) as *mut u16, next);
    }

    /// One request: header, optional data, status byte. Waits for completion.
    unsafe fn request(&mut self, kind: u32, sector: u64, bytes: usize) -> Io {
        if self.lost {
            return Io::Timeout;
        }
        self.requests += 1;
        let header = self.buffers + HEADER_AT;
        let status = self.buffers + STATUS_AT;
        write_volatile(header as *mut u32, kind);
        write_volatile((header + 4) as *mut u32, 0);
        write_volatile((header + 8) as *mut u64, sector);
        write_volatile(status as *mut u8, NO_STATUS);

        self.describe(0, header, 16, D_NEXT, if bytes == 0 { 2 } else { 1 });
        let direction = if kind == T_IN { D_WRITE } else { 0 };
        self.describe(1, self.buffers + DATA_AT, bytes as u32, D_NEXT | direction, 2);
        self.describe(2, status, 1, D_WRITE, 0);

        let ring = self.avail() + 4 + (2 * (self.avail_idx as usize % QUEUE_SIZE)) as u64;
        write_volatile(ring as *mut u16, 0);
        io_fence();
        self.avail_idx = self.avail_idx.wrapping_add(1);
        write_volatile((self.avail() + 2) as *mut u16, self.avail_idx);
        io_fence();
        w32(self.mmio, QUEUE_NOTIFY, 0);

        let started = self.now();
        loop {
            io_fence();
            let used = read_volatile((self.used() + 2) as *const u16);
            if used != self.last_used {
                break;
            }
            if self.now().wrapping_sub(started) > self.timeout_ticks {
                return self.abandon();
            }
            core::hint::spin_loop();
        }
        let element = self.used() + 4 + (8 * (self.last_used as usize % QUEUE_SIZE)) as u64;
        let id = read_volatile(element as *const u32);
        let now_used = read_volatile((self.used() + 2) as *const u16);
        let pending = r32(self.mmio, INTERRUPT_STATUS);
        if pending != 0 {
            w32(self.mmio, INTERRUPT_ACK, pending);
        }
        // Exactly one completion, for the chain that was submitted.
        if now_used != self.last_used.wrapping_add(1) || id != 0 {
            return self.abandon();
        }
        self.last_used = now_used;
        match read_volatile(status as *const u8) {
            0 => Io::Ok,
            NO_STATUS => self.abandon(),
            _ => Io::Error,
        }
    }

    /// Give up on the queue as it stands: reset the device and start again.
    unsafe fn abandon(&mut self) -> Io {
        self.resets += 1;
        if !self.start() {
            self.lost = true;
        }
        Io::Timeout
    }

    /// Read whole sectors into `data()`.
    pub fn read(&mut self, sector: u64, sectors: usize) -> Io {
        unsafe { self.request(T_IN, sector, sectors * SECTOR) }
    }

    /// Write whole sectors from `data()`.
    pub fn write(&mut self, sector: u64, sectors: usize) -> Io {
        unsafe { self.request(T_OUT, sector, sectors * SECTOR) }
    }

    /// Ask the device to make every completed write durable.
    pub fn flush(&mut self) -> Io {
        if self.features & F_FLUSH == 0 {
            return Io::Error;
        }
        let result = unsafe { self.request(T_FLUSH, 0, 0) };
        if result == Io::Ok {
            self.flushes += 1;
        }
        result
    }
}
