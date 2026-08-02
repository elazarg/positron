"""Experimental PolarFire external-master MPU probe.

This is intentionally *not* a new gate verb. It uses ordinary ``peek`` and
``poke`` to perform the first direct-silicon experiment described in
``gate/targets/beaglev-fire.md``. Only after those experiments may an IOPMP
operation become part of the trusted transition interface.

Register geometry and encoding come from Microchip's ``mss_mpu.[ch]`` at the
platform revision pinned in that dossier. The vendor calls these blocks MPUs;
POSITRON calls their role IOPMP to distinguish them from the U54s' CPU PMP.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from ..verbs.api import Rig

MPU_BASE = 0x2000_5000
MPU_STRIDE = 0x100
REGION_STRIDE = 8
STATUS_OFFSET = 0x80

SYSREG_BASE = 0x2000_2000
VIOLATION_STATUS = SYSREG_BASE + 0xF0

PMP_BITS = 38
PMP_MASK = (1 << PMP_BITS) - 1
RESERVED_MASK = ((1 << 18) - 1) << PMP_BITS
MODE_SHIFT = 56
ADDR_MODE_NAPOT = 0x03
MIN_REGION_SIZE = 4096
ADDRESS_LIMIT = 1 << 40


class Master(enum.IntEnum):
    FIC0 = 0
    FIC1 = 1
    FIC2 = 2
    CRYPTO = 3
    GEM0 = 4
    GEM1 = 5
    USB = 6
    MMC = 7
    SCB = 8
    TRACE = 9


REGION_COUNTS: dict[Master, int] = {
    Master.FIC0: 16,
    Master.FIC1: 16,
    Master.FIC2: 8,
    Master.CRYPTO: 4,
    Master.GEM0: 8,
    Master.GEM1: 8,
    Master.USB: 4,
    Master.MMC: 4,
    Master.SCB: 8,
    Master.TRACE: 2,
}


class Permission(enum.IntFlag):
    READ = 1
    WRITE = 2
    EXECUTE = 4


class MpuProbeError(RuntimeError):
    """The raw hardware state could not establish the requested confinement."""


@dataclass(frozen=True)
class Region:
    index: int
    raw: int
    pmp: int
    permissions: Permission
    address_mode: int
    locked: bool
    base: int | None
    size: int | None
    reserved: int

    @property
    def grants_access(self) -> bool:
        return self.address_mode != 0 and bool(self.permissions)


@dataclass(frozen=True)
class Violation:
    master: Master
    global_status: int
    raw: int
    address_field: int
    write: bool
    transaction_id: int
    failed_bit43: bool
    bit42: bool

    @property
    def global_pending(self) -> bool:
        return bool(self.global_status & (1 << int(self.master)))


@dataclass(frozen=True)
class DisabledRoundTrip:
    """One denied register value was changed and restored exactly."""

    index: int
    before: int
    staged: int
    restored: int


def region_address(master: Master, index: int) -> int:
    count = REGION_COUNTS[master]
    if not 0 <= index < count:
        raise ValueError(f"{master.name} has {count} MPU regions, not index {index}")
    return MPU_BASE + int(master) * MPU_STRIDE + index * REGION_STRIDE


def status_address(master: Master) -> int:
    return MPU_BASE + int(master) * MPU_STRIDE + STATUS_OFFSET


def encode_napot(
    base: int,
    size: int,
    permissions: Permission = Permission.READ | Permission.WRITE,
    *,
    lock: bool = False,
) -> int:
    """Encode one aligned power-of-two external-master region."""

    if size < MIN_REGION_SIZE or size & (size - 1):
        raise ValueError("IOPMP size must be a power of two of at least 4 KiB")
    if base < 0 or base % size:
        raise ValueError("IOPMP base must be non-negative and aligned to its size")
    if base + size > ADDRESS_LIMIT:
        raise ValueError("IOPMP range exceeds the 40-bit physical address space")
    if int(permissions) & ~0x7:
        raise ValueError("unknown IOPMP permission bits")

    # Vendor mss_mpu.c: ((base | ((size / 2) - 1)) >> 2), in a 38-bit field.
    pmp = (base | ((size // 2) - 1)) >> 2
    mode = int(permissions) | (ADDR_MODE_NAPOT << 3) | (0x80 if lock else 0)
    return (pmp & PMP_MASK) | (mode << MODE_SHIFT)


def decode_region(index: int, raw: int) -> Region:
    raw &= 0xFFFF_FFFF_FFFF_FFFF
    pmp = raw & PMP_MASK
    mode = (raw >> MODE_SHIFT) & 0xFF
    address_mode = (mode >> 3) & 0x3
    base: int | None = None
    size: int | None = None
    if address_mode == ADDR_MODE_NAPOT:
        ones = 0
        probe = pmp
        while probe & 1:
            ones += 1
            probe >>= 1
        size = 1 << (ones + 3)
        base = (pmp & ~((1 << ones) - 1)) << 2
    return Region(
        index=index,
        raw=raw,
        pmp=pmp,
        permissions=Permission(mode & 0x7),
        address_mode=address_mode,
        locked=bool(mode & 0x80),
        base=base,
        size=size,
        reserved=raw & RESERVED_MASK,
    )


class MpuProbe:
    """Raw, read-back-checked access to one external master's MPU.

    The device must already be quiesced by its device-specific recipe. This
    class cannot establish that precondition and therefore does not pretend to
    be a delegation API.
    """

    def __init__(self, rig: Rig, master: Master):
        self.rig = rig
        self.master = master

    def snapshot(self) -> tuple[Region, ...]:
        return tuple(
            decode_region(i, self._read64(region_address(self.master, i)))
            for i in range(REGION_COUNTS[self.master])
        )

    def revoke_all(self) -> tuple[Region, ...]:
        """Disable every mutable region, refusing before writes if a lock grants."""

        before = self.snapshot()
        locked = [region.index for region in before if region.locked and region.grants_access]
        if locked:
            raise MpuProbeError(
                f"{self.master.name} has access-granting locked regions {locked}; "
                "reset or different gateware is required"
            )
        for region in before:
            if not region.locked:
                # Retain only the address field. Address mode and permissions are
                # both zero, so an interrupted sequence denies rather than grants.
                self._write_exact(
                    region_address(self.master, region.index),
                    region.pmp,
                    f"revoke {self.master.name} region {region.index}",
                )
        after = self.snapshot()
        if any(region.grants_access for region in after):
            raise MpuProbeError(f"{self.master.name} still has an enabled MPU region")
        return after

    def install_exclusive(
        self,
        base: int,
        size: int,
        permissions: Permission = Permission.READ | Permission.WRITE,
        *,
        region: int = 0,
    ) -> Region:
        """Deny all regions, stage one disabled address, then enable and read back.

        A failure after the enabling write triggers a best-effort revocation of
        that entry. The still-running E51 can race these registers while stock HSS
        remains trusted; repeated physical readback is evidence, not a proof that
        the retained monitor never interferes.
        """

        address = region_address(self.master, region)
        if not permissions:
            raise ValueError("an exclusive IOPMP grant needs at least one permission")
        encoded = encode_napot(base, size, permissions)
        self.revoke_all()
        self._write_exact(address, encoded & PMP_MASK, "stage disabled IOPMP range")
        try:
            self._write_exact(address, encoded, "enable exclusive IOPMP range")
        except BaseException:
            try:
                self._write_exact(address, encoded & PMP_MASK, "revoke failed IOPMP grant")
            except BaseException as revoke_error:
                raise MpuProbeError(
                    "IOPMP enable failed and its emergency revocation did not read back"
                ) from revoke_error
            raise

        after = self.snapshot()
        grants = [entry for entry in after if entry.grants_access]
        if len(grants) != 1 or grants[0].index != region or grants[0].raw != encoded:
            try:
                self._write_exact(address, encoded & PMP_MASK, "revoke non-exclusive grant")
            except BaseException as revoke_error:
                raise MpuProbeError(
                    f"{self.master.name} readback was not exclusive and emergency "
                    "revocation failed"
                ) from revoke_error
            raise MpuProbeError(
                f"{self.master.name} readback was not one exclusive region"
            )
        return grants[0]

    def roundtrip_disabled(self, *, region: int | None = None) -> DisabledRoundTrip:
        """Change only a denied address field, read it back, and restore it.

        This is the first safe mutating silicon probe, not a grant operation.
        The mode and permission byte remains zero throughout. Any exception
        after the probe write triggers a best-effort exact restoration.
        """

        if region is None:
            region = REGION_COUNTS[self.master] - 1
        address = region_address(self.master, region)
        before = self.snapshot()
        target = before[region]
        if target.locked:
            raise MpuProbeError(
                f"{self.master.name} region {region} is locked; refusing write probe"
            )
        if (target.raw >> MODE_SHIFT) & 0xFF:
            raise MpuProbeError(
                f"{self.master.name} region {region} is not fully disabled; "
                "refusing write probe"
            )

        staged = encode_napot(0x8000_0000, MIN_REGION_SIZE) & PMP_MASK
        if staged == target.raw:
            staged = encode_napot(0x8000_1000, MIN_REGION_SIZE) & PMP_MASK
        try:
            self._write_exact(address, staged, "stage disabled IOPMP write probe")
        except BaseException:
            try:
                self._write_exact(address, target.raw, "restore failed IOPMP write probe")
            except BaseException as restore_error:
                raise MpuProbeError(
                    "disabled IOPMP write probe failed and its original raw value "
                    "did not restore"
                ) from restore_error
            raise

        try:
            self._write_exact(address, target.raw, "restore IOPMP write probe")
        except BaseException as restore_error:
            raise MpuProbeError(
                "disabled IOPMP write probe read back, but its original raw value "
                "did not restore"
            ) from restore_error

        after = self.snapshot()
        if tuple(entry.raw for entry in after) != tuple(entry.raw for entry in before):
            raise MpuProbeError(
                f"{self.master.name} state changed during the disabled write probe"
            )
        return DisabledRoundTrip(region, target.raw, staged, after[region].raw)

    def violation(self) -> Violation:
        global_status = int.from_bytes(self.rig.peek(VIOLATION_STATUS, 4), "little")
        raw = self._read64(status_address(self.master))
        return Violation(
            master=self.master,
            global_status=global_status,
            raw=raw,
            address_field=raw & PMP_MASK,
            write=bool(raw & (1 << 38)),
            transaction_id=(raw >> 39) & 0xF,
            # The vendor C bitfield puts `failed` at bit 43, while its adjacent
            # comment says offset 42. Preserve both observations until silicon
            # resolves the discrepancy.
            failed_bit43=bool(raw & (1 << 43)),
            bit42=bool(raw & (1 << 42)),
        )

    def clear_global_violation(self) -> None:
        bit = 1 << int(self.master)
        self.rig.poke(VIOLATION_STATUS, bit.to_bytes(4, "little"))
        got = int.from_bytes(self.rig.peek(VIOLATION_STATUS, 4), "little")
        if got & bit:
            raise MpuProbeError(
                f"{self.master.name} violation status did not clear by W1C"
            )

    def _read64(self, address: int) -> int:
        data = self.rig.peek(address, 8)
        if len(data) != 8:
            raise MpuProbeError(f"short IOPMP read at 0x{address:x}: {len(data)} bytes")
        return int.from_bytes(data, "little")

    def _write_exact(self, address: int, value: int, operation: str) -> None:
        self.rig.poke(address, value.to_bytes(8, "little"))
        got = self._read64(address)
        if got != value:
            raise MpuProbeError(
                f"{operation} did not read back: wrote 0x{value:016x}, "
                f"read 0x{got:016x}"
            )
