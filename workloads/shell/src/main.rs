//! One bounded native command shell over the `virtio-net` Ethernet rings.
//!
//! The shell, TCP stack, and command vocabulary are all replaceable workload
//! cargo. Nothing here is a syscall, gate ABI, device driver, or mandatory
//! POSITRON service.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::panic::PanicInfo;
use core::ptr::{addr_of, read_volatile, write_volatile};
use core::slice;
use core::sync::atomic::{AtomicU64, Ordering};

use smoltcp::iface::{Config as InterfaceConfig, Interface, SocketSet, SocketStorage};
use smoltcp::phy::{Device, DeviceCapabilities, Medium, RxToken, TxToken};
use smoltcp::socket::tcp;
use smoltcp::time::Instant;
use smoltcp::wire::{EthernetAddress, IpAddress, IpCidr, Ipv4Address};

const RING_MAGIC: u64 = 0x3147_4e49_5257_584d;
const RING_CAPACITY: u64 = 8;
const RING_HEADER: u64 = 64;
const RING_STRIDE: u64 = 2048;
const RING_PAYLOAD: usize = (RING_STRIDE as usize) - 16;
const RING_PRODUCER: u64 = 24;
const RING_CONSUMER: u64 = 32;
const ETHER_HEADER: usize = 14;
const ETHER_MTU: usize = 1514;

const LINE_CAPACITY: usize = 256;
const OUTPUT_CAPACITY: usize = 384;
const PROMPT: &[u8] = b"positron> ";
const GREETING: &[u8] = b"POSITRON native shell\r\nType 'help' for commands.\r\npositron> ";

global_asm!(
    ".section .text.entry",
    ".globl _shell_start",
    ".balign 4",
    "_shell_start:",
    "    call shell_start",
    "1:  wfi",
    "    j 1b",
);

#[repr(C)]
pub struct Config {
    pub rx_ring: u64,
    pub tx_ring: u64,
    /// MAC octets in the low six bytes, in wire order.
    pub mac: u64,
    /// IPv4 octets in the low four bytes, in wire order.
    pub ipv4: u64,
    pub prefix: u64,
    pub port: u64,
    /// Physical address of the platform's monotonic tick counter.
    pub clock: u64,
    pub clock_hz: u64,
    pub random_seed: u64,
}

#[used]
#[no_mangle]
pub static mut CONFIG: Config = Config {
    rx_ring: 0,
    tx_ring: 0,
    mac: 0,
    ipv4: 0,
    prefix: 0,
    port: 0,
    clock: 0,
    clock_hz: 0,
    random_seed: 0,
};

// ready, error, Ethernet RX, Ethernet TX, malformed ring entries,
// complete command lines, responses committed, accepted TCP connections.
#[used]
#[no_mangle]
pub static STATS: [AtomicU64; 8] = [
    AtomicU64::new(0),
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
            rx_ring: read_volatile(addr_of!(CONFIG.rx_ring)),
            tx_ring: read_volatile(addr_of!(CONFIG.tx_ring)),
            mac: read_volatile(addr_of!(CONFIG.mac)),
            ipv4: read_volatile(addr_of!(CONFIG.ipv4)),
            prefix: read_volatile(addr_of!(CONFIG.prefix)),
            port: read_volatile(addr_of!(CONFIG.port)),
            clock: read_volatile(addr_of!(CONFIG.clock)),
            clock_hz: read_volatile(addr_of!(CONFIG.clock_hz)),
            random_seed: read_volatile(addr_of!(CONFIG.random_seed)),
        }
    }
}

#[inline]
unsafe fn atomic(addr: u64) -> &'static AtomicU64 {
    &*(addr as *const AtomicU64)
}

#[inline]
fn ring_slot(base: u64, sequence: u64) -> u64 {
    base + RING_HEADER + (sequence % RING_CAPACITY) * RING_STRIDE
}

unsafe fn valid_ring(base: u64) -> bool {
    base != 0
        && base & 7 == 0
        && read_volatile(base as *const u64) == RING_MAGIC
        && read_volatile((base + 8) as *const u64) == RING_CAPACITY
        && read_volatile((base + 16) as *const u64) == RING_STRIDE
}

fn fail(code: u64) -> ! {
    STATS[1].store(code, Ordering::Release);
    loop {
        unsafe { asm!("wfi", options(nomem, nostack)) }
    }
}

struct RingDevice {
    rx: u64,
    tx: u64,
}

struct RingRxToken {
    ring: u64,
    consumer: u64,
    frame: u64,
    length: usize,
}

struct RingTxToken {
    ring: u64,
    producer: u64,
}

impl Device for RingDevice {
    type RxToken<'a> = RingRxToken;
    type TxToken<'a> = RingTxToken;

