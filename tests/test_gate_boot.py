"""The gate, booted, spoken to in real frames.

These are the tests that decide whether the machine-side stub is what it claims to
be. They are integration tests on purpose: a gate that passes a host-compiled unit
test of its codec and then wedges on the second frame has passed nothing. So every
assertion here comes from bytes that crossed a serial socket to RISC-V code
running under QEMU.

The suite is organised around the promises the design makes, not around the
functions the code has:

* `TestGateHello`      — the machine describes itself, and knows almost nothing
* `TestGateMemory`     — peek/poke, and the one refusal DESIGN.md §4 requires
* `TestGateSovereignty`— every way the gate must refuse to be locked out (§3, §11)
* `TestGateHarts`      — run/park/regs, and the frozen context of §7
* `TestGateRoute`      — hardware delegation, and the one-`stvec` constraint (§4)
* `TestGateProtocol`   — resynchronisation and unknown verbs on a real wire

`POSITRON_NO_QEMU=1` skips the lot.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import time
import unittest
from dataclasses import replace

from harness.become import (
    DESCRIPTOR_LEN,
    LOCAL_ACK_MAGIC,
    LOCAL_BECOME_MAGIC,
    CapsuleKind,
    CapsuleSection,
    ContinuationCapsule,
    WorldDescriptor,
)
from harness.dtb import Dtb
from harness.elf import ElfImage
from harness.protocol import codec, golden, schema
from harness.protocol.schema import Kind, Nak, Priv, Verb, vec_exc, vec_irq, vec_plic
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.rig.machine import MachineConfig
from harness.verbs.api import Event, Hello, RouteTarget, VerbError

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(REPO, "build", "gate", "gate.elf")
REFLEX = os.path.join(REPO, "build", "recipes", "ecall-reflex.elf")
CONSTRUCTOR0 = os.path.join(REPO, "build", "workloads", "constructor0.elf")
CONTROL_LOOP = os.path.join(REPO, "build", "workloads", "control-loop.elf")

SCRATCH = 0x8010_0000

#: `j .` — a one-instruction loop that jumps to *itself*.  Note this is not
#: `j -4` (0xffdff06f): that jumps four bytes *back* from wherever it sits, into
#: whatever happens to be there, which on a freshly poked page is zeros and an
#: illegal instruction.  The gate correctly freezes such a hart, which makes the
#: mistake look like a gate bug when it is a test bug.
SPIN = struct.pack("<I", 0x0000_006F)
# Nothing is mapped here on QEMU `virt`, and the gate reserves nothing here.
UNMAPPED = 0x1800_0000

CELL_BASE = 0x8040_0000
CELL_SIZE = 0x1_0000
CELL_SETTING = CELL_BASE | (CELL_SIZE.bit_length() - 1)
RECOVERY_BASE = CELL_BASE + CELL_SIZE
RECOVERY_SETTING = RECOVERY_BASE | (CELL_SIZE.bit_length() - 1)
BUILDER_SIZE = CELL_SIZE * 2
BUILDER_SETTING = CELL_BASE | (BUILDER_SIZE.bit_length() - 1)
# The first virtio-mmio transport: readable, byte-stable (its magic is
# "virt"), and the UART's immediate neighbour, so it also shows that the
# reserved port page does not swallow the device beside it.
IO_BASE = 0x1000_1000
IO_SIZE = 0x1000
IO_SETTING = IO_BASE | (IO_SIZE.bit_length() - 1)
SHARED_BASE = 0x8180_0000
SHARED_SIZE = 0x1_0000
SHARED_SETTING = SHARED_BASE | (SHARED_SIZE.bit_length() - 1)

# `sd a1, 0(a0); j .` — the smallest useful confinement probe: one observable
# memory effect followed by a stable place for the operator to park the hart.
STORE_AND_SPIN = struct.pack("<II", 0x00B5_3023, 0x0000_006F)

# `li t0, 0x200; csrs sie, t0; j .` — enable supervisor external
# interrupts once, then stop touching the enable bit. A park/resume cycle must
# preserve it as part of the captured lower-privilege context.
ENABLE_SEIE_SPIN = struct.pack("<III", 0x2000_0293, 0x1042_A073, 0x0000_006F)

# `sd a1, 0(a3); j .`: publish the generation from the fixed M5 entry
# registers at the cell base, without mutating the continuation capsule.
PUBLISH_GENERATION = struct.pack("<II", 0x00B6_B023, 0x0000_006F)

# `auipc t0,0x1400; addi t0,t0,-0x100; sd a1,0(t0); j .` — when
# entered at CELL_BASE+0x100, publish the fixed generation register into
# SHARED_BASE, outside both halves of the rollbackable builder cell.
PUBLISH_SHARED_GENERATION = struct.pack(
    "<IIII", 0x0140_0297, 0xF002_8293, 0x00B2_B023, 0x0000_006F
)

# `addi a1,a1,1; sd a1,0(a0); j -8`: a predecessor whose progress can prove
# that deadline rollback restored the old register file and resumed it.
COUNT_FOREVER = struct.pack("<III", 0x0015_8593, 0x00B5_3023, 0xFF9F_F06F)

# `ecall; j .`: on success the fixed local become entry never returns.
LOCAL_BECOME = struct.pack("<II", 0x0000_0073, 0x0000_006F)

# `ecall; sd a5,0(a4); j .`: timeout must return after the consumed ecall.
LOCAL_BECOME_ROLLBACK = struct.pack(
    "<III", 0x0000_0073, 0x00F7_3023, 0x0000_006F
)

# `lw a1,0(a0); sd a1,0(a2); j .`: read a separately confined physical cell.
READ_IO_AND_SPIN = struct.pack("<III", 0x0005_2583, 0x00B6_3023, 0x0000_006F)

# Prove the provisional fence with an attempted load from a descriptor I/O cell:
# `auipc a0,0; ld a0,16(a0); lwu a1,0(a0); j .; .quad IO_BASE`.
READ_LITERAL_IO = struct.pack(
    "<IIIIQ", 0x0000_0517, 0x0105_3503, 0x0005_6583, 0x0000_006F, IO_BASE
)

# Publish generation, invoke `PXACKNOW`, then read the newly granted I/O cell
# and publish the result. The two literals are reached PC-relatively so the
# same bytes remain valid in any successor cell.
LOCAL_ACK_AND_READ = struct.pack(
    "<10IQQ",
    0x00B6_B023,  # sd a1,0(a3)
    0x0005_8513,  # mv a0,a1
    0x0000_0897,  # auipc a7,0
    0x0208_B883,  # ld a7,32(a7)
    0x0000_0073,  # ecall
    0x0000_0717,  # auipc a4,0
    0x01C7_3703,  # ld a4,28(a4)
    0x0007_6783,  # lwu a5,0(a4)
    0x00F6_B423,  # sd a5,8(a3)
    0x0000_006F,  # j .
    LOCAL_ACK_MAGIC,
    IO_BASE,
)

needs_qemu = unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
needs_gate = unittest.skipUnless(
    os.path.exists(GATE), f"no gate image at {GATE} (python3 tools/build.py gate)"
)


@needs_qemu
@needs_gate
class GateCase(unittest.TestCase):
    """One gate per test class: booting costs ~1 s and the tests do not interfere.

    Except where they do — `TestGateRoute` binds `stvec`, which is machine-wide —
    so that class gets its own machine and says so.
    """

    rig: GatePortRig

    @classmethod
    def setUpClass(cls) -> None:
        cls.rig = GatePortRig.launch(GatePortConfig(kernel=GATE))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.rig.close()

    def _wait_word(self, address: int, predicate, timeout: float = 2.0) -> int:
        deadline = time.monotonic() + timeout
        value = 0
        while time.monotonic() < deadline:
            value = int.from_bytes(self.rig.peek(address, 8), "little")
            if predicate(value):
                return value
            time.sleep(0.005)
        self.fail(f"word at 0x{address:x} never satisfied predicate (last {value})")


class GoldenWire(codec.FrameDecoder):
    """Keep the bytes from the serial socket before the rig unpacks them."""

    def __init__(self):
        super().__init__()
        self.pending = bytearray()
        self.replies = []
        self.events = {}

    def feed(self, data):
        self.pending.extend(data)
        frames = super().feed(data)
        if self.dropped or self.bad_crc:
            raise AssertionError("corrupt or out-of-frame bytes in the golden exchange")
        for frame in frames:
            end = schema.HEADER_LEN + len(frame.body)
            raw = bytes(self.pending[:end])
            del self.pending[:end]
            if frame.kind is Kind.EVENT:
                self.events.setdefault(frame.op, raw)
            else:
                self.replies.append(raw)
        return frames

    @staticmethod
    def expected(name, *substitutions):
        """Only substitute explicitly checked build and scheduling fields."""
        raw = bytearray(golden.by_name(name).frame)
        if substitutions:
            for offset, fmt, value in substitutions:
                struct.pack_into("<" + fmt, raw, schema.HEADER_LEN + offset, value)
            struct.pack_into("<I", raw, 16, codec.crc32(raw[4:16] + raw[20:]))
        return bytes(raw)


@needs_qemu
@needs_gate
class TestGateRecovery(unittest.TestCase):
    def launch(self, harts):
        rig = GatePortRig.launch(GatePortConfig(
            kernel=GATE, machine=MachineConfig(harts=harts),
            keepalive_s=0, liveness_factor=0, timeout=4))
        self.addCleanup(rig.close)
        self.assertEqual(rig.hello().nharts, harts)
        rig.tick(10_000)
        return rig

    def busy(self, n, priv):
        rig = self.launch(n)
        rig.poke(SCRATCH, SPIN)
        for h in range(n):
            rig.run(h, SCRATCH, {"a0": 0x1234 + h, "sp": 0x8100_0000}, priv)
        # No polling actuator remains. A response requires the trap path.
        for h in range(n):
            with self.assertRaises(VerbError) as caught:
                rig.regs(h)
            self.assertEqual(caught.exception.reason, Nak.HART_RUNNING)
        return rig

    def test_nested_fault_keeps_interrupted_frame(self):
        for n, priv in ((1, Priv.S), (4, Priv.S), (1, Priv.U)):
            with self.subTest(harts=n, priv=priv):
                rig = self.busy(n, priv)
                for _ in range(4):
                    self.assertEqual(rig.peek(SCRATCH, 4), SPIN)
                    rig.poke(SCRATCH + 8, b"ok")
                    for op, arg in ((rig.peek, 4), (rig.poke, b"x")):
                        with self.assertRaises(VerbError) as caught:
                            op(UNMAPPED, arg)
                        self.assertEqual(caught.exception.reason, Nak.ACCESS_FAULT)
                self.assertEqual(rig.peek(SCRATCH + 8, 2), b"ok")
                frames = [rig.park(h) for h in range(n)]
                for h, frame in enumerate(frames):
                    self.assertEqual((frame.priv, frame.pc, frame.x[10], frame.x[2]),
                                     (priv, SCRATCH, 0x1234 + h, 0x8100_0000))
                rig.close()

    def test_silence_stops_even_the_hart_servicing_the_port(self):
        for n in (1, 4):
            with self.subTest(harts=n):
                rig = self.busy(n, Priv.S)
                rig.tick(2_000)
                # No host traffic or keepalives. The first regs request
                # must succeed without an explicit park or another reset.
                time.sleep(0.7)
                for h in range(n):
                    self.assertEqual(rig.regs(h).pc, SCRATCH)
                rig.run(0, SCRATCH, {"a0": 73}, Priv.S)
                self.assertEqual(rig.park(0).x[10], 73)
                rig.close()

    def test_an_unread_port_does_not_stop_the_gate(self):
        """The emulated UART stops accepting bytes about 280 bytes after the
        host stops reading. The gate used to wait for it inside the heartbeat,
        interrupts off and port lock held, so cargo outlived the silence window
        for as long as the host stayed away."""
        mtime, hz = 0x0200_BFF8, 10_000_000
        rig = self.launch(2)
        rig.tick(2_000)  # 2 ms heartbeat, 200 ms silence window
        # `ld a1,0(a0); j .-4`: each hart keeps the last time it saw in a1.
        rig.poke(SCRATCH, struct.pack("<II", 0x0005_3583, 0xFFDF_F06F))
        for h in range(2):
            rig.run(h, SCRATCH, {"a0": mtime, "a1": 0}, Priv.S)
        started = int.from_bytes(rig.peek(mtime, 8), "little")
        time.sleep(1.5)  # nobody reads, nobody speaks
        for h in range(2):
            ran_for = (rig.regs(h).x[11] - started) / hz
            self.assertLess(ran_for, 0.75, f"hart {h} ran {ran_for:.2f} s into a 0.2 s window")
        self.assertGreater(rig.sysreg("portdrops"), 0)
        with self.assertRaises(VerbError) as caught:
            rig.sysreg("portdrops", "w", 0)
        self.assertEqual(caught.exception.reason, Nak.SOVEREIGNTY)

    def test_an_idle_hart_takes_the_port_when_its_server_is_given_to_cargo(self):
        """The hart serving the port was told to run cargo and the parked
        harts slept on, so every verb waited for that hart's timer trap, one
        receive buffer at a time: about thirty heartbeats per verb."""
        rig = self.launch(4)
        rig.poke(SCRATCH, SPIN)
        rig.run(0, SCRATCH, {}, Priv.S)
        rig.poll_events(0.0)
        for attempt in range(40):
            rig.poke(SCRATCH + 0x100, attempt.to_bytes(4, "little"))
        heartbeats = sum(event.name == "tick" for event in rig.poll_events(0.0))
        self.assertLess(heartbeats, 200, "forty verbs took more than five heartbeats each")
        with self.assertRaises(VerbError) as caught:
            rig.regs(0)
        self.assertEqual(caught.exception.reason, Nak.HART_RUNNING)

    def test_a_verb_is_not_refused_because_an_idle_hart_polled_the_deadline(self):
        """Parked harts take the transition lock for a moment on every pass of
        their loop. A `poke` that met one was refused BUSY: 3 of 20,000 here
        on the old gate, 40 of 40,000 in the servo investigation."""
        rig = self.launch(4)
        # Keep the contention workload separate from the short silence tests.
        # A paused CI worker must not lose its harts after just 100 ms.
        rig.tick(20_000)
        rig.poke(SCRATCH, SPIN)
        for h in (2, 3):
            rig.run(h, SCRATCH, {}, Priv.S)
        for attempt in range(12_000):
            rig.poke(SCRATCH + 0x100, attempt.to_bytes(4, "little"))
        # Nor is a machine parked for silence while its operator is talking.
        # The watchdog compared a time it had read earlier with the time
        # another hart had just heard the operator, and the difference wrapped.
        for h in (2, 3):
            with self.assertRaises(VerbError) as caught:
                rig.regs(h)
            self.assertEqual(caught.exception.reason, Nak.HART_RUNNING)

    @staticmethod
    def layout(rig, hart):
        """The hart's live PMP table as [(end address, cfg byte)], off entries dropped."""
        cfg = rig.sysreg("pmpcfg0", hart=hart) | rig.sysreg("pmpcfg2", hart=hart) << 64
        table = [(rig.sysreg(f"pmpaddr{i}", hart=hart) << 2, cfg >> (8 * i) & 0xFF)
                 for i in range(11)]
        return [entry for entry in table if entry[1]]

    @staticmethod
    def reserved_default(hello, hart):
        deny, read, open_ = 0x08, 0x09, 0x0F  # TOR with nothing, R, RWX
        claim = 0x0C20_0004 + 0x1000 * (2 * hart + 1)
        return [
            (0x0010_1000, deny),   # reset ROM and power-off finisher
            (0x0200_0000, open_),
            (0x0200_BFF8, deny),   # msip and mtimecmp
            (0x0201_0000, read),   # mtime
            (0x0C00_0000, open_),
            (claim, deny),         # PLIC configuration and other contexts
            (claim + 4, 0x0B),     # S claim/complete only, RW
            (0x1000_1000, deny),   # remaining PLIC and port
            (hello.gate_start, open_),
            (hello.gate_start + hello.gate_len, deny),
            (2**56 - 4, open_),  # RV64 pmpaddr has 54 bits, in four-byte units
        ]

    def test_default_reservations_and_cell_validation(self):
        rig = self.launch(4)
        hello = rig.hello()
        for h in range(4):
            self.assertEqual(self.layout(rig, h), self.reserved_default(hello, h))
        for name in ("pmpcell", "pmpio", "pmpshared"):
            if name == "pmpio":
                rig.sysreg("pmpcell", "w", CELL_SETTING, hart=1)
            for bad in (0x10_0000 | 12, 0x0200_0000 | 12, 0x0200_b000 | 12,
                        0x0200_f000 | 12, 0x1000_0000 | 12, 0x0C00_0000 | 12,
                        0x0C20_2000 | 12, 0x0C20_1000 | 12, 29):
                with self.assertRaises(VerbError) as caught:
                    rig.sysreg(name, "w", bad, hart=1)
                self.assertEqual(caught.exception.reason, Nak.BAD_ARGS)
                self.assertEqual(rig.sysreg(name, hart=1), 0)
        rig.sysreg("pmpio", "w", 0x1000_1000 | 12, hart=1)
        self.assertEqual(rig.sysreg("pmpio", hart=1), 0x1000_1000 | 12)
        # The pulse reflex explicitly requests its own S claim page.
        rig.sysreg("pmpshared", "w", 0x0C20_3000 | 12, hart=1)
        self.assertEqual(self.layout(rig, 1)[:2], [(0x0C20_3004, 8), (0x0C20_3008, 11)])
        rig.sysreg("pmpshared", "w", 0, hart=1)
        # Clearing the cells restores the reserved default, not an open map.
        rig.sysreg("pmpio", "w", 0, hart=1)
        rig.sysreg("pmpcell", "w", 0, hart=1)
        self.assertEqual(self.layout(rig, 1), self.reserved_default(hello, 1))

    def stopped(self, rig, hart):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            for event in rig.poll_events(0.1):
                if event.name == "trap" and event.fields["hart"] == hart:
                    return event.fields
        self.fail(f"hart {hart} did not trap")

    def test_cargo_cannot_reach_the_timer_the_port_or_the_power_switch(self):
        """Each of these stores used to take the machine from the operator."""
        store8, store32, store64, load8 = 0x00B5_0023, 0x00B5_2023, 0x00B5_3023, 0x0005_4583
        attempts = (
            ("mtimecmp of this hart", store64, 0x0200_4008, 2**64 - 1, 7),
            ("mtimecmp of another hart", store64, 0x0200_4000, 2**64 - 1, 7),
            ("the clock itself", store64, 0x0200_BFF8, 0, 7),
            ("msip of another hart", store32, 0x0200_0000, 1, 7),
            ("uart modem control (loopback)", store8, 0x1000_0004, 0x10, 7),
            ("uart receive register", load8, 0x1000_0000, 0, 5),
            ("power-off finisher", store32, 0x0010_0000, 0x5555, 7),
        )
        rig = self.launch(2)
        for priv in (Priv.S, Priv.U):
            for name, insn, addr, value, cause in attempts:
                with self.subTest(target=name, priv=priv):
                    rig.poke(SCRATCH, struct.pack("<II", insn, 0x0000_006F))
                    rig.run(1, SCRATCH, {"a0": addr, "a1": value}, priv)
                    trap = self.stopped(rig, 1)
                    self.assertEqual((trap["cause"], trap["tval"], trap["epc"]),
                                     (cause, addr, SCRATCH))
                    frame = rig.regs(1)
                    self.assertEqual((frame.priv, frame.pc), (priv, SCRATCH))
                    # The operator still has the machine and its clock.
                    self.assertEqual(rig.peek(SCRATCH, 4), struct.pack("<I", insn))
                    self.assertTrue(any(e.name == "tick" for e in rig.poll_events(0.5)))
            # Telling the time is not an attack: `ld a1,0(a0)` on mtime works.
            rig.poke(SCRATCH, struct.pack("<II", 0x0005_3583, 0x0000_006F))
            rig.run(1, SCRATCH, {"a0": 0x0200_BFF8, "a1": 0}, priv)
            time.sleep(0.1)
            frame = rig.park(1)
            self.assertEqual(frame.pc, SCRATCH + 4, "reading mtime must not trap")
            self.assertGreater(frame.x[11], 0)
        # A delegated neighbour of the UART stays reachable through a cell.
        rig.sysreg("pmpcell", "w", CELL_SETTING, hart=1)
        rig.sysreg("pmpio", "w", 0x1000_1000 | 12, hart=1)
        rig.poke(CELL_BASE, struct.pack("<II", 0x0005_2583, 0x0000_006F))  # lw a1,0(a0)
        rig.run(1, CELL_BASE, {"a0": 0x1000_1000}, Priv.S)
        time.sleep(0.2)
        frame = rig.park(1)
        self.assertEqual((frame.pc, frame.x[11]), (CELL_BASE + 4, 0x7472_6976))  # "virt"

    def test_run_of_code_that_faults_at_once_is_not_reported_busy(self):
        """`run` used to wait for a sample of RUNNING. Code that traps on its
        first instruction is frozen again before a descheduled port hart looks,
        and the operator was told BUSY, two seconds later, about a run that had
        happened. Rare on an idle host, routine on a loaded one."""
        rig = self.launch(2)
        rig.poke(SCRATCH, bytes(4))  # an illegal instruction
        for attempt in range(150):
            rig.run(1, SCRATCH, {"a0": attempt}, Priv.S)
            trap = self.stopped(rig, 1)
            self.assertEqual((trap["cause"], trap["epc"]), (2, SCRATCH))
            self.assertEqual(rig.regs(1).x[10], attempt)

    def test_a_run_of_the_port_serving_hart_is_in_effect_before_the_next_answer(self):
        """On one hart the actuator runs itself after replying. It used to
        answer a `regs` that was already waiting first, describing the hart as
        parked with the registers it had just been given."""
        rig = self.launch(1)
        rig.poke(SCRATCH, SPIN)
        for attempt in range(40):
            rig.run(0, SCRATCH, {"a0": attempt}, Priv.S)
            with self.assertRaises(VerbError) as caught:
                rig.regs(0)
            self.assertEqual(caught.exception.reason, Nak.HART_RUNNING)
            self.assertEqual(rig.park(0).x[10], attempt)

    def test_operator_poke_cannot_reach_them_either(self):
        rig = self.launch(1)
        for addr in (0x0200_4000, 0x0200_0000, 0x1000_0004, 0x0010_0000,
                     0x0C00_0000, 0x0C20_0004):
            with self.subTest(addr=hex(addr)):
                with self.assertRaises(VerbError) as caught:
                    rig.poke(addr, b"\0\0\0\0")
                self.assertEqual(caught.exception.reason, Nak.SOVEREIGNTY)
        with self.assertRaises(VerbError) as clock:
            rig.poke(0x0200_BFF8, bytes(8))
        self.assertEqual(clock.exception.reason, Nak.SOVEREIGNTY)
        # Reading the clock is still how a mind tells time.
        first = int.from_bytes(rig.peek(0x0200_BFF8, 8), "little")
        self.assertGreater(int.from_bytes(rig.peek(0x0200_BFF8, 8), "little"), first)


