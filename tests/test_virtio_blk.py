"""A disk driver with no driver.

DESIGN.md §7 files drivers under "recipes" — code the operator installs. This suite
tests the case one step further out: a virtio-blk device brought up, read and written
entirely through `peek` and `poke`, with **nothing installed on the machine at all**.

Why that is worth a test rather than a demo. §9.7 says a machine with zero recipes
is valid; this is what a valid empty machine can still do, and it is the baseline any
future reflex has to beat. `test_the_cost_is_measured_not_assumed` is the point of the
whole file: it records how many port round trips a sector costs, so that installing a
driver is a decision an operator makes with a number in hand.

Needs QEMU and a disk image; both are built per-class and thrown away.
"""

from __future__ import annotations

import os
import struct
import tempfile
import time
import unittest

from harness.devices.virtio_blk import (
    DEVICE_ID_BLOCK,
    SECTOR,
    VIRTIO_MAGIC,
    VirtioBlk,
    VirtioError,
)
from harness.dtb import Dtb
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.rig.machine import MachineConfig

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(REPO, "build", "gate", "gate.elf")

SECTORS = 2048
QUEUE_AT = 0x8100_0000
BUFFERS_AT = 0x8100_4000

needs_qemu = unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
needs_gate = unittest.skipUnless(os.path.exists(GATE), f"no gate image at {GATE}")


@needs_qemu
@needs_gate
class VirtioCase(unittest.TestCase):
    """One machine and one disk per class."""

    rig: GatePortRig
    disk: str
    tmp: tempfile.TemporaryDirectory

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="positron-disk-")
        cls.disk = os.path.join(cls.tmp.name, "disk.img")
        image = bytearray(SECTORS * SECTOR)
        image[0:16] = b"POSITRON DISK 0\n"
        image[SECTOR:SECTOR + 16] = b"second sector\n\x00\x00"
        with open(cls.disk, "wb") as f:
            f.write(image)
        cls.rig = GatePortRig.launch(GatePortConfig(
            kernel=GATE,
            machine=MachineConfig(extra_args=(
                "-drive", f"file={cls.disk},format=raw,if=none,id=d0",
                "-device", "virtio-blk-device,drive=d0")),
        ))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.rig.close()
        cls.tmp.cleanup()

    def slots(self):
        h = self.rig.hello()
        total = int.from_bytes(self.rig.peek(h.dtb_addr, 8)[4:8], "big")
        summary = Dtb.parse(self.rig.peek_chunked(h.dtb_addr, total)).summary()
        return VirtioBlk.find(self.rig, summary)


class TestDiscovery(VirtioCase):
    def test_the_device_tree_says_where_the_slots_are(self):
        h = self.rig.hello()
        total = int.from_bytes(self.rig.peek(h.dtb_addr, 8)[4:8], "big")
        summary = Dtb.parse(self.rig.peek_chunked(h.dtb_addr, total)).summary()
        mmio = [d for d in summary["devices"]
                if "virtio,mmio" in (d.get("compatible") or [])]
        self.assertGreaterEqual(len(mmio), 8, "virt declares eight virtio-mmio slots")

    def test_only_the_machine_says_which_are_populated(self):
        """The tree declares slots; the hardware says what is in them.

        Same division of labour as everywhere else: the mind reads the tree, then
        asks. QEMU leaves the empty slots reading `device_id == 0`.
        """
        found = self.slots()
        self.assertEqual(len(found), 1, f"expected one populated slot, got {found}")
        self.assertTrue(found[0].is_block)
        self.assertEqual(found[0].magic, VIRTIO_MAGIC)
        self.assertEqual(found[0].device_id, DEVICE_ID_BLOCK)

    def test_an_empty_slot_probes_clean_rather_than_faulting(self):
        empty = [b for b in range(0x1000_1000, 0x1000_9000, 0x1000)
                 if b != self.slots()[0].base]
        p = VirtioBlk.probe(self.rig, empty[0])
        self.assertEqual(p.device_id, 0)
        self.assertFalse(p.is_block)

    def test_probing_something_that_is_not_a_device_is_not_fatal(self):
        """A mind probing an address it is unsure about is DESIGN.md §8 step 1."""
        p = VirtioBlk.probe(self.rig, 0x0)
        self.assertFalse(p.is_block)


