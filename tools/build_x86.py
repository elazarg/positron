"""Build the freestanding x86-64 acceptance image without modifying boot media."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from tools import kloc, x86_media

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "gate/x86"
OUTPUT = ROOT / "build/x86"
UNITS = ("efi.c", "platform.c", "display.c", "probe.c", "traps.S")
LINK_UNITS = ("efi.c", "platform.c", "link_display.c", "probe.c", "traps.S", "keyboard.c", "link.c", "radio.c", "program.c")
BLE_UNITS = ("efi.c", "keyboard.c", "ble/start.S", "ble/console.c", "ble/auth.c", "ble/machine.c",
             "ble/usb.c", "ble/intel.c", "ble/hci.c", "ble/att.c", "ble/qr.c", "ble/tones.c")
FLAGS = ("--target=x86_64-pc-windows-msvc", "-std=c11", "-ffreestanding", "-mno-red-zone",
         "-mgeneral-regs-only", "-fno-stack-protector", "-fno-builtin", "-Wall", "-Wextra",
         "-Werror", "-O2")


def compiler():
    if os.environ.get("CLANG"):
        return os.environ["CLANG"]
    local = ROOT / "build/tools/baseline-clang/root/usr/lib/llvm-21/bin/clang"
    return shutil.which("clang-21") or (str(local) if local.is_file() else "clang")


def linker():
    if os.environ.get("LLD_LINK"):
        return [os.environ["LLD_LINK"]]
    # The project's pinned rustc ships LLD with support for PE/COFF.
    sysroot = subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip()
    host = next(line[6:] for line in subprocess.check_output(["rustc", "-vV"], text=True).splitlines()
                if line.startswith("host: "))
    path = Path(sysroot) / "lib/rustlib" / host / "bin/rust-lld"
    return [str(path), "-flavor", "link"] if path.is_file() else ["lld-link"]


def sources(link=False, *, ble=False):
    if ble and link:
        raise ValueError("Select one x86 image")
    units = LINK_UNITS + ("display.c", "program.h") if link else UNITS
    files = (*BLE_UNITS, "ble/seed.h", "boot.h") if ble else (*units, "boot.h", "platform.h")
    files += ("draw.h",)
    return {name: sha256((SOURCE / name).read_bytes()).hexdigest()
            for name in files}


def source_id(inputs):
    """Public source fingerprint. The EFI digest is recorded separately."""
    canonical = json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
    return sha256(canonical).hexdigest()[:16]


def build(link=False, *, ble=False):
    output = OUTPUT / "ble" if ble else OUTPUT / "link" if link else OUTPUT
    units = BLE_UNITS if ble else LINK_UNITS if link else UNITS
    flags = FLAGS + (("-DOPERATOR_LINK",) if link else ())
    inputs = sources(link, ble=ble)
    if ble:
        flags += ("-DBLE_BOOT", f'-DBLE_SOURCE_ID="{source_id(inputs)}"')
    counts = kloc.count_tree(str(SOURCE))
    lines = sum(n for path, n in counts.items() if (ROOT / path).relative_to(SOURCE).as_posix() in inputs)
    if not 0 < lines <= kloc.BUDGETS["stage1"]:
        raise ValueError(f"x64 gate self-test outside the Stage I budget ({lines} lines)")
    cc, ld = compiler(), linker()
    record = dict(sources=inputs, lines=lines,
                  compiler=subprocess.check_output([cc, "--version"], text=True).splitlines()[0],
                  linker=subprocess.check_output([*ld, "--version"], text=True).strip())
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as path:
        tmp = Path(path)
        objects = []
        for name in units:
            objects.append(Path(name).name + ".obj")
            subprocess.run([cc, *flags, "-c", str(SOURCE / name), "-o", objects[-1]],
                           cwd=tmp, check=True)
        subprocess.run([*ld, "/subsystem:efi_application", "/entry:efi_main", "/nodefaultlib",
                        "/machine:x64", "/timestamp:0", "/out:loader.efi", *objects],
                       cwd=tmp, check=True)
        loader = (tmp / "loader.efi").read_bytes()
        image = x86_media.build(loader)
        record["media"] = x86_media.verify(image)
        if record["media"]["efi_sha256"] != sha256(loader).hexdigest() or sources(link, ble=ble) != record["sources"]:
            raise ValueError("Build inputs changed or loader readback failed")
        # Replace only regular build artifacts. Publish the manifest last.
        files = {x86_media.PATH: loader, "positron.img": image,
                 "manifest.json": (json.dumps(record, indent=2)+"\n").encode()}
        for filename, data in files.items():
            target = output / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.parent.resolve() != output.resolve() / Path(filename).parent or (
                    target.is_symlink() or target.exists() and not target.is_file()):
                raise ValueError(f"Invalid output path for {filename}")
            artifact = tmp / "publish"
            artifact.write_bytes(data)
            artifact.replace(target)
    return record


def verified_image(link=False, *, ble=False):
    """Do not boot stale media by accident. This is a local build, not a signature."""
    output = OUTPUT / "ble" if ble else OUTPUT / "link" if link else OUTPUT
    record = json.loads((output / "manifest.json").read_text())
    if record["sources"] != sources(link, ble=ble):
        raise ValueError("Gate sources changed. Rebuild the x86 image")
    image = (output / "positron.img").read_bytes()
    loader = (output / x86_media.PATH).read_bytes()
    if x86_media.verify(image) != record["media"] or sha256(loader).hexdigest() != record["media"]["efi_sha256"]:
        raise ValueError("Image, loader and build record disagree")
    return image


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--link", action="store_true")
    mode.add_argument("--ble", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.link, ble=args.ble), indent=2))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Cannot build the x86 gate. {exc}")
