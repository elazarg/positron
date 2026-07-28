"""A disk driver with no driver — virtio-blk, driven entirely from the mind.

DESIGN.md §7 puts drivers in the "recipes" column: "The mind reads the device tree
from `hello`, picks or writes drivers, installs them as reflexes, wires their rings
to consumers." True, and this module is what that row looks like at its limit —
because a recipe is *also* not mandatory.

Every MMIO register of a virtio-mmio block device is reachable with `peek` and
`poke`. So is the virtqueue, which is just memory the operator owns. So the mind can
bring the device up, negotiate features, build a descriptor chain, kick the queue and
reap the used ring **without installing a single byte on the machine**. Nothing is
resident, nothing is delegated, and the abstraction inventory of a machine that has
just read its disk is still empty.

That is worth having for its own sake — §9.7 says a machine with zero recipes is
valid, and this is what a valid empty machine can still do — and it is worth having
as the baseline the M2 reflex has to beat. See `cost()` below: every register access
is a port round trip, so this is *slow*, and knowing exactly how slow is what makes
installing a reflex a decision rather than a habit.

Also honest about what it does not do: this is the **legacy** (version 1) virtio-mmio
interface, which is what QEMU's `virt` presents by default, and it uses polling
rather than the device's interrupt. Both are deliberate — see the class docstring.

DESIGN.md §7's file-system row says disk is "a big byte array plus a virtio-blk
reflex; layout is the operator's ledger". This module is the byte array. There is no
file system here and there is not going to be one unless some operator decides some
machine needs it.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass

from ..verbs.api import Rig, VerbError

# -- virtio-mmio registers (legacy, version 1) -----------------------------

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
DEVICE_ID_BLOCK = 2

# Status bits.
S_ACKNOWLEDGE = 1
S_DRIVER = 2
S_DRIVER_OK = 4
S_FEATURES_OK = 8
S_FAILED = 128

# Descriptor flags.
F_NEXT = 1
F_WRITE = 2

# Request types.
T_IN = 0  # read from device
T_OUT = 1  # write to device

SECTOR = 512


class VirtioError(Exception):
    """The device refused, or did not answer."""


@dataclass(frozen=True)
class Probe:
    """What a slot turned out to be. `device_id == 0` means the slot is empty."""

    base: int
    magic: int
    version: int
    device_id: int
    vendor_id: int

    @property
    def is_block(self) -> bool:
        return self.magic == VIRTIO_MAGIC and self.device_id == DEVICE_ID_BLOCK


class VirtioBlk:
    """One virtio-blk device, driven through the verb set.

    Two deliberate limitations, both stated rather than worked around:

    **Legacy interface only.** QEMU's `virt` presents virtio-mmio version 1, which
    puts the whole virtqueue in one page-aligned region addressed by `QueuePFN`
    rather than by three separate 64-bit registers. Version 2 is a different
    register dance and this does not implement it; a modern device would report
    `version == 2` and `bring_up` refuses rather than writing to registers that mean
    something else.

    **Polling, not interrupts.** Reaping the used ring by polling costs a `peek` per
    attempt, which is slow but needs nothing installed. Binding the device's PLIC
    source to a reflex is what `recipes/rtc-tick` shows how to do, and it is the
    obvious next step — but it is a step the operator takes when it decides the cost
    is worth paying, which is the whole point.
    """

    def __init__(self, rig: Rig, base: int, queue_addr: int, buffer_addr: int,
                 queue_size: int = 8):
        self.rig = rig
        self.base = base
        self.queue = queue_addr
        self.buffers = buffer_addr
        self.qsize = queue_size
        #: Every verb this driver has issued. The point of counting is `cost()`.
        self.verbs = 0
        self._avail = queue_addr + 16 * queue_size
        # Legacy layout: desc | avail | pad to QueueAlign | used.
        self._used = (self._avail + 6 + 2 * queue_size + 4095) & ~4095
        self._ring_bytes = self._used + 6 + 8 * queue_size - queue_addr

    # -- MMIO ---------------------------------------------------------------

    def _r32(self, off: int) -> int:
        self.verbs += 1
        return struct.unpack("<I", self.rig.peek(self.base + off, 4))[0]

    def _w32(self, off: int, value: int) -> None:
        self.verbs += 1
        self.rig.poke(self.base + off, struct.pack("<I", value & 0xFFFF_FFFF))

    # -- discovery ----------------------------------------------------------

    @staticmethod
    def probe(rig: Rig, base: int) -> Probe:
        """What is in this slot? Four register reads and no assumptions."""
        try:
            raw = rig.peek(base, 16)
        except VerbError:
            return Probe(base, 0, 0, 0, 0)
        magic, version, device_id, vendor = struct.unpack("<IIII", raw)
        return Probe(base, magic, version, device_id, vendor)

    @classmethod
    def find(cls, rig: Rig, dtb_summary: dict) -> list[Probe]:
        """Every populated virtio-mmio slot the device tree declares.

        The device tree says where the *slots* are; only the machine says which are
        populated, because QEMU leaves the rest reading `device_id == 0`. So the mind
        reads the tree and then asks the hardware, which is the same division of
        labour as everywhere else here.
        """
        found = []
        for dev in dtb_summary.get("devices", []):
            if "virtio,mmio" not in (dev.get("compatible") or []):
                continue
            for base, _len in dev.get("reg") or []:
                p = cls.probe(rig, base)
                if p.magic == VIRTIO_MAGIC and p.device_id:
                    found.append(p)
        return found

    # -- bring-up -----------------------------------------------------------

    def bring_up(self, features: int = 0) -> int:
        """Reset, negotiate, install the queue, and go live. Returns the capacity.

        `features = 0` accepts nothing, which a legacy device permits and which keeps
        the request format at its simplest. Every feature this driver does not
        understand is one it must not claim.
        """
        p = self.probe(self.rig, self.base)
        if not p.is_block:
            raise VirtioError(
                f"0x{self.base:x} is not a virtio block device "
                f"(magic 0x{p.magic:x}, device_id {p.device_id})")
        if p.version != 1:
            raise VirtioError(
                f"0x{self.base:x} speaks virtio-mmio version {p.version}; this driver "
                "implements the legacy (version 1) register layout only")

        self._w32(STATUS, 0)  # reset
        self._w32(STATUS, S_ACKNOWLEDGE)
        self._w32(STATUS, S_ACKNOWLEDGE | S_DRIVER)
        self._w32(DRIVER_FEATURES_SEL, 0)
        self._w32(DRIVER_FEATURES, features)

        max_q = self._r32(QUEUE_NUM_MAX)
        if max_q == 0:
            raise VirtioError("queue 0 does not exist")
        if self.qsize > max_q:
            raise VirtioError(f"queue size {self.qsize} exceeds the device's {max_q}")

        self._w32(GUEST_PAGE_SIZE, 4096)
        self._w32(QUEUE_SEL, 0)
        self._w32(QUEUE_NUM, self.qsize)
        self._w32(QUEUE_ALIGN, 4096)
        # The ring is memory the operator owns and chose. Zero it first: the device
        # reads `avail.idx` immediately and a stale value is a request nobody made.
        self.rig.poke_chunked(self.queue, bytes(self._ring_bytes))
        self.verbs += 1
        self._w32(QUEUE_PFN, self.queue >> 12)
        self._w32(STATUS, S_ACKNOWLEDGE | S_DRIVER | S_DRIVER_OK)

        status = self._r32(STATUS)
        if status & S_FAILED or not status & S_DRIVER_OK:
            raise VirtioError(f"device refused to come up (status 0x{status:x})")
        return self.capacity()

    def capacity(self) -> int:
        """Sectors, from the device's own config space."""
        self.verbs += 1
        return struct.unpack("<Q", self.rig.peek(self.base + CONFIG, 8))[0]

    # -- the byte array -----------------------------------------------------

    def read(self, sector: int, count: int = 1) -> bytes:
        out = bytearray()
        for i in range(count):
            out += self._request(sector + i, write=False)
        return bytes(out)

    def write(self, sector: int, data: bytes) -> None:
        if len(data) % SECTOR:
            raise VirtioError(f"{len(data)} bytes is not a whole number of sectors")
        for i in range(len(data) // SECTOR):
            self._request(sector + i, write=True,
                          data=data[i * SECTOR:(i + 1) * SECTOR])

    def _request(self, sector: int, write: bool, data: bytes = b"",
                 timeout: float = 2.0) -> bytes:
        """One three-descriptor chain: header, payload, status byte.

        The shape is virtio's, not this driver's: the device wants a readable
        header, a payload buffer whose direction depends on the operation, and a
        one-byte status it writes back.
        """
        hdr, buf, st = self.buffers, self.buffers + 64, self.buffers + 2048

        self.rig.poke(hdr, struct.pack("<IIQ", T_OUT if write else T_IN, 0, sector))
        self.verbs += 1
        if write:
            self.rig.poke_chunked(buf, data.ljust(SECTOR, b"\0"))
            self.verbs += 1
        # 0xff is not a status the device defines, so a byte still reading 0xff is
        # proof it never answered rather than proof it said "ok".
        self.rig.poke(st, b"\xff")
        self.verbs += 1

        self.rig.poke(self.queue + 0, struct.pack("<QIHH", hdr, 16, F_NEXT, 1))
        self.rig.poke(self.queue + 16, struct.pack(
            "<QIHH", buf, SECTOR, F_NEXT | (0 if write else F_WRITE), 2))
        self.rig.poke(self.queue + 32, struct.pack("<QIHH", st, 1, F_WRITE, 0))
        self.verbs += 3

        idx = self._avail_idx()
        self.rig.poke(self._avail + 4 + 2 * (idx % self.qsize), struct.pack("<H", 0))
        self.rig.poke(self._avail + 2, struct.pack("<H", (idx + 1) & 0xFFFF))
        self.verbs += 2

        before = self._used_idx()
        self._w32(QUEUE_NOTIFY, 0)

        deadline = time.monotonic() + timeout
        while self._used_idx() == before:
            if time.monotonic() > deadline:
                raise VirtioError(
                    f"sector {sector}: the device did not complete in {timeout}s")
            time.sleep(0.001)

        self._w32(INTERRUPT_ACK, self._r32(INTERRUPT_STATUS))
        self.verbs += 1
        code = self.rig.peek(st, 1)[0]
        if code != 0:
            raise VirtioError(
                f"sector {sector}: device returned status {code} "
                f"({'unsupported' if code == 2 else 'I/O error' if code == 1 else 'no answer'})")
        if write:
            return b""
        self.verbs += 1
        return self.rig.peek_chunked(buf, SECTOR)

    def _avail_idx(self) -> int:
        self.verbs += 1
        return struct.unpack("<H", self.rig.peek(self._avail + 2, 2))[0]

    def _used_idx(self) -> int:
        self.verbs += 1
        return struct.unpack("<H", self.rig.peek(self._used + 2, 2))[0]

    # -- what it costs ------------------------------------------------------

    def cost(self) -> dict:
        """Verbs issued, which is the number that motivates installing a reflex.

        Every MMIO access here is a framed round trip over a 16550. A reflex on the
        machine does the same work at memory speed and reports once. Neither is
        better in the abstract — that is the point of DESIGN.md §5.1's two
        timescales — but an operator choosing between them should be choosing with
        this number in hand rather than out of habit.
        """
        return {"verbs": self.verbs, "queue_bytes": self._ring_bytes}
