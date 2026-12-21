"""Compare two firmware implementations with and without a simulated internal ESP."""

import argparse
import json
import time
from hashlib import sha256
from pathlib import Path
from uuid import uuid5

from bench.portable_boot import kit
from bench.portable_boot.guest import INTERNAL, WRITES, guest
from bench.portable_boot.observe import DIM, Screen, wait
from harness.x86_boot import OVMF
from tools import portable
from tools import x86_media as media

PC = ("pc", "usb-ehci", "VGA")
# Ubuntu u-boot-qemu 2025.10-0ubuntu2.2. Its particular use of a file to
# save EFI variables is the subject of the controls, not a UEFI requirement.
UBOOT = "0688bb7686ca0260024eb3e4bb4982f66e3554c8513be4117f38173d28fcfdf2"


def empty_esp(name):
    """Create a fresh GPT disk with an empty EFI/BOOT directory and no executable."""
    image = bytearray(media.IMAGE_BYTES)
    uid = uuid5(media.ESP_TYPE, name)
    media._gpt(image, uid, uuid5(uid, "empty"))
    media._fat32(image, uid, 3)
    entry = media._entry
    directories = [
        [entry(b"POSITRON", 8, 0), entry(b"EFI", 16, 3)],
        [entry(b".", 16, 3), entry(b"..", 16, 0), entry(b"BOOT", 16, 4)],
        [entry(b".", 16, 4), entry(b"..", 16, 3)],
    ]
    for index, entries in enumerate(directories):
        start = (media.ROOT_LBA + index) * media.SECTOR
        image[start : start + 32 * len(entries)] = b"".join(entries)
    return bytes(image)


def variable_size(image):
    """Read the short directory entry on our known GPT layout."""
    base = media.ROOT_LBA * media.SECTOR
    for start in range(base, base + media.SECTOR, 32):
        if image[start : start + 12] == b"UBOOTEFIVAR ":
            return int.from_bytes(image[start + 28 : start + 32], "little")
    return 0


def observe_input(vm, uboot):
    vm.press("2")
    wait(
        vm.capture,
        lambda s: s.selected("PROCESSOR") and s.card(3, "KEY RECEIVED"),
        "selection",
    )
    vm.press("esc", "4", "2")
    wait(vm.capture, lambda s: s.note("42"), "note")
    vm.press("esc", "tab")
    wait(
        vm.capture,
        lambda s: (
            s.says(16, 52, "Device list", size=2)
            and (
                s.says(29, 132, "Firmware returned no device records.", DIM)
                if uboot
                else s.says(29, 119, "PCI ", size=2 if s.w >= 820 else 1)
            )
        ),
        "inventory",
    )
    vm.press("r", "esc")
    wait(vm.capture, lambda s: s.note("42"), "note after refresh")
    vm.press("esc", "tab")
    wait(vm.capture, lambda s: s.selected("PROCESSOR"), "selection after refresh")


def control(vm, video):
    log = vm.work / "console.log"
    marker = b"(0 bootflows, 0 valid)" if video else b"Failed to set up video"
    end = time.monotonic() + 30
    while time.monotonic() < end:
        if log.exists() and marker in log.read_bytes():
            return marker.decode()
        time.sleep(0.05)
    raise ValueError("Missing U-Boot control outcome")


def writes(vm, before, originals, expected):
    """Require an unchanged disk or the observed firmware-variable side effect."""
    after = vm.drive_stats()
    result = {}
    for name, original in originals.items():
        if any(before[name][k] != after[name][k] for k in WRITES):
            raise ValueError("Storage counters changed during interaction")
        stats = after[name]
        if any(stats[k] for k in WRITES if k not in ("wr_bytes", "wr_operations")):
            raise ValueError("Unexpected discard or failed request")
        actual = (vm.work / (name + ".img")).read_bytes()
        if name == expected:
            size = variable_size(actual)
            if (
                not size
                or variable_size(original)
                or not stats["wr_bytes"]
                or not stats["wr_operations"]
            ):
                raise ValueError("No evidence of firmware variable storage")
            result["ubootefi.var"] = {
                "drive": name,
                "file_bytes": size,
                "written_bytes": stats["wr_bytes"],
                "writes": stats["wr_operations"],
            }
        elif actual != original or stats["wr_bytes"] or stats["wr_operations"]:
            raise ValueError(f"Unexpected disk activity on {name}")
    return result


