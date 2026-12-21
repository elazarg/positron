"""A separate EFI observer that starts a byte-for-byte copy of the lab."""

import json
from pathlib import Path

from bench.input_lab import build as lab
from tools import build_x86, kloc, portable, x86_ble_kit, x86_media

FIRMWARE = Path("/lib/firmware/intel")
RADIO = (
    "gate/x86/ble/seed.h",
    "gate/x86/ble/auth.c",
    "gate/x86/ble/att.c",
    "gate/x86/ble/intel.c",
    "bench/input_radio/radio.h",
    "bench/input_radio/main.c",
    "bench/input_radio/hci.c",
    "bench/input_radio/link.c",
    "bench/input_radio/usb.c",
)
BOOT = x86_media.PATH


def payload(app, firmware):
    """Include data only. The firmware is optional for an operational radio."""
    blobs = {"workspace": app, **firmware}
    code = [
        '#include "bench/input_radio/radio.h"',
        "extern u8 sfi[3][832 * 1024], ddc[3][1024];",
        "extern u32 sfi_size[3], ddc_size[3];",
        f"const u32 length = {len(app)};",
    ]
    load = ["const struct development_api *development;", "void firmware(void) {"]
    for name, data in blobs.items():
        sym = name.replace(".", "_")
        code.extend(
            [
                f"extern const u8 {sym}[];",
                f'__asm__(".section .rdata,\\"dr\\"\\n.globl {sym}\\n{sym}:\\n.incbin \\"{name}\\"\\n.text");',
            ]
        )
        if name == "workspace":
            continue
        base, ext = name.lower().split(".")
        i = ("bt0", "bt16", "btax").index(base)
        load.extend(
            (
                f"copy({ext}[{i}], {sym}, {len(data)});",
                f"{ext}_size[{i}] = {len(data)};",
            )
        )
    blobs["payload.c"] = ("\n".join([*code, *load, "}", ""])).encode()
    return blobs


def bundle(firmware=None, root=build_x86.ROOT):
    sources = lab.snapshot(root)
    clean, manifest = lab.assemble(sources)
    files = {name: (root / name).read_bytes() for name in lab.SHARED + RADIO}
    inputs = {name: lab.digest(data) for name, data in files.items()}
    blobs = x86_ble_kit.inputs(firmware) if firmware else {}
    data = payload(clean[BOOT], blobs)
    lines = sum(
        kloc.native_lines([*files.items(), ("payload.c", data["payload.c"])]).values()
    )
    if lines > kloc.BUDGETS["stage1"]:
        raise ValueError(f"Oversized observer ({lines})")
    app = portable._compile({**files, **data}, version=lab.VERSION)
    if app.count(clean[BOOT]) != 1 or any(blob not in app for blob in blobs.values()):
        raise ValueError("Embedded data differs")
    if sources != lab.snapshot(root) or any(
        (root / n).read_bytes() != v for n, v in files.items()
    ):
        raise ValueError("Inputs changed during build")
    return {**clean, BOOT: app}, {
        "control": manifest,
        "observer": {
            "inputs": inputs,
            "data_source": lab.digest(data["payload.c"]),
            "firmware": {n: lab.digest(b) for n, b in blobs.items()},
            "lines": lines,
            "bytes": len(app),
            "sha256": lab.digest(app),
        },
    }


def guest_image(files, key):
    if set(files) != {BOOT, portable.MOUSE}:
        raise ValueError("Expected only the two public files")
    drivers = [(portable.MOUSE_FILE, files[portable.MOUSE])]
    image = x86_media.build(files[BOOT], drivers=drivers, trace_key=key)
    read = x86_media.verify(image, drivers=drivers, trace_key=key)
    if read["efi_sha256"] != lab.digest(files[BOOT]):
        raise ValueError("Guest image differs")
    return image


if __name__ == "__main__":
    print(json.dumps(bundle(FIRMWARE)[1], indent=2))