class TestGateHello(GateCase):
    def test_hello_describes_the_machine(self):
        h = self.rig.hello()
        self.assertEqual(h.proto_ver, schema.PROTO_VERSION)
        self.assertEqual(h.gate_ver, 5)
        self.assertEqual(h.nharts, 4)
        self.assertEqual(h.boot_hart, 0)
        self.assertEqual(h.gate_start, 0x8000_0000)
        self.assertGreater(h.gate_len, 0)
        self.assertEqual(h.tick_us, schema.TICK_DEFAULT_US)

    def test_the_gate_does_not_know_what_a_device_tree_is(self):
        """`dtb_len == 0` is a design property, not an oversight (§9.4)."""
        h = self.rig.hello()
        self.assertNotEqual(h.dtb_addr, 0, "the gate must pass on the pointer it was given")
        self.assertEqual(h.dtb_len, 0, "a gate that reported the length would have parsed the blob")
        head = self.rig.peek(h.dtb_addr, 8)
        self.assertEqual(head[:4], b"\xd0\x0d\xfe\xed", "and the mind can read it itself")

    def test_the_wire_is_clean(self):
        self.rig.peek(0x1000, 64)
        self.assertEqual(self.rig._dec.bad_crc, 0)
        self.assertEqual(self.rig._dec.dropped, 0)


class TestGateMemory(GateCase):
    def test_peek_reads_the_reset_rom(self):
        """The same bytes M0's puppet read through the gdbstub."""
        rom = self.rig.peek(0x1000, 16)
        self.assertEqual(rom[:4], struct.pack("<I", 0x0000_0297), "auipc t0, 0")

    def test_poke_then_peek_round_trips(self):
        payload = bytes(range(64))
        self.rig.poke(SCRATCH, payload)
        self.assertEqual(self.rig.peek(SCRATCH, 64), payload)

    def test_a_chunked_transfer_larger_than_one_frame(self):
        payload = bytes((i * 7 + 3) & 0xFF for i in range(9000))
        self.rig.poke_chunked(SCRATCH + 0x1000, payload)
        self.assertEqual(self.rig.peek_chunked(SCRATCH + 0x1000, len(payload)), payload)

    def test_poke_into_the_gates_range_is_refused(self):
        h = self.rig.hello()
        with self.assertRaises(VerbError) as caught:
            self.rig.poke(h.gate_start, b"\x00")
        self.assertEqual(caught.exception.reason, Nak.GATE_RANGE)

    def test_a_poke_straddling_the_gates_last_byte_is_refused(self):
        """Off-by-one here would be a hole straight through the trust floor."""
        h = self.rig.hello()
        end = h.gate_start + h.gate_len
        with self.assertRaises(VerbError):
            self.rig.poke(end - 1, b"\x00\x00")
        # One byte past the end is somebody else's memory and must be allowed.
        self.rig.poke(end, b"\x5a")
        self.assertEqual(self.rig.peek(end, 1), b"\x5a")

    def test_peek_of_the_gates_range_is_allowed(self):
        """§4 refuses only `poke`: a mind that cannot read its TCB cannot audit it."""
        h = self.rig.hello()
        self.assertEqual(len(self.rig.peek(h.gate_start, 32)), 32)

    def test_an_oversized_peek_is_refused_not_truncated(self):
        body = codec.encode_cmd(Verb.PEEK, addr=SCRATCH, length=schema.MAX_PAYLOAD + 1)
        with self.assertRaises(VerbError) as caught:
            self.rig._txn(Verb.PEEK, body)
        self.assertEqual(caught.exception.reason, Nak.BAD_LENGTH)


class TestGateSovereignty(GateCase):
    def test_run_at_machine_mode_is_refused(self):
        with self.assertRaises(VerbError) as caught:
            self.rig.run(1, SCRATCH, {}, Priv.M)
        self.assertEqual(caught.exception.reason, Nak.SOVEREIGNTY)

    def test_routing_the_gates_own_timer_is_refused(self):
        for vec in (vec_irq(schema.IRQ_M_TIMER), vec_irq(schema.IRQ_M_SOFT)):
            with self.assertRaises(VerbError) as caught:
                self.rig.route(vec, RouteTarget.direct(SCRATCH))
            self.assertEqual(caught.exception.reason, Nak.SOVEREIGNTY, f"vec {vec}")
            # Nor by pretending to hand it back to the port.
            with self.assertRaises(VerbError):
                self.rig.route(vec, RouteTarget.port())

    def test_the_watchdog_clamps_and_never_reaches_zero(self):
        self.assertEqual(self.rig.tick(0), schema.TICK_MIN_US)
        self.assertEqual(self.rig.tick(1), schema.TICK_MIN_US)
        self.assertEqual(self.rig.tick(schema.TICK_MAX_US * 100), schema.TICK_MAX_US)
        self.assertEqual(self.rig.tick(250_000), 250_000)
        self.rig.tick(schema.TICK_DEFAULT_US)

    def test_the_watchdog_actually_ticks(self):
        seen = 0
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline:
            seen += sum(1 for ev in self.rig.poll_events(0.2) if ev.name == "tick")
        self.assertGreaterEqual(seen, 5, "the heartbeat is the sovereignty guarantee's pulse")

    def test_a_hostile_s_mode_reflex_cannot_lock_the_gate_out(self):
        """`csrwi sie,0; csrci sstatus,2; j -4` — everything S-mode can do."""
        self.rig.poke(SCRATCH + 0x200, struct.pack("<III", 0x1040_5073, 0x1001_7073, 0xFFDF_F06F))
        self.rig.run(1, SCRATCH + 0x200, {}, Priv.S)
        ticks = 0
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            ticks += sum(1 for ev in self.rig.poll_events(0.2) if ev.name == "tick")
        self.assertEqual(self.rig.sysreg("sie"), 0, "it really did disable what it could")
        self.assertGreaterEqual(ticks, 4, "and the gate kept talking anyway")
        snap = self.rig.park(1)
        self.assertIsNotNone(snap)
        # And the hart is usable again, with no reset.
        self.rig.poke(SCRATCH + 0x240, struct.pack("<I", 0x0000_0013))
        self.rig.run(1, SCRATCH + 0x240, {}, Priv.S)
        self.rig.park(1)


