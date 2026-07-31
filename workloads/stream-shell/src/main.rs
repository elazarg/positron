//! A transport-independent command application for `interactive-v0`.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::cmp::min;
use core::panic::PanicInfo;
use core::ptr::{addr_of, read_volatile, write_volatile};
use core::sync::atomic::{AtomicU64, Ordering};

const STREAM_MAGIC: u64 = 0x0031_4d52_5453_5850;
const STREAM_CAPACITY: u64 = 4096;
const STREAM_HEADER: u64 = 64;
const LINE_CAPACITY: usize = 256;

global_asm!(
    ".section .text.entry",
    ".globl _stream_shell_start",
    ".balign 4",
    "_stream_shell_start:",
    "    call stream_shell_start",
    "1:  wfi",
    "    j 1b",
);

#[repr(C)]
pub struct Config {
    pub input: u64,
    pub output: u64,
    pub clock: u64,
    pub clock_hz: u64,
}

#[used]
#[no_mangle]
pub static mut CONFIG: Config = Config {
    input: 0,
    output: 0,
    clock: 0,
    clock_hz: 0,
};

// ready, error, input bytes, output bytes, commands, responses, long lines.
#[used]
#[no_mangle]
pub static STATS: [AtomicU64; 7] = [
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
    AtomicU64::new(0),
];

#[inline]
fn config() -> Config {
    unsafe {
        Config {
            input: read_volatile(addr_of!(CONFIG.input)),
            output: read_volatile(addr_of!(CONFIG.output)),
            clock: read_volatile(addr_of!(CONFIG.clock)),
            clock_hz: read_volatile(addr_of!(CONFIG.clock_hz)),
        }
    }
}

#[inline]
unsafe fn atomic(address: u64) -> &'static AtomicU64 {
    &*(address as *const AtomicU64)
}

unsafe fn valid_stream_ring(base: u64) -> bool {
    base != 0
        && base & 7 == 0
        && read_volatile(base as *const u64) == STREAM_MAGIC
        && read_volatile((base + 8) as *const u64) == STREAM_CAPACITY
}

fn fail(code: u64) -> ! {
    STATS[1].store(code, Ordering::Release);
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}

fn checked_pending(producer: u64, consumer: u64) -> u64 {
    let pending = producer.wrapping_sub(consumer);
    if pending > STREAM_CAPACITY {
        fail(2);
    }
    pending
}

fn stream_pending(base: u64) -> usize {
    unsafe {
        let consumer = atomic(base + 24).load(Ordering::Relaxed);
        let producer = atomic(base + 16).load(Ordering::Acquire);
        checked_pending(producer, consumer) as usize
    }
}

fn stream_space(base: u64) -> usize {
    unsafe {
        let producer = atomic(base + 16).load(Ordering::Relaxed);
        let consumer = atomic(base + 24).load(Ordering::Acquire);
        (STREAM_CAPACITY - checked_pending(producer, consumer)) as usize
    }
}

fn stream_read(base: u64, output: &mut [u8]) -> usize {
    unsafe {
        let consumer = atomic(base + 24).load(Ordering::Relaxed);
        let count = min(output.len(), stream_pending(base));
        for (offset, byte) in output[..count].iter_mut().enumerate() {
            let index = consumer.wrapping_add(offset as u64) % STREAM_CAPACITY;
            *byte = read_volatile((base + STREAM_HEADER + index) as *const u8);
        }
        if count != 0 {
            atomic(base + 24).store(
                consumer.wrapping_add(count as u64),
                Ordering::Release,
            );
        }
        count
    }
}

fn stream_write(base: u64, data: &[u8]) -> usize {
    unsafe {
        let producer = atomic(base + 16).load(Ordering::Relaxed);
        let count = min(data.len(), stream_space(base));
        for (offset, byte) in data[..count].iter().enumerate() {
            let index = producer.wrapping_add(offset as u64) % STREAM_CAPACITY;
            write_volatile((base + STREAM_HEADER + index) as *mut u8, *byte);
        }
        if count != 0 {
            atomic(base + 16).store(
                producer.wrapping_add(count as u64),
                Ordering::Release,
            );
        }
        count
    }
}

