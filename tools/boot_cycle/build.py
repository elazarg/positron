"""Build the optional USB selector and signed, independently bootable images."""

import hashlib
import struct
import subprocess
import tempfile
from pathlib import Path

from tools import build_x86 as build
from tools import kloc, live_x86, x86_media

ROOT = Path(__file__).parent.resolve()
FILE_SIZE = 8 << 20
WINDOW = FILE_SIZE // 2 - 4096
UPDATE = "POSBOOT.UPD"
RESCUE = "EFI/POSITRON/RESCUE.BIN"
TRIAL, KEEP = 1, 2
PINS = (
    '.section .rdata,"dr"\n.globl modulus,rescue_hash,marker_hash\n'
    'modulus: .incbin "pins",0,257\n'
    'rescue_hash: .incbin "pins",257,32\n'
    'marker_hash: .incbin "pins",289,32\n'
)


def digest(data):
    return hashlib.sha256(data).digest()


def marker(public, nonce):
    if len(nonce) != 32 or len(public) != 256:
        raise ValueError("Boot volume identity size")
    return (
        b"POSBANK1" + struct.pack("<II", FILE_SIZE, WINDOW) + nonce + digest(public)
    ).ljust(512, b"\0")


def blank(seal):
    if len(seal) != 512 or not seal.startswith(b"POSBANK1"):
        raise ValueError("Missing provisioned update label")
    return seal + bytes(FILE_SIZE - 1024) + seal


def payload(slot):
    if slot not in (0, 1):
        raise ValueError("Unknown slot")
    return 4096 + WINDOW * slot


def record(key, image, sequence, slot, kind):
    x86_media._check_loader(image)
    if (
        not 1 <= sequence <= 0xFFFFFFFF
        or slot not in (0, 1)
        or kind not in (TRIAL, KEEP)
    ):
        raise ValueError("Invalid boot record")
    if len(image) > WINDOW or len(image) % 512:
        raise ValueError("Image does not fit boot slot")
    header = live_x86.HEADER.pack(
        b"POSBOOT1", sequence, len(image), slot, kind, digest(image)
    )
    return header + live_x86.sign(key, header)


def shared_sha():
    """Use the receiver's hash without its BLE packet code or fault handler."""
    sha, sep, _ = (
        (build.SOURCE / "ble/auth.c").read_text().partition("void sign_packet(")
    )
    if not sep:
        raise ValueError("Missing shared SHA-256")
    return sha


def selector_lines(manifest=None):
    """Account for the common selector and the optional hardware matcher."""
    shared = 0
    for name in ("boot.h", "ble/seed.h", "touch/verify.h", "ble/auth.c"):
        data = (build.SOURCE / name).read_bytes()
        if manifest and digest(data).hex() != manifest["inputs"][name]:
            raise ValueError(f"Selector and receiver disagree on {name}")
        shared += len(
            kloc.strip_c(shared_sha() if name == "ble/auth.c" else data.decode())
        )
    unique = len(kloc.strip_asm(PINS, True)) + sum(
        len(kloc.strip_c((ROOT / name).read_text()))
        for name in ("manager.c", "efi.h", "format.h", "path.h")
    )
    return shared, unique


def driver_lines():
    shared, unique = selector_lines()
    units = [
        build.ROOT / "worlds/portable/desktop.h",
        build.SOURCE / "touch/boot/profiles.c",
        *(
            build.SOURCE / "portable" / name
            for name in ("driver.h", "efi.h", "platform.h", "bus.c")
        ),
    ]
    return shared + unique + sum(len(kloc.strip_c(p.read_text())) for p in units)


def footprint(manifest):
    """Report each independent image and count shared sources only once."""
    shared, unique = selector_lines(manifest)
    report = {
        "dashboard": manifest["lines"],
        "selector": unique + shared,
        "shared": shared,
        "distinct_boot": manifest["lines"] + unique,
    }
    if "portable" in manifest:
        workspace = manifest["portable"]
        if workspace["efi_sha256"] != manifest["inputs"]["portable"]:
            raise ValueError("Embedded workspace differs from its manifest")
        repeated = 0
        for name, expected in workspace["inputs"].items():
            local = name.removeprefix("gate/x86/")
            if manifest["inputs"].get(local) == expected:
                data = (build.SOURCE / local).read_bytes()
                if digest(data).hex() != expected:
                    raise ValueError(f"Shared workspace source changed: {local}")
                repeated += kloc.native_lines([(local, data)])[local]
        report["portable"] = workspace["lines"]
        report["shared"] += repeated
        report["distinct_boot"] += workspace["lines"] - repeated
    return report


