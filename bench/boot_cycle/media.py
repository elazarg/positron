"""Disposable MBR/FAT32 SanDisk model with a second, monitored internal disk."""

import struct
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from bench import ble_usb
from harness import x86_boot
from tools import x86_media as fat
from tools.boot_cycle import build


def image(boot, recovery, public, arena, *, files=None, drivers=(), notebook=None):
    """Model partition 1 at LBA 2048, 512-byte blocks and two FATs."""
    if len(arena) != build.FILE_SIZE:
        raise ValueError("Wrong test volume")
    media = bytearray(fat.IMAGE_BYTES)
    identity = UUID("042feb41-2a08-4194-80e2-3f3ca5593645")
    media[440:444] = identity.bytes_le[:4]
    struct.pack_into(
        "<B3sB3sII",
        media,
        446,
        128,
        b"\x00\x21\x00",
        12,
        b"\xfe\xff\xff",
        fat.ESP_FIRST,
        fat.ESP_SECTORS,
    )
    media[510:512] = b"\x55\xaa"
    entry = fat._entry
    root = [entry(b"POSITRON", 8, 0), entry(b"EFI", 16, 3)]
    efi = [
        entry(b".", 16, 3),
        entry(b"..", 16, 0),
        entry(b"BOOT", 16, 4),
        entry(b"POSITRON", 16, 5),
    ]
    default = [entry(b".", 16, 4), entry(b"..", 16, 3)]
    support = [entry(b".", 16, 5), entry(b"..", 16, 3)]
    cluster = 6
    ends = [5]

    def add(directory, name, data):
        nonlocal cluster
        directory.append(entry(name, 32, cluster, len(data)))
        start = (fat.ROOT_LBA + cluster - 2) * 512
        media[start : start + len(data)] = data
        cluster += (len(data) + 511) // 512
        ends.append(cluster - 1)
        return start

    add(default, b"BOOTX64 EFI", boot)
    for name, data in drivers:
        add(default, name, data)
    add(support, b"AUDIO   KEY", bytes(range(16)))
    add(support, b"UPDATE  PUB", public)
    add(support, b"RESCUE  BIN", recovery)
    for name, data in (files or {}).items():
        title, ext = name.split(".")
        add(support, (title.ljust(8) + ext).encode(), data)
    start = add(root, b"POSBOOT UPD", arena)
    if notebook is not None:
        if not 0 < len(notebook) <= 128 * 1024:
            raise ValueError("Invalid simulated notebook size")
        add(root, b"POSNOTE BIN", notebook)
    fat._fat32(media, identity, cluster - 2)
    for index, entries in enumerate((root, efi, default, support)):
        pos = (fat.ROOT_LBA + index) * 512
        media[pos : pos + 32 * len(entries)] = b"".join(entries)
    for base in (
        fat.ESP_FIRST + fat.RESERVED,
        fat.ESP_FIRST + fat.RESERVED + fat.FAT_SECTORS,
    ):
        for last in ends:
            struct.pack_into("<I", media, base * 512 + last * 4, fat.EOC)
    return bytes(media), start


@contextmanager
def guest(
    accel,
    media,
    *,
    readonly=False,
    revision=None,
    files=None,
    height=1080,
    witness=False,
    variable_store=None,
    mouse=False,
    backend=None,
    writethrough=False,
    no_shutdown=False,
):
    """The only writable drives and EFI variables live in TemporaryDirectory."""
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        usb = work / "test.img"
        if backend is None:
            usb.write_bytes(media)
        else:
            usb = Path(backend.disk.path)
            if readonly or usb.read_bytes() != media:
                raise ValueError("Expected the same writable test disk")
        internal = work / "internal.img"
        # A second valid ESP gives firmware an alternative boot target.
        # Keep it writable so attempted and completed writes are observable.
        size = struct.unpack_from("<I", media, (fat.ROOT_LBA + 2) * 512 + 2 * 32 + 28)[
            0
        ]
        pos = (fat.ROOT_LBA + 4) * 512
        internal.write_bytes(fat.build(media[pos : pos + size]))
        original = x86_boot._argv
        if witness:
            # Only the stall fixture needs a test port and an independent
            # host view of the writable OVMF variables.
            variables = work / "vars.fd"
            variables.write_bytes(
                variable_store
                if variable_store is not None
                else (x86_boot.OVMF / "OVMF_VARS_4M.fd").read_bytes()
            )
            signal = work / "trial.log"

        def argv(*args, **kwargs):
            args = original(*args, **kwargs)
            args.remove("-no-reboot")
            if no_shutdown:
                args.append("-no-shutdown")
            args[args.index("VGA")] = f"VGA,xres=1920,yres={height}"
            old = "if=none,id=stick,format=raw,readonly=on,file=usb.img"
            drive = f"if=none,id=stick,format=raw,readonly={'on' if readonly else 'off'},file={usb}"
            if backend is not None:
                drive = backend.qemu_drive("stick")[1]
                if writethrough:
                    drive = drive.replace("cache=writeback", "cache=writethrough")
            args[args.index(old)] = drive
            if mouse:
                args += ["-device", "usb-mouse,bus=xhci.0,port=3"]
            if witness:
                old = "if=pflash,unit=1,format=raw,file=vars.fd"
                args[args.index(old)] = old.replace("vars.fd", str(variables))
                args += [
                    "-chardev",
                    f"file,id=trial,path={signal}",
                    "-device",
                    "isa-debugcon,iobase=0xe9,chardev=trial",
                ]
            return [
                *args,
                "-drive",
                f"if=none,id=internal,format=raw,file={internal}",
                "-device",
                "nvme,drive=internal,serial=TEST0001,bootindex=2",
            ]

        with (
            patch.object(x86_boot, "_argv", argv),
            ble_usb.boot(accel, image=b"", revision=revision) as vm,
        ):
            radio, capture, press = vm
            radio.files = files
            if witness:
                radio.variables = variables
                radio.trial_signal = signal
            yield radio, capture, press, usb, internal
