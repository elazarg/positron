"""RV64-backed drive. Only the mailbox crosses the host / guest data path."""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import struct
import tempfile
import time

from harness.elf import ElfImage
from harness.worlds.optimization import Bandit
from harness.physical_media import RAM_BASE, SharedRam
from harness.protocol.schema import Priv, vec_exc
from harness.verbs.api import RouteTarget
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.rig.machine import MachineConfig
from harness.transcript.writer import Transcript
from harness.verbs.transcribe import TranscribingRig

ROOT = Path(__file__).resolve().parents[3]
IMAGE = ROOT / "build/workloads/dos-drive.elf"
GATE = ROOT / "build/gate/gate.elf"
MAIL, CACHE = 0x80600000, 0x81000000
BLOCK = 16384
READ, FILL, WRITE, PROTECT, STATS, READ_FOLDED = range(1, 7)
INSTALL, READ_RECORD, FILL_RECORD, READ_INDEX = range(7, 11)
SECTOR = 512


class DriveRig(TranscribingRig):
    """For long game sessions retain watchdog mask changes and every other event."""
    last_mask = None

    def _observe_event(self, event):
        if event.name == "tick":
            mask = event.fields["running_mask"]
            if mask == self.last_mask:
                return
            self.last_mask = mask
        super()._observe_event(event)


class Drive:
    """One serialized requester. A miss is refilled from the backing file."""

    def __init__(self, ram, rig, directory=None):
        self.directory = directory
        self.ram, self.rig, self.log = ram, rig, rig.transcript
        self.ticket = self.committed = self.opens = 0
        self.failed = False
        self.counters = {}
        self.learner = self.kernel = self.synthesis = None

    def optimize(self):
        self.learner = Bandit("drive", self.report, self.directory)

    def synthesize(self):
        from .synthesis import Optimizer
        self.synthesis = Optimizer(self)

    def report(self, state):
        self.log.note("Live optimization", source="controller", state=state)

    def request(self, op, node=0, revision=0, block=0, start=0, count=0, payload=b"", *,
                spin=0, shift=0, ready=False, arg=0):
        if self.failed or len(payload) > BLOCK:
            raise OSError(errno.EIO, "DOS drive unavailable")
        m = MAIL - RAM_BASE
        mem = self.ram.map
        self.ticket += 1
        valid = len(payload)
        if op in (READ, READ_FOLDED, READ_INDEX):
            valid = shift | (int(ready) << 32)
        elif op in (READ_RECORD, FILL_RECORD):
            valid |= (arg << 16) | (int(ready) << 32)
        struct.pack_into("<7Q", mem, m + 16, op, node, revision, block, start, count, valid)
        if payload:
            mem[m+128:m+128+len(payload)] = payload
        self.ram.write_u64(MAIL, self.ticket)
        deadline = time.monotonic() + 2
        yield_at = time.monotonic_ns() + spin * 1000 if spin else 0
        while self.ram.u64(MAIL + 8) != self.ticket:
            if time.monotonic() > deadline:
                self.failed = True
                raise OSError(errno.EIO, "RV64 drive did not acknowledge the request")
            if not yield_at or time.monotonic_ns() >= yield_at:
                time.sleep(0)
        if op in (READ, READ_FOLDED, READ_INDEX):
            self.polls, = struct.unpack_from("<Q", mem, m + 64)
        elif op in (READ_RECORD, FILL_RECORD):
            self.polls, self.action = struct.unpack_from("<II", mem, m + 64)
        status, *values = struct.unpack_from("<7Q", mem, m + 72)
        self.counters = dict(zip(("hits", "misses", "read", "granted", "denied", "protected"), values))
        if status == 2:
            raise OSError(errno.EROFS, "DOS drive is write protected")
        if status == 1 and op in (READ, READ_FOLDED, READ_INDEX, READ_RECORD):
            return None
        if status:
            raise OSError(errno.EIO, "Invalid drive operation")
        if op == INSTALL:
            self.kernel = object()
            split, length = struct.unpack_from("<HH", mem, m + 128)
            if not 0 < split < length <= 256:
                raise ValueError("Invalid native record kernel")
            return mem[m+132:m+132+split*4], mem[m+132+split*4:m+132+length*4]
        return mem[m+128:m+128+count] if op in (READ, READ_FOLDED, READ_INDEX, FILL, READ_RECORD, FILL_RECORD) else b""

    def record(self, node, fd, offset, arg, *, spin=0, ready=False):
        """Read one sector and run the installed decision on the same resident bytes."""
        block, start = divmod(offset, BLOCK)
        if (offset < 0 or start % 2 or start + SECTOR > BLOCK or not 0 <= arg <= 65535
                or offset + SECTOR > os.fstat(fd).st_size):
            raise ValueError("Expected a complete aligned record and a 16-bit argument")
        args = node, self.opens, block, start, SECTOR
        data = self.request(READ_RECORD, *args, arg=arg, spin=spin, ready=ready)
        if data is None:
            page = os.pread(fd, BLOCK, block * BLOCK)
            if len(page) < start + SECTOR:
                raise OSError(errno.EIO, "Backing file changed during a read")
            data = self.request(FILL_RECORD, *args, payload=page, arg=arg, spin=spin)
        return data, self.action

    def read(self, node, fd, offset, size, *, binding=None, spin=0, ready=False, shift=0):
        stat = os.fstat(fd)
        limit = min(offset + size, stat.st_size)
        result = bytearray()
        while offset < limit:
            block, start = divmod(offset, BLOCK)
            n = min(limit - offset, BLOCK - start)
            # The PC holds the disk exclusively. A fresh open after LOAD changes
            # the generation. Within one generation WRITE invalidates just its slot.
            args = node, self.opens, block, start, n
            if self.synthesis:
                wall = time.monotonic_ns()
                binding = self.synthesis.binding
            elif self.learner:
                wall, cpu = time.monotonic_ns(), time.thread_time_ns()
                spin, shift = self.learner.settings
                ready = self.learner.active.startswith("ready")
            op = READ_FOLDED if shift else READ
            if binding is not None and binding is self.kernel:
                op = READ_INDEX
            data = self.request(op, *args, spin=spin, shift=shift, ready=ready)
            hit = data is not None
            if data is None:
                page = os.pread(fd, BLOCK, block * BLOCK)
                if len(page) < start + n:
                    raise OSError(errno.EIO, "Backing file changed during a read")
                data = self.request(FILL, *args, payload=page, spin=spin)
            result.extend(data)
            if self.synthesis:
                self.synthesis.observe(args[:3], time.monotonic_ns()-wall, 0, hit)
            elif self.learner:
                self.learner.record(args[:3], wall, cpu, hit, self.polls)
            offset += n
        return result

    def write(self, node, fd, offset, data):
        total = 0
        while total < len(data):
            block, start = divmod(offset + total, BLOCK)
            n = min(len(data) - total, BLOCK - start)
            self.request(WRITE, node, 0, block, start, n)
            written = os.pwrite(fd, data[total:total+n], offset + total)
            self.committed += written
            total += written
            if written != n:
                break
        return total

    def sample(self, message=None):
        self.rig.poll_events()
        # The sole requester already received all six counters on its
        # latest completion. Reading them again can wake an idle hart.
        if not self.learner or not self.counters:
            self.request(STATS)
        state = dict(**self.counters, written=self.committed, opens=self.opens)
        if message:
            self.log.note(message, source="controller", state=state)
        self.log.note("DOS drive sample", **state)
        return state


