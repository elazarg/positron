"""Release stack budgets, using the archived frame and edge inventory."""

import itertools
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tools import gate_stack as audit

RECORD = audit.ROOT / "bench/results/gate-stack-v1/release.json"


class Budget(unittest.TestCase):
    def setUp(self):
        self.images = json.loads(RECORD.read_text())

    def test_recount_every_release_and_full_second_trap(self):
        self.assertEqual(set(self.images), {"gate", "gate-beaglev-fire"})
        for name, info in self.images.items():
            with self.subTest(name=name):
                self.assertEqual(len(info["frames"]), 79)
                tables = info["local_table_lengths"]
                self.assertEqual({k: len(v) for k, v in tables.items()}, audit.SWITCHES)
                self.assertEqual(
                    sum(map(sum, tables.values())), 152 if name == "gate" else 133
                )
                result = audit.budget(info["per_hart"], info["frames"], info["edges"])
                for k, v in result.items():
                    self.assertEqual(v, info[k])
                self.assertEqual(result["nested"]["path"][0], audit.TRAP)
                self.assertIn(audit.PANIC, result["outer"]["path"])
                self.assertIn(audit.PARKED, result["outer"]["path"])
                self.assertGreater(result["remaining"], 0)
                for k in ("outer", "nested"):
                    path = result[k]["path"]
                    for parent, child in itertools.pairwise(path):
                        self.assertIn(child, info["edges"][parent])
                    self.assertEqual(
                        result[k]["bytes"], sum(info["frames"][n] for n in path)
                    )

    def test_too_little_space_for_nested_frames_fails(self):
        row = self.images["gate"]
        with self.assertRaisesRegex(ValueError, "Need up to"):
            audit.budget(2 * row["nested"]["bytes"], row["frames"], row["edges"])

    def test_missing_frame_or_park_cycle_cannot_get_a_finite_bound(self):
        row = self.images["gate"]
        edges, frames = row["edges"], row["frames"]
        edges[audit.PARK].append(audit.PARKED)
        with self.assertRaisesRegex(ValueError, "Repeated live frame"):
            audit.budget(8192, frames, edges)
        del frames[audit.TRAP]
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            audit.budget(8192, frames, edges)


# A small example in the pinned compiler's printed format. Check only the
# build reader. The gate job also runs it on both real ELF files.
EXAMPLE = """0000 <_start>:
0: auipc sp, 16
0004 <.Lpcrel_hi3>:
4: addi sp, sp, 0
8: lui t1, 2
c: mv t1, t1
10: mul t1, a0, t1
14: sub sp, sp, t1
0018 <__trap_stub>:
18: sd sp, 16(t3)
1c: ld sp, 328(t0)
20: jalr -16(ra) <trap_rust>
0024 <__trap_return>:
24: ld sp, 16(t3)
0028 <trap_rust>:
28: addi sp, sp, -64
2c: ret
0030 <gate::harts::park_loop>:
30: mv sp, a1
34: j 0x38 <gate::harts::parked>
0038 <gate::harts::parked>:
38: ret
"""


class Reader(unittest.TestCase):
    @patch.object(audit, "TABLES", {"owner": [2]})
    def test_local_labels_cannot_jump_out_or_allocate_the_frame_again(self):
        code = {"owner": [(4, "addi sp, sp, -16"), (8, "jr a0"), (12, "ret")]}

        def labels(target, count=2):
            data = (12).to_bytes(8, "little") + target.to_bytes(8, "little")
            return SimpleNamespace(
                symbols={".LJTI1_0": 16}, flat=lambda: (16, data[: count * 8])
            )

        self.assertEqual(audit.local_tables("gate", labels(8), code), {"owner": [2]})
        for image in (labels(16), labels(4), labels(12, 1)):
            with self.assertRaises(ValueError):
                audit.local_tables("gate", image, code)

    def test_slot_extent_and_assembly_agree(self):
        code = audit.functions(EXAMPLE)
        symbols = {
            "__stack_top": 65536,
            "__stack_bottom": 0,
            "STACK_SIZE": 8192,
            "MAX_HARTS": 8,
        }
        self.assertEqual(audit.reset_stack(code, symbols), 8192)
        for field, size in symbols.items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit.reset_stack(code, {**symbols, field: size + 16})

    @patch.object(audit, "SWITCHES", {})
    def test_handoff_and_conditional_entry_checks(self):
        frames, edges = audit.inventory(audit.functions(EXAMPLE))
        self.assertEqual(dict(frames), {"trap_rust": 64})
        self.assertEqual(edges[audit.TRAP], {"trap_rust"})
        self.assertFalse(edges[audit.PARK])
        for line in (
            EXAMPLE.replace("mv sp, a1", "mv a0, a1"),
            EXAMPLE.replace("addi sp, sp, -64", "sub sp, sp, a0"),
            EXAMPLE.replace("2c: ret", "2c: j 0x28 <trap_rust>"),
            EXAMPLE.replace("2c: ret", "2c: jr a2"),
            EXAMPLE.replace("2c: ret", "2c: jalr a2"),
            EXAMPLE.replace("2c: ret", "2c: <unknown>"),
            EXAMPLE.replace("2c: ret", "  2c? unsupported"),
            EXAMPLE.replace("ld sp, 328(t0)", "ld sp, 16(t0)"),
        ):
            with self.subTest(example=line), self.assertRaises(ValueError):
                audit.inventory(audit.functions(line))

    def test_the_panic_size_exception_only_applies_to_the_checked_constant(self):
        panic = ["li a3, 360", "li a2, 0", "auipc ra, 3", f"jalr 0(ra) <{audit.SEND}>"]
        send = [
            *["nop"] * 5,
            "mv s2, a3",
            "lui a3, 1",
            "addi a3, a3, 1",
            "bgeu s2, a3, 0xa <label>",
            "ret",
            "lui a2, 1",
            "li a0, 0",
            "mv a1, s2",
            "auipc ra, 3",
            f"jalr 0(ra) <{audit.BOUNDS}>",
        ]
        code = {audit.PANIC: list(enumerate(panic)), audit.SEND: list(enumerate(send))}
        audit.panic_diagnostic(code)
        for name, offset, change in (
            (audit.PANIC, 0, "li a3, 5000"),
            (audit.SEND, 6, "lui a3, 2"),
            (audit.SEND, 8, "bgeu s2, a3, 0x8 <label>"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                modified = list(code[name])
                modified[offset] = (offset, change)
                audit.panic_diagnostic({**code, name: modified})
