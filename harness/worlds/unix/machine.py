"""RV64 userspace on the POSITRON gate. QEMU shared RAM carries trap frames."""
from __future__ import annotations

import errno
import hashlib
import os
import struct
import tempfile
from contextlib import contextmanager
from pathlib import Path

from harness.elf import ElfImage, PF_X, PF_W
from harness.physical_media import RAM_BASE, SharedRam
from harness.protocol.schema import Priv, vec_exc
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.rig.machine import MachineConfig
from harness.transcript.writer import Transcript
from harness.verbs.api import RouteTarget
from harness.verbs.transcribe import TranscribingRig

ROOT = Path(__file__).resolve().parents[3]
RELAY = ROOT / "build/workloads/user-relay.elf"
GATE = ROOT / "build/gate/gate.elf"
BANK = 16 << 20
SLOTS = 24
MASK = (1 << 64) - 1
FRAME = struct.Struct("<68Q")  # pc, cause, satp, x[32], f[32], fcsr
EMPTY = bytes(BANK)


def mailbox(hart):
    return 0x80500000 + hart * 4096


PAGE = 4096
LEAF_BASE = 0x80900000  # 8 leaf tables per 16 MiB slot, below the user banks.


def code_pages(image):
    """Require whole-page separation of writable data and executable text."""
    code, writable = set(), set()
    for segment in image.segments:
        pages = range(segment.vaddr // PAGE, (segment.vaddr + segment.memsz + PAGE-1) // PAGE)
        if segment.flags & PF_X:
            code.update(pages)
        if segment.flags & PF_W:
            writable.update(pages)
    if (not code or min(code) < 1 or max(code) >= BANK // PAGE or code & writable
            or image.entry // PAGE not in code):
        raise ValueError("Unsupported executable layout for pinned image")
    return frozenset(code)


def text_digest(data, pages):
    digest = hashlib.sha256()
    for page in sorted(pages):
        digest.update(data[page*PAGE:(page+1)*PAGE])
    return digest.hexdigest()


def expected_text(image, pages):
    # Include zero fill and the padding at both ends of every executable page.
    data = bytearray((max(pages) + 1) * PAGE)
    for segment in image.segments:
        start = segment.vaddr
        if start < len(data):
            data[start:start+len(segment.data)] = segment.data
    return text_digest(memoryview(data), pages)


class Memory:
    """One private 16 MiB user window, identically addressed after migration."""

    def __init__(self, ram, slot, *, size=BANK, code=None):
        if not 0 < size <= BANK or size % (2 << 20):
            raise ValueError("invalid user window size")
        self.size = size
        self.code = code
        self.loaded = False
        self.ram = ram
        self.slot = slot
        self.offset = 0x4000000 + slot * BANK
        root = 0x80800000 + slot * 8192
        self.satp = (8 << 60) | (root >> 12)
        # Identity map RAM for S, then map the user window starting at VA 0.
        ram.write_u64(root + 16, (RAM_BASE >> 2) | 0xcf)
        ram.write_u64(root, ((root + 4096) >> 2) | 1)
        for i in range(size >> 21):
            phys = RAM_BASE + self.offset + (i << 21)
            entry = root + 4096 + 8 * i
            if code is None:
                ram.write_u64(entry, (phys >> 2) | 0xdf)
            else:
                # Sv39 user pages. Executable pages are RX. All remaining
                # data, stack and heap pages are RW with execute disabled.
                leaf = LEAF_BASE + slot * 8 * PAGE + i * PAGE
                entries = [((phys+j*PAGE) >> 2) | (0xdb if 512*i+j in code else 0xd7)
                           for j in range(512)]
                if i == 0:
                    entries[0] = 0
                struct.pack_into("<512Q", ram.map, leaf-RAM_BASE, *entries)
                ram.write_u64(entry, (leaf >> 2) | 1)

    def text_digest(self):
        with memoryview(self.ram.map) as ram:
            return text_digest(ram[self.offset:self.offset+self.size], self.code)

    def check(self, addr, length):
        if addr < 4096 or length < 0 or addr + length > self.size:
            raise OSError(errno.EFAULT, "bad user address")
        return self.offset + addr

    def read(self, addr, length):
        start = self.check(addr, length)
        return self.ram.map[start:start + length]

    def guard(self, addr, length):
        """Accept exactly the destinations that write() accepts, without writing."""
        start = self.check(addr, length)
        if self.code is not None and length:
            pages = range(addr // PAGE, (addr+length-1) // PAGE + 1)
            if any(page in self.code for page in pages):
                raise OSError(errno.EFAULT, "Read-only user text")
        return start

    def write(self, addr, data):
        start = self.guard(addr, len(data))
        self.ram.map[start:start + len(data)] = data

    def string(self, addr):
        start = self.check(addr, 1)
        end = self.ram.map.find(b"\0", start, min(start + 4096, self.offset + self.size))
        if end < 0:
            raise OSError(errno.ENAMETOOLONG, "unterminated string")
        return os.fsdecode(self.ram.map[start:end])

    def strings(self, addr):
        values = []
        while addr:
            pointer, = struct.unpack("<Q", self.read(addr, 8))
            if not pointer:
                break
            if len(values) >= 1024:
                raise OSError(errno.E2BIG, "argument vector")
            values.append(self.string(pointer))
            addr += 8
        return values

    def copy_from(self, source):
        if self.size != source.size or self.code != source.code:
            raise ValueError("incompatible user windows")
        self.ram.map.move(self.offset, source.offset, self.size)
        self.loaded = True

    def load(self, image, argv, env):
        """Build an ELF initial stack including the auxiliary vector used by libc."""
        if sum(len(os.fsencode(arg)) + 9 for arg in argv + env) > 256 * 1024:
            raise OSError(errno.E2BIG, "argument list")
        self.ram.map[self.offset:self.offset + self.size] = memoryview(EMPTY)[:self.size]
        self.loaded = True
        for segment in image.segments:
            # Only the trusted loader populates text, before dispatch.
            start = self.check(segment.vaddr, len(segment.data))
            self.ram.map[start:start+len(segment.data)] = segment.data
        top = self.size - 16

        def push(data):
            nonlocal top
            top -= len(data)
            self.write(top, data)
            return top

        argvp = [push(os.fsencode(arg) + b"\0") for arg in argv]
        envp = [push(os.fsencode(arg) + b"\0") for arg in env]
        first = image.segments[0]
        phoff = phentsize = phnum = 0
        if first.data.startswith(b"\x7fELF") and len(first.data) >= 64:
            phoff, = struct.unpack_from("<Q", first.data, 32)
            phentsize, phnum = struct.unpack_from("<HH", first.data, 54)
        words = [len(argv), *argvp, 0, *envp, 0,
                 3, first.vaddr + phoff, 4, phentsize, 5, phnum, 6, 4096,
                 9, image.entry, 11, 1000, 12, 1000, 13, 1000, 14, 1000,
                 17, 100, 25, push(os.urandom(16)), 31, argvp[0], 0, 0]
        sp = (top - 8 * len(words)) & ~15
        self.write(sp, struct.pack(f"<{len(words)}Q", *words))
        frame = [image.entry, 0, self.satp] + [0] * 65
        frame[3 + 2] = sp
        return frame


def enter(memory, hart, frame):
    ram = memory.ram
    addr = mailbox(hart)
    FRAME.pack_into(ram.map, addr - RAM_BASE + 8, *frame)
    start = RAM_BASE + memory.offset
    struct.pack_into("<QQ", ram.map, addr - RAM_BASE + 8 + FRAME.size,
                     start, start + memory.size if memory.loaded else start)
    memory.loaded = False
    ram.write_u64(addr, 1)


def returned(ram, hart):
    addr = mailbox(hart) - RAM_BASE
    if struct.unpack_from("<Q", ram.map, addr)[0] != 2:
        return None
    return list(FRAME.unpack_from(ram.map, addr + 8))


@contextmanager
def machine(directory, harts, *, durable=False):
    image = ElfImage.from_file(str(RELAY))
    # RAM includes transient session contents. It never becomes a run artifact.
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        path = Path(scratch) / "ram"
        args = SharedRam.qemu_args(path, MachineConfig.memory_mb)
        raw = GatePortRig(GatePortConfig(kernel=str(GATE), workdir=str(directory),
                                        machine=MachineConfig(extra_args=args, exit_with_parent=durable)))
        with Transcript(str(directory / "transcript.jsonl"),
                        meta={"backend": raw.name, "world": "unix"}) as log:
            rig = TranscribingRig(raw, log)
            try:
                rig.hello()
                for addr, data in image.load_plan():
                    rig.poke_chunked(addr, data)
                for cause in (2, 3, 4, 6, 8, 12, 13, 15):
                    rig.route(vec_exc(cause), RouteTarget.direct(image.symbols["_relay_trap"], Priv.S))
                ram = SharedRam(path)
                try:
                    if durable:
                        # Both processes already hold the mapping. A subsequent
                        # supervisor crash must not leave a guest RAM dump.
                        path.unlink()

                    def start(hart):
                        ram.write_u64(mailbox(hart), 0)
                        rig.run(hart, image.entry, {"a0": mailbox(hart)}, Priv.S)

                    def interrupt(hart):
                        rig.park(hart)
                        start(hart)

                    for hart in harts:
                        start(hart)
                    with raw.keepalive_while_idle():
                        yield ram, log, interrupt
                finally:
                    ram.close()
                for hart in harts:
                    rig.park(hart)
            finally:
                rig.close()
