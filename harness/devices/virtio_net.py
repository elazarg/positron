"""A network device driven directly by the mind.

This is the M2 baseline, not the eventual data path.  The operator discovers a
legacy virtio-mmio NIC, constructs its two virtqueues in physical RAM, and moves
whole Ethernet frames with ``peek`` and ``poke``.  No code is installed on the
machine and no interrupt is delegated.

That is intentionally inefficient.  It proves the device and wire format before
they are buried in a reflex, and ``cost()`` measures the port round trips that the
resident virtio-net recipe must eliminate.  The same progression already exists
for virtio-blk: first show that the mind can drive the physical mechanism, then
install a reflex only when the measured timescale demands one.

Only the legacy (virtio-mmio version 1) interface is implemented because that is
what the reference QEMU ``virt`` machine exposes.  Unsupported versions and
features are refused explicitly.
"""

from __future__ import annotations

import binascii
import struct
import time
from dataclasses import dataclass

from ..verbs.api import Rig, VerbError

# -- virtio-mmio registers -------------------------------------------------

MAGIC = 0x000
VERSION = 0x004
DEVICE_ID = 0x008
VENDOR_ID = 0x00C
DEVICE_FEATURES = 0x010
DEVICE_FEATURES_SEL = 0x014
DRIVER_FEATURES = 0x020
DRIVER_FEATURES_SEL = 0x024
GUEST_PAGE_SIZE = 0x028
QUEUE_SEL = 0x030
QUEUE_NUM_MAX = 0x034
QUEUE_NUM = 0x038
QUEUE_ALIGN = 0x03C
QUEUE_PFN = 0x040
QUEUE_NOTIFY = 0x050
INTERRUPT_STATUS = 0x060
INTERRUPT_ACK = 0x064
STATUS = 0x070
CONFIG = 0x100

VIRTIO_MAGIC = 0x7472_6976  # "virt"
DEVICE_ID_NET = 1

# Device status.
S_ACKNOWLEDGE = 1
S_DRIVER = 2
S_DRIVER_OK = 4
S_FAILED = 128

# Features and descriptor flags.
F_MAC = 1 << 5
D_NEXT = 1
D_WRITE = 2

RX_QUEUE = 0
TX_QUEUE = 1
NET_HEADER = 10  # legacy virtio_net_hdr, with no negotiated extensions
MAX_FRAME = 1514
BUFFER_SIZE = 2048

# Device continuation v1. This is recipe cargo carried in a become capsule, not
# a gate ABI. Keep the byte form in exact agreement with recipes/virtio-net.
NET_CONTINUATION_MAGIC = int.from_bytes(b"PXNETC1\0", "little")
NET_CONTINUATION_VERSION = 1
NET_CONTINUATION_BYTES = 96
_NET_CONTINUATION = struct.Struct("<QHHIQQ7QII")
assert _NET_CONTINUATION.size == NET_CONTINUATION_BYTES


class VirtioNetError(Exception):
    """The NIC or its transport refused an operation."""


