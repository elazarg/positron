import json
import unittest
from dataclasses import replace
from unittest import mock

from harness.elf import EM_RISCV, PF_R, PF_W, PF_X, ElfImage, Segment
from harness.heal import (
    HealInterrupted, HealRefused, RepairProgress, _different_runs, heal_executable_corruption,
)
from harness.protocol.codec import Snapshot
from harness.protocol.schema import Nak
from harness.verbs.api import Event, RigClosed, VerbError


class MemoryRig:
    def __init__(self, address: int, data: bytes):
        self.address = address
        self.memory = bytearray(data)
        self.pokes = []
        self.runs = []
        self.snapshot = trap().fields["snapshot"]

    def regs(self, hart):
        if self.runs:
            raise VerbError(Nak.HART_RUNNING)
        return self.snapshot

    def peek_chunked(self, address, length):
        start = address - self.address
        return bytes(self.memory[start:start + length])

    def poke_chunked(self, address, data):
        start = address - self.address
        self.memory[start:start + len(data)] = data
        self.pokes.append((address, bytes(data)))

    def run(self, hart, pc, regs, priv):
        self.runs.append((hart, pc, regs, priv))


def image(flags=PF_R | PF_X):
    data = bytes(range(32))
    segment = Segment(
        vaddr=0x8020_0000,
        paddr=0x8020_0000,
        filesz=len(data),
        memsz=len(data),
        flags=flags,
        data=data,
    )
    return ElfImage(
        entry=segment.paddr,
        machine=EM_RISCV,
        segments=(segment,),
        symbols={},
    )


def trap(cause=2, epc=0x8020_0008):
    return Event(
        "trap",
        {
            "hart": 1,
            "cause": cause,
            "epc": epc,
            "tval": 0,
            "snapshot": Snapshot(tuple(range(32)), epc, 1, {}),
        },
    )