fn write_all(base: u64, mut data: &[u8]) {
    while !data.is_empty() {
        let written = stream_write(base, data);
        data = &data[written..];
        core::hint::spin_loop();
    }
}

fn respond(base: u64, data: &[u8]) {
    let length = data.len();
    write_all(base, data);
    STATS[3].fetch_add(length as u64, Ordering::Relaxed);
    STATS[5].fetch_add(1, Ordering::Relaxed);
}

fn write_decimal(base: u64, mut number: u64) {
    let mut digits = [0u8; 20];
    let mut cursor = digits.len();
    if number == 0 {
        respond(base, b"0");
        return;
    }
    while number != 0 {
        cursor -= 1;
        digits[cursor] = b'0' + (number % 10) as u8;
        number /= 10;
    }
    respond(base, &digits[cursor..]);
}

fn trim(mut text: &[u8]) -> &[u8] {
    while text.first() == Some(&b' ') || text.first() == Some(&b'\t') {
        text = &text[1..];
    }
    while text.last() == Some(&b' ') || text.last() == Some(&b'\t') {
        text = &text[..text.len() - 1];
    }
    text
}

fn execute(c: &Config, line: &[u8]) {
    let command = trim(line);
    STATS[4].fetch_add(1, Ordering::Relaxed);
    if command == b"help" {
        respond(c.output, b"help  id  echo TEXT  uptime\r\n");
    } else if command == b"id" {
        respond(
            c.output,
            b"POSITRON stream application; terminal transport is a reflex\r\n",
        );
    } else if command == b"uptime" {
        let ticks = unsafe { read_volatile(c.clock as *const u64) };
        write_decimal(c.output, ticks / c.clock_hz);
        respond(c.output, b" seconds\r\n");
    } else if command == b"echo" {
        respond(c.output, b"\r\n");
    } else if command.starts_with(b"echo ") {
        respond(c.output, trim(&command[5..]));
        respond(c.output, b"\r\n");
    } else if command.is_empty() {
        // An empty line still gets a fresh prompt.
    } else {
        respond(c.output, b"unknown command; try 'help'\r\n");
    }
    respond(c.output, b"positron> ");
}

#[no_mangle]
pub extern "C" fn stream_shell_start() -> ! {
    let c = config();
    if unsafe { !valid_stream_ring(c.input) || !valid_stream_ring(c.output) }
        || c.clock == 0
        || c.clock_hz == 0
    {
        fail(1);
    }

    respond(
        c.output,
        b"POSITRON interactive-v0\r\nType 'help' for commands.\r\npositron> ",
    );
    STATS[0].store(1, Ordering::Release);

    let mut incoming = [0u8; 128];
    let mut line = [0u8; LINE_CAPACITY];
    let mut used = 0usize;
    let mut discarding = false;
    loop {
        let count = stream_read(c.input, &mut incoming);
        if count == 0 {
            core::hint::spin_loop();
            continue;
        }
        STATS[2].fetch_add(count as u64, Ordering::Relaxed);
        for byte in &incoming[..count] {
            match *byte {
                b'\r' | b'\n' => {
                    if *byte == b'\n' && used == 0 && !discarding {
                        continue;
                    }
                    if discarding {
                        respond(c.output, b"line too long\r\npositron> ");
                    } else {
                        execute(&c, &line[..used]);
                    }
                    used = 0;
                    discarding = false;
                }
                8 | 127 if !discarding => {
                    used = used.saturating_sub(1);
                }
                byte if !discarding && used < line.len() => {
                    line[used] = byte;
                    used += 1;
                }
                _ if !discarding => {
                    discarding = true;
                    STATS[6].fetch_add(1, Ordering::Relaxed);
                }
                _ => {}
            }
        }
    }
}

#[panic_handler]
fn on_panic(_: &PanicInfo) -> ! {
    fail(0xffff)
}