@dataclass(frozen=True)
class VirtioNetContinuation:
    """Semantic virtio-net state that survives a legacy device reset."""

    features: int
    mac: bytes
    rx_producer: int
    rx_consumer: int
    tx_producer: int
    tx_consumer: int
    nic_rx: int
    nic_tx: int
    drops: int

    @staticmethod
    def _validate_ring(name: str, producer: int, consumer: int) -> None:
        occupied = (producer - consumer) & 0xFFFF_FFFF_FFFF_FFFF
        if occupied > 8:
            raise VirtioNetError(
                f"{name} continuation has {occupied} entries in an eight-slot ring"
            )

    def _validate(self) -> None:
        if not self.features & F_MAC:
            raise VirtioNetError("virtio-net continuation omits VIRTIO_NET_F_MAC")
        if len(self.mac) != 6:
            raise VirtioNetError("virtio-net continuation MAC must be six bytes")
        values = (
            self.features,
            self.rx_producer,
            self.rx_consumer,
            self.tx_producer,
            self.tx_consumer,
            self.nic_rx,
            self.nic_tx,
            self.drops,
        )
        if any(value < 0 or value > 0xFFFF_FFFF_FFFF_FFFF for value in values):
            raise VirtioNetError("virtio-net continuation fields must fit u64")
        self._validate_ring("RX", self.rx_producer, self.rx_consumer)
        self._validate_ring("TX", self.tx_producer, self.tx_consumer)

    def encode(self) -> bytes:
        self._validate()
        raw = _NET_CONTINUATION.pack(
            NET_CONTINUATION_MAGIC,
            NET_CONTINUATION_VERSION,
            NET_CONTINUATION_BYTES,
            0,
            self.features,
            int.from_bytes(self.mac, "little"),
            self.rx_producer,
            self.rx_consumer,
            self.tx_producer,
            self.tx_consumer,
            self.nic_rx,
            self.nic_tx,
            self.drops,
            0,
            0,
        )
        checksum = binascii.crc32(raw[:88]) & 0xFFFF_FFFF
        return raw[:88] + struct.pack("<II", checksum, 0)

    @classmethod
    def decode(cls, raw: bytes) -> VirtioNetContinuation:
        if len(raw) != NET_CONTINUATION_BYTES:
            raise VirtioNetError(
                f"virtio-net continuation is {len(raw)} bytes, "
                f"expected {NET_CONTINUATION_BYTES}"
            )
        (
            magic,
            version,
            length,
            flags,
            features,
            mac,
            rx_producer,
            rx_consumer,
            tx_producer,
            tx_consumer,
            nic_rx,
            nic_tx,
            drops,
            checksum,
            reserved,
        ) = _NET_CONTINUATION.unpack(raw)
        if magic != NET_CONTINUATION_MAGIC:
            raise VirtioNetError("bad virtio-net continuation magic")
        if version != NET_CONTINUATION_VERSION or length != NET_CONTINUATION_BYTES:
            raise VirtioNetError(
                f"unsupported virtio-net continuation v{version}/{length}"
            )
        if flags != 0 or reserved != 0:
            raise VirtioNetError("virtio-net continuation reserved fields are nonzero")
        expected = binascii.crc32(raw[:88]) & 0xFFFF_FFFF
        if checksum != expected:
            raise VirtioNetError(
                f"virtio-net continuation CRC is 0x{checksum:08x}, "
                f"expected 0x{expected:08x}"
            )
        if mac >> 48:
            raise VirtioNetError("virtio-net continuation MAC has nonzero padding")
        continuation = cls(
            features=features,
            mac=mac.to_bytes(8, "little")[:6],
            rx_producer=rx_producer,
            rx_consumer=rx_consumer,
            tx_producer=tx_producer,
            tx_consumer=tx_consumer,
            nic_rx=nic_rx,
            nic_tx=nic_tx,
            drops=drops,
        )
        continuation._validate()
        return continuation


@dataclass(frozen=True)
class NetProbe:
    base: int
    magic: int
    version: int
    device_id: int
    vendor_id: int

    @property
    def is_net(self) -> bool:
        return self.magic == VIRTIO_MAGIC and self.device_id == DEVICE_ID_NET


@dataclass(frozen=True)
class _Queue:
    index: int
    addr: int
    buffers: int
    size: int

    @property
    def avail(self) -> int:
        return self.addr + 16 * self.size

    @property
    def used(self) -> int:
        return (self.avail + 6 + 2 * self.size + 4095) & ~4095

    @property
    def ring_bytes(self) -> int:
        return self.used + 6 + 8 * self.size - self.addr

    def buffer(self, descriptor: int) -> int:
        return self.buffers + descriptor * BUFFER_SIZE


