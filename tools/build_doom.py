#!/usr/bin/env python3
"""Fetch and build the Doom cargo against an operator-supplied IWAD.

This is intentionally not part of the gate build. It needs a RISC-V C
toolchain and picolibc, both ordinary operator cargo. The generated executable
contains no IWAD bytes; the world supplies those at runtime.

**No engine source is committed to this repository.** POSITRON is MIT and the
Doom engine is GPL, so the engine is treated exactly the way the IWAD already
is: named, pinned, and fetched onto the operator's own machine. What this
repository carries is only POSITRON's side of the port —
`workloads/doom/port/` (MIT: no Doom header included, no Doom code derived) and
`workloads/doom/patches/` (GPL: a patch against the pinned upstream, plus one
new source file that does derive from the engine). `workloads/doom/README.md`
states which is which and why.

`workloads/doom/UPSTREAM.json` is the pin. The tarball's SHA-256 is verified
before anything is unpacked: a build that silently accepted a different upstream
would make every hash downstream of it meaningless.

Upstream's `make iwad` runs `bin_to_c` and turns the whole WAD into a C array
compiled into the binary. That is exactly what DOOM.md's sixth acceptance point
forbids — no game data in the tree, and none in the image. So `doom_iwad.h` and
`doom_iwad.c` are written here instead, from three facts about the operator's
file that carry none of its content: how long it is, what it is called, and the
address the world promises to have loaded it at. `w_file_stdc.c` then reads the
WAD straight out of that immutable region.

Exit codes: 0 built; 2 a prerequisite is missing or the upstream did not verify.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = ROOT / "workloads" / "doom"
UPSTREAM = PORT / "UPSTREAM.json"
#: The fetched, patched working tree. Under build/, so it is gitignored and
#: `./positron build`'s own outputs and this one are removed together.
DOOM = ROOT / "build" / "doom"
WORLD = ROOT / "worlds" / "interactive" / "world.json"

#: `./positron doctor` reports on exactly these, so they live here rather than
#: only in the argument parser's defaults.
DEFAULT_GCC = "riscv64-unknown-elf-gcc"
DEFAULT_OBJCOPY = "riscv64-unknown-elf-objcopy"
DEFAULT_PICOLIBC_PREFIX = "/usr/lib/picolibc"

#: Where tools/install-doom-toolchain.sh puts a rootless toolchain. Searched
#: after PATH so a system install always wins, and so nothing has to be
#: exported for the common case of having run that script.
LOCAL_PREFIX = Path(
    os.environ.get("POSITRON_RISCV_ELF_PREFIX",
                   os.path.expanduser("~/.local/opt/riscv-elf"))
)
INSTALL_HINT = "tools/install-doom-toolchain.sh installs both without root"


def find_tool(name: str) -> str | None:
    """Locate a cross tool on PATH, then in the rootless prefix."""
    found = shutil.which(name)
    if found:
        return found
    candidate = LOCAL_PREFIX / "usr" / "bin" / name
    return str(candidate) if os.access(candidate, os.X_OK) else None


def find_picolibc() -> Path | None:
    """Locate a picolibc built for this target, or `None`.

    Order matches `find_tool`: an explicit `PICOLIBC_PREFIX` first, then the
    system location, then whatever the rootless installer unpacked.
    """
    roots = []
    explicit = os.environ.get("PICOLIBC_PREFIX")
    if explicit:
        roots.append(Path(explicit))
    roots.append(Path(DEFAULT_PICOLIBC_PREFIX))
    roots.append(LOCAL_PREFIX / "usr" / "lib" / "picolibc")
    for root in roots:
        target = root / "riscv64-unknown-elf"
        if (target / "include").is_dir() and (
            target / "lib" / "rv64imac" / "lp64"
        ).is_dir():
            return target
    return None


def upstream() -> dict:
    with UPSTREAM.open(encoding="utf-8") as handle:
        return json.load(handle)


def fetch_source(pin: dict, cache: Path) -> Path:
    """Download the pinned tarball, verify it, and return the local path.

    The hash is checked before `tarfile` is allowed near the bytes. A cached
    tarball is re-verified rather than trusted for having the right name.
    """
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / f"{pin['name']}-{pin['commit']}.tar.gz"
    if not archive.is_file():
        print(f"fetching {pin['tarball']}")
        with urllib.request.urlopen(pin["tarball"]) as response:
            archive.write_bytes(response.read())
    got = hashlib.sha256(archive.read_bytes()).hexdigest()
    if got != pin["tarball_sha256"]:
        archive.unlink()
        raise SystemExit(
            f"upstream tarball does not match the pin in {UPSTREAM.name}:\n"
            f"  expected {pin['tarball_sha256']}\n"
            f"  got      {got}\n"
            "Refusing to build. Nothing was unpacked."
        )
    return archive


def prepare_source() -> None:
    """Produce `build/doom`: pinned upstream, plus POSITRON's port.

    Rebuilt from scratch whenever the pin or the port files change, because a
    half-applied patch is worse than a slow build.
    """
    pin = upstream()
    stamp_text = pin["commit"] + "\n" + "\n".join(
        f"{path.relative_to(PORT)}:{hashlib.sha256(path.read_bytes()).hexdigest()}"
        for path in sorted(PORT.rglob("*"))
        if path.is_file()
    )
    stamp = DOOM / ".positron-stamp"
    if stamp.is_file() and stamp.read_text(encoding="utf-8") == stamp_text:
        return

    archive = fetch_source(pin, ROOT / "build" / "cache")
    if DOOM.exists():
        shutil.rmtree(DOOM)
    DOOM.parent.mkdir(parents=True, exist_ok=True)
    prefix = f"{pin['name']}-{pin['commit']}/{pin['subdirectory']}/"
    with tarfile.open(archive) as tar:
        members = []
        for member in tar.getmembers():
            if not member.name.startswith(prefix) or not member.isfile():
                continue
            member.name = member.name[len(prefix):]
            members.append(member)
        if not members:
            raise SystemExit(f"{prefix} not found inside {archive.name}")
        tar.extractall(DOOM, members=members, filter="data")

    for path in sorted((PORT / "port").iterdir()):
        shutil.copy2(path, DOOM / path.name)
    shutil.copy2(PORT / "patches" / "positron_sound.c", DOOM / "positron_sound.c")
    subprocess.run(
        ["patch", "-p1", "--batch", "--forward",
         "-i", str(PORT / "patches" / "0001-positron-port.patch")],
        cwd=DOOM, check=True, stdout=subprocess.DEVNULL,
    )
    stamp.write_text(stamp_text, encoding="utf-8")
    print(f"prepared {DOOM} from {pin['name']}@{pin['commit'][:12]} + workloads/doom")


def iwad_address() -> int:
    """Where the world loads the operator's IWAD.

    Read from the world manifest rather than repeated here, because
    `harness/worlds/interactive.py` builds the QEMU `-device loader` from the
    same entry. If the two ever disagree, Doom reads whatever else is at that
    address and fails somewhere far away from the cause.
    """
    with WORLD.open(encoding="utf-8") as handle:
        return int(json.load(handle)["memory"]["doom_iwad"], 0)


def c_string(text: str) -> str:
    """A C string literal holding exactly the bytes of an operating system name.

    The IWAD name is operator input and a file name may contain a quote, a
    backslash or a newline. Written raw, any of those ends the literal and the
    rest of the name is compiled as C. Printable ASCII is kept readable. Every
    other byte becomes a three-digit octal escape, which cannot run into the
    character after it. `?` is escaped so no trigraph can form.
    """
    out = []
    for byte in os.fsencode(text):
        ch = chr(byte)
        if ch in '"\\?':
            out.append("\\" + ch)
        elif 0x20 <= byte < 0x7f:
            out.append(ch)
        else:
            out.append(f"\\{byte:03o}")
    return '"' + "".join(out) + '"'


def write_iwad_reference(iwad: Path, address: int) -> None:
    """Generate the header and translation unit that name the IWAD."""
    size = iwad.stat().st_size
    # d_iwad.c identifies the game from this name (`freedoom1.wad` is Freedoom
    # Phase 1, retail); M_FileExists is stubbed true in this port, so it is
    # never opened. Case matters to IdentifyIWADByName's table.
    name = iwad.name
    banner = (
        "/* Generated by tools/build_doom.py. Do not edit and do not commit.\n"
        " * No IWAD bytes here: only the operator file's length and name, and\n"
        " * the world address it is loaded at. */\n"
    )
    (DOOM / "doom_iwad.h").write_text(
        f"{banner}"
        "#ifndef DOOM_IWAD_H_\n"
        "#define DOOM_IWAD_H_\n"
        "\n"
        "#include <stdint.h>\n"
        "\n"
        f"#define DOOM_SIZE {size}\n"
        f"#define DOOM_FILENAME {c_string(name)}\n"
        "\n"
        "extern const uint8_t* doom;\n"
        "\n"
        "#endif\n",
        encoding="utf-8",
    )
    (DOOM / "doom_iwad.c").write_text(
        f"{banner}"
        '#include "doom_iwad.h"\n'
        "\n"
        "/* worlds/interactive/world.json: memory.doom_iwad */\n"
        f"const uint8_t* doom = (const uint8_t*)0x{address:x}UL;\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("iwad", type=Path, help="operator-supplied IWAD")
    parser.add_argument("--gcc", default=DEFAULT_GCC)
    parser.add_argument("--objcopy", default=DEFAULT_OBJCOPY)
    args = parser.parse_args()
    gcc = find_tool(args.gcc)
    objcopy = find_tool(args.objcopy)
    if gcc is None or objcopy is None:
        missing = [
            name for name, path in ((args.gcc, gcc), (args.objcopy, objcopy))
            if path is None
        ]
        raise SystemExit(
            f"Doom needs {' and '.join(missing)}; {INSTALL_HINT}"
        )
    if not args.iwad.is_file():
        raise SystemExit(f"IWAD not found: {args.iwad}")
    prepare_source()
    target = find_picolibc()
    if target is None:
        raise SystemExit(
            f"no picolibc for riscv64-unknown-elf under {DEFAULT_PICOLIBC_PREFIX} "
            f"or {LOCAL_PREFIX}; {INSTALL_HINT}, or set PICOLIBC_PREFIX"
        )
    include = target / "include"
    lib = target / "lib" / "rv64imac" / "lp64"
    specs = target / "picolibc.specs"
    env = os.environ.copy()
    env["CCBARE"] = gcc
    env["OBJCOPY"] = objcopy
    env["IWAD"] = str(args.iwad.resolve())
    env["CFLAGS"] = (
        "-O2 -mcmodel=medany -mabi=lp64 "
        "-march=rv64imac_zicsr_zifencei "
        f"-I{include}"
    )
    env["LDFLAGS"] = (
        f"--specs={specs} --crt0=none -oslib=none "
        f"-Wl,--no-warn-rwx-segments -L{lib} -lm"
    )
    # The Makefile's `iwad` target is intentionally not used: it would embed
    # the IWAD. This names the world-provided immutable address instead.
    address = iwad_address()
    write_iwad_reference(args.iwad, address)
    subprocess.run(
        ["make", "CCBARE=" + gcc, "OBJCOPY=" + objcopy, "all"],
        cwd=DOOM,
        env=env,
        check=True,
    )
    output = DOOM / "doomgeneric.bin"
    print(
        f"built {output} ({output.stat().st_size} bytes); "
        f"{args.iwad.name} ({args.iwad.stat().st_size} bytes) stays external, "
        f"read at 0x{address:x}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
