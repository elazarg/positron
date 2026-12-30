"""A FAT32 prefix for the notebook and a bounded, implicit zero tail."""

import struct
from contextlib import contextmanager

from bench.keep_file import build
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check
from harness.devices.faultdisk import DiskError, FaultDisk
from tools import x86_media as fat
from tools.boot_cycle import build as slots

# From the published USB probe. The disk identity remains the artificial
# QEMU fixture. Reserved space and FAT lengths are choices for this test.
BLOCKS = 120126720
PARTITION = 120124608
SECTOR = fat.SECTOR
SPC = 64
CLUSTER = SPC * SECTOR
RESERVED = 64
FAT_SECTORS = 14688
ROOT = (fat.ESP_FIRST + RESERVED + 2 * FAT_SECTORS) * SECTOR
CLUSTERS = (PARTITION - RESERVED - 2 * FAT_SECTORS) // SPC
ENTRY = ROOT + 3 * 32
SIZE = BLOCKS * SECTOR


def offset(cluster):
    return ROOT + (cluster - 2) * CLUSTER


def dimensions(raw):
    base = fat.ESP_FIRST * SECTOR
    first, blocks = struct.unpack_from("<II", raw, 454)
    size, spc, reserved, fats = struct.unpack_from("<HBHB", raw, base + 11)
    hidden, length, fat_sectors, _, root = struct.unpack_from("<5I", raw, base + 28)
    return {
        "disk_blocks": SIZE // size,
        "first": first,
        "partition_blocks": blocks,
        "bytes_per_sector": size,
        "sectors_per_cluster": spc,
        "fats": fats,
        "hidden": hidden,
        "sectors": length,
        "root": root,
        "reserved": reserved,
        "fat_sectors": fat_sectors,
        "prefix_bytes": len(raw),
    }


def expand(raw):
    """Repack only the generated four directories and contiguous test files."""
    check(
        len(raw) == fat.IMAGE_BYTES
        and struct.unpack_from("<I", raw, 440)[0] == 0x042FEB41
        and struct.unpack_from("<II", raw, 454) == (fat.ESP_FIRST, fat.ESP_SECTORS),
        "Need the small QEMU notebook fixture",
    )
    result = bytearray(fat.IMAGE_BYTES)
    result[:SECTOR] = raw[:SECTOR]
    struct.pack_into("<I", result, 458, PARTITION)
    table = bytearray(FAT_SECTORS * SECTOR)
    struct.pack_into("<6I", table, 0, 0x0FFFFFF8, *([fat.EOC] * 5))
    cluster = 6
    # The generator in bench.boot_cycle.media appends files in this order.
    source = fat.ROOT_LBA + 4
    for index in (1, 2, 3, 0):
        start = (fat.ROOT_LBA + index) * SECTOR
        directory = bytearray(raw[start : start + SECTOR])
        for entry in range(0, SECTOR, 32):
            if not directory[entry]:
                break
            if directory[entry + 11] in (8, 16):
                continue
            first, n = struct.unpack_from("<HI", directory, entry + 26)
            check(
                directory[entry + 11] == 32
                and n > 0
                and not any(directory[entry + 20 : entry + 22])
                and fat.ROOT_LBA + first - 2 == source
                and source * SECTOR + n <= len(raw)
                and offset(cluster) + n <= len(result),
                "Unexpected source allocation",
            )
            pos = offset(cluster)
            result[pos : pos + n] = raw[source * SECTOR : source * SECTOR + n]
            source += (n + SECTOR - 1) // SECTOR
            struct.pack_into("<H", directory, entry + 26, cluster)
            last = cluster + (n - 1) // CLUSTER
            for c in range(cluster, last + 1):
                struct.pack_into("<I", table, 4 * c, c + 1 if c < last else fat.EOC)
            cluster = last + 1
        pos = offset(index + 2)
        result[pos : pos + SECTOR] = directory

    base = fat.ESP_FIRST * SECTOR
    boot = bytearray(raw[base : base + 3 * SECTOR])
    struct.pack_into("<BH", boot, 13, SPC, RESERVED)
    struct.pack_into("<II", boot, 32, PARTITION, FAT_SECTORS)
    struct.pack_into("<II", boot, SECTOR + 488, CLUSTERS - (cluster - 2), cluster)
    for at in (base, base + 6 * SECTOR):
        result[at : at + len(boot)] = boot
    for at in (ROOT - 2 * len(table), ROOT - len(table)):
        result[at : at + len(table)] = table
    for pos, name, length in (
        (ENTRY - 32, b"POSBOOT UPD", slots.FILE_SIZE),
        (ENTRY, b"POSNOTE BIN", build.SIZE),
    ):
        check(
            result[pos : pos + 11] == name
            and struct.unpack_from("<I", result, pos + 28)[0] == length,
            "Expected the bank and notebook",
        )
    bank = offset(struct.unpack_from("<H", result, ENTRY - 32 + 26)[0])
    note = offset(struct.unpack_from("<H", result, ENTRY + 26)[0])
    check(
        note == bank + slots.FILE_SIZE and note + build.SIZE == offset(cluster),
        "Unexpected notebook placement",
    )
    return bytes(result), bank


class LargeDisk(FaultDisk):
    """QEMU sees the advertised capacity. Only the populated prefix is writable."""

    def __init__(self, path):
        super().__init__(path)
        self.prefix = self.size
        self.size = SIZE
        self.refused = 0

    def read(self, offset, length):
        if length > self.prefix:
            raise DiskError("Unexpected read length")
        data = super().read(offset, length)
        if len(data) != max(0, min(length, self.prefix - offset)):
            raise DiskError("Incomplete prefix")
        return data.ljust(length, b"\0")

    def write(self, offset, data):
        if offset + len(data) > self.prefix:
            self.refused += 1
            raise DiskError("Write outside the test prefix")
        super().write(offset, data)


@contextmanager
def storage(raw, *, visits=None):
    check(len(raw) == fat.IMAGE_BYTES, "Expected a compact virtual disk")
    with fixture(raw, disk_type=LargeDisk) as backend:
        yield backend
    disk = backend.disk
    check(not disk.refused, "Write to the implicit tail")
    if visits is not None:
        tail = [
            r["offset"] + r["length"]
            for r in disk.log
            if r["event"] == "read" and r["offset"] + r["length"] > disk.prefix
        ]
        visits.append(
            {
                "advertised": disk.size,
                "prefix": disk.prefix,
                "tail_reads": len(tail),
                "tail_read_end": max(tail, default=None),
                "tail_writes": disk.refused,
            }
        )