class VirtioNet:
    """One legacy virtio-mmio NIC, operated through the eight verbs."""

    def __init__(
        self,
        rig: Rig,
        base: int,
        rx_queue: int,
        tx_queue: int,
        rx_buffers: int,
        tx_buffers: int,
        queue_size: int = 8,
    ):
        if queue_size <= 0 or queue_size & (queue_size - 1):
            raise VirtioNetError("queue size must be a positive power of two")
        self.rig = rig
        self.base = base
        self.qsize = queue_size
        self.rx = _Queue(RX_QUEUE, rx_queue, rx_buffers, queue_size)
        self.tx = _Queue(TX_QUEUE, tx_queue, tx_buffers, queue_size)
        self.verbs = 0
        self.mac = b""
        self._rx_used = 0
        self._tx_used = 0

    # -- MMIO --------------------------------------------------------------

    def _r32(self, off: int) -> int:
        self.verbs += 1
        return struct.unpack("<I", self.rig.peek(self.base + off, 4))[0]

    def _w32(self, off: int, value: int) -> None:
        self.verbs += 1
        self.rig.poke(self.base + off, struct.pack("<I", value & 0xFFFF_FFFF))

    # -- discovery ---------------------------------------------------------

    @staticmethod
    def probe(rig: Rig, base: int) -> NetProbe:
        try:
            raw = rig.peek(base, 16)
        except VerbError:
            return NetProbe(base, 0, 0, 0, 0)
        return NetProbe(base, *struct.unpack("<IIII", raw))

    @classmethod
    def find(cls, rig: Rig, dtb_summary: dict) -> list[NetProbe]:
        found = []
        for dev in dtb_summary.get("devices", []):
            if "virtio,mmio" not in (dev.get("compatible") or []):
                continue
            for base, _length in dev.get("reg") or []:
                probe = cls.probe(rig, base)
                if probe.is_net:
                    found.append(probe)
        return found

    # -- bring-up ----------------------------------------------------------

    def bring_up(self) -> bytes:
        probe = self.probe(self.rig, self.base)
        if not probe.is_net:
            raise VirtioNetError(
                f"0x{self.base:x} is not a virtio network device "
                f"(magic 0x{probe.magic:x}, device_id {probe.device_id})"
            )
        if probe.version != 1:
            raise VirtioNetError(
                f"0x{self.base:x} speaks virtio-mmio version {probe.version}; "
                "this baseline implements version 1 only"
            )

        self._w32(STATUS, 0)
        self._w32(STATUS, S_ACKNOWLEDGE)
        self._w32(STATUS, S_ACKNOWLEDGE | S_DRIVER)
        self._w32(DEVICE_FEATURES_SEL, 0)
        offered = self._r32(DEVICE_FEATURES)
        if not offered & F_MAC:
            raise VirtioNetError("the NIC did not offer VIRTIO_NET_F_MAC")
        self._w32(DRIVER_FEATURES_SEL, 0)
        self._w32(DRIVER_FEATURES, F_MAC)
        self._w32(GUEST_PAGE_SIZE, 4096)

        self._install_queue(self.rx)
        self._install_queue(self.tx)
        self._post_receive_buffers()

        self._w32(STATUS, S_ACKNOWLEDGE | S_DRIVER | S_DRIVER_OK)
        status = self._r32(STATUS)
        if status & S_FAILED or not status & S_DRIVER_OK:
            raise VirtioNetError(f"device refused to come up (status 0x{status:x})")

        self.verbs += 1
        self.mac = self.rig.peek(self.base + CONFIG, 6)
        if len(self.mac) != 6:
            raise VirtioNetError("device returned a truncated MAC address")
        self._rx_used = self._used_idx(self.rx)
        self._tx_used = self._used_idx(self.tx)
        return self.mac

    def _install_queue(self, queue: _Queue) -> None:
        self._w32(QUEUE_SEL, queue.index)
        maximum = self._r32(QUEUE_NUM_MAX)
        if maximum == 0:
            raise VirtioNetError(f"queue {queue.index} does not exist")
        if queue.size > maximum:
            raise VirtioNetError(
                f"queue size {queue.size} exceeds queue {queue.index}'s {maximum}"
            )
        if queue.addr & 0xFFF:
            raise VirtioNetError(f"queue {queue.index} is not page aligned")

        self._w32(QUEUE_NUM, queue.size)
        self._w32(QUEUE_ALIGN, 4096)
        self.rig.poke_chunked(queue.addr, bytes(queue.ring_bytes))
        self.verbs += 1
        self._w32(QUEUE_PFN, queue.addr >> 12)

    def _post_receive_buffers(self) -> None:
        for descriptor in range(self.rx.size):
            self.rig.poke(
                self.rx.addr + 16 * descriptor,
                struct.pack(
                    "<QIHH",
                    self.rx.buffer(descriptor),
                    BUFFER_SIZE,
                    D_WRITE,
                    0,
                ),
            )
            self.rig.poke(
                self.rx.avail + 4 + 2 * descriptor,
                struct.pack("<H", descriptor),
            )
            self.verbs += 2
        self.rig.poke(self.rx.avail + 2, struct.pack("<H", self.rx.size))
        self.verbs += 1

    # -- packets -----------------------------------------------------------

    def send(self, frame: bytes, timeout: float = 2.0) -> None:
        if not self.mac:
            raise VirtioNetError("bring_up must run before send")
        if not 14 <= len(frame) <= MAX_FRAME:
            raise VirtioNetError(f"Ethernet frame length {len(frame)} is outside 14..{MAX_FRAME}")

        descriptor = self._tx_used % self.tx.size
        payload = bytes(NET_HEADER) + frame
        address = self.tx.buffer(descriptor)
        self.rig.poke_chunked(address, payload)
        self.rig.poke(
            self.tx.addr + 16 * descriptor,
            struct.pack("<QIHH", address, len(payload), 0, 0),
        )
        self.verbs += 2

        avail = self._avail_idx(self.tx)
        self.rig.poke(
            self.tx.avail + 4 + 2 * (avail % self.tx.size),
            struct.pack("<H", descriptor),
        )
        self.rig.poke(self.tx.avail + 2, struct.pack("<H", (avail + 1) & 0xFFFF))
        self.verbs += 2
        self._w32(QUEUE_NOTIFY, TX_QUEUE)
        self._wait_used(self.tx, self._tx_used, timeout, "transmit")
        self._tx_used = (self._tx_used + 1) & 0xFFFF
        self._ack_interrupt()

    def receive(self, timeout: float = 2.0) -> bytes:
        if not self.mac:
            raise VirtioNetError("bring_up must run before receive")
        self._wait_used(self.rx, self._rx_used, timeout, "receive")
        slot = self._rx_used % self.rx.size
        self.verbs += 1
        descriptor, length = struct.unpack(
            "<II", self.rig.peek(self.rx.used + 4 + 8 * slot, 8)
        )
        self._rx_used = (self._rx_used + 1) & 0xFFFF
        if descriptor >= self.rx.size:
            raise VirtioNetError(f"device returned invalid RX descriptor {descriptor}")
        if length < NET_HEADER or length > BUFFER_SIZE:
            raise VirtioNetError(f"device returned invalid RX length {length}")

        self.verbs += 1
        packet = self.rig.peek_chunked(self.rx.buffer(descriptor), length)
        self._requeue_receive(descriptor)
        self._ack_interrupt()
        return packet[NET_HEADER:]

    def _requeue_receive(self, descriptor: int) -> None:
        avail = self._avail_idx(self.rx)
        self.rig.poke(
            self.rx.avail + 4 + 2 * (avail % self.rx.size),
            struct.pack("<H", descriptor),
        )
        self.rig.poke(self.rx.avail + 2, struct.pack("<H", (avail + 1) & 0xFFFF))
        self.verbs += 2

    # -- ring observations -------------------------------------------------

    def _avail_idx(self, queue: _Queue) -> int:
        self.verbs += 1
        return struct.unpack("<H", self.rig.peek(queue.avail + 2, 2))[0]

    def _used_idx(self, queue: _Queue) -> int:
        self.verbs += 1
        return struct.unpack("<H", self.rig.peek(queue.used + 2, 2))[0]

    def _wait_used(
        self,
        queue: _Queue,
        previous: int,
        timeout: float,
        operation: str,
    ) -> None:
        deadline = time.monotonic() + timeout
        while self._used_idx(queue) == previous:
            if time.monotonic() >= deadline:
                raise VirtioNetError(
                    f"{operation}: device did not complete in {timeout}s"
                )
            time.sleep(0.001)

    def _ack_interrupt(self) -> None:
        pending = self._r32(INTERRUPT_STATUS)
        if pending:
            self._w32(INTERRUPT_ACK, pending)

    def cost(self) -> dict:
        return {
            "verbs": self.verbs,
            "queue_bytes": self.rx.ring_bytes + self.tx.ring_bytes,
            "resident_bytes": 0,
        }
