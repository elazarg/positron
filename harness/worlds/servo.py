"""Operate a running adaptive servo world through the POSITRON port."""
from __future__ import annotations

import argparse
import hashlib
from decimal import Decimal, InvalidOperation
from pathlib import Path
import shlex
import struct
import time

from bench.control_loop import GATE, ROOT, read, words
from harness.dtb import Dtb
from harness.elf import ElfError, ElfImage, read_image
from harness.protocol.schema import Priv, vec_exc
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.transcript.writer import Transcript
from harness.verbs.api import RouteTarget
from harness.verbs.transcribe import TranscribingRig

IMAGE = ROOT / "build/workloads/adaptive-servo.elf"
CLOCK = 0x80400000
CONFIG = CLOCK + 0x2000
TRACE = CLOCK + 0x8000
MAIL = (CLOCK + 0x20000, CLOCK + 0x21000)
WORKERS = (0x80500000, 0x80510000)
CODE_OFFSET = 0x8000
TICKET = CONFIG + 9 * 8
SETTINGS = CONFIG + 18 * 8
PERMIT = CONFIG + 19 * 8
PERIOD_NS = 10_000_000
MAX_TICKET = 2**32 - 1
RING = 512
ROW = struct.Struct("<4Q3q3Q3qQ")
FIELDS = ("ticket", "due", "arrival", "completion", "before", "after", "gain4",
          "fixed", "learned", "owner", "action", "target", "bias", "permitted")


def settings(target, gain4, bias):
    if not (-512 <= target <= 512 and 4 <= abs(gain4) <= 28 and -8 <= bias <= 8):
        raise ValueError("target must be within ±512, gain magnitude 1–7, bias within ±8")
    return (target & 65535) | ((gain4 & 255) << 16) | ((bias & 255) << 24)