class TestGateSurvival(GateCase):
    """The gate must survive being asked ordinary questions with wrong answers.

    Every test here corresponds to a way the machine was, at one point, brickable
    by a single verb. They are separated from `TestGateSovereignty` because those
    are attacks and these are *accidents* — and the accidents were the dangerous
    ones, because nobody thinks to defend against them.
    """

    def test_peek_of_an_unmapped_address_answers_and_the_machine_lives(self):
        """The bug that made the project's central claim false.

        `peek` dereferences whatever the operator asked for, from inside the port's
        critical section. An unmapped address raised a load access fault, the
        servicing hart froze, and the port lock was never released: no reply, no
        further verbs, and the watchdog silent because the heartbeat needs the same
        lock. QEMU alive, socket open, decoder clean, machine gone — from probing an
        address you are not sure about, which is DESIGN.md §8 step 1.
        """
        before = self._count_ticks(1.0)
        self.assertGreater(before, 3, "the heartbeat must be running to begin with")
        actuator = self.rig.hello().boot_hart
        parked = self.rig.regs(actuator)

        with self.assertRaises(VerbError) as caught:
            self.rig.peek(0x0, 4)
        self.assertEqual(caught.exception.reason, Nak.ACCESS_FAULT)
        self.assertEqual(caught.exception.detail, 0x0, "detail is the faulting address")

        self.assertGreater(self._count_ticks(1.0), 3, "the watchdog must survive")
        self.assertEqual(self.rig.sysreg("mhartid"), 0, "and so must the port")
        self.assertEqual(
            self.rig.regs(actuator),
            parked,
            "a gate-internal access fault must use the M-mode scratch frame, "
            "not overwrite the actuator hart's parked cargo context",
        )

    def test_poke_of_an_unmapped_address_answers_and_the_machine_lives(self):
        with self.assertRaises(VerbError) as caught:
            self.rig.poke(UNMAPPED + 0x10, b"\x01\x02")
        self.assertEqual(caught.exception.reason, Nak.ACCESS_FAULT)
        self.assertGreater(self._count_ticks(1.0), 3)
        self.assertEqual(self.rig.sysreg("mhartid"), 0)

    def test_a_partial_fault_reports_where_it_stopped(self):
        """RAM ends at 0xc0000000 on this machine; a read spanning the edge should
        say exactly where it got to, so a mind can binary-search its memory map."""
        with self.assertRaises(VerbError) as caught:
            self.rig.peek(0xC000_0000 - 8, 32)
        self.assertEqual(caught.exception.reason, Nak.ACCESS_FAULT)
        self.assertEqual(caught.exception.detail, 0xC000_0000)

    def test_a_fault_on_the_actuator_hart_does_not_kill_the_machine(self):
        """DESIGN.md §3 lists what the gate keeps, and a hart is not on the list.

        Hart 0 was once the only hart that served the port, so a fault on it — or
        an operator simply *using* it — left the UART unpolled with every hart still
        alive. The last idle hart now elects itself, so the machine survives losing
        whichever hart happened to be serving.
        """
        self.rig.poke(SCRATCH + 0x400, struct.pack("<I", 0x0000_3083))  # ld x1, 0(x0)
        self.rig.run(0, SCRATCH + 0x400, {}, Priv.S)
        trap = None
        deadline = time.monotonic() + 8.0
        while trap is None and time.monotonic() < deadline:
            for ev in self.rig.poll_events(0.25):
                if ev.name == "trap":
                    trap = ev
        self.assertIsNotNone(trap, "the fault must be reported")
        self.assertEqual(trap.fields["hart"], 0)

        self.assertGreater(self._count_ticks(1.0), 3,
                           "another hart must have taken over the heartbeat")
        self.assertEqual(self.rig.sysreg("mhartid"), 0,
                         "the boot hart is deterministically the first actuator")
        # And the operator can have the hart back and use it again.
        self.rig.park(0)
        self.rig.poke(SCRATCH + 0x440, SPIN)
        self.rig.run(0, SCRATCH + 0x440, {}, Priv.S)
        self.rig.park(0)

    def test_park_of_the_actuator_hart_is_not_a_permanent_refusal(self):
        """The gate refuses to park the hart servicing the port, so if hart 0 were
        the only hart that ever served it, `park(0)` would be `BUSY` forever."""
        snap = self.rig.park(0)
        self.assertIsNotNone(snap)

    def test_run_with_no_pc_is_refused_rather_than_launched_at_zero(self):
        body = codec.encode_cmd(Verb.RUN, hart=1, priv=int(Priv.S), sets=[])
        with self.assertRaises(VerbError):
            self.rig._txn(Verb.RUN, body)

    def _count_ticks(self, secs: float) -> int:
        seen = 0
        deadline = time.monotonic() + secs
        while time.monotonic() < deadline:
            seen += sum(1 for ev in self.rig.poll_events(0.2) if ev.name == "tick")
        return seen


@needs_qemu
@needs_gate
class TestGateBackstop(unittest.TestCase):
    """The half of the sovereignty guarantee normal operation never reaches.

    DESIGN.md §3: "if the operator is unreachable for N ticks, all harts park and
    the machine waits." `harts::park_everything` cannot be exercised incidentally:
    at the default 100 ms period the window is 10 s and the harness speaks every
    2 s, so it never fires unless a test makes it.

    Its own machine, because it deliberately stops talking and that would confuse
    every other test's timing.
    """

    def setUp(self) -> None:
        # Keepalive off: the point is what the gate does when the mind goes quiet.
        # Liveness check off: the *harness* is deliberately not talking, so its own
        # "the gate has gone away" detector would fire on our own silence.
        self.rig = GatePortRig.launch(
            GatePortConfig(kernel=GATE, keepalive_s=0.0, liveness_factor=0.0))

    def tearDown(self) -> None:
        self.rig.close()

    def test_the_gate_parks_a_running_hart_when_the_operator_goes_quiet(self):
        # Shorten the window from 10 s to 100 ms so the test takes a second, not two
        # minutes. This is the operator adjusting its own comeback, which is exactly
        # what `tick` is for.
        self.assertEqual(self.rig.tick(schema.TICK_MIN_US), schema.TICK_MIN_US)
        self.rig.poke(SCRATCH + 0x500, SPIN)
        self.rig.run(1, SCRATCH + 0x500, {}, Priv.S)

        # Say nothing at all for many times the window.
        ticks = 0
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            ticks += sum(1 for ev in self.rig.poll_events(0.2) if ev.name == "tick")
        self.assertGreater(ticks, schema.UNREACHABLE_TICKS,
                           "the window must actually have elapsed")

        # A parked hart's registers are readable; a running hart's are refused. So
        # `regs` succeeding *is* the assertion that the backstop fired.
        snap = self.rig.regs(1)
        self.assertEqual(snap.pc, SCRATCH + 0x500)

    def test_the_machine_is_still_usable_after_the_backstop_fires(self):
        """Parking everything is a comeback, not a shutdown."""
        self.rig.tick(schema.TICK_MIN_US)
        self.rig.poke(SCRATCH + 0x540, SPIN)
        self.rig.run(1, SCRATCH + 0x540, {}, Priv.S)
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            self.rig.poll_events(0.2)
        self.assertEqual(self.rig.regs(1).pc, SCRATCH + 0x540)
        self.rig.tick(schema.TICK_DEFAULT_US)
        self.rig.run(1, SCRATCH + 0x540, {}, Priv.S)
        self.assertEqual(self.rig.park(1).pc, SCRATCH + 0x540)

    def test_the_silent_window_does_not_shrink_with_four_running_harts(self):
        """Elapsed watchdog epochs, not per-hart trap entries, define silence."""
        period = 5_000
        self.rig.tick(period)
        for hart in range(4):
            pc = SCRATCH + 0x580 + 0x10 * hart
            self.rig.poke(pc, SPIN)
            self.rig.run(hart, pc, {}, Priv.S)
        try:
            # Four harts produce 100 aggregate timer entries in about 125 ms,
            # but the promised 100-period window is 500 ms.
            time.sleep(0.25)
            with self.assertRaises(VerbError) as caught:
                self.rig.regs(1)
            self.assertEqual(caught.exception.reason, Nak.HART_RUNNING)

            # Changing the period changes the epoch quotient discontinuously.
            # Silence is measured from absolute mtime, so increasing it cannot
            # wrap a smaller epoch past LAST_HEARD and park the world.
            self.rig.tick(schema.TICK_DEFAULT_US)
            time.sleep(0.2)
            with self.assertRaises(VerbError) as caught:
                self.rig.regs(1)
            self.assertEqual(caught.exception.reason, Nak.HART_RUNNING)
        finally:
            for hart in range(4):
                self.rig.park(hart)


class TestKeepaliveMatchesTheWindow(unittest.TestCase):
    """The obligation the gate places on the mind, derived rather than guessed.

    Needs no QEMU: it is a property of the two constants agreeing.
    """

    def test_the_derived_interval_is_a_safe_fraction_of_the_window(self):
        cfg = GatePortConfig()
        rig = GatePortRig(cfg)
        for period in (schema.TICK_MIN_US, schema.TICK_DEFAULT_US, schema.TICK_MAX_US):
            rig._hello = Hello(proto_ver=1, gate_ver=1, nharts=1, boot_hart=0,
                               gate_start=0, gate_len=0, dtb_addr=0, dtb_len=0,
                               tick_us=period)
            window = (period / 1e6) * schema.UNREACHABLE_TICKS
            self.assertLess(rig.keepalive_interval, window,
                            f"a keepalive slower than the window at {period} us "
                            "would have the gate park the machine mid-thought")
            self.assertGreater(rig.keepalive_interval, 0)

    def test_an_explicit_interval_still_wins(self):
        rig = GatePortRig(GatePortConfig(keepalive_s=1.5))
        self.assertEqual(rig.keepalive_interval, 1.5)
        calls = []
        rig._hello = Hello(proto_ver=1, gate_ver=1, nharts=1, boot_hart=0,
                           gate_start=0, gate_len=0, dtb_addr=0, dtb_len=0,
                           tick_us=schema.TICK_DEFAULT_US)
        rig.poll_events = lambda timeout=0.0: calls.append(timeout) or []
        with rig.keepalive_while_idle():
            time.sleep(0.02)
        self.assertGreaterEqual(len(calls), 1)

    def test_idle_keepalive_does_not_eat_the_event_that_wakes_the_mind(self):
        rig = GatePortRig(GatePortConfig(keepalive_s=1.5))
        rig._hello = Hello(proto_ver=1, gate_ver=1, nharts=1, boot_hart=0,
                           gate_start=0, gate_len=0, dtb_addr=0, dtb_len=0,
                           tick_us=schema.TICK_DEFAULT_US)
        event = Event("trap", {"hart": 0, "cause": 5})
        tick = Event("tick", {"epoch": 1})
        delivered = False

        def poll(_timeout=0.0):
            nonlocal delivered
            if delivered:
                return []
            delivered = True
            return [tick, event]

        rig.poll_events = poll
        with rig.keepalive_while_idle():
            time.sleep(0.02)
        self.assertEqual(rig._events, [event])

    def test_the_two_sides_agree_on_the_number(self):
        """`schema.UNREACHABLE_TICKS` and the gate's constant must be the same, or
        the mind derives an interval for a window the gate does not have."""
        with open(os.path.join(REPO, "gate", "src", "harts.rs"),
                  encoding="utf-8") as f:
            src = f.read()
        match = re.search(r"UNREACHABLE_TICKS:\s*u64\s*=\s*(\d+)", src)
        self.assertIsNotNone(match, "the gate must still define UNREACHABLE_TICKS")
        self.assertEqual(int(match.group(1)), schema.UNREACHABLE_TICKS)