    fn receive(&mut self, _timestamp: Instant) -> Option<(RingRxToken, RingTxToken)> {
        unsafe {
            let consumer = atomic(self.rx + RING_CONSUMER).load(Ordering::Relaxed);
            let producer = atomic(self.rx + RING_PRODUCER).load(Ordering::Acquire);
            let pending = producer.wrapping_sub(consumer);
            if pending == 0 {
                return None;
            }
            if pending > RING_CAPACITY {
                fail(3);
            }

            let tx_producer = atomic(self.tx + RING_PRODUCER).load(Ordering::Relaxed);
            let tx_consumer = atomic(self.tx + RING_CONSUMER).load(Ordering::Acquire);
            let tx_pending = tx_producer.wrapping_sub(tx_consumer);
            if tx_pending > RING_CAPACITY {
                fail(4);
            }
            if tx_pending == RING_CAPACITY {
                return None;
            }

            let slot = ring_slot(self.rx, consumer);
            let sequence = read_volatile(slot as *const u64);
            let length = read_volatile((slot + 8) as *const u64) as usize;
            if sequence != consumer.wrapping_add(1)
                || !(ETHER_HEADER..=RING_PAYLOAD).contains(&length)
            {
                atomic(self.rx + RING_CONSUMER).store(consumer.wrapping_add(1), Ordering::Release);
                STATS[4].fetch_add(1, Ordering::Relaxed);
                return None;
            }
            Some((
                RingRxToken {
                    ring: self.rx,
                    consumer,
                    frame: slot + 16,
                    length,
                },
                RingTxToken {
                    ring: self.tx,
                    producer: tx_producer,
                },
            ))
        }
    }

    fn transmit(&mut self, _timestamp: Instant) -> Option<RingTxToken> {
        unsafe {
            let producer = atomic(self.tx + RING_PRODUCER).load(Ordering::Relaxed);
            let consumer = atomic(self.tx + RING_CONSUMER).load(Ordering::Acquire);
            let pending = producer.wrapping_sub(consumer);
            if pending > RING_CAPACITY {
                fail(5);
            }
            if pending == RING_CAPACITY {
                None
            } else {
                Some(RingTxToken {
                    ring: self.tx,
                    producer,
                })
            }
        }
    }

    fn capabilities(&self) -> DeviceCapabilities {
        let mut capabilities = DeviceCapabilities::default();
        capabilities.medium = Medium::Ethernet;
        capabilities.max_transmission_unit = ETHER_MTU;
        capabilities.max_burst_size = Some(RING_CAPACITY as usize);
        capabilities
    }
}

impl RxToken for RingRxToken {
    fn consume<R, F>(self, f: F) -> R
    where
        F: FnOnce(&[u8]) -> R,
    {
        let result = unsafe {
            let frame = slice::from_raw_parts(self.frame as *const u8, self.length);
            f(frame)
        };
        unsafe {
            atomic(self.ring + RING_CONSUMER)
                .store(self.consumer.wrapping_add(1), Ordering::Release);
        }
        STATS[2].fetch_add(1, Ordering::Relaxed);
        result
    }
}

impl TxToken for RingTxToken {
    fn consume<R, F>(self, length: usize, f: F) -> R
    where
        F: FnOnce(&mut [u8]) -> R,
    {
        if !(ETHER_HEADER..=RING_PAYLOAD).contains(&length) {
            fail(6);
        }
        let slot = ring_slot(self.ring, self.producer);
        unsafe {
            write_volatile(slot as *mut u64, self.producer.wrapping_add(1));
            write_volatile((slot + 8) as *mut u64, length as u64);
        }
        let result = unsafe {
            let frame = slice::from_raw_parts_mut((slot + 16) as *mut u8, length);
            f(frame)
        };
        unsafe {
            atomic(self.ring + RING_PRODUCER)
                .store(self.producer.wrapping_add(1), Ordering::Release);
        }
        STATS[3].fetch_add(1, Ordering::Relaxed);
        result
    }
}

#[inline]
fn ticks(c: &Config) -> u64 {
    unsafe { read_volatile(c.clock as *const u64) }
}

#[inline]
fn now(c: &Config) -> Instant {
    let divisor = c.clock_hz / 1000;
    Instant::from_millis((ticks(c) / divisor) as i64)
}

fn append(output: &mut [u8], length: &mut usize, data: &[u8]) {
    if data.len() > output.len() - *length {
        fail(11);
    }
    output[*length..*length + data.len()].copy_from_slice(data);
    *length += data.len();
}

fn append_u64(output: &mut [u8], length: &mut usize, mut value: u64) {
    let mut digits = [0u8; 20];
    let mut start = digits.len();
    loop {
        start -= 1;
        digits[start] = b'0' + (value % 10) as u8;
        value /= 10;
        if value == 0 {
            break;
        }
    }
    append(output, length, &digits[start..]);
}

