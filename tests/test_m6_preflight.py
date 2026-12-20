"""The first physical inspection is read-only and rejects the wrong substrate."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from bench.m6_preflight import EXPECTED_GATE_LEN, EXPECTED_HARTS, inspect
from harness.platforms.polarfire_mpu import MODE_SHIFT, Master, region_address
from harness.protocol import schema
from harness.verbs.api import Hello


RV64_IMASU = (
    2 << 62
    | 1 << (ord("I") - ord("A"))
    | 1 << (ord("M") - ord("A"))
    | 1 << (ord("A") - ord("A"))
    | 1 << (ord("S") - ord("A"))
    | 1 << (ord("U") - ord("A"))
)


class FirstBootRig:
    def __init__(self):
        self.hello_value = Hello(
            proto_ver=schema.PROTO_VERSION,
            gate_ver=5,
            nharts=4,
            boot_hart=1,
            gate_start=0x8000_0000,
            gate_len=0x1B000,
            dtb_addr=0,
            dtb_len=0,
            tick_us=100_000,
            backend="gateport-serial",
        )
        self.memory: dict[int, int] = {}
        self.time = 100
        self.writes: list[tuple[int, bytes]] = []

    def hello(self) -> Hello:
        return self.hello_value

    def sysreg(self, csr, rw="r", value=None, hart=0) -> int:
        if csr == "mhartid":
            return hart
        if csr == "misa":
            return RV64_IMASU
        if csr == "time":
            self.time += 1
            return self.time
        if csr == "pmpcfg0":
            return int.from_bytes(bytes([8, 9, 8, 11, 8, 15, 8, 15]), "little")
        if str(csr).startswith("pmpaddr"):
            claim = 0x0C20_0004 + 0x2000 * hart
            limits = [0x0200_BFF8, 0x0201_0000, claim, claim + 4, 0x2000_8000,
                      0x8000_0000, 0x8001_B000, (1 << 56) - 4]
            return limits[int(csr[7:])] >> 2
        raise AssertionError(f"unexpected CSR {csr}")

    def peek(self, address: int, length: int) -> bytes:
        return self.memory.get(address, 0).to_bytes(length, "little")

    def poke(self, address: int, data: bytes) -> None:
        self.writes.append((address, data))


class TestM6Preflight(unittest.TestCase):
    def test_current_elf_matches_the_expected_protected_range(self):
        sidecar = Path(__file__).resolve().parents[1] / "gate/gate-beaglev-fire.json"
        symbols = json.loads(sidecar.read_text())["symbols"]
        self.assertEqual(symbols["__gate_end"] - symbols["__gate_start"], EXPECTED_GATE_LEN)

    def test_a_rounded_claim_boundary_is_rejected(self):
        rig = FirstBootRig()
        original = rig.sysreg

        def rounded(csr, rw="r", value=None, hart=0):
            value = original(csr, rw, value, hart)
            return value & ~1023 if csr == "pmpaddr2" else value

        rig.sysreg = rounded  # type: ignore[method-assign]
        self.assertFalse(inspect(rig)["ok"])  # type: ignore[arg-type]
        self.assertEqual(rig.writes, [])

    def test_expected_first_boot_passes_without_any_write(self):
        rig = FirstBootRig()
        result = inspect(rig)  # type: ignore[arg-type]
        self.assertTrue(result["ok"])
        self.assertTrue(all(result["checks"].values()))
        self.assertEqual(result["hart_ids"], {str(h): h for h in EXPECTED_HARTS})
        self.assertEqual(len(result["gem0_iopmp"]), 8)
        self.assertEqual(rig.writes, [])

    def test_wrong_physical_hart_identity_is_visible(self):
        rig = FirstBootRig()
        original = rig.sysreg

        def wrong(csr, rw="r", value=None, hart=0):
            return 0 if csr == "mhartid" and hart == 4 else original(
                csr, rw=rw, value=value, hart=hart,
            )

        rig.sysreg = wrong  # type: ignore[method-assign]
        result = inspect(rig)  # type: ignore[arg-type]
        self.assertFalse(result["ok"])
        self.assertFalse(result["checks"]["physical hart ids are U54_1 through U54_4"])

    def test_locked_wide_open_gem_region_rejects_the_substrate(self):
        rig = FirstBootRig()
        # NAPOT + RW + lock. The address is irrelevant to this read-only check:
        # any immutable access grant prevents POSITRON from later narrowing GEM0.
        rig.memory[region_address(Master.GEM0, 3)] = (
            (0x80 | 0x18 | 0x03) << MODE_SHIFT
        )
        result = inspect(rig)  # type: ignore[arg-type]
        self.assertFalse(result["ok"])
        self.assertFalse(result["checks"]["GEM0 has no immutable access grant"])
        self.assertEqual(rig.writes, [])


if __name__ == "__main__":
    unittest.main()
