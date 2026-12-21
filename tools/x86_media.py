"""A reproducible GPT disk with one FAT32 ESP and one removable x64 loader.

This module only handles bytes. It never opens an image, drive or mount.
The format is a fixed profile of UEFI 2.11 chapters 5 and 13, Microsoft
FAT32 v1.03 and the PE32+ executable format. The IDs bind the image to the
loader for repeatable comparisons. Authenticity requires an external hash.
"""

from __future__ import annotations

import struct
from hashlib import sha256
from uuid import UUID, uuid5
from zlib import crc32

SECTOR = 512
IMAGE_BYTES = 40 << 20
LAST = IMAGE_BYTES // SECTOR - 1
ESP_FIRST = 2048
ESP_SECTORS = (38 << 20) // SECTOR
ESP_LAST = ESP_FIRST + ESP_SECTORS - 1
ESP_TYPE = UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b")
PATH = "EFI/BOOT/BOOTX64.EFI"

# One sector per cluster. Account for the two reserved FAT entries and
# two tables. Each FAT sector describes 128 data clusters.
RESERVED = 32
FAT_SECTORS = (ESP_SECTORS - RESERVED + 2 + 129) // 130
CLUSTERS = ESP_SECTORS - RESERVED - 2 * FAT_SECTORS
ROOT_LBA = ESP_FIRST + RESERVED + 2 * FAT_SECTORS
FILE_CLUSTER = 5  # clusters 2, 3, 4 hold the root, EFI and BOOT directories
EOC = 0x0fffffff
GPT_HEADER = struct.Struct("<8sIIIIQQQQ16sQIII")


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _check_loader(efi, *, boot_driver=False):
    """Verify the PE envelopes and a file-backed executable entry point."""
    _check(64 <= len(efi) <= (CLUSTERS - 3) * SECTOR, "EFI payload size outside bounds")
    pe, = struct.unpack_from("<I", efi, 60)
    _check(efi[:2] == b"MZ" and 64 <= pe <= len(efi) - 24 and efi[pe:pe+4] == b"PE\0\0",
           "Missing DOS or PE signature")
    machine, count, opt_len, flags = struct.unpack_from("<HH12xHH", efi, pe + 4)
    opt = pe + 24
    sections = opt + opt_len
    _check(machine == 0x8664 and flags & 2 and 1 <= count <= 96, "Expected an x64 executable")
    _check(opt_len >= 112 and sections + 40 * count <= len(efi), "Truncated PE headers")
    magic, = struct.unpack_from("<H", efi, opt)
    subsystem, = struct.unpack_from("<H", efi, opt + 68)
    _check(magic == 0x20b and subsystem == (11 if boot_driver else 10),
           "Expected a PE32+ EFI boot driver" if boot_driver else "Expected a PE32+ EFI application")
    entry, = struct.unpack_from("<I", efi, opt + 16)
    virtual_align, raw_align = struct.unpack_from("<II", efi, opt + 32)
    mapped, headers = struct.unpack_from("<II", efi, opt + 56)
    directories, = struct.unpack_from("<I", efi, opt + 108)
    _check(112 + directories * 8 <= opt_len and sections + count * 40 <= headers <= len(efi),
           "Invalid PE header extents")
    _check(512 <= raw_align <= 65536 and virtual_align >= raw_align
           and raw_align.bit_count() == virtual_align.bit_count() == 1
           and (virtual_align >= 4096 or virtual_align == raw_align)
           and not (mapped % virtual_align or headers % raw_align), "Invalid PE alignment")
    executable = False
    memory_end = file_end = headers
    for index in range(count):
        size, rva, raw_size, offset, perms = struct.unpack_from(
            "<IIII12xI", efi, sections + 40 * index + 8)
        _check(memory_end <= rva and rva + size <= mapped and not rva % virtual_align,
               "Invalid mapped PE section")
        memory_end = rva + size
        if raw_size:
            _check(file_end <= offset and offset + raw_size <= len(efi)
                   and not (offset % raw_align or raw_size % raw_align), "Invalid PE file data")
            file_end = offset + raw_size
        if perms & 0x20000000 and rva <= entry < rva + min(size, raw_size):
            executable = True
    _check(executable, "Entry point is outside executable file data")