def selector(recovery, public, seal, *, driver=False):
    """Pin the recovery image, volume label and owner key at provisioning."""
    if driver and driver_lines() > kloc.BUDGETS["stage1"]:
        raise ValueError("Native driver exceeds the stage I budget")
    x86_media._check_loader(recovery)
    if len(recovery) > WINDOW or marker(public, seal[16:48]) != seal:
        raise ValueError("Invalid recovery media")
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        (tmp / "pins").write_bytes(public + b"\0" + digest(recovery) + digest(seal))
        (tmp / "pins.S").write_text(PINS)
        (tmp / "sha.c").write_text(shared_sha())
        objects = []
        units = [ROOT / "manager.c", tmp / "sha.c", tmp / "pins.S"]
        flags = []
        if driver:
            units += [
                build.SOURCE / "touch/boot/profiles.c",
                build.SOURCE / "portable/bus.c",
            ]
            flags = [
                "-DPOSITRON_DRIVER",
                "-I",
                build.SOURCE / "portable",
                "-I",
                build.ROOT / "worlds/portable",
            ]
        for unit in units:
            obj = unit.name + ".obj"
            subprocess.run(
                [
                    build.compiler(),
                    *build.FLAGS,
                    "-Oz",
                    "-I",
                    build.SOURCE,
                    "-I",
                    build.SOURCE / "ble",
                    *flags,
                    f"-DRESCUE_BYTES={len(recovery)}",
                    "-c",
                    unit,
                    "-o",
                    obj,
                ],
                cwd=tmp,
                check=True,
            )
            objects.append(obj)
        subprocess.run(
            [
                *build.linker(),
                "/subsystem:efi_application",
                "/entry:pack_main" if driver else "/entry:efi_main",
                "/nodefaultlib",
                "/machine:x64",
                "/timestamp:0",
                "/out:boot.efi",
                *objects,
            ],
            cwd=tmp,
            check=True,
        )
        loader = (tmp / "boot.efi").read_bytes()
        x86_media._check_loader(loader)
        return loader


def check_layout(link_map):
    """Every service address is part of the measured desktop interface."""
    layout = {}
    for line in link_map.read_text().splitlines():
        row = line.split()
        if len(row) == 4 and row[1] in ABI:
            layout[row[1]] = int(row[2], 16) - 0x140000000
    if layout != ABI:
        raise ValueError("Review the new boot payload and its receiver layout")
    return layout


def desktop(key, receiver):
    """Rebuild from the measured source, checking every external service address."""
    from tools import touch_desktop, touch_observer

    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        version, digest = touch_observer.MANAGED_BUILDS[receiver]
        data, record = touch_desktop.assemble(tmp, key, managed_version=version)
        check_layout(tmp / "dashboard.map")
        if record["receiver"] != receiver or record["runtime_sha256"] != digest:
            raise ValueError("Review the new boot payload and its receiver layout")
    record["version"] = version
    return data, record


# Paired with bench/boot_cycle/usb.h. Include the receiver's page-sized gap
# before the command wrapper, used as the only DMA data buffer.
ABI = {
    "boot": 0x120F0,
    "memory_map": 0x12130,
    "health": 0x12068,
    "info": 0x2DC9B8,
    "modulus": 0x62140,
    "plot": 0x6220,
    "pci": 0xD190,
    "sha256": 0x81A0,
    "boot_ticket": 0x8BE000,
    "op": 0x2E7018,
    "usb_caps": 0x2E7058,
    "stride": 0x2E7000,
    "slot": 0x2E7004,
    "disabled": 0x2EF024,
    "media_status": 0x2EF02C,
    "command_drive": 0xF340,
    "storage": 0xF490,
    "bulk": 0x10070,
    "command_ticket": 0x2F8048,
    "pending": 0x2F8054,
    "device": 0x2F0000,
    "pipes": 0x2F3000,
    "deadline": 0x2F8000,
    "sector": 0x6FC000,
    "wrapper": 0x6FD000,
}
