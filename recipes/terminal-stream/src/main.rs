//! One TCP terminal translated into two bounded application byte rings.
//!
//! This is world cargo, not a syscall layer. The application and this reflex
//! may be replaced together with a different stream contract.

#![no_main]
#![no_std]

use core::arch::{asm, global_asm};
use core::cmp::min;
use core::panic::PanicInfo;
use core::ptr::{addr_of, read_volatile, write_volatile};
use core::slice;
use core::sync::atomic::{AtomicU64, Ordering};

use smoltcp::iface::{Config as InterfaceConfig, Interface, SocketSet, SocketStorage};
use smoltcp::phy::{Device, DeviceCapabilities, Medium, RxToken, TxToken};
use smoltcp::socket::tcp;
use smoltcp::time::Instant;
use smoltcp::wire::{EthernetAddress, IpAddress, IpCidr, Ipv4Address};

const ETHER_RING_MAGIC: u64 = 0x3147_4e49_5257_5850;
const ETHER_RING_CAPACITY: u64 = 8;
const ETHER_RING_HEADER: u64 = 64;
const ETHER_RING_STRIDE: u64 = 2048;
const ETHER_RING_PAYLOAD: usize = (ETHER_RING_STRIDE as usize) - 16;
const RING_PRODUCER: u64 = 24;
const RING_CONSUMER: u64 = 32;
const ETHER_HEADER: usize = 14;
const ETHER_MTU: usize = 1514;

const STREAM_MAGIC: u64 = 0x0031_4d52_5453_5850;
const STREAM_CAPACITY: u64 = 4096;
const STREAM_HEADER: u64 = 64;
const COPY_CHUNK: usize = 512;

global_asm!(
    ".section .text.entry",
    ".globl _terminal_stream_start",
    ".balign 4",
    "_terminal_stream_start:",
    "    call terminal_stream_start",
    "1:  wfi",
    "    j 1b",
);

#[repr(C)]
pub struct Config {
    pub ethernet_rx: u64,
    pub ethernet_tx: u64,
    pub application_input: u64,
    pub application_output: u64,
    pub mac: u64,
    pub ipv4: u64,
    pub prefix: u64,
    pub port: u64,
    pub clock: u64,
    pub clock_hz: u64,
    pub random_seed: u64,
}

#[used]
#[no_mangle]
pub static mut CONFIG: Config = Config {
    ethernet_rx: 0,
    ethernet_tx: 0,
    application_input: 0,
    application_output: 0,
    mac: 0,
    ipv4: 0,
    prefix: 0,
    port: 0,
    clock: 0,
    clock_hz: 0,
    random_seed: 0,
};

