#!/usr/bin/env python3
"""Build the vendored Doom cargo with an operator-supplied IWAD.

This is intentionally not part of the gate build. It needs a RISC-V C
toolchain and picolibc, both ordinary operator cargo. The generated executable
contains no IWAD bytes; the world supplies those at runtime.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOOM = ROOT / "third_party" / "rvdoom" / "doom"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("iwad", type=Path, help="operator-supplied IWAD")
    parser.add_argument("--gcc", default="riscv64-unknown-elf-gcc")
    parser.add_argument("--objcopy", default="riscv64-unknown-elf-objcopy")
    args = parser.parse_args()
    gcc = shutil.which(args.gcc)
    objcopy = shutil.which(args.objcopy)
    if gcc is None or objcopy is None:
        raise SystemExit("Doom needs riscv64-unknown-elf-gcc and objcopy in PATH")
    if not args.iwad.is_file():
        raise SystemExit(f"IWAD not found: {args.iwad}")
    env = os.environ.copy()
    env["CCBARE"] = gcc
    env["OBJCOPY"] = objcopy
    env["IWAD"] = str(args.iwad.resolve())
    prefix = Path(os.environ.get("PICOLIBC_PREFIX", "/usr/lib/picolibc"))
    target = prefix / "riscv64-unknown-elf"
    include = target / "include"
    lib = target / "lib" / "rv64imac" / "lp64"
    specs = target / "picolibc.specs"
    if not include.is_dir() or not lib.is_dir():
        raise SystemExit(
            f"picolibc not found under {target}; set PICOLIBC_PREFIX to the operator cargo root"
        )
    env["CFLAGS"] = (
        "-O2 -mcmodel=medany -mabi=lp64 "
        "-march=rv64imac_zicsr_zifencei "
        f"-I{include}"
    )
    env["LDFLAGS"] = (
        f"--specs={specs} --crt0=hosted -oslib=none -Tbaremetal.ld "
        f"-Wl,--no-warn-rwx-segments -L{lib} -lm"
    )
    # The Makefile's iwad target is intentionally not used: it would embed the
    # IWAD. doom_iwad.c already names the world-provided immutable address.
    subprocess.run(
        ["make", "CCBARE=" + gcc, "OBJCOPY=" + objcopy, "all"],
        cwd=DOOM,
        env=env,
        check=True,
    )
    output = DOOM / "doomgeneric.bin"
    print(f"built {output} ({output.stat().st_size} bytes), IWAD external")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