class TestGateHarts(GateCase):
    def test_regs_of_a_parked_hart(self):
        snap = self.rig.regs(2)
        self.assertEqual(len(snap.x), 32)
        self.assertEqual(snap.x[0], 0, "x0 is hardwired to zero and must read as zero")

    def test_regs_of_a_running_hart_is_refused(self):
        self.rig.poke(SCRATCH + 0x300, SPIN)
        self.rig.run(3, SCRATCH + 0x300, {}, Priv.S)
        try:
            with self.assertRaises(VerbError) as caught:
                self.rig.regs(3)
            self.assertEqual(caught.exception.reason, Nak.HART_RUNNING)
        finally:
            self.rig.park(3)

    def test_run_sets_the_registers_it_was_given(self):
        """There is no ABI but the one the operator chooses at entry (§7)."""
        self.rig.poke(SCRATCH + 0x340, SPIN)
        self.rig.run(2, SCRATCH + 0x340, {"a0": 0xDEAD, "sp": 0x8030_0000}, Priv.S)
        snap = self.rig.park(2)
        self.assertEqual(snap.x[10], 0xDEAD, "a0")
        self.assertEqual(snap.x[2], 0x8030_0000, "sp")

    def test_resume_preserves_delegated_supervisor_interrupt_enables(self):
        pc = SCRATCH + 0x360
        self.rig.poke(pc, ENABLE_SEIE_SPIN)
        self.rig.route(vec_irq(9), RouteTarget.direct(pc, Priv.S))
        try:
            self.rig.run(2, pc, {}, Priv.S)
            first = self.rig.park(2)
            self.assertEqual(first.csrs["mie"] & 0x200, 0x200)

            # Resume at the stable `j .`, after the one instruction that set
            # SEIE. If `run` reconstructs mie instead of restoring it, nothing
            # in the workload can hide the loss.
            self.rig.run(2, first.pc, {}, Priv.S)
            second = self.rig.park(2)
            self.assertEqual(second.csrs["mie"] & 0x200, 0x200)
        finally:
            self.rig.route(vec_irq(9), RouteTarget.port())

    def test_run_synchronizes_a_live_code_patch_to_instruction_fetch(self):
        pc = SCRATCH + 0x3A0
        self.rig.poke(pc, SPIN)
        self.rig.run(1, pc, {}, Priv.S)
        self.rig.park(1)

        # This address has already been fetched. Without a target-hart FENCE.I,
        # QEMU correctly keeps executing its old translation after the poke.
        self.rig.poke(pc, b"\0\0\0\0")
        self.rig.run(1, pc, {}, Priv.S)
        deadline = time.monotonic() + 3.0
        trap = None
        while time.monotonic() < deadline and trap is None:
            trap = next(
                (
                    event
                    for event in self.rig.poll_events(0.1)
                    if event.name == "trap" and event.fields["hart"] == 1
                ),
                None,
            )
        self.assertIsNotNone(trap)
        self.assertEqual(trap.fields["cause"], 2)
        self.assertEqual(trap.fields["epc"], pc)

        # Leave the shared class machine with an ordinary parked context.
        self.rig.poke(pc, SPIN)
        self.rig.run(1, pc, {}, Priv.S)
        self.rig.park(1)

    def test_an_elected_actuator_does_not_overwrite_the_parked_context(self):
        pcs = [SCRATCH + 0x700 + 0x10 * hart for hart in range(4)]
        for hart, pc in enumerate(pcs):
            self.rig.poke(pc, SPIN)
            self.rig.run(
                hart,
                pc,
                {"a0": 0xA000 + hart, "sp": 0x8190_0000 + 0x1000 * hart},
                Priv.S,
            )
        try:
            parked = self.rig.park(1)
            # With every other hart delegated, the newly parked hart may become
            # the polling actuator. Multiple watchdog epochs must not turn its
            # cargo snapshot into a snapshot of the gate's actuator loop.
            deadline = time.monotonic() + 0.3
            while time.monotonic() < deadline:
                self.rig.poll_events(0.05)
            after = self.rig.regs(1)
            self.assertEqual(after.pc, parked.pc)
            self.assertEqual(after.x[10], 0xA001)
            self.assertEqual(after.x[2], 0x8190_1000)
        finally:
            for hart in (0, 2, 3):
                self.rig.park(hart)

    def test_a_nonexistent_hart_is_refused(self):
        with self.assertRaises(VerbError) as caught:
            self.rig.run(7, SCRATCH, {}, Priv.S)
        self.assertEqual(caught.exception.reason, Nak.BAD_HART)

    def test_an_unrouted_fault_freezes_the_context(self):
        """DESIGN.md §7: the context is preserved, not killed."""
        self.rig.poke(SCRATCH + 0x380, struct.pack("<I", 0x0000_3083))  # ld x1, 0(x0)
        self.rig.run(1, SCRATCH + 0x380, {}, Priv.S)
        trap = None
        deadline = time.monotonic() + 8.0
        while trap is None and time.monotonic() < deadline:
            for ev in self.rig.poll_events(0.25):
                if ev.name == "trap":
                    trap = ev
        self.assertIsNotNone(trap, "the gate must report a fault it has no route for")
        self.assertEqual(trap.fields["hart"], 1)
        self.assertEqual(trap.fields["cause"], 5, "load access fault")
        self.assertEqual(trap.fields["tval"], 0)
        self.assertEqual(trap.fields["epc"], SCRATCH + 0x380)
        snap = trap.fields["snapshot"]
        self.assertEqual((snap.csrs["mstatus"] >> 11) & 3, int(Priv.S),
                         "snapshot CSRs must come from the frozen hart, not the port hart")
        # Still readable afterwards: that is what "frozen, not dead" means.
        self.assertEqual(self.rig.regs(1).pc, SCRATCH + 0x380)

    def test_an_ordinary_ecall_is_still_an_unrouted_fault(self):
        pc = SCRATCH + 0x390
        self.rig.poke(pc, struct.pack("<I", 0x0000_0073))
        self.rig.run(1, pc, {"a7": 0}, Priv.S)
        trap = None
        deadline = time.monotonic() + 3.0
        while trap is None and time.monotonic() < deadline:
            trap = next(
                (
                    event
                    for event in self.rig.poll_events(0.1)
                    if event.name == "trap" and event.fields["hart"] == 1
                ),
                None,
            )
        self.assertIsNotNone(trap)
        self.assertEqual(trap.fields["cause"], 9)
        self.assertEqual(trap.fields["epc"], pc)

    def test_sysreg_reads_and_writes(self):
        for hart in range(self.rig.hello().nharts):
            self.assertEqual(self.rig.sysreg("mhartid", hart=hart), hart)
        self.assertNotEqual(self.rig.sysreg("misa"), 0)
        before = self.rig.sysreg("scounteren", hart=2)
        self.assertEqual(self.rig.sysreg("scounteren", "w", 7, hart=2), 7)
        self.assertEqual(self.rig.sysreg("scounteren", hart=2), 7)
        self.rig.sysreg("scounteren", "w", before, hart=2)

        # The same mailbox path must work while the target is executing, when
        # its CSR bank is reachable only by taking an IPI on that hart.
        pc = SCRATCH + 0x3C0
        self.rig.poke(pc, SPIN)
        self.rig.run(2, pc, {}, Priv.S)
        try:
            self.assertEqual(self.rig.sysreg("mhartid", hart=2), 2)
        finally:
            self.rig.park(2)

    def test_sysreg_cannot_rewrite_the_gates_own_mechanisms(self):
        """Raw M-mode CSR access must not be another spelling of "turn off the gate"."""
        for csr in ("mstatus", "mie", "mtvec", "mscratch", "mideleg", "medeleg",
                    "pmpcfg0", "pmpaddr0"):
            with self.subTest(csr=csr), self.assertRaises(VerbError) as caught:
                self.rig.sysreg(csr, "w", 0)
            self.assertEqual(caught.exception.reason, Nak.SOVEREIGNTY)
        # Every refused write was side-effect free; the port and watchdog live.
        self.assertEqual(self.rig.sysreg("mhartid"), 0)

    def test_an_unknown_csr_is_refused_not_zero(self):
        with self.assertRaises(VerbError) as caught:
            self.rig.sysreg(0x7B0)  # dcsr: a debug CSR this gate does not name
        self.assertEqual(caught.exception.reason, Nak.BAD_ARGS)

    def test_menvcfg_is_reachable(self):
        """Added after a live operator session found it missing while building a
        stimecmp-based S-mode timer reflex (bench/results/OPERATOR-SMOKE.md).

        This only tests that the register is reachable and WARL-honest, not that
        setting STCE actually unblocks `stimecmp` on any given QEMU build. It does
        not on the build this project develops against, which is recorded as an open
        question rather than asserted here.
        """
        before = self.rig.sysreg("menvcfg")
        STCE = 1 << 63
        got = self.rig.sysreg("menvcfg", "w", before | STCE)
        self.assertEqual(got & STCE, STCE, "the write must be visible in the read-back")
        self.rig.sysreg("menvcfg", "w", before)  # leave the machine as found


class TestGatePmpCell(GateCase):
    """M3's first boundary: one hart can touch exactly one assigned RAM cell."""

    HART = 1

    def tearDown(self) -> None:
        # Every test returns the hart to the ordinary trusted world.  A denied
        # access leaves it frozen, which is still a state where this structural
        # setting may be changed.
        self.rig.sysreg("pmpshared", "w", 0, hart=self.HART)
        self.rig.sysreg("pmpio", "w", 0, hart=self.HART)
        self.rig.sysreg("pmpcell", "w", 0, hart=self.HART)

    def _install(self) -> None:
        got = self.rig.sysreg("pmpcell", "w", CELL_SETTING, hart=self.HART)
        self.assertEqual(got, CELL_SETTING)

    def _wait_for_trap(self):
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            for event in self.rig.poll_events(0.25):
                if event.name == "trap" and event.fields["hart"] == self.HART:
                    return event
        self.fail("the confined hart did not report its access fault")

    def _park_after_store(self, address: int) -> None:
        # RUN acknowledges dispatch. All three guests start with a zero
        # result and store one nonzero word before spinning. Let the guest
        # publish it before PARK, then check the exact value while parked.
        try:
            self._wait_word(address, lambda value: value != 0)
        finally:
            self.rig.park(self.HART)

    def test_allowed_memory_is_writable(self):
        code = CELL_BASE
        data = CELL_BASE + 0x100
        value = 0xCAFE_BABE_DEAD_BEEF
        self.rig.poke(code, STORE_AND_SPIN)
        self.rig.poke(data, b"\x00" * 8)
        self._install()

        self.rig.run(self.HART, code, {"a0": data, "a1": value}, Priv.S)
        self._park_after_store(data)

        self.assertEqual(struct.unpack("<Q", self.rig.peek(data, 8))[0], value)

    def test_clearing_restores_the_ordinary_world(self):
        self._install()
        self.assertEqual(self.rig.sysreg("pmpcell", "w", 0, hart=self.HART), 0)
        hello = self.rig.hello()
        self.assertEqual(TestGateRecovery.layout(self.rig, self.HART),
                         TestGateRecovery.reserved_default(hello, self.HART))

        self.rig.poke(SCRATCH, SPIN)
        self.rig.run(self.HART, SCRATCH, {}, Priv.S)
        self.rig.park(self.HART)

    def test_installed_layout_is_auditable(self):
        self._install()
        self.assertEqual(self.rig.sysreg("pmpcell", hart=self.HART), CELL_SETTING)
        self.assertEqual(self.rig.sysreg("pmpaddr0", hart=self.HART), CELL_BASE >> 2)
        self.assertEqual(
            self.rig.sysreg("pmpaddr1", hart=self.HART),
            (CELL_BASE + CELL_SIZE) >> 2,
        )
        # TOR deny / TOR RWX / TOR deny, one byte per entry.
        self.assertEqual(self.rig.sysreg("pmpcfg0", hart=self.HART) & 0xFF_FFFF, 0x08_0F_08)

    def test_a_second_non_executable_cell_can_name_mmio(self):
        code = CELL_BASE
        result = CELL_BASE + 0x100
        self.rig.poke(code, READ_IO_AND_SPIN)
        self.rig.poke(result, b"\0" * 8)
        expected = int.from_bytes(self.rig.peek(IO_BASE, 4), "little")
        self.assertNotEqual(expected, 0, "the MMIO fixture must differ from the empty result")
        self._install()
        self.assertEqual(
            self.rig.sysreg("pmpio", "w", IO_SETTING, hart=self.HART),
            IO_SETTING,
        )

        self.rig.run(
            self.HART,
            code,
            {"a0": IO_BASE, "a2": result},
            Priv.S,
        )
        self._park_after_store(result)
        self.assertEqual(int.from_bytes(self.rig.peek(result, 8), "little"), expected)
        self.assertEqual(self.rig.sysreg("pmpio", hart=self.HART), IO_SETTING)
        self.assertEqual(
            self.rig.sysreg("pmpcfg0", hart=self.HART) & 0xFF_FFFF_FFFF,
            0x08_0F_08_0B_08,
            "I/O is RW, RAM is RWX, and every unnamed interval is denied",
        )
        with self.assertRaises(VerbError) as execute_io:
            self.rig.run(self.HART, IO_BASE, {}, Priv.S)
        self.assertEqual(execute_io.exception.reason, Nak.BAD_ARGS)

    def test_a_shared_cell_is_a_third_auditable_non_executable_range(self):
        code = CELL_BASE
        self.rig.poke(code, STORE_AND_SPIN)
        self.rig.poke(SHARED_BASE, b"\0" * 8)
        self._install()
        self.rig.sysreg("pmpio", "w", IO_SETTING, hart=self.HART)
        self.assertEqual(
            self.rig.sysreg("pmpshared", "w", SHARED_SETTING, hart=self.HART),
            SHARED_SETTING,
        )

        self.rig.run(
            self.HART,
            code,
            {"a0": SHARED_BASE, "a1": 0xC0DE_CAFE},
            Priv.S,
        )
        self._park_after_store(SHARED_BASE)
        self.assertEqual(
            int.from_bytes(self.rig.peek(SHARED_BASE, 8), "little"),
            0xC0DE_CAFE,
        )
        expected_addrs = (
            IO_BASE,
            IO_BASE + IO_SIZE,
            CELL_BASE,
            CELL_BASE + CELL_SIZE,
            SHARED_BASE,
            SHARED_BASE + SHARED_SIZE,
        )
        for index, address in enumerate(expected_addrs):
            self.assertEqual(
                self.rig.sysreg(f"pmpaddr{index}", hart=self.HART),
                address >> 2,
            )
        self.assertEqual(
            self.rig.sysreg("pmpcfg0", hart=self.HART) & 0xFF_FFFF_FFFF_FFFF,
            0x08_0B_08_0F_08_0B_08,
        )

    def test_invalid_or_gate_overlapping_cells_are_refused(self):
        bad = (
            (1 << 56) | 12,  # above the RV64 PMP address width
            CELL_BASE | 11,  # smaller than the representation's 4 KiB floor
            (CELL_BASE + 0x1000) | 16,  # not aligned to its encoded 64 KiB size
            0x8000_0000 | 20,  # contains the gate
        )
        for setting in bad:
            with self.subTest(setting=setting), self.assertRaises(VerbError) as caught:
                self.rig.sysreg("pmpcell", "w", setting, hart=self.HART)
            self.assertEqual(caught.exception.reason, Nak.BAD_ARGS)
        self.assertEqual(self.rig.sysreg("pmpcell", hart=self.HART), 0)

    def test_run_cannot_start_outside_the_cell(self):
        self._install()
        before = self.rig.regs(self.HART)
        with self.assertRaises(VerbError) as caught:
            self.rig.run(
                self.HART,
                SCRATCH,
                {"a0": 0xBAD0_BAD0, "sp": CELL_BASE + CELL_SIZE},
                Priv.S,
            )
        self.assertEqual(caught.exception.reason, Nak.BAD_ARGS)
        self.assertEqual(
            self.rig.regs(self.HART),
            before,
            "a refused RUN must not corrupt the parked continuation",
        )

    def test_store_outside_the_cell_freezes_with_evidence(self):
        code = CELL_BASE
        outside = CELL_BASE + CELL_SIZE
        self.rig.poke(code, STORE_AND_SPIN)
        self._install()

        self.rig.run(self.HART, code, {"a0": outside, "a1": 0xBAD}, Priv.S)
        trap = self._wait_for_trap()

        self.assertEqual(trap.fields["cause"], 7, "store/AMO access fault")
        self.assertEqual(trap.fields["tval"], outside)
        self.assertEqual(trap.fields["epc"], code)
        self.assertEqual(self.rig.sysreg("pmpcell", hart=self.HART), CELL_SETTING)

    def test_a_running_hart_cannot_have_its_boundary_moved(self):
        code = CELL_BASE
        self.rig.poke(code, SPIN)
        self._install()
        self.rig.run(self.HART, code, {}, Priv.S)
        try:
            with self.assertRaises(VerbError) as caught:
                self.rig.sysreg("pmpcell", "w", 0, hart=self.HART)
            self.assertEqual(caught.exception.reason, Nak.HART_RUNNING)
        finally:
            self.rig.park(self.HART)


