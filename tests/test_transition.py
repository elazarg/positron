"""M5's generation-specific world descriptor and opaque semantic capsule."""

from __future__ import annotations

import dataclasses
import unittest

from harness.become import (
    CapsuleFlags,
    CapsuleKind,
    CapsuleSection,
    ContinuationCapsule,
    TransitionFormatError,
    WorldDescriptor,
    cell_range,
    crc32,
)
from harness.protocol.schema import Priv


CELL_BASE = 0x8040_0000
CELL_SHIFT = 16
CELL = CELL_BASE | CELL_SHIFT
IO_CELL = 0x1000_1000 | 12
SHARED_CELL = 0x8180_0000 | 16


def descriptor(**changes) -> WorldDescriptor:
    values = {
        "generation": 1,
        "cell": CELL,
        "pc": CELL_BASE + 0x100,
        "sp": CELL_BASE + (1 << CELL_SHIFT),
        "capsule_addr": CELL_BASE + 0x800,
        "capsule_len": 128,
        "cell_hash": bytes(range(32)),
        "deadline_us": 100_000,
        "hart": 2,
        "priv": Priv.S,
    }
    values.update(changes)
    return WorldDescriptor(**values)


class DescriptorTests(unittest.TestCase):
    def test_fixed_wire_form_round_trips(self):
        """One layout, one length, whether or not the optional cells are used."""
        encoded = descriptor().encode()
        self.assertEqual(len(encoded), 112)
        self.assertEqual(WorldDescriptor.decode(encoded), descriptor())
        self.assertEqual(WorldDescriptor.from_json(descriptor().to_json()), descriptor())
        with_io = descriptor(io_cell=IO_CELL)
        self.assertEqual(len(with_io.encode()), 112)
        self.assertEqual(WorldDescriptor.decode(with_io.encode()), with_io)
        with_shared = descriptor(io_cell=IO_CELL, shared_cell=SHARED_CELL)
        self.assertEqual(len(with_shared.encode()), 112)
        self.assertEqual(WorldDescriptor.decode(with_shared.encode()), with_shared)
        self.assertEqual(
            WorldDescriptor.from_json(with_shared.to_json()),
            with_shared,
        )

    def test_a_short_descriptor_is_refused(self):
        """The gate has one parser; an older, shorter layout is not a descriptor."""
        with self.assertRaisesRegex(TransitionFormatError, "112"):
            WorldDescriptor.decode(descriptor().encode()[:96])

    def test_cell_encoding_has_one_exact_interpretation(self):
        self.assertEqual(cell_range(CELL), (CELL_BASE, CELL_BASE + (1 << CELL_SHIFT)))
        with self.assertRaisesRegex(TransitionFormatError, "aligned"):
            cell_range(0x8040_8000 | CELL_SHIFT)
        with self.assertRaisesRegex(TransitionFormatError, "shift"):
            cell_range(CELL_BASE | 11)

    def test_entry_stack_and_capsule_must_stay_inside_the_cell(self):
        bad = (
            descriptor(pc=CELL_BASE - 4),
            descriptor(sp=CELL_BASE + 8),
            descriptor(capsule_addr=CELL_BASE + (1 << CELL_SHIFT) - 64),
            descriptor(capsule_len=0),
            descriptor(cell_hash=b"short"),
        )
        for candidate in bad:
            with self.subTest(candidate=candidate):
                with self.assertRaises(TransitionFormatError):
                    candidate.encode()

    def test_gate_overlap_and_m_mode_are_structural_failures(self):
        self.assertTrue(descriptor(priv=Priv.M).problems())
        self.assertIn(
            "successor cell overlaps the gate",
            descriptor().problems((CELL_BASE, CELL_BASE + 0x1000)),
        )
        self.assertIn(
            "I/O cell overlaps the successor RAM cell",
            descriptor(io_cell=CELL).problems(),
        )
        self.assertIn(
            "shared cell overlaps the successor RAM cell",
            descriptor(shared_cell=CELL).problems(),
        )
        self.assertIn(
            "shared cell overlaps the I/O cell",
            descriptor(io_cell=IO_CELL, shared_cell=IO_CELL).problems(),
        )

    def test_reserved_wire_bits_cannot_acquire_later_meaning_silently(self):
        encoded = bytearray(descriptor().encode())
        encoded[4] = 1
        with self.assertRaisesRegex(TransitionFormatError, "flags/reserved"):
            WorldDescriptor.decode(bytes(encoded))


class CapsuleTests(unittest.TestCase):
    def setUp(self):
        self.capsule = ContinuationCapsule(
            predecessor_generation=0,
            successor_generation=1,
            next_commit=19,
            sections=(
                CapsuleSection(CapsuleKind.OBLIGATIONS, 1, b'["serve-shell"]'),
                CapsuleSection(CapsuleKind.PENDING_EVENTS, 1, b""),
                CapsuleSection(CapsuleKind.DEVICE_CONTINUATIONS, 1, b"none"),
                CapsuleSection(CapsuleKind.LEDGER, 3, b'{"owner":"world:1"}'),
                CapsuleSection(
                    CapsuleKind.SHARED_IMMUTABLE,
                    1,
                    b'{"addr":2153775104,"length":4096}',
                    CapsuleFlags.IMMUTABLE_REFERENCE,
                ),
            ),
        )

    def test_every_required_semantic_kind_round_trips_opaquely(self):
        encoded = self.capsule.encode()
        self.assertEqual(ContinuationCapsule.decode(encoded), self.capsule)
        self.assertEqual(
            {section.kind for section in self.capsule.sections},
            set(CapsuleKind),
        )

    def test_directory_and_each_payload_are_covered_by_crcs(self):
        encoded = bytearray(self.capsule.encode())
        for offset in (48, len(encoded) - 1):
            damaged = encoded.copy()
            damaged[offset] ^= 1
            with self.subTest(offset=offset):
                with self.assertRaisesRegex(TransitionFormatError, "CRC"):
                    ContinuationCapsule.decode(bytes(damaged))

    def test_sections_cannot_overlap_or_leave_hidden_trailing_state(self):
        encoded = bytearray(self.capsule.encode())
        # First section's offset field is at header + 8 bytes into its entry.
        encoded[56:60] = (48).to_bytes(4, "little")
        # Repair the body CRC so the directory-structure check is what rejects it.
        encoded[32:36] = crc32(bytes(encoded[48:])).to_bytes(4, "little")
        with self.assertRaisesRegex(TransitionFormatError, "overlap"):
            ContinuationCapsule.decode(bytes(encoded))

        trailing = self.capsule.encode() + b"x"
        total = len(trailing)
        trailing = bytearray(trailing)
        trailing[28:32] = total.to_bytes(4, "little")
        trailing[32:36] = crc32(bytes(trailing[48:])).to_bytes(4, "little")
        with self.assertRaisesRegex(TransitionFormatError, "trailing"):
            ContinuationCapsule.decode(bytes(trailing))

    def test_generation_and_commit_counters_are_explicit_semantic_state(self):
        encoded = self.capsule.encode()
        changed = dataclasses.replace(self.capsule, successor_generation=2)
        self.assertNotEqual(encoded, changed.encode())
        self.assertEqual(ContinuationCapsule.decode(encoded).next_commit, 19)


if __name__ == "__main__":
    unittest.main()