class Servo:
    def __init__(self, rig):
        self.rig = rig
        self.image = ElfImage.from_file(str(IMAGE))
        linked, self.code = self.image.flat()
        if linked != CLOCK or len(self.code) > CONFIG - CLOCK:
            raise ValueError("unexpected guest link layout")
        self.target, self.gain4, self.bias = 96, 8, 0
        self.boot = [0, 0]

    def install(self, slot, fault_at=0, *, local_recovery=False):
        base, mailbox = WORKERS[slot], MAIL[slot]
        hart = slot + 2
        self.rig.poke_chunked(base, self.code)
        self.rig.poke(base + CODE_OFFSET, bytes(20))
        if self.rig.peek_chunked(base, len(self.code)) != self.code:
            raise RuntimeError("worker image readback mismatch")
        self.rig.sysreg("pmpcell", "w", base | 16, hart=hart)
        self.rig.sysreg("pmpshared", "w", mailbox | 12, hart=hart)
        if self.rig.sysreg("pmpio", hart=hart) != 0:
            raise RuntimeError("worker has unexpected device access")
        if local_recovery:
            self.configure_recovery()
        self.boot[slot] += 1
        self.rig.run(hart, base + self.image.symbols["_worker"] - CLOCK, {
            "a0": mailbox, "a1": base + CODE_OFFSET, "a2": slot, "a3": fault_at,
            "a4": self.boot[slot], "a5": 0, "sp": base + 65536}, Priv.S)

    def configure_recovery(self):
        """Map the global vector VA to the learner's private RX page under Sv39."""
        base = WORKERS[1]
        root, branch, leaves = (base + offset for offset in (0xa000, 0xb000, 0xc000))
        record = base + 0x9000
        # All addresses in this deliberately small address space share the
        # upper two indices. Table pages are in the hart's existing PMP cell.
        tables = {p: bytearray(4096) for p in (root, branch, leaves)}
        def pte(page, index, address, flags):
            struct.pack_into("<Q", tables[page], index * 8, ((address >> 12) << 10) | flags)
        pte(root, (base >> 30) & 511, branch, 1)
        pte(branch, (base >> 21) & 511, leaves, 1)
        def map_page(virtual, physical, flags):
            if virtual >> 21 != base >> 21:
                raise ValueError("recovery map exceeds a single Sv39 leaf table")
            pte(leaves, (virtual >> 12) & 511, physical, flags | 0xc1)  # V, A, D
        for offset in range(0, 65536, 4096):
            flags = 0xa if offset < len(self.code) else 0x6  # RX text, RW private data
            if offset == CODE_OFFSET:
                flags = 0xe  # private native emitter and execution site
            map_page(base + offset, base + offset, flags)
        map_page(MAIL[1], MAIL[1], 0x6)
        if self.image.symbols["_clock_irq"] - CLOCK >= 4096:
            raise ValueError("recovery vector escaped its alias page")
        map_page(CLOCK, base, 0xa)
        for address, data in tables.items():
            self.rig.poke_chunked(address, bytes(data))
        offset = lambda symbol: base + self.image.symbols[symbol] - CLOCK
        self.rig.poke(record, words(offset("_fault"), MAIL[1], base + CODE_OFFSET,
                                    base + 65536, offset("_worker"), 2, *([0] * 9)))
        self.rig.sysreg("sscratch", "w", record, hart=3)
        satp = (8 << 60) | (root >> 12)
        self.rig.sysreg("satp", "w", satp, hart=3)
        if self.rig.sysreg("satp", hart=3) != satp:
            raise RuntimeError("learner hart did not adopt its recovery address space")

    def install_external(self, path):
        """Validate the complete image before withdrawing the running learner."""
        raw = read_image(path)
        image = ElfImage.parse(raw)
        base = WORKERS[1]
        if image.relocated or not all(base <= s.paddr < s.end <= base + 0xf000 for s in image.segments):
            raise ValueError("link the policy in 0x80510000–0x8051efff with identity addresses")
        if image.entry % 4 or not any(
                s.paddr <= image.entry < s.paddr + s.filesz and "x" in s.perm for s in image.segments):
            raise ValueError("policy entry must be aligned and backed by executable file bytes")
        cell = bytearray(65536)
        for addr, data in image.load_plan():
            cell[addr-base:addr-base+len(data)] = data
        self.rig.park(3)
        self.rig.poke(MAIL[1] + 8, words(0))
        # A new binary cannot inherit qualification by reusing the predecessor's
        # version number. Observe a complete tick with its reply withdrawn.
        until = self.ticket() + 2
        deadline = time.monotonic() + 1
        while self.ticket() < until:
            if time.monotonic() >= deadline:
                raise RuntimeError("clock stopped while revoking the old policy")
            time.sleep(PERIOD_NS / 1e9)
        self.rig.poke_chunked(base, bytes(cell))
        if self.rig.peek_chunked(base, len(cell)) != cell:
            raise RuntimeError("policy cell readback mismatch")
        # Reuse the learner's existing private cell and mailbox grants.
        self.boot[1] += 1
        self.rig.run(3, image.entry, {
            "a0": MAIL[1], "a1": base + CODE_OFFSET, "a2": 1,
            "a3": 0, "a4": self.boot[1], "sp": base + 65536}, Priv.S)
        digest = hashlib.sha256(raw).hexdigest()
        self.rig.transcript.note("installed external servo policy", sha256=digest, entry=image.entry)
        return digest

    def start(self, *, live, count, gains, biases, fault=0, adaptive=True, delay_at=0, local_recovery=False):
        hello = self.rig.hello()
        length = int.from_bytes(self.rig.peek(hello.dtb_addr, 8)[4:], "big")
        devices = Dtb.parse(self.rig.peek_chunked(hello.dtb_addr, length)).summary()["devices"]
        rtc = next(d for d in devices if "google,goldfish-rtc" in d["compatible"])
        plic = next(d for d in devices if "riscv,plic0" in d["compatible"])
        rtc_base = rtc["reg"][0][0]
        claim = plic["reg"][0][0] + 0x203004
        self.rig.poke_chunked(CLOCK, self.code)
        config = [rtc_base, claim, *MAIL, TRACE, PERIOD_NS, count, *gains,
                  0, 0, 0, 0, 0, *biases, 0, 0, settings(self.target, self.gain4, self.bias),
                  0 if live else count, int(live), 0, 0, 0, 0, int(adaptive), 0, 0, 0, delay_at]
        self.rig.poke(CONFIG, words(*(field & (2**64 - 1) for field in config)))
        for mailbox in MAIL:
            self.rig.poke(mailbox, words(0, 0, 0))
        self.install(0, 0 if local_recovery else fault)
        if adaptive:
            self.install(1, fault, local_recovery=local_recovery)
        self.rig.sysreg("pmpcell", "w", CLOCK | 18, hart=1)
        self.rig.sysreg("pmpio", "w", rtc_base | 12, hart=1)
        self.rig.sysreg("pmpshared", "w", (claim & ~4095) | 12, hart=1)
        if local_recovery:
            self.rig.route(vec_exc(3), RouteTarget.direct(self.image.symbols["_clock_irq"], Priv.S))
        self.rig.route(256 + rtc["interrupts"][0], RouteTarget.direct(self.image.symbols["_clock_irq"], Priv.S))
        self.rig.run(1, self.image.entry, {"a0": CONFIG, "sp": CLOCK + 0x40000}, Priv.S)

    def ticket(self):
        return read(self.rig, TICKET, 1)[0]

    def latest(self):
        for _ in range(3):
            ticket = self.ticket() - 1
            if ticket < 1:
                time.sleep(PERIOD_NS / 1e9)
                continue
            addr = TRACE + ((ticket - 1) % RING) * ROW.size
            row = dict(zip(FIELDS, ROW.unpack(self.rig.peek(addr, ROW.size))))
            if row["ticket"] == ticket and self.ticket() <= ticket + RING:
                return row
        raise RuntimeError("could not read a complete sample")

    def set_plant(self, target, gain4, bias):
        self.rig.poke(SETTINGS, words(settings(target, gain4, bias)))
        self.target, self.gain4, self.bias = target, gain4, bias

    def arm(self, duration):
        if not 1 <= duration <= 3000:
            raise ValueError("arm duration must be 1–3000 ticks")
        stop = min(MAX_TICKET, self.ticket() + duration - 1)
        self.rig.poke(PERMIT, words(stop))
        return stop


