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

`MAXWELL_NO_QEMU=1` skips the lot.
"""

from __future__ import annotations

import os
import struct
import time
import unittest

from harness.elf import ElfImage
from harness.protocol import codec, schema
from harness.protocol.schema import Kind, Nak, Priv, Verb, vec_exc, vec_irq
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.verbs.api import RouteTarget, VerbError

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(REPO, "build", "gate", "gate.elf")
REFLEX = os.path.join(REPO, "build", "recipes", "ecall-reflex.elf")

SCRATCH = 0x8010_0000

#: `j .` — a one-instruction loop that jumps to *itself*.  Note this is not
#: `j -4` (0xffdff06f): that jumps four bytes *back* from wherever it sits, into
#: whatever happens to be there, which on a freshly poked page is zeros and an
#: illegal instruction.  The gate correctly freezes such a hart, which makes the
#: mistake look like a gate bug when it is a test bug.
SPIN = struct.pack("<I", 0x0000_006F)

needs_qemu = unittest.skipIf(os.environ.get("MAXWELL_NO_QEMU"), "MAXWELL_NO_QEMU is set")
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


class TestGateHello(GateCase):
    def test_hello_describes_the_machine(self):
        h = self.rig.hello()
        self.assertEqual(h.proto_ver, schema.PROTO_VERSION)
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
        # Still readable afterwards: that is what "frozen, not dead" means.
        self.assertEqual(self.rig.regs(1).pc, SCRATCH + 0x380)

    def test_sysreg_reads_and_writes(self):
        self.assertEqual(self.rig.sysreg("mhartid"), 0)
        self.assertNotEqual(self.rig.sysreg("misa"), 0)
        self.rig.sysreg("mscratch", "w", 0x1234_5678)
        self.assertEqual(self.rig.sysreg("mscratch"), 0x1234_5678)

    def test_an_unknown_csr_is_refused_not_zero(self):
        with self.assertRaises(VerbError) as caught:
            self.rig.sysreg(0x7B0)  # dcsr: a debug CSR this gate does not name
        self.assertEqual(caught.exception.reason, Nak.BAD_ARGS)


@needs_qemu
@needs_gate
@unittest.skipUnless(os.path.exists(REFLEX), "build recipes/ecall-reflex first")
class TestGateRoute(unittest.TestCase):
    """Its own machine: binding `stvec` changes the machine for everyone."""

    def setUp(self) -> None:
        self.rig = GatePortRig.launch(GatePortConfig(kernel=GATE))
        with open(REFLEX, "rb") as f:
            img = ElfImage.parse(f.read())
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

    def test_a_direct_route_at_machine_mode_is_refused(self):
        with self.assertRaises(VerbError) as caught:
            self.rig.route(vec_exc(9), RouteTarget(schema.RouteKind.DIRECT,
                                                   self.sym["_reflex"], Priv.M))
        self.assertEqual(caught.exception.reason, Nak.SOVEREIGNTY)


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
        self.rig._sock.sendall(b"\x00\xff" * 32 + b"MXWL" + b"\x01" * 7)
        # A perfectly good verb, immediately after nonsense.
        self.assertEqual(len(self.rig.peek(0x1000, 8)), 8)

    def test_a_truncated_frame_does_not_wedge_the_decoder(self):
        good = codec.encode_frame(Kind.CMD, int(Verb.PEEK), 0x11,
                                  codec.encode_cmd(Verb.PEEK, addr=0x1000, length=4))
        self.rig._sock.sendall(good[:12])  # header cut in half, never completed
        time.sleep(0.2)
        self.rig._sock.sendall(good[12:])  # ... and then finished
        self.assertEqual(len(self.rig.peek(0x1000, 8)), 8)

    def test_a_bad_crc_frame_is_ignored_and_the_next_one_works(self):
        frame = bytearray(codec.encode_frame(Kind.CMD, int(Verb.PEEK), 0x22,
                                             codec.encode_cmd(Verb.PEEK, addr=0x1000, length=4)))
        frame[16] ^= 0xFF  # corrupt the CRC
        self.rig._sock.sendall(bytes(frame))
        self.assertEqual(len(self.rig.peek(0x1000, 8)), 8)


if __name__ == "__main__":
    unittest.main()