@needs_qemu
@needs_gate
@unittest.skipUnless(os.path.exists(REFLEX), "build recipes/ecall-reflex first")
class TestGateRoute(unittest.TestCase):
    """Its own machine: binding `stvec` changes the machine for everyone."""

    def setUp(self) -> None:
        img = ElfImage.from_file(REFLEX)
        self.rig = GatePortRig.launch(GatePortConfig(kernel=GATE))
        self.sym = img.symbols
        for paddr, data in img.load_plan():
            self.rig.poke_chunked(paddr, data)

    def tearDown(self) -> None:
        self.rig.close()

    def test_a_direct_route_puts_the_reflex_on_the_metal(self):
        """The measured form of §4's "with the gate not on the path"."""
        self.rig.route(vec_exc(9), RouteTarget.direct(self.sym["_reflex"], Priv.S))
        self.assertEqual(self.rig.sysreg("medeleg") & (1 << 9), 1 << 9)
        self.assertEqual(self.rig.sysreg("stvec"), self.sym["_reflex"])

        before = struct.unpack("<Q", self.rig.peek(self.sym["COUNTER"], 8))[0]
        self.rig.run(1, self.sym["_caller"], {}, Priv.S)
        gate_frames = 0
        t0 = time.monotonic()
        while time.monotonic() - t0 < 0.6:
            for ev in self.rig.poll_events(0.15):
                gate_frames += 1
                self.assertNotEqual(ev.name, "trap", "a delegated ecall must not reach the gate")
        served = struct.unpack("<Q", self.rig.peek(self.sym["COUNTER"], 8))[0] - before
        self.rig.park(1)

        self.assertGreater(served, 100_000, "the reflex should run at hardware speed")
        self.assertLess(gate_frames / served, 1e-4,
                        "the gate must not be on the path once the vector is bound")

    def test_a_second_direct_route_to_a_different_pc_is_refused(self):
        """RISC-V has one `stvec`; the gate does not grow a demux table (§9.4)."""
        self.rig.route(vec_exc(9), RouteTarget.direct(self.sym["_reflex"], Priv.S))
        with self.assertRaises(VerbError) as caught:
            self.rig.route(vec_exc(8), RouteTarget.direct(self.sym["_reflex"] + 4, Priv.S))
        self.assertEqual(caught.exception.reason, Nak.BAD_ARGS)
        # The same entry point for a second vector is fine: the reflex demuxes.
        self.rig.route(vec_exc(8), RouteTarget.direct(self.sym["_reflex"], Priv.S))

    def test_releasing_every_direct_route_lets_a_reflex_move(self):
        """A reflex must be relocatable, or the heal loop cannot heal by moving it.

        If the first DIRECT route pinned the machine's single `stvec` for the rest
        of its life, the operator could hand every vector back to the port and still
        not install a reflex anywhere else. DESIGN.md §5.3's heal loop is "reflex
        faults -> mind diagnoses -> patches -> reinstalls", and M3's exit criterion
        is an autonomous heal in under five minutes. The one-`stvec` argument
        justifies refusing two *simultaneous* entry points; it does not justify
        refusing to ever change the one.
        """
        first = self.sym["_reflex"]
        second = self.sym["_reflex"] + 4
        self.rig.route(vec_exc(9), RouteTarget.direct(first, Priv.S))
        self.assertEqual(self.rig.sysreg("stvec"), first)
        # While it is bound, a different entry point is still refused.
        with self.assertRaises(VerbError):
            self.rig.route(vec_exc(8), RouteTarget.direct(second, Priv.S))
        # Hand the vector back, and the entry point is free again.
        self.rig.route(vec_exc(9), RouteTarget.port())
        self.rig.route(vec_exc(9), RouteTarget.direct(second, Priv.S))
        self.assertEqual(self.rig.sysreg("stvec"), second)

    def test_a_direct_route_at_machine_mode_is_refused(self):
        with self.assertRaises(VerbError) as caught:
            self.rig.route(vec_exc(9), RouteTarget(schema.RouteKind.DIRECT,
                                                   self.sym["_reflex"], Priv.M))
        self.assertEqual(caught.exception.reason, Nak.SOVEREIGNTY)

    def test_a_direct_route_cannot_claim_u_mode_and_enter_s_mode(self):
        with self.assertRaises(VerbError) as caught:
            self.rig.route(vec_exc(9), RouteTarget.direct(self.sym["_reflex"], Priv.U))
        self.assertEqual(caught.exception.reason, Nak.BAD_ARGS)

    def test_releasing_one_plic_source_keeps_the_other_delegated(self):
        pc = self.sym["_reflex"]
        self.rig.route(vec_plic(11), RouteTarget.direct(pc, Priv.S))
        self.rig.route(vec_plic(12), RouteTarget.direct(pc, Priv.S))
        self.rig.route(vec_plic(11), RouteTarget.port())
        self.assertNotEqual(self.rig.sysreg("mideleg") & (1 << schema.IRQ_S_EXT), 0)

        # The raw SEI vector is another spelling of the same delegation bit.
        self.rig.route(vec_irq(schema.IRQ_S_EXT), RouteTarget.direct(pc, Priv.S))
        self.rig.route(vec_plic(12), RouteTarget.port())
        self.assertNotEqual(self.rig.sysreg("mideleg") & (1 << schema.IRQ_S_EXT), 0)
        self.rig.route(vec_plic(12), RouteTarget.direct(pc, Priv.S))
        self.rig.route(vec_irq(schema.IRQ_S_EXT), RouteTarget.port())
        self.assertNotEqual(self.rig.sysreg("mideleg") & (1 << schema.IRQ_S_EXT), 0)
        self.rig.route(vec_plic(12), RouteTarget.port())
        self.assertEqual(self.rig.sysreg("mideleg") & (1 << schema.IRQ_S_EXT), 0)

    def test_supervisor_route_may_only_be_narrowed_by_the_operator(self):
        source = 11
        rig = self.rig
        rig.route(vec_plic(source), RouteTarget.direct(self.sym["_reflex"], Priv.S))
        first = 0x0C00_2000
        supervisor = first + 0x80
        other = supervisor + 0x100
        before = rig.peek(supervisor, 4)
        bit = 1 << source
        self.assertTrue(int.from_bytes(before, "little") & bit)
        rig.poke(supervisor, before)
        rig.poke(supervisor, bytes(4))
        self.assertEqual(rig.peek(supervisor, 4), bytes(4))
        self.assertTrue(int.from_bytes(rig.peek(other, 4), "little") & bit)
        for addr, data in ((supervisor, before), (first, bytes(4)), (supervisor + 1, bytes(4)),
                           (supervisor, bytes(8)), (supervisor, bytes(1))):
            with self.subTest(addr=addr, length=len(data)), self.assertRaises(VerbError) as why:
                rig.poke(addr, data)
            self.assertEqual(why.exception.reason, Nak.SOVEREIGNTY)
        self.assertEqual(rig.peek(supervisor, 4), bytes(4))

    def test_a_full_route_table_refuses_before_touching_hardware(self):
        pc = self.sym["_reflex"]
        for cause in range(64):
            self.rig.route(vec_exc(cause), RouteTarget.direct(pc, Priv.S))
        for source in range(1, 33):
            self.rig.route(vec_plic(source), RouteTarget.direct(pc, Priv.S))

        # Hart 0 S-mode PLIC enable word containing source 33.
        enable = 0x0C00_0000 + 0x2000 + 0x80 + 4
        before = struct.unpack("<I", self.rig.peek(enable, 4))[0]
        self.assertEqual(before & (1 << 1), 0)
        with self.assertRaises(VerbError) as caught:
            self.rig.route(vec_plic(33), RouteTarget.direct(pc, Priv.S))
        self.assertEqual(caught.exception.reason, Nak.OUT_OF_RANGE)
        after = struct.unpack("<I", self.rig.peek(enable, 4))[0]
        self.assertEqual(after & (1 << 1), 0,
                         "a refused route must not enable its PLIC source")


@needs_qemu
@needs_gate
@unittest.skipUnless(os.path.exists(os.path.join(REPO, "build", "recipes", "rtc-tick.elf")),
                     "build recipes/rtc-tick first")
class TestGateDeviceInterrupt(unittest.TestCase):
    """A *device* interrupt entering installed code, with the gate off the path.

    `TestGateRoute` proves hardware delegation using an exception, which isolates
    the property but routes nothing through the interrupt controller. This class
    binds PLIC source 11 — the goldfish RTC `virt` has anyway — so the whole path is
    exercised: RTC alarm → PLIC → `mideleg(SEIE)` → `stvec` → reflex → `sret`.

    Without it, `route(vec_plic(n), DIRECT)` is code in the trusted base that
    nothing runs: `vec_plic` appears in no other test.

    Its own machine: binding `stvec` changes the machine for everyone.
    """

    HART = 1
    PERIOD_NS = 20_000_000

    def setUp(self) -> None:
        self.rig = GatePortRig(GatePortConfig(kernel=GATE))
        self.addCleanup(self.rig.close)
        self.rig._dec = self.wire = GoldenWire()
        h = self.rig.hello()
        blob = self.rig.peek_chunked(
            h.dtb_addr, int.from_bytes(self.rig.peek(h.dtb_addr, 8)[4:8], "big"))
        devices = Dtb.parse(blob).summary()["devices"]
        rtc = next(d for d in devices if "google,goldfish-rtc" in d["compatible"])
        plic = next(d for d in devices if "riscv,plic0" in d["compatible"])
        self.rtc, self.irq = rtc["reg"][0][0], rtc["interrupts"][0]
        self.plic = plic["reg"][0][0]
        img = ElfImage.from_file(os.path.join(REPO, "build", "recipes", "rtc-tick.elf"))
        self.sym = img.symbols
        for paddr, data in img.load_plan():
            self.rig.poke_chunked(paddr, data)

    def _arm(self) -> None:
        """Everything the mind does before the reflex exists as far as hardware
        is concerned: the arithmetic, the config, and the first alarm."""
        claim = self.plic + 0x20_0000 + 0x1000 * (2 * self.HART + 1) + 4
        self.rig.poke(self.sym["CONFIG"],
                      struct.pack("<QQQQ", claim, self.rtc, self.PERIOD_NS, 0))
        self.rig.poke(self.rtc + 0x10, struct.pack("<I", 1))  # IRQ_ENABLED
        lo = struct.unpack("<I", self.rig.peek(self.rtc + 0x00, 4))[0]
        hi = struct.unpack("<I", self.rig.peek(self.rtc + 0x04, 4))[0]
        nxt = (lo | (hi << 32)) + self.PERIOD_NS
        self.rig.poke(self.rtc + 0x0C, struct.pack("<I", nxt >> 32))
        self.rig.poke(self.rtc + 0x08, struct.pack("<I", nxt & 0xFFFF_FFFF))

    def _ticks(self) -> int:
        return struct.unpack("<Q", self.rig.peek(self.sym["CONFIG"] + 24, 8))[0]

    def test_a_device_interrupt_reaches_the_reflex_and_not_the_gate(self):
        self._arm()
        self.rig.route(self.irq + 256, RouteTarget.direct(self.sym["_rtc_reflex"], Priv.S))
        self.assertEqual(self.rig.sysreg("mideleg") & (1 << 9), 1 << 9,
                         "the external interrupt must be delegated to S-mode")
        self.rig.run(self.HART, self.sym["_rtc_idle"], {}, Priv.S)

        irqs = traps = 0
        t0 = time.monotonic()
        while time.monotonic() - t0 < 1.5:
            for ev in self.rig.poll_events(0.2):
                irqs += ev.name == "irq"
                traps += ev.name == "trap"
        elapsed = time.monotonic() - t0
        served = self._ticks()
        self.rig.park(self.HART)

        expected = elapsed / (self.PERIOD_NS / 1e9)
        self.assertGreater(served, expected * 0.5,
                           f"only {served} interrupts in {elapsed:.1f}s; the reflex is "
                           "not re-arming the alarm")
        self.assertEqual(irqs, 0, "a delegated PLIC source must not reach the gate")
        self.assertEqual(traps, 0, "and must not fault")

    def test_handing_the_source_back_to_the_port_makes_the_gate_see_it(self):
        """The other half of `route`: `PORT` means the gate claims it and says so.

        Same device, same wire, opposite decision — which is what makes it evidence
        that the DIRECT case was really bypassing the gate rather than the device
        simply not firing.
        """
        self._arm()
        self.rig.route(self.irq + 256, RouteTarget.port())
        irqs = []
        t0 = time.monotonic()
        while time.monotonic() - t0 < 2.0 and not irqs:
            for ev in self.rig.poll_events(0.2):
                if ev.name == "irq":
                    irqs.append(ev)
        self.assertTrue(irqs, "a source routed to the port must arrive as an irq event")
        self.assertEqual(irqs[0].fields["n"], self.irq)
        hart = irqs[0].fields["hart"]
        self.assertIn(hart, range(self.rig.hello().nharts))
        self.assertEqual(self.wire.events[schema.Event.IRQ],
                         self.wire.expected("evt_irq", (4, "I", hart)))


class TestGateAccessWidth(GateCase):
    """MMIO at the width the address implies, not always a byte.

    `peek`/`poke` were byte-at-a-time, on the reasoning that some MMIO registers
    fault on the wrong width. True, and backwards for the device that found it:
    QEMU's goldfish RTC accepts *only* 4-byte accesses, so `poke` of its
    IRQ_ENABLED register faulted and the mind could not arm the one interrupting
    device on the machine. DESIGN.md §4 calls these verbs the MMIO path; a path
    that cannot reach half the devices is not one.
    """

    def test_a_word_only_device_register_is_reachable(self):
        h = self.rig.hello()
        blob = self.rig.peek_chunked(
            h.dtb_addr, int.from_bytes(self.rig.peek(h.dtb_addr, 8)[4:8], "big"))
        rtc = next(d for d in Dtb.parse(blob).summary()["devices"]
                   if "google,goldfish-rtc" in d["compatible"])["reg"][0][0]
        # 4-aligned, 4 bytes: a word access, and the only kind this device accepts.
        self.rig.poke(rtc + 0x10, struct.pack("<I", 1))
        self.assertEqual(struct.unpack("<I", self.rig.peek(rtc + 0x10, 4))[0], 1)

    def test_a_byte_request_is_still_a_byte_access(self):
        """The 16550 has byte registers; a 1-byte request must stay 1 byte."""
        self.assertEqual(len(self.rig.peek(0x1000_0005, 1)), 1)

    def test_ram_round_trips_at_every_width(self):
        for off, payload in ((0, b"\x11"), (2, b"\x22\x33"),
                             (4, b"\x44\x55\x66\x77"),
                             (8, bytes(range(8))), (16, bytes(range(24)))):
            with self.subTest(width=len(payload)):
                self.rig.poke(SCRATCH + 0x600 + off, payload)
                self.assertEqual(self.rig.peek(SCRATCH + 0x600 + off, len(payload)),
                                 payload)

    def test_an_unaligned_request_falls_back_rather_than_faulting(self):
        self.rig.poke(SCRATCH + 0x681, b"\xaa\xbb\xcc")
        self.assertEqual(self.rig.peek(SCRATCH + 0x681, 3), b"\xaa\xbb\xcc")