def _gpt(image, disk_id, partition_id):
    # Protective MBR, CHS geometry 255 heads and 63 sectors per track.
    cylinder, track = divmod(LAST, 255 * 63)
    head, sector = divmod(track, 63)
    struct.pack_into("<8BII", image, 446, 0, 0, 2, 0, 0xee, head, sector + 1, cylinder, 1, LAST)
    image[510:512] = b"\x55\xaa"

    entries = bytearray(128 * 128)
    struct.pack_into("<16s16sQQQ72s", entries, 0, ESP_TYPE.bytes_le, partition_id.bytes_le,
                     ESP_FIRST, ESP_LAST, 0, "POSITRON".encode("utf-16le"))
    for header, other, table in ((1, LAST, 2), (LAST, 1, LAST - 32)):
        offset = table * SECTOR
        image[offset:offset+len(entries)] = entries
        record = bytearray(GPT_HEADER.pack(
            b"EFI PART", 0x10000, GPT_HEADER.size, 0, 0, header, other,
            34, LAST - 33, disk_id.bytes_le, table, 128, 128, crc32(entries)))
        struct.pack_into("<I", record, 16, crc32(record))
        offset = header * SECTOR
        image[offset:offset+len(record)] = record


def _fat32(image, disk_id, occupied, ends=()):
    # The FAT32 three-sector boot record and its backup include FSInfo.
    boot = bytearray(3 * SECTOR)
    struct.pack_into("<3s8sHBHBHHBHHHII", boot, 0, b"\xeb\x58\x90", b"POSITRON", SECTOR,
                     1, RESERVED, 2, 0, 0, 0xf8, 0, 63, 255, ESP_FIRST, ESP_SECTORS)
    struct.pack_into("<IHHIHH", boot, 36, FAT_SECTORS, 0, 0, 2, 1, 6)
    struct.pack_into("<BBB4s11s8s", boot, 64, 0x80, 0, 0x29, disk_id.bytes_le[:4],
                     b"POSITRON   ", b"FAT32   ")
    boot[90:92] = b"\xeb\xfe"  # no legacy BIOS loader
    struct.pack_into("<I", boot, SECTOR, 0x41615252)
    free = CLUSTERS - occupied
    struct.pack_into("<III", boot, SECTOR + 484, 0x61417272, free,
                     occupied + 2 if free else 0xffffffff)
    for end in (SECTOR, 2 * SECTOR, 3 * SECTOR):
        boot[end-2:end] = b"\x55\xaa"
    for lba in (ESP_FIRST, ESP_FIRST + 6):
        image[lba*SECTOR:(lba+3)*SECTOR] = boot

    fat = bytearray(FAT_SECTORS * SECTOR)
    struct.pack_into("<5I", fat, 0, 0x0ffffff8, EOC, EOC, EOC, EOC)
    for cluster in range(FILE_CLUSTER, occupied + 1):
        struct.pack_into("<I", fat, 4 * cluster, cluster + 1)
    struct.pack_into("<I", fat, 4 * (occupied + 1), EOC)
    for end in ends:
        struct.pack_into("<I", fat, 4 * end, EOC)
    for lba in (ESP_FIRST + RESERVED, ESP_FIRST + RESERVED + FAT_SECTORS):
        image[lba*SECTOR:(lba+FAT_SECTORS)*SECTOR] = fat


def _entry(name, flags, cluster, size=0):
    # The first cluster of every directory and the file fits in 16 bits.
    # 0x21 is the first encodable FAT date, 1980-01-01.
    return struct.pack("<11sB4xHH4xHHI", name.ljust(11, b" "), flags, 0x21, 0x21,
                       0x21, cluster, size)


def build(efi: bytes, *, drivers=(), trace_key=None) -> bytes:
    """Package one x64 EFI application in a read-only-by-convention image."""
    _check_loader(efi)
    disk_id = uuid5(ESP_TYPE, "positron:" + sha256(efi).hexdigest())
    image = bytearray(IMAGE_BYTES)
    _gpt(image, disk_id, uuid5(disk_id, PATH))
    _check(len(drivers) <= 2 and len({name for name, _ in drivers}) == len(drivers),
           "Duplicate or excessive driver files")
    for name, data in drivers:
        _check(name in (b"MOUSE   DRV", b"NATIVE  DRV") and 0 < len(data) <= 65536,
               "Unexpected driver file")
    if trace_key is not None:
        _check(len(drivers) == 1 and drivers[0][0] == b"MOUSE   DRV"
               and type(trace_key) is bytes and len(trace_key) == 16,
               "Expected a pointer lab and a 16-byte guest observer key")
        drivers = (*drivers, (b"TRACE   KEY", trace_key))
    root = ROOT_LBA * SECTOR
    directories = [
        [_entry(b"POSITRON", 8, 0), _entry(b"EFI", 16, 3)],
        [_entry(b".", 16, 3), _entry(b"..", 16, 0), _entry(b"BOOT", 16, 4)],
        [_entry(b".", 16, 4), _entry(b"..", 16, 3)],
    ]
    cluster, ends = FILE_CLUSTER, []
    for name, data in ((b"BOOTX64 EFI", efi), *drivers):
        _check(cluster <= 65535, "Driver outside short FAT profile")
        directories[2].append(_entry(name, 32, cluster, len(data)))
        start = root + (cluster - 2) * SECTOR
        cluster += (len(data) + SECTOR - 1) // SECTOR
        _check(cluster <= CLUSTERS + 2, "EFI files outside ESP")
        ends.append(cluster - 1)
        image[start:start + len(data)] = data
    _fat32(image, disk_id, cluster - 2, ends)
    for index, entries in enumerate(directories):
        start = root + index * SECTOR
        image[start:start+32*len(entries)] = b"".join(entries)
    return bytes(image)


