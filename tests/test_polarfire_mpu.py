"""Pinned geometry and fail-closed ordering for the pre-interface IOPMP probe."""

from __future__ import annotations

import unittest

from harness.platforms.polarfire_mpu import (
    ADDR_MODE_NAPOT,
    MODE_SHIFT,
    MPU_BASE,
    MpuProbe,
    MpuProbeError,
    Master,
    Permission,
    REGION_COUNTS,
    VIOLATION_STATUS,
    decode_region,
    encode_napot,
    region_address,
    status_address,
)


class MemoryRig:
    def __init__(self):
        self.memory: dict[int, int] = {}
        self.writes: list[tuple[int, bytes]] = []
        self.corrupt_enabled_readback = False
        self.corrupt_disabled_readbacks = 0

    def peek(self, address: int, length: int) -> bytes:
        value = self.memory.get(address, 0)
        if (
            self.corrupt_enabled_readback
            and length == 8
            and ((value >> MODE_SHIFT) & 0x7)
        ):
            value ^= 1
        if self.corrupt_disabled_readbacks and self.writes and length == 8:
            self.corrupt_disabled_readbacks -= 1
            value ^= 1
        return value.to_bytes(length, "little")

    def poke(self, address: int, data: bytes) -> None:
        self.writes.append((address, bytes(data)))
        value = int.from_bytes(data, "little")
        if address == VIOLATION_STATUS:
            self.memory[address] = self.memory.get(address, 0) & ~value
        else:
            self.memory[address] = value


class TestPolarFireMpuEncoding(unittest.TestCase):
    def test_gem0_geometry_matches_the_pinned_vendor_hal(self):
        self.assertEqual(
            [REGION_COUNTS[master] for master in Master],
            [16, 16, 8, 4, 8, 8, 4, 4, 8, 2],
        )
        self.assertEqual(region_address(Master.GEM0, 0), MPU_BASE + 4 * 0x100)
        self.assertEqual(region_address(Master.GEM0, 7), MPU_BASE + 4 * 0x100 + 56)
        self.assertEqual(status_address(Master.GEM0), MPU_BASE + 4 * 0x100 + 0x80)
        with self.assertRaisesRegex(ValueError, "has 8 MPU regions"):
            region_address(Master.GEM0, 8)

    def test_napot_round_trip_is_exact(self):
        raw = encode_napot(0x8000_0000, 0x1_0000)
        self.assertEqual(raw, 0x1B00_0000_2000_1FFF)
        region = decode_region(3, raw)
        self.assertEqual(region.index, 3)
        self.assertEqual(region.base, 0x8000_0000)
        self.assertEqual(region.size, 0x1_0000)
        self.assertEqual(region.address_mode, ADDR_MODE_NAPOT)
        self.assertEqual(region.permissions, Permission.READ | Permission.WRITE)
        self.assertFalse(region.locked)
        self.assertEqual(region.reserved, 0)

    def test_invalid_ranges_are_refused_before_any_hardware_access(self):
        for base, size in (
            (0x8000_0000, 2048),
            (0x8000_0000, 12_288),
            (0x8000_1000, 0x1_0000),
            ((1 << 40) - 0x1000, 0x2000),
        ):
            with self.subTest(base=base, size=size):
                with self.assertRaises(ValueError):
                    encode_napot(base, size)