// ready, error, Ethernet RX, Ethernet TX, malformed Ethernet entries,
// network->application bytes, application->network bytes, connections,
// malformed stream state.
#[used]
#[no_mangle]
pub static STATS: [AtomicU64; 9] = [
    AtomicU64::new(0),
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
            ethernet_rx: read_volatile(addr_of!(CONFIG.ethernet_rx)),
            ethernet_tx: read_volatile(addr_of!(CONFIG.ethernet_tx)),
            application_input: read_volatile(addr_of!(CONFIG.application_input)),
            application_output: read_volatile(addr_of!(CONFIG.application_output)),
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
fn ether_slot(base: u64, sequence: u64) -> u64 {
    base + ETHER_RING_HEADER + (sequence % ETHER_RING_CAPACITY) * ETHER_RING_STRIDE
}

unsafe fn valid_ether_ring(base: u64) -> bool {
    base != 0
        && base & 7 == 0
        && read_volatile(base as *const u64) == ETHER_RING_MAGIC
        && read_volatile((base + 8) as *const u64) == ETHER_RING_CAPACITY
        && read_volatile((base + 16) as *const u64) == ETHER_RING_STRIDE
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

fn checked_stream_pending(producer: u64, consumer: u64) -> u64 {
    let pending = producer.wrapping_sub(consumer);
    if pending > STREAM_CAPACITY {
        STATS[8].fetch_add(1, Ordering::Relaxed);
        fail(13);
    }
    pending
}

fn stream_pending(base: u64) -> u64 {
    unsafe {
        let consumer = atomic(base + 24).load(Ordering::Relaxed);
        let producer = atomic(base + 16).load(Ordering::Acquire);
        checked_stream_pending(producer, consumer)
    }
}

fn stream_space(base: u64) -> usize {
    unsafe {
        let producer = atomic(base + 16).load(Ordering::Relaxed);
        let consumer = atomic(base + 24).load(Ordering::Acquire);
        (STREAM_CAPACITY - checked_stream_pending(producer, consumer)) as usize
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

fn stream_peek(base: u64, output: &mut [u8]) -> usize {
    unsafe {
        let consumer = atomic(base + 24).load(Ordering::Relaxed);
        let count = min(output.len(), stream_pending(base) as usize);
        for (offset, byte) in output[..count].iter_mut().enumerate() {
            let index = consumer.wrapping_add(offset as u64) % STREAM_CAPACITY;
            *byte = read_volatile((base + STREAM_HEADER + index) as *const u8);
        }
        count
    }
}

fn stream_consume(base: u64, count: usize) {
    if count == 0 {
        return;
    }
    unsafe {
        let consumer = atomic(base + 24).load(Ordering::Relaxed);
        atomic(base + 24).store(
            consumer.wrapping_add(count as u64),
            Ordering::Release,
        );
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
            if pending > ETHER_RING_CAPACITY {
                fail(3);
            }

            let tx_producer = atomic(self.tx + RING_PRODUCER).load(Ordering::Relaxed);
            let tx_consumer = atomic(self.tx + RING_CONSUMER).load(Ordering::Acquire);
            let tx_pending = tx_producer.wrapping_sub(tx_consumer);
            if tx_pending > ETHER_RING_CAPACITY {
                fail(4);
            }
            if tx_pending == ETHER_RING_CAPACITY {
                return None;
            }

            let slot = ether_slot(self.rx, consumer);
            let sequence = read_volatile(slot as *const u64);
            let length = read_volatile((slot + 8) as *const u64) as usize;
            if sequence != consumer.wrapping_add(1)
                || !(ETHER_HEADER..=ETHER_RING_PAYLOAD).contains(&length)
            {
                atomic(self.rx + RING_CONSUMER)
                    .store(consumer.wrapping_add(1), Ordering::Release);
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
            if pending > ETHER_RING_CAPACITY {
                fail(5);
            }
            if pending == ETHER_RING_CAPACITY {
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
        capabilities.max_burst_size = Some(ETHER_RING_CAPACITY as usize);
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
        if !(ETHER_HEADER..=ETHER_RING_PAYLOAD).contains(&length) {
            fail(6);
        }
        let slot = ether_slot(self.ring, self.producer);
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

#[no_mangle]
pub extern "C" fn terminal_stream_start() -> ! {
    let c = config();
    if unsafe {
        !valid_ether_ring(c.ethernet_rx)
            || !valid_ether_ring(c.ethernet_tx)
            || !valid_stream_ring(c.application_input)
            || !valid_stream_ring(c.application_output)
    } || c.prefix > 32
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
        rx: c.ethernet_rx,
        tx: c.ethernet_tx,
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
    let mut from_network = [0u8; COPY_CHUNK];
    let mut from_application = [0u8; COPY_CHUNK];
    let mut was_active = false;

    STATS[0].store(1, Ordering::Release);
    loop {
        let timestamp = now(&c);
        interface.poll(timestamp, &mut device, &mut sockets);

        let socket = sockets.get_mut::<tcp::Socket>(tcp_handle);
        if !socket.is_open() && socket.listen(c.port as u16).is_err() {
            fail(8);
        }
        if socket.is_active() && !was_active {
            STATS[7].fetch_add(1, Ordering::Relaxed);
        }
        was_active = socket.is_active();

        if socket.can_recv() {
            let space = min(stream_space(c.application_input), COPY_CHUNK);
            if space != 0 {
                match socket.recv_slice(&mut from_network[..space]) {
                    Ok(received) => {
                        let written =
                            stream_write(c.application_input, &from_network[..received]);
                        if written != received {
                            fail(9);
                        }
                        STATS[5].fetch_add(received as u64, Ordering::Relaxed);
                    }
                    Err(_) => fail(10),
                }
            }
        }

        if socket.can_send() {
            let free = socket.send_capacity() - socket.send_queue();
            let available = min(free, COPY_CHUNK);
            let count = stream_peek(
                c.application_output,
                &mut from_application[..available],
            );
            if count != 0 {
                match socket.send_slice(&from_application[..count]) {
                    Ok(sent) => {
                        stream_consume(c.application_output, sent);
                        STATS[6].fetch_add(sent as u64, Ordering::Relaxed);
                    }
                    Err(_) => fail(11),
                }
            }
        }

        core::hint::spin_loop();
    }
}

#[panic_handler]
fn on_panic(_: &PanicInfo) -> ! {
    fail(0xffff)
}
