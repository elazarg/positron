"""Run new provider code on a separate user hart. Publish effects only on return."""
from __future__ import annotations

import base64
import hashlib
import struct
import time
from dataclasses import dataclass

from harness.elf import EHDR, ET_EXEC, PF_X, PHDR, ElfError, ElfImage
from . import abi
from .machine import MASK, SLOTS, Memory, enter, returned

WINDOW = 2 << 20
REQUEST = 1 << 20
OUTPUT = REQUEST + 4096
LIMIT = 4096
BUDGET = .1
HART = 3
MAX_IMAGE = 64 << 10


class Failure(ValueError):
    """A failed invocation has no client effects."""


def number(value):
    n = int(value)
    if not 0 <= n < MASK:
        raise ValueError("expected a nonnegative RV64 number below 2^64 - 1")
    return n


@dataclass(frozen=True)
class Program:
    digest: str
    image: ElfImage
    calls: tuple[int, ...]
    placement: bool

    @classmethod
    def decode(cls, keys, encoded):
        names = keys.split(",")
        placement = "place" in names
        calls = tuple(sorted({number(k) for k in names if k != "place"}))
        if len(names) > 32 or len(names) != len(calls) + placement:
            raise ValueError("expected up to 32 distinct syscall numbers or place")
        raw = base64.b64decode(encoded, validate=True)
        if not EHDR.size <= len(raw) <= MAX_IMAGE:
            raise ValueError("expected a provider ELF of at most 64 KiB")
        header = list(EHDR.unpack_from(raw))
        offset, count = header[5], header[10]
        if (header[1] != ET_EXEC or count > 16 or header[9] != PHDR.size
                or offset < EHDR.size or offset + count * PHDR.size > len(raw)):
            raise ValueError("expected a static executable with at most 16 program headers")
        if any(PHDR.unpack_from(raw, offset + i * PHDR.size)[0] in (2, 3) for i in range(count)):
            raise ValueError("dynamic loading is unavailable")
        # Never traverse controller-supplied section/symbol tables.
        header[6] = header[12] = header[13] = 0
        try:
            image = ElfImage.parse(EHDR.pack(*header) + raw[EHDR.size:])
        except ElfError as exc:
            raise ValueError(str(exc)) from exc
        if (image.relocated or image.load_addr < 4096 or image.end_addr > REQUEST
                or image.entry % 2 or not any(
                    s.flags & PF_X and s.vaddr <= image.entry < s.vaddr + s.filesz
                    for s in image.segments)):
            raise ValueError("provider must load below 1 MiB with an executable entry")
        scope = ",".join([*(str(n) for n in calls), *(["place"] if placement else [])])
        digest = hashlib.sha256(b"rv64/1\0" + scope.encode() + b"\0" + raw).hexdigest()
        return cls(digest, image, calls, placement)


@dataclass(frozen=True)
class Reply:
    value: int
    index: int = 0
    data: bytes = b""

    def __post_init__(self):
        if not -(1 << 63) <= self.value <= MASK:
            raise ValueError("result does not fit RV64")
        if not 0 <= self.index < 6 or len(self.data) > LIMIT:
            raise ValueError("expected argument 0–5 and at most 4096 bytes")

    def apply(self, task):
        if self.data:
            task.mem.write(task.frame[13 + self.index], self.data)
        return self.value


@dataclass(frozen=True)
class Guard:
    """Owner-selected invariants on a proposed reply, independent of its author."""
    result: int
    index: int
    size: int
    spans: tuple

    @classmethod
    def parse(cls, spec):
        if (not isinstance(spec, dict) or set(spec) != {"result", "index", "size", "bytes"}
                or not isinstance(spec["bytes"], dict)
                or not all(type(spec[k]) is int for k in ("result", "index", "size"))
                or not 0 <= spec["size"] <= LIMIT):
            raise ValueError("expected result, index, size and a map of required bytes")
        Reply(spec["result"], spec["index"])
        spans = []
        for key, value in spec["bytes"].items():
            if not isinstance(value, str):
                raise ValueError("expected hexadecimal bytes")
            start, data = number(key), bytes.fromhex(value)
            if start + len(data) > spec["size"]:
                raise ValueError("required bytes exceed reply size")
            spans.append((start, data))
        return cls(spec["result"], spec["index"], spec["size"], tuple(spans))

    def check(self, reply):
        if (reply.value & MASK != self.result & MASK or reply.index != self.index
                or len(reply.data) != self.size
                or any(not reply.data.startswith(data, start) for start, data in self.spans)):
            raise Failure("reply violates owner guard")


def registers(task):
    return [task.frame[20], task.pid, task.parent, task.last_hart - 1, *task.frame[13:19]]


class Workshop:
    """One synchronous computation at a time, on a hart outside task placement."""

    def __init__(self, ram, interrupt, guards):
        self.memory = Memory(ram, SLOTS, size=WINDOW)
        self.interrupt = interrupt
        self._resident = None
        self.guards = {number(key): Guard.parse(spec) for key, spec in guards.items()}

    def check(self, nr, reply):
        if nr in self.guards:
            self.guards[nr].check(reply)

    def bind_rules(self, interface, rules):
        """Only the straight-line, load-only rules compiler can earn residency."""
        from ..decisions import build

        if type(rules) is not list:
            raise ValueError("Only declarative rules can be resident")
        program = build(interface, rules)

        def invoke(words, spin_ns):
            entry = self._resident
            self._resident = None
            if entry is None or entry[0] is not program:
                entry = program, self.memory.load(program.image, ["provider"], [])
            # Trap registers and request data never become the next invocation's inputs.
            reply = self._execute(entry[1].copy(), words, None, spin_ns)
            self._resident = entry
            return reply

        return invoke

    def run(self, program, words, task=None):
        # A raw provider can modify any byte of its private window.
        self._resident = None
        frame = self.memory.load(program.image, ["provider"], [])
        return self._execute(frame, words, task, 0)

    def _execute(self, frame, words, task, spin_ns):
        mem = self.memory
        mem.write(REQUEST, struct.pack(f"<{len(words)}Q", *words))
        frame[13:15] = [REQUEST, OUTPUT]
        deadline = time.monotonic() + BUDGET
        copied = False
        while True:
            enter(mem, HART, frame)
            yield_at = time.monotonic_ns() + spin_ns if spin_ns else 0
            while (frame := returned(mem.ram, HART)) is None:
                if time.monotonic() >= deadline:
                    self.interrupt(HART)
                    raise Failure("timeout")
                if not yield_at or time.monotonic_ns() >= yield_at:
                    time.sleep(.00005)
            if time.monotonic() >= deadline:
                raise Failure("timeout")
            if frame[1] != 8:
                raise Failure(f"trap {frame[1]}")
            value, length, action = frame[13:16]
            if action == 6:
                return None
            if words[0] == MASK:
                if action != 0:
                    raise Failure("bad placement response")
                return value, length
            if action == 7:
                if copied or value >= 6 or not 0 < length <= LIMIT:
                    raise Failure("bad input request")
                copied = True
                frame[0] += 4
                frame[13] = (-abi.EFAULT) & MASK
                if task is not None:
                    try:
                        mem.write(OUTPUT, task.mem.read(words[4 + value], length))
                        frame[13] = OUTPUT
                    except OSError:
                        pass
                continue
            if length > LIMIT or action >= 6:
                raise Failure("bad reply extent or destination")
            return Reply(value, action, mem.read(OUTPUT, length))
