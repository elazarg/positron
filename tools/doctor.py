#!/usr/bin/env python3
"""Prerequisite check — what a fresh clone still needs before it can be run.

The harness itself is standard-library Python and needs no install step, but
`./positron build` and most of `./positron test` reach outside the tree: a
RISC-V Rust toolchain to compile the gate and the corpus, an objcopy that
understands RISC-V ELF to cross-check the flat images, QEMU to be the
workshop, and Lean to check the M5 mechanism model.

Two of those do not fail where you look for them. A missing objcopy only
weakens the build's cross-check, and a `rustup` with no default toolchain
answers `cargo --version` with an error rather than being absent, so a
`shutil.which("cargo")` guard reports the toolchain as present and the build
dies later. Each check below asks its question the way the build asks it, and
names the command that fixes what is missing.

Nothing here installs anything. It reports.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from tools import build_doom  # noqa: E402

#: `./positron test` and `./positron build` need these.  Anything else is
#: optional.
REQUIRED = "required"
OPTIONAL = "optional"

#: Kept in step with tools/build.py OBJCOPY_CANDIDATES.
OBJCOPY_CANDIDATES = ("rust-objcopy", "llvm-objcopy", "/usr/bin/llvm-objcopy")

RISCV_TARGET = "riscv64imac-unknown-none-elf"

MIN_PYTHON = (3, 13)

#: Imported rather than repeated: `tools/build_doom.py` decides what it needs.
DOOM_TOOLS = (build_doom.DEFAULT_GCC, build_doom.DEFAULT_OBJCOPY)
DEFAULT_PICOLIBC_PREFIX = build_doom.DEFAULT_PICOLIBC_PREFIX

#: Where a Doom-compatible IWAD usually lands. The operator may pass any other
#: path to `--iwad`; this list only makes the common case discoverable.
IWAD_PATHS = (
    "/usr/share/games/doom/freedoom1.wad",
    "/usr/share/games/doom/freedoom2.wad",
    "/usr/share/games/doom/doom1.wad",
    "~/.local/opt/freedoom/usr/share/games/doom/freedoom1.wad",
)


@dataclass
class Check:
    name: str
    kind: str
    ok: bool
    detail: str
    #: Shell lines that would fix it.  Empty when nothing is wrong.
    fix: list[str] = field(default_factory=list)
    #: What breaks if this stays missing.  Only interesting when not ok.
    cost: str = ""


def _run(argv: list[str], timeout: float = 60.0, cwd: str | None = None) -> tuple[int, str]:
    """Run a command, returning (exit code, combined output).

    A missing or unrunnable binary is reported as exit 127 rather than raising,
    so every check below reads the same way whether the tool is absent, broken,
    or merely unhappy.
    """
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return 127, ""
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def _first_line(text: str) -> str:
    return text.splitlines()[0] if text else ""


def check_python() -> Check:
    v = sys.version_info
    ok = (v.major, v.minor) >= MIN_PYTHON
    return Check(
        "python", REQUIRED, ok,
        f"{v.major}.{v.minor}.{v.micro} at {sys.executable}",
        fix=[] if ok else [f"install Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+"],
        cost="" if ok else "the harness itself will not import",
    )


def check_qemu() -> Check:
    found = shutil.which("qemu-system-riscv64")
    if not found:
        return Check(
            "qemu-system-riscv64", REQUIRED, False, "not on PATH",
            fix=["sudo apt install qemu-system-misc",
                 "# or, without root:  sh tools/install-qemu.sh"],
            cost="every QEMU-backed test skips itself and no demo, world or "
                 "bench can run",
        )
    _, out = _run(["qemu-system-riscv64", "--version"])
    return Check("qemu-system-riscv64", REQUIRED, True, _first_line(out) or found)


def check_cargo() -> Check:
    """cargo that actually resolves to a toolchain, not just a rustup shim."""
    found = shutil.which("cargo")
    if not found:
        return Check(
            "cargo", REQUIRED, False, "not on PATH",
            fix=["curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh"],
            cost="the gate, recipes and workloads cannot be built, and the "
                 "boot tests skip themselves",
        )
    code, out = _run(["cargo", "--version"])
    if code != 0:
        # The Ubuntu/Debian `rustup` package installs the shims with no
        # toolchain behind them.  `which cargo` succeeds; running it does not.
        return Check(
            "cargo", REQUIRED, False,
            f"{found} exists but resolves to no toolchain "
            f"({_first_line(out) or 'no output'})",
            fix=["rustup default stable"],
            cost="every cargo invocation in tools/build.py fails; the boot "
                 "tests guard on `which cargo`, so they fail rather than skip",
        )
    return Check("cargo", REQUIRED, True, _first_line(out))


def check_riscv_target() -> Check:
    code, out = _run(["rustup", "target", "list", "--installed"])
    if code != 0:
        # Not managed by rustup: ask the compiler whether it can emit for the
        # target at all, which is the only thing the build actually needs.
        code, out = _run(["rustc", "--print", "target-libdir",
                          "--target", RISCV_TARGET])
        ok = code == 0
        return Check(
            f"rust target {RISCV_TARGET}", REQUIRED, ok,
            _first_line(out) if ok
            else "rustc cannot emit for it, and rustup is not available to add it",
            fix=[] if ok else [f"install the {RISCV_TARGET} std for your Rust"],
            cost="" if ok else "no machine-side code compiles",
        )
    ok = RISCV_TARGET in out.split()
    return Check(
        f"rust target {RISCV_TARGET}", REQUIRED, ok,
        "installed" if ok else "not installed",
        fix=[] if ok else [f"rustup target add {RISCV_TARGET}"],
        cost="" if ok else "no machine-side code compiles",
    )


def check_objcopy() -> Check:
    for candidate in OBJCOPY_CANDIDATES:
        found = shutil.which(candidate)
        if found:
            return Check("objcopy (RISC-V)", OPTIONAL, True, found)
    return Check(
        "objcopy (RISC-V)", OPTIONAL, False,
        "none of " + ", ".join(OBJCOPY_CANDIDATES) + " on PATH",
        fix=["rustup component add llvm-tools-preview",
             "cargo install cargo-binutils --locked",
             '# rust-objcopy lands in ~/.cargo/bin — put it on PATH:',
             '#     export PATH="$HOME/.cargo/bin:$PATH"'],
        cost="the build still succeeds, but skips the second, independent "
             "flattener that cross-checks every blob",
    )


def _pinned_lean_installed(toolchain: str) -> bool | None:
    """Whether elan already holds the pinned toolchain; None if it cannot say."""
    if not toolchain or not shutil.which("elan"):
        return None
    code, out = _run(["elan", "toolchain", "list"], timeout=10.0)
    if code != 0:
        return None
    return any(line.split()[0] == toolchain for line in out.splitlines() if line.split())


def check_lean() -> Check:
    found = shutil.which("lake")
    toolchain = ""
    path = os.path.join(REPO, "formal", "lean-toolchain")
    try:
        with open(path, "r", encoding="utf-8") as f:
            toolchain = f.read().strip()
    except OSError:
        pass
    if not found:
        return Check(
            "lean (lake)", OPTIONAL, False, "not on PATH",
            fix=["curl -sSfL https://elan.lean-lang.org/elan-init.sh | sh",
                 "# elan reads formal/lean-toolchain and fetches "
                 + (toolchain or "the pinned toolchain")],
            cost="the M5 mechanism model and its proofs go unchecked "
                 "(`cd formal && lake build`)",
        )
    # Ask from formal/, where elan reads the pin.  Asked from the repository
    # root, elan resolves its own default toolchain and downloads that release
    # when it is absent: this check then took a minute and started fetching a
    # compiler nobody had asked for.  Nor is the pinned one fetched from here.
    if _pinned_lean_installed(toolchain) is False:
        return Check("lean (lake)", OPTIONAL, True,
                     f"{found}; formal/ pins {toolchain}, which elan fetches "
                     "on the first `cd formal && lake build`")
    _, out = _run(["lake", "--version"], timeout=10.0, cwd=os.path.join(REPO, "formal"))
    return Check("lean (lake)", OPTIONAL, True,
                 f"{_first_line(out) or found}; formal/ pins {toolchain or 'nothing'}")


def check_doom_toolchain() -> Check:
    """The C cross-compiler and picolibc the Doom cargo is built with.

    Separate from the Rust checks on purpose: the gate and the corpus never
    need a C compiler. This is the one piece of cargo that does.
    """
    # Ask the way the build asks: PATH first, then the rootless prefix.
    found = {name: build_doom.find_tool(name) for name in DOOM_TOOLS}
    missing = [name for name, path in found.items() if path is None]
    libc = build_doom.find_picolibc()
    if not missing and libc is not None:
        _, out = _run([found[DOOM_TOOLS[0]], "-dumpversion"])
        return Check("doom C toolchain", OPTIONAL, True,
                     f"gcc {_first_line(out) or '?'}, picolibc at {libc}")
    detail = []
    if missing:
        detail.append("no " + ", ".join(missing))
    if libc is None:
        detail.append("no picolibc for riscv64-unknown-elf")
    return Check(
        "doom C toolchain", OPTIONAL, False, "; ".join(detail),
        fix=["sh tools/install-doom-toolchain.sh",
             "# or with root:  sudo apt install gcc-riscv64-unknown-elf "
             "picolibc-riscv64-unknown-elf"],
        cost="tools/build_doom.py cannot build the Doom cargo, so "
             "`./positron world doom` has nothing to load. Doom is C; a C "
             "program on a bare machine needs a C compiler and a C library "
             "for it. Nothing else in this tree does",
    )


def check_iwad() -> Check:
    """Game data is the operator's to supply; the repository holds none."""
    found = [path for path in IWAD_PATHS if os.path.isfile(os.path.expanduser(path))]
    if found:
        return Check("doom IWAD", OPTIONAL, True,
                     os.path.expanduser(found[0]))
    return Check(
        "doom IWAD", OPTIONAL, False, "none found in the usual places",
        fix=["sh tools/install-doom-toolchain.sh",
             "# or with root:  sudo apt install freedoom",
             "# any Doom-compatible IWAD works; pass it with --iwad"],
        cost="`./positron world doom` has no game data to load. POSITRON "
             "commits none: DOOM.md's sixth acceptance point is that the "
             "operator supplies it",
    )