fn render_command(
    command: &[u8],
    c: &Config,
    overflowed: bool,
    output: &mut [u8; OUTPUT_CAPACITY],
) -> (usize, bool) {
    let mut length = 0;
    let mut close = false;
    if overflowed {
        append(output, &mut length, b"error: line too long\r\n");
    } else if command.is_empty() {
        // An empty line only redraws the prompt.
    } else if command == b"help" {
        append(
            output,
            &mut length,
            b"commands: help id echo uptime exit\r\n",
        );
    } else if command == b"id" {
        append(
            output,
            &mut length,
            b"positron native shell; no kernel ABI\r\n",
        );
    } else if command == b"uptime" {
        append(output, &mut length, b"uptime ");
        append_u64(output, &mut length, ticks(c) / c.clock_hz);
        append(output, &mut length, b" seconds\r\n");
    } else if command == b"echo" {
        append(output, &mut length, b"\r\n");
    } else if command.starts_with(b"echo ") {
        append(output, &mut length, &command[5..]);
        append(output, &mut length, b"\r\n");
    } else if command == b"exit" {
        append(output, &mut length, b"bye\r\n");
        close = true;
    } else {
        append(output, &mut length, b"unknown command\r\n");
    }
    if !close {
        append(output, &mut length, PROMPT);
    }
    (length, close)
}

#[no_mangle]
pub extern "C" fn shell_start() -> ! {
    let c = config();
    if unsafe { !valid_ring(c.rx_ring) || !valid_ring(c.tx_ring) }
        || c.prefix > 32
        || c.port == 0
        || c.port > u16::MAX as u64
        || c.clock == 0
        || c.clock_hz < 1000
    {
        fail(1);
    }

    let mac_bytes = c.mac.to_le_bytes();
    let mac = EthernetAddress([
        mac_bytes[0],
        mac_bytes[1],
        mac_bytes[2],
        mac_bytes[3],
        mac_bytes[4],
        mac_bytes[5],
    ]);
    if mac.is_broadcast() || mac.is_multicast() {
        fail(2);
    }
    let ip_bytes = c.ipv4.to_le_bytes();
    let ip = Ipv4Address::new(ip_bytes[0], ip_bytes[1], ip_bytes[2], ip_bytes[3]);

    let mut device = RingDevice {
        rx: c.rx_ring,
        tx: c.tx_ring,
    };
    let mut interface_config = InterfaceConfig::new(mac.into());
    interface_config.random_seed = c.random_seed;
    let mut interface = Interface::new(interface_config, &mut device, now(&c));
    interface.update_ip_addrs(|addresses| {
        if addresses
            .push(IpCidr::new(IpAddress::Ipv4(ip), c.prefix as u8))
            .is_err()
        {
            fail(7);
        }
    });

    let mut tcp_rx_storage = [0u8; 2048];
    let mut tcp_tx_storage = [0u8; 2048];
    let tcp_socket = tcp::Socket::new(
        tcp::SocketBuffer::new(&mut tcp_rx_storage[..]),
        tcp::SocketBuffer::new(&mut tcp_tx_storage[..]),
    );
    let mut socket_storage = [SocketStorage::EMPTY];
    let mut sockets = SocketSet::new(&mut socket_storage[..]);
    let tcp_handle = sockets.add(tcp_socket);

    let mut line = [0u8; LINE_CAPACITY];
    let mut line_length = 0usize;
    let mut overflowed = false;
    let mut greeted = false;
    let mut closing = false;
    let mut was_active = false;

    STATS[0].store(1, Ordering::Release);
    loop {
        let timestamp = now(&c);
        interface.poll(timestamp, &mut device, &mut sockets);

        let socket = sockets.get_mut::<tcp::Socket>(tcp_handle);
        if !socket.is_open() {
            if socket.listen(c.port as u16).is_err() {
                fail(8);
            }
            line_length = 0;
            overflowed = false;
            greeted = false;
            closing = false;
        }
        if socket.is_active() && !was_active {
            STATS[7].fetch_add(1, Ordering::Relaxed);
        }
        was_active = socket.is_active();

        let free = socket.send_capacity() - socket.send_queue();
        if !greeted && socket.can_send() && free >= GREETING.len() {
            match socket.send_slice(GREETING) {
                Ok(sent) if sent == GREETING.len() => {}
                _ => fail(9),
            }
            greeted = true;
            STATS[6].fetch_add(1, Ordering::Relaxed);
        }

        let free = socket.send_capacity() - socket.send_queue();
        if greeted && !closing && socket.can_recv() && free >= OUTPUT_CAPACITY {
            let mut byte = [0u8; 1];
            match socket.recv_slice(&mut byte) {
                Ok(1) => {}
                Ok(_) => continue,
                Err(_) => fail(10),
            }
            if byte[0] == b'\n' {
                if line_length > 0 && line[line_length - 1] == b'\r' {
                    line_length -= 1;
                }
                let mut output = [0u8; OUTPUT_CAPACITY];
                let (output_length, close) =
                    render_command(&line[..line_length], &c, overflowed, &mut output);
                match socket.send_slice(&output[..output_length]) {
                    Ok(sent) if sent == output_length => {}
                    _ => fail(12),
                }
                STATS[5].fetch_add(1, Ordering::Relaxed);
                STATS[6].fetch_add(1, Ordering::Relaxed);
                line_length = 0;
                overflowed = false;
                if close {
                    closing = true;
                    socket.close();
                }
            } else if line_length < line.len() {
                line[line_length] = byte[0];
                line_length += 1;
            } else {
                overflowed = true;
            }
        }

        core::hint::spin_loop();
    }
}

#[panic_handler]
fn on_panic(_: &PanicInfo) -> ! {
    fail(0xffff)
}
