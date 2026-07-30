import unittest

from harness.elf import EM_RISCV, PF_R, PF_W, PF_X, ElfImage, Segment
from harness.heal import HealRefused, _different_runs, heal_executable_corruption
from harness.protocol.codec import Snapshot
from harness.verbs.api import Event


class MemoryRig:
    def __init__(self, address: int, data: bytes):
        self.address = address
        self.memory = bytearray(data)
        self.pokes = []
        self.runs = []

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