class TestGateProtocol(GateCase):
    def test_an_unknown_verb_is_naked_with_its_tag(self):
        tag = self.rig._send(Verb.PEEK, b"")  # tag is what we check; op is replaced below
        del tag
        raw = codec.encode_frame(Kind.CMD, 0x7E, 0xABCD_1234, b"")
        self.rig._sock.sendall(raw)
        frames = []
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not frames:
            frames = [f for f in self.rig._pump(0.2) if f.tag == 0xABCD_1234]
        self.assertTrue(frames, "an unanswered tag is a hung mind")
        self.assertEqual(frames[0].kind, Kind.NAK)
        self.assertEqual(frames[0].op, Nak.UNKNOWN_VERB)

    def test_the_gate_resynchronises_past_garbage(self):
        """A real serial line loses bytes; the decoder must hunt for the next magic."""
        self.rig._sock.sendall(b"\x00\xff" * 32 + b"PXPT" + b"\x01" * 7)
        # A perfectly good verb, immediately after nonsense.
        self.assertEqual(len(self.rig.peek(0x1000, 8)), 8)

    def test_a_truncated_frame_does_not_wedge_the_decoder(self):
        good = codec.encode_frame(Kind.CMD, int(Verb.PEEK), 0x11,
                                  codec.encode_cmd(Verb.PEEK, addr=0x1000, length=4))
        self.rig._sock.sendall(good[:12])  # header cut in half, never completed
        time.sleep(0.2)
        self.rig._sock.sendall(good[12:])  # ... and then finished
        self.assertEqual(len(self.rig.peek(0x1000, 8)), 8)

    def test_every_golden_command_frame_crosses_the_wire(self):
        """Send tests/data/golden_frames.json commands and match serial response bytes."""
        rig = GatePortRig(GatePortConfig(kernel=GATE, keepalive_s=0, liveness_factor=0))
        self.addCleanup(rig.close)
        rig._dec = wire = GoldenWire()
        rig.hello()
        cases = {c["name"]: c for c in json.loads(golden.GOLDEN_PATH.read_text())}
        pending = {name for name, c in cases.items() if c["kind"] == "cmd"}

        def send(name, answer=None):
            command = "cmd_" + name
            pending.remove(command)
            before = len(wire.replies)
            rig._sock.sendall(bytes.fromhex(cases[command]["hex"]))
            deadline = time.monotonic() + 4
            while len(wire.replies) == before and time.monotonic() < deadline:
                rig._pump(0.1)
            expected = bytes.fromhex(cases[answer or "reply_" + name]["hex"])
            self.assertEqual(wire.replies[before:], [expected], command)

        def event(kind):
            deadline = time.monotonic() + 3
            while kind not in wire.events and time.monotonic() < deadline:
                rig._pump(0.1)
            self.assertIn(kind, wire.events)
            return wire.events[kind]

        symbols = ElfImage.from_file(GATE).symbols
        gate_len = symbols["__gate_end"] - symbols["__gate_start"]
        self.assertEqual(event(schema.Event.HELLO),
                         wire.expected("evt_hello", (24, "Q", gate_len)))
        tick = event(schema.Event.TICK)
        count, = struct.unpack_from("<Q", tick, schema.HEADER_LEN)
        self.assertGreater(count, 0)
        self.assertEqual(tick, wire.expected("evt_tick", (0, "Q", count)))

        send("regs")
        send("regs_hart3")
        send("poke_gate", "nak_gate_range")
        send("peek_high_addr", "nak_peek_high_addr")
        send("poke_empty")
        send("peek_empty")
        send("poke_max")
        send("peek_max_payload")
        rig.poke(SCRATCH + 0x3000, golden.HELLO_LINE)
        send("peek")
        send("poke")
        self.assertEqual(rig.peek(SCRATCH, 16), struct.pack("<I", 0x73) + golden.pattern(12))
        send("run_no_sets", "nak_run_no_sets")
        send("run")
        self.assertEqual(event(schema.Event.TRAP), wire.expected("evt_run_trap"))
        send("regs_frozen")
        send("park")
        rig.poke(SCRATCH + 0x1000, SPIN)
        send("run_u_mode")
        snap = rig.park(3)
        self.assertEqual((snap.pc, snap.priv), (SCRATCH + 0x1000, Priv.U))

        send("route_direct")
        self.assertEqual(rig.sysreg("stvec"), SCRATCH)
        self.assertTrue(rig.sysreg("mideleg") & (1 << schema.IRQ_S_EXT))
        send("route_port")
        self.assertFalse(rig.sysreg("mideleg") & (1 << schema.IRQ_S_EXT))
        for name, vec, pc, csr in (
            ("route_exception", vec_exc(5), SCRATCH + 0x1000, "medeleg"),
            ("route_timer", vec_irq(5), SCRATCH + 0x2000, "mideleg"),
        ):
            send(name)
            self.assertEqual(rig.sysreg("stvec"), pc)
            self.assertTrue(rig.sysreg(csr) & (1 << 5))
            rig.route(vec, RouteTarget.port())
        send("tick_min")
        send("tick_max")
        send("tick_default")
        send("sysreg_write")
        send("sysreg_read")

        rig.poke_chunked(CELL_BASE, golden.IMAGE)
        send("prepare")
        send("activate")
        self.assertEqual(rig.sysreg("phase"), 2)
        self.assertEqual(rig.sysreg("pmpcell", hart=2), CELL_BASE | 12)
        send("ack")
        send("finalize")
        self.assertEqual(rig.sysreg("authority"), 1)
        send("prepare_grant")
        self.assertEqual(pending, set())

    def test_a_bad_crc_frame_is_ignored_and_the_next_one_works(self):
        frame = bytearray(codec.encode_frame(Kind.CMD, int(Verb.PEEK), 0x22,
                                             codec.encode_cmd(Verb.PEEK, addr=0x1000, length=4)))
        frame[16] ^= 0xFF  # corrupt the CRC
        self.rig._sock.sendall(bytes(frame))
        self.assertEqual(len(self.rig.peek(0x1000, 8)), 8)