def _read_gpt(image):
    _check(image[510:512] == b"\x55\xaa" and image[450] == 0xee, "Missing protective MBR")
    copies = []
    for lba in (1, LAST):
        record = bytearray(image[lba*SECTOR:lba*SECTOR+GPT_HEADER.size])
        (magic, version, n, crc, reserved, here, other, begin, end, disk_id,
         table, count, width, check) = GPT_HEADER.unpack(record)
        struct.pack_into("<I", record, 16, 0)
        _check(magic == b"EFI PART" and version == 65536 and n == 92 and not reserved
               and here == lba and other == LAST + 1 - here and crc32(record) == crc,
               "Invalid GPT header or CRC")
        _check(count == width == 128 and table == (2 if lba == 1 else LAST - 32),
               "Wrong GPT table geometry")
        entries = image[table*SECTOR:table*SECTOR+count*width]
        _check(crc32(entries) == check and not any(entries[width:]), "Invalid GPT entries or CRC")
        kind, partition_id, first, last = struct.unpack_from("<16s16sQQ", entries)
        _check(kind == ESP_TYPE.bytes_le and begin <= first <= last <= end
               and (first, last) == (ESP_FIRST, ESP_LAST), "Wrong ESP")
        copies.append((disk_id, partition_id))
    _check(copies[0] == copies[1], "Mismatched GPT identities")
    return copies[0]


def _read_loader(image):
    base = ESP_FIRST * SECTOR
    bps, spc, reserved, count = struct.unpack_from("<HBHB", image, base + 11)
    total, length = struct.unpack_from("<II", image, base + 32)
    root, = struct.unpack_from("<I", image, base + 44)
    _check((bps, spc, reserved, count, total, length, root) ==
           (512, 1, RESERVED, 2, ESP_SECTORS, FAT_SECTORS, 2), "Wrong FAT32 geometry")
    _check(image[base:base+3*bps] == image[base+6*bps:base+9*bps], "Boot record mismatch")
    fat = base + reserved * bps
    data = fat + count * length * bps
    _check(image[fat:fat+length*bps] == image[fat+length*bps:data], "Mismatched FAT copies")

    # Follow the directory entries, then verify every link in the data chain.
    for index, (slot, name) in enumerate(((1, b"EFI        "), (2, b"BOOT       "),
                                          (2, b"BOOTX64 EFI"))):
        offset = data + index * bps + slot * 32
        label, flags, high, low, size = struct.unpack_from("<11sB8xH4xHI", image, offset)
        _check(label == name and flags == (32 if index == 2 else 16)
               and high == 0 and low == index + 3, "Missing EFI boot path")
    _check(0 < size <= (CLUSTERS - 3) * bps, "Invalid EFI file size")
    last = low + (size - 1) // bps
    for cluster in range(root, last + 1):
        link, = struct.unpack_from("<I", image, fat + cluster * 4)
        _check(link == (EOC if cluster < low or cluster == last else cluster + 1),
               "Invalid FAT allocation chain")
    offset = data + (low - 2) * bps
    return image[offset:offset+size]


def verify(image: bytes, *, drivers=(), trace_key=None) -> dict:
    """Read back the disk. Reject any variation from the canonical profile."""
    _check(len(image) == IMAGE_BYTES, "Wrong disk image size")
    disk_id, partition_id = _read_gpt(image)
    efi = _read_loader(image)
    # Also checks the PE envelope and digest-derived IDs. Check unused bytes,
    # secondary fields and filesystem padding rather than ignoring slack.
    _check(build(efi, drivers=drivers, trace_key=trace_key) == image,
           "Image does not match its canonical loader or metadata")
    return {
        "image_bytes": len(image),
        "image_sha256": sha256(image).hexdigest(),
        "efi_bytes": len(efi),
        "efi_sha256": sha256(efi).hexdigest(),
        "path": PATH,
        "disk_guid": str(UUID(bytes_le=disk_id)),
        "partition_guid": str(UUID(bytes_le=partition_id)),
        "esp_first_lba": ESP_FIRST,
        "esp_sectors": ESP_SECTORS,
    }