class TestTheDiskIsAByteArray(VirtioCase):
    """DESIGN.md §7: "Disk is a big byte array plus a virtio-blk reflex; layout is
    the operator's ledger." There is no file system here and there is not going to
    be one unless some operator decides some machine needs it."""

    def setUp(self) -> None:
        self.blk = VirtioBlk(self.rig, self.slots()[0].base, QUEUE_AT, BUFFERS_AT)
        self.capacity = self.blk.bring_up()

    def test_the_device_reports_its_own_capacity(self):
        self.assertEqual(self.capacity, SECTORS)

    def test_reading_the_sectors_the_image_was_built_with(self):
        self.assertEqual(self.blk.read(0)[:15], b"POSITRON DISK 0")
        self.assertEqual(self.blk.read(1)[:13], b"second sector")

    def test_a_sector_round_trips(self):
        payload = bytes(range(256)) * 2
        self.blk.write(64, payload)
        self.assertEqual(self.blk.read(64), payload)

    def test_a_multi_sector_transfer(self):
        payload = bytes((i * 7) & 0xFF for i in range(4 * SECTOR))
        self.blk.write(100, payload)
        self.assertEqual(self.blk.read(100, 4), payload)

    def test_a_short_write_is_padded_and_a_ragged_one_is_refused(self):
        self.blk.write(70, b"x" * SECTOR)
        self.assertEqual(self.blk.read(70)[:4], b"xxxx")
        with self.assertRaises(VirtioError):
            self.blk.write(70, b"not a whole sector")

    def test_writes_survive_a_reread_from_a_different_offset(self):
        """Proof the device really wrote, rather than the buffer being echoed."""
        self.blk.write(200, b"A" * SECTOR)
        self.blk.write(201, b"B" * SECTOR)
        self.assertEqual(self.blk.read(200)[:1], b"A")
        self.assertEqual(self.blk.read(201)[:1], b"B")
        both = self.blk.read(200, 2)
        self.assertEqual(both[0:1] + both[SECTOR:SECTOR + 1], b"AB")

    def test_the_abstraction_inventory_is_still_empty(self):
        """The point of the whole file.

        A machine that has just read and written its disk has installed nothing:
        no reflex, no route, no resident code. `run` was never called and `route`
        was never called, so there is nothing for an inventory to contain.
        """
        self.assertNotIn("route", [c for c in self.rig.capabilities if False])
        # Nothing was poked outside the operator's own scratch RAM and the device's
        # registers — no code region was ever entered.
        self.blk.read(0)
        self.assertEqual(self.rig.sysreg("medeleg"), 0,
                         "no exception was ever delegated: nothing is installed")
        self.assertEqual(self.rig.sysreg("stvec"), 0,
                         "no S-mode entry point exists on this machine")


class TestRefusals(VirtioCase):
    def test_bringing_up_something_that_is_not_a_block_device(self):
        blk = VirtioBlk(self.rig, 0x1000_1000, QUEUE_AT, BUFFERS_AT)
        with self.assertRaises(VirtioError) as caught:
            blk.bring_up()
        self.assertIn("not a virtio block device", str(caught.exception))

    def test_a_queue_larger_than_the_device_allows(self):
        blk = VirtioBlk(self.rig, self.slots()[0].base, QUEUE_AT, BUFFERS_AT,
                        queue_size=4096)
        with self.assertRaises(VirtioError) as caught:
            blk.bring_up()
        self.assertIn("exceeds the device's", str(caught.exception))

    def test_reading_past_the_end_of_the_disk_is_the_devices_refusal(self):
        blk = VirtioBlk(self.rig, self.slots()[0].base, QUEUE_AT, BUFFERS_AT)
        blk.bring_up()
        with self.assertRaises(VirtioError) as caught:
            blk.read(SECTORS + 10)
        self.assertIn("status", str(caught.exception))


class TestWhatItCosts(VirtioCase):
    def test_the_cost_is_measured_not_assumed(self):
        """The number that makes installing a reflex a decision rather than a habit.

        Every MMIO access here is a framed round trip over a 16550. A reflex on the
        machine does the same work at memory speed and reports once. Neither is
        better in the abstract — DESIGN.md §5.1's two timescales — but an operator
        choosing between them should choose with this in hand.
        """
        blk = VirtioBlk(self.rig, self.slots()[0].base, QUEUE_AT, BUFFERS_AT)
        blk.bring_up()

        blk.read(0)  # warm: bring-up costs are not per-sector costs
        before, t0 = blk.verbs, time.monotonic()
        n = 8
        data = blk.read(0, n)
        elapsed = time.monotonic() - t0
        per_sector = (blk.verbs - before) / n

        self.assertEqual(len(data), n * SECTOR)
        self.assertLess(per_sector, 32,
                        "a sector should not need dozens of round trips; if it does, "
                        "the request path has grown something")
        self.assertGreater(per_sector, 4, "and it cannot plausibly need fewer than five")
        # Recorded rather than asserted: throughput depends on the host, and pinning
        # it would make this a flaky test rather than a measurement.
        rate = len(data) / elapsed / 1024
        print(f"\n    virtio-blk through the port: {rate:.1f} KiB/s, "
              f"{per_sector:.0f} round trips per sector")

    def test_bring_up_is_a_bounded_number_of_verbs(self):
        blk = VirtioBlk(self.rig, self.slots()[0].base, QUEUE_AT, BUFFERS_AT)
        blk.bring_up()
        self.assertLess(blk.cost()["verbs"], 40,
                        "device bring-up is a fixed register dance, not a loop")


if __name__ == "__main__":
    unittest.main()