class TestGateTransition(GateCase):
    """The first concrete M5 slice: one hashed, PMP-confined successor cell."""

    def setUp(self):
        # Transition generations are intentionally monotonic until reset. Each
        # test gets a boot world so its expected identities are self-contained.
        self.rig.reset()

    # Allow two guest seconds for the host's provisional reads and ACK, as
    # in the port-hart handoff. A descheduled runner can miss a 100 ms lease.
    def _stage(self, generation: int, code: bytes, deadline_us: int = 2_000_000,
               size: int = CELL_SIZE, hart: int = 2):
        capsule = ContinuationCapsule(
            predecessor_generation=0,
            successor_generation=generation,
            next_commit=23,
            sections=(
                CapsuleSection(CapsuleKind.OBLIGATIONS, 1, b'["continue"]'),
                CapsuleSection(CapsuleKind.PENDING_EVENTS, 1, b"[]"),
                CapsuleSection(CapsuleKind.DEVICE_CONTINUATIONS, 1, b"[]"),
                CapsuleSection(CapsuleKind.LEDGER, 1, b'{"next_commit":23}'),
            ),
        ).encode()
        image = bytearray(size)
        entry = 0x100
        capsule_offset = 0x800
        image[entry:entry + len(code)] = code
        image[capsule_offset:capsule_offset + len(capsule)] = capsule
        self.rig.poke_chunked(CELL_BASE, bytes(image))
        descriptor = WorldDescriptor(
            generation=generation,
            cell=CELL_BASE | (size.bit_length() - 1),
            pc=CELL_BASE + entry,
            sp=CELL_BASE + size,
            capsule_addr=CELL_BASE + capsule_offset,
            capsule_len=len(capsule),
            cell_hash=hashlib.sha256(image).digest(),
            deadline_us=deadline_us,
            hart=hart,
            priv=Priv.S,
        )
        return descriptor, capsule

    def _wait_rollback(self, hart: int, expected_cell: int):
        # The guest starts its deadline after capture and hashing. Host time
        # since ACTIVATE cannot tell us whether restoration finished.
        deadline = time.monotonic() + 6
        while (phase := self.rig.sysreg("phase")) != 0:
            self.assertEqual(phase, 2, "expected provisional until rollback")
            if time.monotonic() >= deadline:
                self.fail(f"hart {hart} still provisional after 6 s")
            time.sleep(0.01)
        self.assertEqual(self.rig.sysreg("authority"), 0)
        self.assertEqual(self.rig.sysreg("pmpcell", hart=hart), expected_cell)

    def _wait_running_mask(self, expected: int):
        # Only a fresh heartbeat can witness the harts after the last verb.
        self.rig.poll_events(0)
        last = None
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            for event in self.rig.poll_events(0.05):
                if event.name == "tick":
                    last = event.fields["running_mask"]
                    if last == expected:
                        return
        self.fail(f"no heartbeat with running mask {expected:#x} (last {last})")

    def test_rollback_restores_the_supervisor_bank_on_the_successor_hart(self):
        for csr in ("phase", "authority"):
            self.assertEqual(self.rig.sysreg(csr), 0)
            with self.assertRaises(VerbError) as forbidden:
                self.rig.sysreg(csr, "w", 1)
            self.assertEqual(forbidden.exception.reason, Nak.SOVEREIGNTY)
        identity = self.rig.prepare()
        self.assertEqual(self.rig.sysreg("phase"), 1)
        descriptor, _ = self._stage(identity.generation, PUBLISH_GENERATION)
        # A parked hart's last sysreg write can be newer than its trap frame.
        # A successor must start in bare mode even when replacing an Sv39 world.
        values = {"stvec": SCRATCH, "sscratch": 0xBEEF, "sepc": SCRATCH + 4,
                  "sstatus": 1 << 18, "scounteren": 2, "scause": 5, "stval": 0x1234,
                  "satp": 8 << 60 | SCRATCH >> 12}
        accepted = {reg: self.rig.sysreg(reg, "w", value, hart=2)
                    for reg, value in values.items()}
        self.assertEqual(accepted["satp"], values["satp"])
        self.rig.activate(identity.capability, descriptor)
        self._wait_word(CELL_BASE, lambda value: value == identity.generation)
        self.assertEqual(self.rig.sysreg("phase"), 2)
        self.assertEqual(self.rig.sysreg("authority"), identity.generation)
        for reg in ("stvec", "sscratch", "satp"):
            self.assertEqual(self.rig.sysreg(reg, hart=2), 0, reg)
        self._wait_rollback(2, 0)
        self.assertEqual({reg: self.rig.sysreg(reg, hart=2) for reg in values}, accepted)

    def test_provisional_cells_must_be_ram_before_hash_or_install(self):
        identity = self.rig.prepare()
        descriptor, _ = self._stage(identity.generation, SPIN, deadline_us=1_000_000)
        for base in (IO_BASE, 0x0C20_5000, 0xC000_0000):
            for bad in (replace(descriptor, shared_cell=base | 12),
                        replace(descriptor, cell=base | 12, pc=base, sp=base + 4096,
                                capsule_addr=base + 128)):
                with self.subTest(cell=bad.cell, shared=bad.shared_cell):
                    with self.assertRaises(VerbError) as caught:
                        self.rig.activate(identity.capability, bad)
                    self.assertEqual((caught.exception.reason, caught.exception.detail),
                                     (Nak.BAD_ARGS, base | 12))
                    self.assertEqual(self.rig.sysreg("pmpcell", hart=2), 0)
        # Validation is before the one-shot identity is consumed.
        self.rig.activate(identity.capability, descriptor)
        self.rig.ack(identity.generation)
        self.rig.finalize(identity.generation)

    def test_port_requires_exclusive_live_ram_and_exact_auxiliary_transfer(self):
        identity = self.rig.prepare()
        descriptor, _ = self._stage(identity.generation, SPIN, deadline_us=1_000_000)
        self.rig.poke(SCRATCH, SPIN)
        # A spinning hart can answer ACTIVATE from its timer trap with BUSY
        # before ownership is examined. Give the actuator the first request.
        self.assertEqual(self.rig.tick(schema.TICK_MAX_US), schema.TICK_MAX_US)
        for cell, pc in ((0, SCRATCH), (CELL_SETTING, descriptor.pc)):
            self.rig.sysreg("pmpcell", "w", cell, hart=3)
            self.rig.run(3, pc, {}, Priv.S)
            with self.assertRaises(VerbError) as conflict:
                self.rig.activate(identity.capability, descriptor)
            self.assertEqual((conflict.exception.reason, conflict.exception.detail),
                             (Nak.BAD_ARGS, 3))
            self.assertEqual(self.rig.park(3).pc, pc)
        self.rig.sysreg("pmpcell", "w", SCRATCH | 16, hart=2)
        self.rig.sysreg("pmpshared", "w", SHARED_SETTING, hart=2)
        self.rig.run(2, SCRATCH, {}, Priv.S)
        with self.assertRaises(VerbError) as partial:
            self.rig.activate(identity.capability, replace(descriptor, shared_cell=SHARED_BASE | 12))
        self.assertEqual((partial.exception.reason, partial.exception.detail), (Nak.BAD_ARGS, 2))
        self.rig.activate(identity.capability, replace(descriptor, shared_cell=SHARED_SETTING))
        self.rig.ack(identity.generation)
        self.rig.finalize(identity.generation)
        self.assertEqual(self.rig.sysreg("pmpshared", hart=2), SHARED_SETTING)
        self.assertEqual(self.rig.sysreg("authority"), identity.generation)

    def test_park_from_busy_machine_then_hash_rollback_leaves_stack_margin(self):
        symbols = ElfImage.from_file(GATE).symbols
        size, top = symbols["STACK_SIZE"], symbols["__stack_top"]
        self.assertEqual(top - symbols["__stack_bottom"], symbols["MAX_HARTS"] * size)
        self.assertGreaterEqual(size, 8192)
        identity = self.rig.prepare()
        descriptor, _ = self._stage(identity.generation, SPIN)
        for hart in range(4):
            pc = SCRATCH + hart * 4096
            self.rig.poke(pc, SPIN)
            self.rig.sysreg("pmpcell", "w", pc | 12, hart=hart)
        # RUN arms this hart's next timer. Give 0..2 long first periods, then
        # let 3 take the normal 100 ms watchdog. Otherwise a timer on 0..2 can
        # take ACTIVATE and correctly refuse it as BUSY even after 3 parks.
        self.assertEqual(self.rig.tick(schema.TICK_MAX_US), schema.TICK_MAX_US)
        for hart in range(3):
            self.rig.run(hart, SCRATCH + hart * 4096, {}, Priv.S)
        self.assertEqual(self.rig.tick(schema.TICK_DEFAULT_US), schema.TICK_DEFAULT_US)
        self.rig.run(3, SCRATCH + 3 * 4096, {}, Priv.S)
        # There is no actuator. The timer path must take and answer this park.
        self._wait_running_mask(0b1111)
        self.assertEqual(self.rig.park(3).pc, SCRATCH + 3 * 4096)
        # A self-park replies from the trap before returning to the actuator.
        self._wait_running_mask(0b0111)
        with self.assertRaises(VerbError) as mismatch:
            self.rig.activate(identity.capability, replace(descriptor, cell_hash=bytes(32)))
        self.assertEqual(mismatch.exception.reason, Nak.HASH_MISMATCH)
        self.assertEqual(mismatch.exception.detail, int.from_bytes(descriptor.cell_hash[:8], "little"))
        self._wait_running_mask(0b0111)
        for hart in range(3):
            self.assertEqual(self.rig.park(hart).pc, SCRATCH + hart * 4096)
        for hart in range(4):
            self.assertEqual(self.rig.peek(top - (hart + 1) * size, 1024), bytes(1024), hart)

    def test_acknowledged_successor_keeps_capsule_and_releases_predecessor(self):
        identity = self.rig.prepare()
        self.assertEqual((identity.generation, identity.capability), (1, 1))
        descriptor, capsule = self._stage(identity.generation, PUBLISH_GENERATION)

        self.rig.activate(identity.capability, descriptor)
        self.assertEqual(
            self._wait_word(CELL_BASE, lambda value: value == identity.generation),
            identity.generation,
        )
        self.assertEqual(
            self.rig.peek(descriptor.capsule_addr, descriptor.capsule_len),
            capsule,
            "the successor received semantic state without the gate rewriting it",
        )
        self.assertEqual(
            ContinuationCapsule.decode(capsule).next_commit,
            23,
            "the external-effect sequence floor crossed the transition",
        )
        self.assertEqual(self.rig.sysreg(0x7C0, hart=2), CELL_SETTING)

        with self.assertRaises(VerbError) as provisional_poke:
            self.rig.poke(SCRATCH, b"\x5a")
        self.assertEqual(provisional_poke.exception.reason, Nak.BAD_STATE)
        self.rig.ack(identity.generation)
        with self.assertRaises(VerbError) as acknowledged_poke:
            self.rig.poke(SCRATCH, b"\x5a")
        self.assertEqual(acknowledged_poke.exception.reason, Nak.BAD_STATE)
        self.rig.finalize(identity.generation)
        self.rig.poke(SCRATCH, b"\x5a")
        self.assertEqual(self.rig.peek(SCRATCH, 1), b"\x5a")
        with self.assertRaises(VerbError) as duplicate:
            self.rig.finalize(identity.generation)
        self.assertEqual(duplicate.exception.reason, Nak.BAD_STATE)

    def test_timeout_restores_progress_and_consumes_the_failed_generation(self):
        counter = SCRATCH + 0x1000
        self.rig.poke(SCRATCH, COUNT_FOREVER)
        self.rig.poke(counter, b"\0" * 8)
        self.rig.sysreg("pmpcell", "w", SCRATCH | 16, hart=2)
        self.rig.run(2, SCRATCH, {"a0": counter, "a1": 0}, Priv.S)
        before = self._wait_word(counter, lambda value: value > 100)

        identity = self.rig.prepare()
        descriptor, _ = self._stage(identity.generation, SPIN)
        self.rig.activate(identity.capability, descriptor)
        # The predecessor also ran during staging. Its last value while
        # suspended is the baseline for progress after the rollback.
        frozen = int.from_bytes(self.rig.peek(counter, 8), "little")
        self.assertGreaterEqual(frozen, before)
        self._wait_running_mask(1 << 2)
        with self.assertRaises(VerbError) as still_provisional:
            self.rig.poke(SCRATCH, b"\x5a")
        self.assertEqual((still_provisional.exception.reason, still_provisional.exception.detail),
                         (Nak.BAD_STATE, 2))
        self.assertEqual(int.from_bytes(self.rig.peek(counter, 8), "little"), frozen)
        self._wait_rollback(2, SCRATCH | 16)
        after = self._wait_word(counter, lambda value: value > frozen)
        self.assertGreater(after, frozen, "the exact predecessor context resumed")

        with self.assertRaises(VerbError) as late_ack:
            self.rig.ack(identity.generation)
        self.assertEqual(late_ack.exception.reason, Nak.BAD_STATE)
        replacement = self.rig.prepare()
        self.assertEqual(replacement.generation, identity.generation + 1)
        self.assertEqual(replacement.capability, identity.capability + 1)

    def test_hash_mismatch_restores_running_phase_and_consumes_identity(self):
        identity = self.rig.prepare()
        descriptor, _ = self._stage(identity.generation, SPIN)
        corrupted = replace(
            descriptor,
            cell_hash=bytes([descriptor.cell_hash[0] ^ 1]) + descriptor.cell_hash[1:],
        )

        with self.assertRaises(VerbError) as mismatch:
            self.rig.activate(identity.capability, corrupted)
        self.assertEqual(mismatch.exception.reason, Nak.HASH_MISMATCH)

        replacement = self.rig.prepare()
        self.assertEqual(replacement.generation, identity.generation + 1)
        self.assertEqual(replacement.capability, identity.capability + 1)

    def test_an_s_mode_constructor_can_invoke_the_final_handoff(self):
        self.rig.sysreg("pmpcell", "w", BUILDER_SETTING, hart=1)
        self.rig.sysreg("pmpio", "w", IO_SETTING, hart=1)
        identity = self.rig.prepare(constructor=1)
        expected_io = int.from_bytes(self.rig.peek(IO_BASE, 4), "little")
        descriptor, _ = self._stage(identity.generation, LOCAL_ACK_AND_READ)
        descriptor = replace(descriptor, io_cell=IO_SETTING)
        code_addr = RECOVERY_BASE
        descriptor_addr = RECOVERY_BASE + 0x1000
        self.rig.poke(descriptor_addr, descriptor.encode())
        self.rig.poke(code_addr, LOCAL_BECOME)

        self.rig.run(1, code_addr, {
            "a0": identity.capability,
            "a1": descriptor_addr,
            "a2": len(descriptor.encode()),
            "a3": RECOVERY_SETTING,
            "sp": RECOVERY_BASE + CELL_SIZE,
            "a7": LOCAL_BECOME_MAGIC,
        }, Priv.S)
        self.assertEqual(
            self._wait_word(CELL_BASE + 8, lambda value: value == expected_io),
            expected_io,
            "successor touched MMIO only after its local acknowledgement returned",
        )
        self.assertEqual(self.rig.sysreg("pmpio", hart=2), IO_SETTING)
        with self.assertRaises(VerbError) as duplicate_ack:
            self.rig.ack(identity.generation)
        self.assertEqual(duplicate_ack.exception.reason, Nak.BAD_STATE)
        self.rig.finalize(identity.generation)

    def test_provisional_successor_cannot_touch_descriptor_io(self):
        identity = self.rig.prepare()
        descriptor, _ = self._stage(identity.generation, READ_LITERAL_IO)
        descriptor = replace(descriptor, io_cell=IO_SETTING)
        self.rig.activate(identity.capability, descriptor)

        trap = self._wait_trap(2)
        self.assertEqual((trap.fields["cause"], trap.fields["tval"]), (5, IO_BASE))
        self.assertEqual(self.rig.sysreg("pmpio", hart=2), 0)
        with self.assertRaises(VerbError) as remote_ack:
            self.rig.ack(identity.generation)
        self.assertEqual(remote_ack.exception.reason, Nak.BAD_ARGS)

        self._wait_rollback(2, 0)
        replacement = self.rig.prepare()
        self.assertEqual(replacement.generation, identity.generation + 1)

    def test_local_handoff_refuses_overlapping_live_authority(self):
        self.rig.sysreg("pmpcell", "w", BUILDER_SETTING, hart=1)
        identity = self.rig.prepare(constructor=1)
        descriptor, _ = self._stage(identity.generation, PUBLISH_GENERATION)
        code_addr = RECOVERY_BASE
        descriptor_addr = RECOVERY_BASE + 0x1000
        self.rig.poke(code_addr, LOCAL_BECOME)
        self.rig.poke(descriptor_addr, descriptor.encode())

        # An unconfined running hart can reach every non-gate RAM byte,
        # including both halves of the constructor cell. The local surgeon must
        # refuse before granting the successor any authority.
        self.rig.poke(SCRATCH, SPIN)
        self.rig.run(3, SCRATCH, {}, Priv.S)
        self.rig.run(1, code_addr, {
            "a0": identity.capability,
            "a1": descriptor_addr,
            "a2": len(descriptor.encode()),
            "a3": RECOVERY_SETTING,
            "sp": RECOVERY_BASE + CELL_SIZE,
            "a7": LOCAL_BECOME_MAGIC,
        }, Priv.S)
        trap = None
        deadline = time.monotonic() + 3.0
        while trap is None and time.monotonic() < deadline:
            trap = next(
                (
                    event
                    for event in self.rig.poll_events(0.1)
                    if event.name == "trap" and event.fields["hart"] == 1
                ),
                None,
            )
        self.assertIsNotNone(trap)
        self.assertEqual(trap.fields["cause"], 9)
        self.assertEqual(trap.fields["tval"], Nak.BAD_ARGS, "the refusal names its reason")
        self.assertEqual(trap.fields["epc"], code_addr)
        self.assertEqual(int.from_bytes(self.rig.peek(CELL_BASE, 8), "little"), 0)
        replacement = self.rig.prepare()
        self.assertEqual(replacement.generation, identity.generation + 1)
        self.rig.park(3)

    def test_local_timeout_returns_after_the_consumed_become(self):
        self.rig.sysreg("pmpcell", "w", BUILDER_SETTING, hart=1)
        self.rig.sysreg("pmpshared", "w", SHARED_SETTING, hart=1)
        identity = self.rig.prepare(constructor=1)
        descriptor, _ = self._stage(
            identity.generation,
            PUBLISH_SHARED_GENERATION,
            deadline_us=20_000,
        )
        descriptor = replace(descriptor, shared_cell=SHARED_SETTING)
        code_addr = RECOVERY_BASE
        descriptor_addr = RECOVERY_BASE + 0x1000
        marker_addr = RECOVERY_BASE + 0x1800
        self.rig.poke(SHARED_BASE, b"\0" * 8)
        self.rig.poke(descriptor_addr, descriptor.encode())
        self.rig.poke(marker_addr, b"\0" * 8)
        self.rig.poke(code_addr, LOCAL_BECOME_ROLLBACK)

        self.rig.run(1, code_addr, {
            "a0": identity.capability,
            "a1": descriptor_addr,
            "a2": len(descriptor.encode()),
            "a3": RECOVERY_SETTING,
            "a4": marker_addr,
            "a5": 0xBEEF,
            "sp": RECOVERY_BASE + CELL_SIZE,
            "a7": LOCAL_BECOME_MAGIC,
        }, Priv.S)
        self.assertEqual(
            self._wait_word(marker_addr, lambda value: value == 0xBEEF),
            0xBEEF,
            "rollback replayed or froze at the consumed ecall",
        )
        self.rig.park(1)
        self.assertEqual(self.rig.sysreg("pmpcell", hart=1), BUILDER_SETTING)
        self.assertEqual(self.rig.sysreg("pmpshared", hart=1), SHARED_SETTING)
        self.assertEqual(
            int.from_bytes(self.rig.peek(SHARED_BASE, 8), "little"),
            identity.generation,
            "rollback restored authority but must not rewind shared bytes",
        )
        with self.assertRaises(VerbError) as late_ack:
            self.rig.ack(identity.generation)
        self.assertEqual(late_ack.exception.reason, Nak.BAD_STATE)
        # Rollback spent the grant with the identity. The same constructor
        # guessing the next capability has no authority until it is named again.
        self._become(1, identity.capability + 1, descriptor_addr)
        self._refused(1, Nak.UNAUTHORIZED)
        self.assertEqual(self.rig.prepare().generation, identity.generation + 1)

    # -- who may invoke the local aperture ---------------------------------

    def _become(self, hart, capability, descriptor_addr, code_addr=RECOVERY_BASE,
                recovery=RECOVERY_SETTING, sp=RECOVERY_BASE + CELL_SIZE):
        self.rig.poke(code_addr, LOCAL_BECOME)
        self.rig.run(hart, code_addr, {
            "a0": capability,
            "a1": descriptor_addr,
            "a2": DESCRIPTOR_LEN,
            "a3": recovery,
            "sp": sp,
            "a7": LOCAL_BECOME_MAGIC,
        }, Priv.S)

    def _wait_trap(self, hart):
        trap = None
        deadline = time.monotonic() + 3.0
        while trap is None and time.monotonic() < deadline:
            trap = next((event for event in self.rig.poll_events(0.1)
                         if event.name == "trap" and event.fields["hart"] == hart), None)
        self.assertIsNotNone(trap, f"hart {hart} did not trap")
        return trap

    def _refused(self, hart, reason, code_addr=RECOVERY_BASE):
        """The caller froze at its ecall saying why, and the operator still
        has the whole machine: the frozen frame, memory, and the clock."""
        trap = self._wait_trap(hart)
        self.assertEqual(
            (trap.fields["cause"], trap.fields["tval"], trap.fields["epc"]),
            (9, reason, code_addr))
        frame = self.rig.regs(hart)
        self.assertEqual((frame.priv, frame.pc, frame.x[17]),
                         (Priv.S, code_addr, LOCAL_BECOME_MAGIC))
        self.assertEqual(self.rig.peek(code_addr, 4), LOCAL_BECOME[:4])
        self.assertTrue(any(e.name == "tick" for e in self.rig.poll_events(0.5)))

    def _local(self, constructor=1, **grant):
        """Confine a constructor, name it, and stage a successor for hart 2."""
        self.rig.sysreg("pmpcell", "w", BUILDER_SETTING, hart=1)
        identity = self.rig.prepare(constructor, **grant) if constructor is not None \
            else self.rig.prepare()
        descriptor, _ = self._stage(identity.generation, PUBLISH_GENERATION)
        descriptor_addr = RECOVERY_BASE + 0x1000
        self.rig.poke(descriptor_addr, descriptor.encode())
        return identity, descriptor, descriptor_addr

    def _succeeded(self, generation, hart=2):
        self.assertEqual(
            self._wait_word(CELL_BASE, lambda value: value == generation), generation)
        self.rig.ack(generation)
        self.rig.finalize(generation)
        with self.assertRaises(VerbError) as running:
            self.rig.regs(hart)
        self.assertEqual(running.exception.reason, Nak.HART_RUNNING)

    def test_remote_only_prepare_gives_no_hart_the_local_aperture(self):
        identity, descriptor, descriptor_addr = self._local(constructor=None)
        self._become(1, identity.capability, descriptor_addr)
        self._refused(1, Nak.UNAUTHORIZED)
        # Nothing was consumed: the operator's own activation still works.
        self.rig.activate(identity.capability, descriptor)
        self._succeeded(identity.generation)

    def test_only_the_named_hart_may_become(self):
        other = 0x8060_0000
        self.rig.sysreg("pmpcell", "w", other | 17, hart=3)
        identity, _, descriptor_addr = self._local(constructor=1)
        # Hart 3 is confined, knows the capability and asks first.
        self._become(3, identity.capability, other + 0x1000, code_addr=other,
                     recovery=(other + CELL_SIZE) | 16, sp=other + CELL_SIZE)
        self._refused(3, Nak.UNAUTHORIZED, code_addr=other)
        # Its attempt cost the named constructor nothing.
        self._become(1, identity.capability, descriptor_addr)
        self._succeeded(identity.generation)

    def test_a_grant_binds_the_world_the_constructor_held_when_named(self):
        identity, _, descriptor_addr = self._local(constructor=1)
        self.rig.sysreg("pmpshared", "w", SHARED_SETTING, hart=1)
        self._become(1, identity.capability, descriptor_addr)
        self._refused(1, Nak.UNAUTHORIZED)
        # An unconfined hart has no world to name at all.
        with self.assertRaises(VerbError) as unconfined:
            self.rig.prepare(constructor=3)
        self.assertEqual(unconfined.exception.reason, Nak.BAD_ARGS)
        with self.assertRaises(VerbError) as absent:
            self.rig.prepare(constructor=7)
        self.assertEqual(absent.exception.reason, Nak.BAD_ARGS)
        # A refused prepare allocated nothing.
        self.assertEqual(self.rig.prepare().generation, identity.generation + 1)

    def test_a_grant_expires(self):
        identity, _, descriptor_addr = self._local(constructor=1, lifetime_us=1_000)
        time.sleep(0.05)
        self._become(1, identity.capability, descriptor_addr)
        self._refused(1, Nak.STALE)
        with self.assertRaises(VerbError) as too_short:
            self.rig.prepare(constructor=1, lifetime_us=999)
        self.assertEqual(too_short.exception.reason, Nak.BAD_ARGS)
        # The operator names the constructor again and it proceeds.
        fresh, _, descriptor_addr = self._local(constructor=1)
        self._become(1, fresh.capability, descriptor_addr)
        self._succeeded(fresh.generation)

    def test_a_later_prepare_replaces_the_grant(self):
        first, _, descriptor_addr = self._local(constructor=1)
        second = self.rig.prepare()  # remote-only
        for capability in (first.capability, second.capability):
            self._become(1, capability, descriptor_addr)
            self._refused(1, Nak.UNAUTHORIZED)
        third = self.rig.prepare(constructor=1)
        self._become(1, second.capability, descriptor_addr)
        self._refused(1, Nak.STALE)
        self.assertEqual(third.generation, first.generation + 2)

    def test_a_constructor_cannot_replace_itself_on_its_own_hart(self):
        identity, descriptor, descriptor_addr = self._local(constructor=1)
        self.rig.poke(descriptor_addr, replace(descriptor, hart=1).encode())
        self._become(1, identity.capability, descriptor_addr)
        self._refused(1, Nak.BAD_ARGS)
        self.assertEqual(self.rig.sysreg("pmpcell", hart=1), BUILDER_SETTING)
        # The mistake is recoverable inside the same grant: fix the descriptor.
        self.rig.poke(descriptor_addr, descriptor.encode())
        self._become(1, identity.capability, descriptor_addr)
        self._succeeded(identity.generation)

    def test_local_handoff_may_name_the_hart_that_serves_the_port(self):
        """The constructor's trap installs the successor's PMP world through
        the target hart's mailbox. The polling actuator had no mailbox service,
        so naming it as successor waited a second and was refused."""
        self.rig.sysreg("pmpcell", "w", BUILDER_SETTING, hart=1)
        identity = self.rig.prepare(constructor=1)
        descriptor, _ = self._stage(identity.generation, PUBLISH_GENERATION, hart=0)
        descriptor_addr = RECOVERY_BASE + 0x1000
        self.rig.poke(descriptor_addr, descriptor.encode())
        self._become(1, identity.capability, descriptor_addr)
        self._succeeded(identity.generation, hart=0)
        # The constructor parked and took over the port; hart 0 is cargo now.
        self.assertEqual(self.rig.sysreg("pmpcell", hart=0), CELL_SETTING)
        self.assertEqual(self.rig.sysreg("mhartid", hart=0), 0)

    def test_a_successor_needs_its_own_grant_to_build_the_next_world(self):
        first, _, descriptor_addr = self._local(constructor=1)
        self._become(1, first.capability, descriptor_addr)
        self._succeeded(first.generation)

        # Generation 1 now owns CELL on hart 2. It splits that cell to build
        # generation 2 for hart 1: successor below, its own recovery above.
        half = CELL_SIZE // 2
        code_addr, descriptor_addr = CELL_BASE + half, CELL_BASE + half + 0x1000
        succession = {"code_addr": code_addr, "recovery": code_addr | 15,
                      "sp": CELL_BASE + CELL_SIZE}
        self.rig.park(2)
        self._become(2, first.capability + 1, descriptor_addr, **succession)
        self._refused(2, Nak.UNAUTHORIZED, code_addr=code_addr)

        second = self.rig.prepare(constructor=2)
        descriptor, _ = self._stage(second.generation, PUBLISH_GENERATION,
                                    size=half, hart=1)
        self.rig.poke(descriptor_addr, descriptor.encode())
        self._become(2, second.capability, descriptor_addr, **succession)
        self._succeeded(second.generation, hart=1)
        self.assertEqual(self.rig.sysreg("pmpcell", hart=1), CELL_BASE | 15)
        self.assertEqual(self.rig.sysreg("pmpcell", hart=2), 0)

    @unittest.skipUnless(os.path.exists(CONTROL_LOOP), "build workloads/control-loop first")
    def test_rtc_sample_stops_at_capacity_and_completes_late_claims(self):
        cargo = ElfImage.from_file(CONTROL_LOOP)
        for paddr, data in cargo.load_plan():
            self.rig.poke_chunked(paddr, data)
        clock, journal, rtc = 0x8062_0000, 0x8061_0000, 0x8063_0000
        self.rig.poke(SCRATCH, struct.pack("<I", 0x0010_0073))  # ebreak after return
        for count in (63, 64, 65):
            with self.subTest(count=count):
                # RAM stands in for the registers. On the last iteration
                # clearing the alarm also clears our simulated claim word,
                # so completing the claim must write its source back.
                claim = rtc + (28 if count == 65 else 32)
                self.rig.poke(rtc, struct.pack("<9I", 123, 0, 0, 0, 0, 0, 0, 11, 11))
                header = struct.pack("<7Q", claim, rtc, 20, 200, count, journal, 100)
                samples = header + bytes(64 * 32) + b"sentinel"
                entries = struct.pack("<4Q", 0, 63, 0, 0) + bytes(64 * 24)
                self.rig.poke(clock, samples)
                self.rig.poke(journal, entries)
                self.rig.run(1, cargo.symbols["rtc_sample"], {
                    "a0": clock, "sp": CELL_BASE + CELL_SIZE, "ra": SCRATCH,
                }, Priv.S)
                trap = self._wait_trap(1)
                self.assertEqual((trap.fields["cause"], trap.fields["epc"]), (3, SCRATCH))
                self.assertEqual(self.rig.peek(claim, 4), struct.pack("<I", 11))
                if count != 65:
                    self.assertEqual(self.rig.peek(rtc + 28, 4), bytes(4))
                if count == 63:
                    self.assertEqual(self.rig.peek(clock + 32, 8), struct.pack("<Q", 64))
                    self.assertEqual(self.rig.peek(clock + 56 + 63 * 32, 32),
                                     struct.pack("<4Q", 200, 123, 123, 1))
                    self.assertEqual(self.rig.peek(journal + 8, 8), struct.pack("<Q", 64))
                else:
                    self.assertEqual(self.rig.peek(clock, len(samples)), samples)
                    self.assertEqual(self.rig.peek(journal, len(entries)), entries)

    def _launch_constructor0(self, *, grant=True, deadline_us=5_000_000):
        constructor = ElfImage.from_file(CONSTRUCTOR0)
        for paddr, data in constructor.load_plan():
            self.rig.poke_chunked(paddr, data)

        self.rig.sysreg("pmpcell", "w", BUILDER_SETTING, hart=1)
        identity = self.rig.prepare(constructor=1 if grant else None)
        code_addr = RECOVERY_BASE + 0x4000
        descriptor_addr = RECOVERY_BASE + 0x5000
        status_addr = RECOVERY_BASE + 0x5100
        config_addr = RECOVERY_BASE + 0x5200
        self.rig.poke(code_addr, PUBLISH_GENERATION)
        self.rig.poke(status_addr, b"\0" * 8)
        config = struct.pack(
            "<QQQQQIIQQQQHBBI",
            identity.capability,
            0,
            identity.generation,
            77,
            code_addr,
            len(PUBLISH_GENERATION),
            deadline_us,
            CELL_SETTING,
            RECOVERY_SETTING,
            descriptor_addr,
            status_addr,
            2,
            int(Priv.S),
            0,
            0,
        )
        self.rig.poke(config_addr, config)
        self.rig.run(
            1,
            constructor.symbols["_constructor0_start"],
            {"a0": config_addr, "sp": RECOVERY_BASE + CELL_SIZE},
            Priv.S,
        )
        return identity, status_addr, descriptor_addr

    @unittest.skipUnless(os.path.exists(CONSTRUCTOR0), "build workloads/constructor0 first")
    def test_constructor0_refusal_freezes_at_ready_with_the_reason(self):
        identity, status_addr, _ = self._launch_constructor0(grant=False)
        trap = self._wait_trap(1)
        self.assertEqual((trap.fields["cause"], trap.fields["tval"]), (9, Nak.UNAUTHORIZED))
        self.assertEqual(trap.fields["snapshot"].x[10], identity.capability)
        self.assertEqual(trap.fields["snapshot"].x[17], LOCAL_BECOME_MAGIC)
        self.assertEqual(self.rig.sysreg("phase"), 1)
        self.assertEqual(self.rig.peek(status_addr, 8), struct.pack("<Q", 0x5058_5245_4144_5930))

    @unittest.skipUnless(os.path.exists(CONSTRUCTOR0), "build workloads/constructor0 first")
    def test_constructor0_timeout_resumes_after_ecall_and_marks_rollback(self):
        identity, status_addr, _ = self._launch_constructor0(deadline_us=300_000)
        self._wait_word(status_addr, lambda value: value == 0x5058_524F_4C4C_4230, timeout=4)
        self.assertEqual(self.rig.peek(CELL_BASE, 8), struct.pack("<Q", identity.generation))
        self.assertEqual(self.rig.sysreg("phase"), 0)
        self.assertEqual(self.rig.sysreg("authority"), 0)
        self.assertEqual(self.rig.sysreg("pmpcell", hart=1), BUILDER_SETTING)

    @unittest.skipUnless(os.path.exists(CONSTRUCTOR0), "build workloads/constructor0 first")
    def test_constructor0_builds_capsule_descriptor_and_cell_locally(self):
        identity, status_addr, descriptor_addr = self._launch_constructor0()

        self.assertEqual(
            self._wait_word(CELL_BASE, lambda value: value == identity.generation),
            identity.generation,
        )
        descriptor = WorldDescriptor.decode(
            self.rig.peek(descriptor_addr, DESCRIPTOR_LEN)
        )
        self.assertEqual(descriptor.generation, identity.generation)
        self.assertEqual(descriptor.cell, CELL_SETTING)
        self.assertEqual(descriptor.pc, CELL_BASE + 0x100)
        self.assertEqual(
            int.from_bytes(self.rig.peek(status_addr, 8), "little"),
            0x5058_5245_4144_5930,
            "constructor did not reach its locally sealed handoff",
        )
        capsule = ContinuationCapsule.decode(self.rig.peek(CELL_BASE + 0x800, 128))
        self.assertEqual(capsule.successor_generation, identity.generation)
        self.assertEqual(capsule.next_commit, 77)
        cell = bytearray(self.rig.peek_chunked(CELL_BASE, CELL_SIZE))
        cell[:8] = b"\0" * 8  # undo the successor's one post-entry publication
        self.assertEqual(hashlib.sha256(cell).digest(), descriptor.cell_hash)

        self.rig.ack(identity.generation)
        self.rig.finalize(identity.generation)

    def test_reprepare_fences_old_identity_and_duplicate_activation(self):
        abandoned = self.rig.prepare()
        identity = self.rig.prepare()
        descriptor, _ = self._stage(identity.generation, SPIN)

        with self.assertRaises(VerbError) as stale_capability:
            self.rig.activate(abandoned.capability, descriptor)
        self.assertEqual(stale_capability.exception.reason, Nak.STALE)

        replayed = replace(descriptor, generation=abandoned.generation)
        with self.assertRaises(VerbError) as stale_descriptor:
            self.rig.activate(identity.capability, replayed)
        self.assertEqual(stale_descriptor.exception.reason, Nak.STALE)

        # The successor's timer trap can serve the duplicate and return BUSY
        # before the actuator checks the phase. Arm its first tick beyond
        # the provisional window. The actuator still polls the deadline.
        self.assertEqual(self.rig.tick(schema.TICK_MAX_US), schema.TICK_MAX_US)
        self.rig.activate(identity.capability, descriptor)
        with self.assertRaises(VerbError) as duplicate:
            self.rig.activate(identity.capability, descriptor)
        self.assertEqual((duplicate.exception.reason, duplicate.exception.detail),
                         (Nak.BAD_STATE, 2))
        self.assertEqual(self.rig.sysreg("authority"), identity.generation)

        self._wait_rollback(2, 0)
        replacement = self.rig.prepare()
        self.assertEqual(replacement.generation, identity.generation + 1)
        self.assertEqual(replacement.capability, identity.capability + 1)


if __name__ == "__main__":
    unittest.main()