CHECKS = (check_python, check_qemu, check_cargo, check_riscv_target,
          check_objcopy, check_lean, check_doom_toolchain, check_iwad)


def run_checks() -> list[Check]:
    return [fn() for fn in CHECKS]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    checks = run_checks()
    missing_required = [c for c in checks if c.kind == REQUIRED and not c.ok]
    missing_optional = [c for c in checks if c.kind == OPTIONAL and not c.ok]

    if args.json:
        json.dump(
            {
                "ok": not missing_required,
                "checks": [
                    {"name": c.name, "kind": c.kind, "ok": c.ok,
                     "detail": c.detail, "fix": c.fix, "cost": c.cost}
                    for c in checks
                ],
            },
            sys.stdout, indent=2)
        print()
        return 1 if missing_required else 0

    width = max(len(c.name) for c in checks)
    for c in checks:
        mark = "ok  " if c.ok else ("MISS" if c.kind == REQUIRED else "warn")
        print(f"  [{mark}] {c.name:<{width}}  {c.detail}")

    for c in missing_required + missing_optional:
        print()
        print(f"{c.name}: {c.cost}")
        for line in c.fix:
            print(f"    {line}")

    print()
    if missing_required:
        print(f"{len(missing_required)} required prerequisite(s) missing; "
              f"`./positron build` and part of `./positron test` will fail.")
        return 1
    if missing_optional:
        print("everything required is present; the optional items above only "
              "narrow what can be checked.")
    else:
        print("everything is present. `./positron test` and `./positron build` "
              "should be green.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