def sample(accel, rom, layout, image, internal, *, video=True):
    uboot = rom is not None
    has_esp = internal != INTERNAL
    case = {"usb": layout, "nvme_esp": has_esp}
    size = (1280, 1024) if video else (0, 0)
    with guest(
        image, accel, *size, board=PC, keyboard="usb", internal=internal, rom=rom
    ) as vm:
        if video and layout != "empty":
            screen = wait(vm.capture, Screen.home, "map", 35)
            before = vm.drive_stats()
            if not before["stick"]["rd_bytes"] or not before["internal"]["rd_bytes"]:
                raise ValueError("Expected firmware reads of both disks")
            observe_input(vm, uboot)
            case.update(
                map=[screen.width, screen.height],
                list="no records" if uboot else "PCI",
                edit_and_selection_retained=True,
                writes_or_discards_after_map=0,
            )
        else:
            case["firmware_stop"] = control(vm, video)
            before = vm.drive_stats()
        expected = None
        if uboot and video:
            if has_esp:
                expected = "internal"
            elif layout in ("gpt", "empty"):
                expected = "stick"
        original = {"stick": image, "internal": internal}
        case.update(writes(vm, before, original, expected))
        case["unchanged"] = [d for d in original if d != expected]
        return case


def experiment(accels, rom):
    files, record = kit.read()
    internal = empty_esp("internal")
    blank = empty_esp("usb")
    record.update(
        board=list(PC),
        ovmf_sha256=sha256((OVMF / "OVMF_CODE_4M.fd").read_bytes()).hexdigest(),
        empty_efi_sha256={
            "internal": sha256(internal).hexdigest(),
            "usb": sha256(blank).hexdigest(),
        },
    )
    firmwares = {"OVMF": None}
    if rom is not None:
        if sha256(rom).hexdigest() != UBOOT:
            raise ValueError("These controls require the recorded U-Boot ROM")
        firmwares["U-Boot"] = rom
        record["uboot_sha256"] = UBOOT
    # Use identical FAT metadata across firmware and accelerator comparisons.
    gpt = media.build(
        files[media.PATH], drivers=((portable.MOUSE_FILE, files[portable.MOUSE]),)
    )
    record["gpt_sha256"] = sha256(gpt).hexdigest()
    cases = {(name, accel): [] for name in firmwares for accel in accels}
    for layout in (*kit.LAYOUTS, "gpt"):
        image = gpt if layout == "gpt" else kit.volume(files, layout)
        for (name, accel), results in cases.items():
            for disk in (INTERNAL, internal):
                results.append(sample(accel, firmwares[name], layout, image, disk))
    if rom is not None:
        for accel in accels:
            results = cases["U-Boot", accel]
            for disk in (INTERNAL, internal):
                results.append(sample(accel, rom, "empty", blank, disk))
            results.append(sample(accel, rom, "gpt", gpt, internal, video=False))
    record["runs"] = [
        {"firmware": name, "accelerator": accel, "cases": results}
        for (name, accel), results in cases.items()
    ]
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument(
        "--uboot", type=Path, help="Also test the recorded x86-64 U-Boot ROM"
    )
    args = parser.parse_args()
    accels = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    rom = None
    if args.uboot:
        if not args.uboot.is_file() or args.uboot.stat().st_size != 2 << 20:
            parser.error("Expected the 2 MiB x86-64 U-Boot ROM file")
        rom = args.uboot.read_bytes()
    print(json.dumps(experiment(accels, rom), indent=2))


if __name__ == "__main__":
    main()