HELP = ("status | target POSITION | plant GAIN BIAS | arm TICKS | hold | "
        "park fixed|learner | restart fixed|learner | install ELF | wait TICKS | quit")


def dispatch(servo, line):
    parts = shlex.split(line)
    match parts:
        case ["status"]:
            row = servo.latest()
            owner = ("neutral", "fixed", "learner")[row["owner"]]
            return (f"tick {row['ticket']}  position {row['after']}  target {row['target']}  "
                    f"effort {row['action']}  owner {owner}  permit {bool(row['permitted'])}")
        case ["target", value]:
            servo.set_plant(int(value), servo.gain4, servo.bias)
        case ["plant", gain, bias]:
            quarter = Decimal(gain) * 4
            if not quarter.is_finite() or quarter != int(quarter):
                raise ValueError("gain must be a multiple of 0.25")
            servo.set_plant(servo.target, int(quarter), int(bias))
        case ["arm", duration]:
            return f"permitted through tick {servo.arm(int(duration))}"
        case ["install", path]:
            return f"installed sha256:{servo.install_external(path)}"
        case ["hold"]:
            servo.rig.poke(PERMIT, words(0))
        case [op, worker] if op in ("park", "restart") and worker in ("fixed", "learner"):
            slot = int(worker == "learner")
            servo.rig.park(2 + slot)
            if op == "restart":
                servo.install(slot)
        case ["wait", duration]:
            ticks = int(duration)
            if not 1 <= ticks <= 3000:
                raise ValueError("wait duration must be 1–3000 ticks")
            start = servo.ticket()
            if start + ticks > MAX_TICKET:
                raise ValueError("wait exceeds this world's ticket range")
            deadline = time.monotonic() + 2 + 2 * ticks * PERIOD_NS / 1e9
            while servo.ticket() < start + ticks:
                if time.monotonic() > deadline:
                    raise RuntimeError("servo stopped advancing")
                time.sleep(min(0.1, ticks * PERIOD_NS / 1e9))
        case ["help"] | []:
            return HELP
        case _:
            raise ValueError(HELP)
    return "ok"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--command", action="append", default=[])
    args = parser.parse_args()
    args.workdir.mkdir(parents=True, exist_ok=False)
    raw = GatePortRig(GatePortConfig(kernel=str(GATE), workdir=str(args.workdir)))
    transcript = Transcript(str(args.workdir / "transcript.jsonl"), meta={"backend": raw.name})
    rig = TranscribingRig(raw, transcript)
    try:
        servo = Servo(rig)
        servo.start(live=True, count=MAX_TICKET, gains=(0, 0), biases=(0, 0))
        with raw.keepalive_while_idle():
            if args.command:
                for cmd in args.command:
                    if cmd.strip() == "quit":
                        break
                    print(dispatch(servo, cmd))
            else:
                print(HELP)
                while True:
                    try:
                        cmd = input("servo> ")
                    except EOFError:
                        break
                    if cmd.strip() == "quit":
                        break
                    try:
                        print(dispatch(servo, cmd))
                    except (ValueError, InvalidOperation, OSError, ElfError) as exc:
                        print(exc)
    finally:
        try:
            rig.close()
        finally:
            transcript.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