class CodeHealTests(unittest.TestCase):
    def damaged(self):
        segment = image().segments[0]
        rig = MemoryRig(segment.paddr, segment.image())
        rig.memory[8:12] = bytes(4)
        rig.memory[20:24] = bytes(4)
        return rig

    @staticmethod
    def interrupt_write(rig, target, landed):
        original = rig.poke_chunked

        def fail(address, data):
            if len(rig.pokes) + 1 == target:
                if landed:
                    original(address, data[:landed])
                raise RigClosed("connection lost")
            original(address, data)

        return mock.patch.object(rig, "poke_chunked", fail)

    def test_replacement_reconciles_each_interrupted_write_from_actual_bytes(self):
        for target in (1, 2):
            for landed in (0, 2, 4):
                with self.subTest(target=target, landed=landed):
                    rig = self.damaged()
                    save = []
                    with self.interrupt_write(rig, target, landed):
                        with self.assertRaises(HealInterrupted) as stopped:
                            heal_executable_corruption(rig, trap(), image(), checkpoint=save.append)
                    self.assertIsInstance(stopped.exception.__cause__, RigClosed)
                    self.assertFalse(rig.runs)
                    state = RepairProgress.from_json(json.loads(json.dumps(save[-1].to_json())))
                    self.assertEqual(stopped.exception.progress, state)
                    self.assertEqual((state.phase, state.confirmed, state.offered),
                                     ("write", 4 * (target - 1), 4 * target))
                    repair = heal_executable_corruption(
                        rig, trap(), image(), pending=state, checkpoint=save.append)
                    self.assertEqual(repair.changed_bytes, 8)
                    self.assertEqual(save[-1].phase, "complete")
                    self.assertEqual(bytes(rig.memory), image().segments[0].image())
                    self.assertEqual(sum(len(d) for _, d in rig.pokes), 8, "no repeated writes")
                    self.assertEqual(len(rig.runs), 1)

    def test_a_lost_run_is_retried_only_for_the_original_frozen_context(self):
        for delivered in (True, False):
            with self.subTest(delivered=delivered):
                rig = self.damaged()

                def lose_reply(*args, run=rig.run, delivered=delivered):
                    if delivered:
                        run(*args)
                    raise RigClosed("no reply")

                with mock.patch.object(rig, "run", lose_reply):
                    with self.assertRaises(HealInterrupted) as stopped:
                        heal_executable_corruption(rig, trap(), image())
                state = stopped.exception.progress
                self.assertEqual((state.phase, state.confirmed), ("run", 8))
                if delivered:
                    with self.assertRaisesRegex(HealRefused, "running"):
                        heal_executable_corruption(rig, trap(), image(), pending=state)
                else:
                    with self.assertRaisesRegex(HealRefused, "matches"):
                        heal_executable_corruption(rig, trap(), image())
                    heal_executable_corruption(rig, trap(), image(), pending=state)
                self.assertEqual(len(rig.pokes), 2)
                self.assertEqual(len(rig.runs), 1)

    def test_another_worker_cannot_continue_changed_or_unoffered_effects(self):
        rig = self.damaged()
        with mock.patch.object(rig, "poke_chunked", side_effect=RigClosed("lost")):
            with self.assertRaises(HealInterrupted) as stopped:
                heal_executable_corruption(rig, trap(), image())
        state = stopped.exception.progress
        # An unrelated change, the second repair arriving first, and an
        # out-of-order subset of the first patch all invalidate the plan.
        for offset in (1, 20, 10):
            with self.subTest(offset=offset):
                rig = self.damaged()
                rig.memory[offset] ^= 1 if offset == 1 else offset
                with self.assertRaises(HealRefused):
                    heal_executable_corruption(rig, trap(), image(), pending=state)
                self.assertFalse(rig.pokes or rig.runs)
        rig = self.damaged()
        with self.assertRaisesRegex(HealRefused, "bound"):
            heal_executable_corruption(rig, trap(), image(), pending=state, max_changed_bytes=4)
        with self.assertRaisesRegex(HealRefused, "different trap or image"):
            heal_executable_corruption(rig, trap(epc=rig.address + 12), image(), pending=state)
        rig.snapshot = replace(rig.snapshot, csrs={"mstatus": 0x11})
        with self.assertRaisesRegex(HealRefused, "frozen context"):
            heal_executable_corruption(rig, trap(), image(), pending=state)
        self.assertFalse(rig.pokes or rig.runs)

    def test_verification_must_complete_even_if_all_pokes_were_acknowledged(self):
        rig = self.damaged()
        with mock.patch.object(rig, "peek_chunked", side_effect=[bytes(rig.memory), RigClosed()]):
            with self.assertRaises(HealInterrupted) as stopped:
                heal_executable_corruption(rig, trap(), image())
        state = stopped.exception.progress
        self.assertEqual((state.phase, state.confirmed), ("verify", 8))
        self.assertFalse(rig.runs)
        rig.memory[8] = 0
        with self.assertRaises(HealRefused):
            heal_executable_corruption(rig, trap(), image(), pending=state)
        self.assertFalse(rig.runs)

    def test_failed_checkpoint_precedes_dispatch(self):
        rig = self.damaged()
        failed = mock.Mock(side_effect=OSError("could not record intent"))
        with self.assertRaises(HealInterrupted) as stopped:
            heal_executable_corruption(rig, trap(), image(), checkpoint=failed)
        state = stopped.exception.progress
        self.assertEqual((state.confirmed, state.offered), (0, 0))
        self.assertFalse(rig.pokes or rig.runs)
        heal_executable_corruption(rig, trap(), image(), pending=state)
        self.assertEqual(len(rig.runs), 1)

    def test_different_runs_are_maximal(self):
        self.assertEqual(
            _different_runs(b"abcdefgh", b"abXXeYYh"),
            [(2, b"cd"), (5, b"fg")],
        )

    def test_repairs_only_differences_and_resumes_exact_context(self):
        expected = image()
        live = bytearray(expected.segments[0].image())
        live[8:12] = b"\0\0\0\0"
        rig = MemoryRig(0x8020_0000, live)

        repair = heal_executable_corruption(rig, trap(), expected)

        self.assertEqual(bytes(rig.memory), expected.segments[0].image())
        self.assertEqual(rig.pokes, [(0x8020_0008, bytes(range(8, 12)))])
        self.assertEqual(rig.runs[0][:3], (1, 0x8020_0008, {}))
        self.assertEqual(int(rig.runs[0][3]), 1)
        self.assertEqual(repair.changed_bytes, 4)
        self.assertEqual(repair.patches, ({"addr": 0x8020_0008, "len": 4},))

    def test_refuses_a_diagnosis_without_matching_evidence(self):
        expected = image()
        rig = MemoryRig(0x8020_0000, expected.segments[0].image())
        with self.assertRaisesRegex(HealRefused, "matches"):
            heal_executable_corruption(rig, trap(), expected)
        with self.assertRaisesRegex(HealRefused, "cause 5"):
            heal_executable_corruption(rig, trap(cause=5), expected)

    def test_refuses_writable_executable_as_an_authoritative_image(self):
        expected = image(PF_R | PF_W | PF_X)
        live = bytearray(expected.segments[0].image())
        live[8] = 0
        rig = MemoryRig(0x8020_0000, live)
        with self.assertRaisesRegex(HealRefused, "writable"):
            heal_executable_corruption(rig, trap(), expected)


if __name__ == "__main__":
    unittest.main()