def install_workshop(ram, rig):
    from harness.worlds.unix.machine import RELAY, mailbox
    from harness.worlds.unix.workshop import HART, Workshop

    # The user relay consists of one position-independent segment. Leave
    # the drive and its stack at 0x80400000, and move both relay entries.
    image = ElfImage.from_file(str(RELAY))
    base = 0x80420000
    delta = base - image.load_addr
    if len(image.segments) != 1 or image.end_addr - image.load_addr > 65536:
        raise ValueError("Unexpected supervisor relay layout")
    for addr, data in image.load_plan():
        rig.poke_chunked(addr + delta, data)
    target = RouteTarget.direct(image.symbols["_relay_trap"] + delta, Priv.S)
    for cause in (2, 3, 4, 6, 8, 12, 13, 15):
        rig.route(vec_exc(cause), target)

    def start(hart):
        ram.write_u64(mailbox(hart), 0)
        rig.run(hart, image.entry + delta, {"a0": mailbox(hart)}, Priv.S)

    def interrupt(hart):
        rig.park(hart)
        start(hart)

    start(HART)
    rig.transcript.note("Decision relay installed", world={"harts": {"Decision relay": HART}})
    return Workshop(ram, interrupt, {})


@contextmanager
def machine(directory, protected=False, evolve=False, optimize=False):
    image = ElfImage.from_file(str(IMAGE))
    # The drive's cell includes its stack. The optional supervisor is
    # relocated into a separate cell at 0x80420000 by install_workshop.
    if not 0x80400000 <= image.load_addr < image.end_addr <= 0x80410000:
        raise ValueError("Drive image is outside the assigned 64 KiB cell")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ram"
        args = SharedRam.qemu_args(path, MachineConfig.memory_mb)
        raw = GatePortRig(GatePortConfig(kernel=str(GATE), workdir=str(directory),
                                        machine=MachineConfig(extra_args=args)))
        meta = {"backend": raw.name, "world": "dos", "capabilities": sorted(raw.capabilities)}
        with Transcript(str(directory / "transcript.jsonl"), meta=meta) as log:
            rig = DriveRig(raw, log)
            try:
                hello = rig.hello()
                for addr, data in image.load_plan():
                    rig.poke_chunked(addr, data)
                if hello.dtb_addr:
                    head = rig.peek(hello.dtb_addr, 8)
                    size = int.from_bytes(head[4:], "big")
                    if head[:4] == bytes.fromhex("d00dfeed") and 8 < size <= 65536:
                        rig.peek_chunked(hello.dtb_addr, size)
                for reg, value in (("pmpcell", 0x80400000 | 16), ("pmpshared", MAIL | 15),
                                   ("pmpio", CACHE | 23)):
                    if rig.sysreg(reg, "w", value, hart=1) != value:
                        raise RuntimeError("Drive grant failed")
                rig.tick(20000)
                ram = SharedRam(path)
                try:
                    workshop = install_workshop(ram, rig) if evolve else None
                    rig.run(1, image.entry, {"a0": MAIL, "sp": 0x80410000}, Priv.S)
                    with raw.keepalive_while_idle():
                        disk = Drive(ram, rig, directory)
                        if optimize:
                            disk.optimize()
                        disk.workshop = workshop
                        disk.request(PROTECT, start=int(protected))
                        log.note("DOS drive installed", world={"harts": {"DOS drive": 1}})
                        yield disk
                    rig.park(1)
                    if workshop:
                        from harness.worlds.unix.workshop import HART
                        rig.park(HART)
                finally:
                    ram.close()
            finally:
                rig.close()