class TestPolarFireMpuProbe(unittest.TestCase):
    def setUp(self):
        self.rig = MemoryRig()
        self.probe = MpuProbe(self.rig, Master.GEM0)  # type: ignore[arg-type]

    def test_exclusive_install_revokes_every_region_before_grant(self):
        wide = encode_napot(0x8000_0000, 0x4000_0000)
        for index in range(8):
            self.rig.memory[region_address(Master.GEM0, index)] = wide

        got = self.probe.install_exclusive(0x9000_0000, 0x1_0000)
        self.assertEqual((got.base, got.size), (0x9000_0000, 0x1_0000))
        self.assertEqual(
            len([entry for entry in self.probe.snapshot() if entry.grants_access]),
            1,
        )

        first_eight = self.rig.writes[:8]
        self.assertEqual(
            [address for address, _ in first_eight],
            [region_address(Master.GEM0, i) for i in range(8)],
        )
        self.assertTrue(all(
            ((int.from_bytes(data, "little") >> MODE_SHIFT) & 0xFF) == 0
            for _, data in first_eight
        ))
        self.assertNotEqual(
            (int.from_bytes(self.rig.writes[-1][1], "little") >> MODE_SHIFT) & 0x7,
            0,
        )

    def test_access_granting_lock_refuses_before_any_write(self):
        self.rig.memory[region_address(Master.GEM0, 2)] = encode_napot(
            0x8000_0000, 0x1_0000, lock=True,
        )
        with self.assertRaisesRegex(MpuProbeError, r"locked regions \[2\]"):
            self.probe.revoke_all()
        self.assertEqual(self.rig.writes, [])

    def test_disabled_locked_region_is_safe_to_leave_in_place(self):
        self.rig.memory[region_address(Master.GEM0, 2)] = 0x123 | (0x80 << MODE_SHIFT)
        after = self.probe.revoke_all()
        self.assertFalse(any(region.grants_access for region in after))
        self.assertNotIn(
            region_address(Master.GEM0, 2),
            [address for address, _ in self.rig.writes],
        )

    def test_failed_enable_attempts_emergency_revocation(self):
        self.rig.corrupt_enabled_readback = True
        with self.assertRaisesRegex(MpuProbeError, "enable exclusive"):
            self.probe.install_exclusive(0x9000_0000, 0x1_0000)
        target_writes = [
            int.from_bytes(data, "little")
            for address, data in self.rig.writes
            if address == region_address(Master.GEM0, 0)
        ]
        self.assertGreaterEqual(len(target_writes), 3)
        self.assertEqual((target_writes[-1] >> MODE_SHIFT) & 0xFF, 0)

    def test_zero_permission_grant_is_refused_before_writes(self):
        with self.assertRaisesRegex(ValueError, "at least one permission"):
            self.probe.install_exclusive(
                0x9000_0000, 0x1_0000, Permission(0),
            )
        self.assertEqual(self.rig.writes, [])

    def test_disabled_register_roundtrip_restores_exact_state(self):
        address = region_address(Master.GEM0, 7)
        self.rig.memory[address] = 0x1234
        result = self.probe.roundtrip_disabled()
        self.assertEqual(result.index, 7)
        self.assertNotEqual(result.staged, result.before)
        self.assertEqual(result.restored, result.before)
        self.assertEqual(self.rig.memory[address], 0x1234)
        self.assertEqual(
            [int.from_bytes(data, "little") for _, data in self.rig.writes],
            [result.staged, result.before],
        )

    def test_roundtrip_refuses_enabled_or_locked_target_before_write(self):
        address = region_address(Master.GEM0, 7)
        for raw, message in (
            (encode_napot(0x8000_0000, 0x1000), "not fully disabled"),
            (
                encode_napot(
                    0x8000_0000,
                    0x1000,
                    permissions=Permission(0),
                ),
                "not fully disabled",
            ),
            (0x1234 | (0x80 << MODE_SHIFT), "is locked"),
        ):
            with self.subTest(message=message):
                self.rig.memory[address] = raw
                with self.assertRaisesRegex(MpuProbeError, message):
                    self.probe.roundtrip_disabled()
                self.assertEqual(self.rig.writes, [])

    def test_bad_disabled_readback_attempts_exact_restoration(self):
        address = region_address(Master.GEM0, 7)
        self.rig.memory[address] = 0x1234
        self.rig.corrupt_disabled_readbacks = 1
        with self.assertRaisesRegex(MpuProbeError, "stage disabled"):
            self.probe.roundtrip_disabled()
        self.assertEqual(
            int.from_bytes(self.rig.writes[-1][1], "little"),
            0x1234,
        )

    def test_violation_preserves_the_vendor_failed_bit_discrepancy(self):
        self.rig.memory[VIOLATION_STATUS] = 1 << int(Master.GEM0)
        self.rig.memory[status_address(Master.GEM0)] = (
            0x1234 | (1 << 38) | (7 << 39) | (1 << 43)
        )
        violation = self.probe.violation()
        self.assertTrue(violation.global_pending)
        self.assertTrue(violation.write)
        self.assertEqual(violation.transaction_id, 7)
        self.assertFalse(violation.bit42)
        self.assertTrue(violation.failed_bit43)

        # If the adjacent vendor comment is right instead, the alleged failed
        # bit is also the high transaction-id bit under the declared bitfield.
        self.rig.memory[status_address(Master.GEM0)] |= 1 << 42
        ambiguous = self.probe.violation()
        self.assertTrue(ambiguous.bit42)
        self.assertEqual(ambiguous.transaction_id, 15)

        self.probe.clear_global_violation()
        self.assertFalse(self.probe.violation().global_pending)


if __name__ == "__main__":
    unittest.main()
