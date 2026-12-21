#!/usr/bin/env python3
"""build.py — turn the operator's cargo into images the mind can load.

    python3 tools/build.py            # everything: workloads, recipes, gate
    python3 tools/build.py hello      # one package

WHY this exists rather than a Makefile or a cargo workspace: every workload and
recipe is a *standalone* crate (DESIGN.md §5.2 — cargo, not kernel), so there is
no workspace to build and nothing that links them together.  What they share is
not code but a procedure: build for `riscv64imac-unknown-none-elf` in release
mode, flatten to a blob, and describe the blob in a sidecar the operator can
read.  This file is that procedure, written once so the three copies of it do
not drift.

Three things it is careful about.

* **`CARGO_TARGET_DIR`.**  It is exported globally on some development machines
  (to a shared scratch directory), which would scatter build output outside the
  repo and let an unrelated project's artifacts show up here.  We override it to
  `build/cargo` unconditionally.
* **The source tree stays clean.**  The blob itself lands in `build/` and is
  never committed; only the sidecar belongs beside its source, because a recipe
  is source + sidecar + notes (PLAN.md §1) and the sidecar — a hash and a load
  address — is the part worth reviewing in a diff.
* **Two flatteners, cross-checked.**  `rust-objcopy -O binary` and
  `tools/blobpack.py` both turn the ELF into a flat image.  We run both and
  compare: if the two disagree about what is going to be poked into RAM, that is
  a bug in one of them, and a wrong image would silently poison every
  measurement taken downstream of it.

`tools/blobpack.py` is invoked as a subprocess, not imported, because its CLI is
the contract other tools use (spec §A4) and running it here keeps that contract
exercised on every build.

Exit codes: 0 everything built and described; 1 a build step failed; 2 usage
error; 3 built, but an image is undescribed or the two flatteners disagree — a
distinction worth having, because 3 means the bytes may be fine and the *record*
of them is not.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TARGET_TRIPLE = "riscv64imac-unknown-none-elf"
BUILD_DIR = REPO / "build"
CARGO_TARGET_DIR = BUILD_DIR / "cargo"
BLOBPACK = REPO / "tools" / "blobpack.py"
GATE_PLATFORMS = ("qemu-virt", "beaglev-fire")

#: Where standalone crates live.  `gate/` is a package in its own right and is
#: built when it exists (it does not until M1).
SOURCE_ROOTS = ("workloads", "recipes")
GATE_ROOT = "gate"

#: In preference order.  `rust-objcopy` ships with cargo-binutils and is the one
#: the PLAN names; the llvm-objcopy fallbacks keep a machine without
#: cargo-binutils buildable.
OBJCOPY_CANDIDATES = ("rust-objcopy", "llvm-objcopy", "/usr/bin/llvm-objcopy")


class BuildError(Exception):
    """A step failed in a way that makes the resulting image untrustworthy."""


@dataclass(frozen=True)
class Package:
    """One standalone crate that produces one loadable image."""

    name: str
    """Package name — also the name of the emitted `.elf` / `.bin` / sidecar."""

    bin_name: str
    """Name of the binary cargo actually emits (differs if `[[bin]]` renames it)."""

    kind: str
    """`workloads`, `recipes` or `gate` — decides the output directory."""

    src: Path
    """Directory holding `Cargo.toml`."""

    priv: str = "M"
    """Descriptive default privilege written to the operator-side sidecar."""

    features: tuple[str, ...] = ()
    """Cargo features selected for this image; empty means package defaults."""

    target_dir: Path | None = None
    """Optional isolated Cargo target directory, required for feature variants."""

    @property
    def outdir(self) -> Path:
        return BUILD_DIR / self.kind

    @property
    def sidecar(self) -> Path:
        """The sidecar lives beside its source, and is meant to be committed."""
        return self.src / f"{self.name}.json"

    @property
    def rel_src(self) -> str:
        return self.src.relative_to(REPO).as_posix()


@dataclass
class Result:
    """What one package produced, or why it did not."""

    package: Package
    elf: Path | None = None
    blob: Path | None = None
    sidecar: dict | None = None
    ok: bool = False
    detail: str = ""


def read_manifest(manifest: Path) -> tuple[str, str]:
    """Return `(package_name, binary_name)` from a Cargo.toml.

    Parsed with `tomllib` rather than guessed with a regex: the name decides
    every output path, and a wrong guess would silently build the wrong thing.
    """
    with manifest.open("rb") as handle:
        data = tomllib.load(handle)
    try:
        name = str(data["package"]["name"])
    except KeyError as exc:  # pragma: no cover - malformed manifest
        raise BuildError(f"{manifest}: no [package] name") from exc
    bins = data.get("bin") or []
    bin_name = str(bins[0]["name"]) if bins and "name" in bins[0] else name
    return name, bin_name


def read_priv(manifest: Path) -> str:
    """Read optional operator-side execution metadata, defaulting to M.

    This is descriptive sidecar input, never a format consumed by the machine.
    Most early cargo starts at reset in M-mode; Stage-II constructors are the
    first workload for which claiming that default would be actively wrong.
    """
    with manifest.open("rb") as handle:
        data = tomllib.load(handle)
    priv = str(
        data.get("package", {})
        .get("metadata", {})
        .get("positron", {})
        .get("priv", "M")
    )
    if priv not in {"M", "S", "U"}:
        raise BuildError(f"{manifest}: package.metadata.positron.priv must be M, S, or U")
    return priv


def discover(repo: Path = REPO) -> list[Package]:
    """Find every buildable package, in a stable order.

    A package is any directory under `workloads/` or `recipes/` containing a
    `Cargo.toml`, plus `gate/` itself when it has one.  Nothing is listed
    anywhere: adding a workload means adding a directory, which is what makes
    the corpus a corpus and not a registry.
    """
    found: list[Package] = []
    for kind in SOURCE_ROOTS:
        root = repo / kind
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            manifest = child / "Cargo.toml"
            if manifest.is_file():
                name, bin_name = read_manifest(manifest)
                found.append(Package(name, bin_name, kind, child, read_priv(manifest)))
    gate_manifest = repo / GATE_ROOT / "Cargo.toml"
    if gate_manifest.is_file():
        name, bin_name = read_manifest(gate_manifest)
        found.append(
            Package(name, bin_name, GATE_ROOT, repo / GATE_ROOT, read_priv(gate_manifest))
        )
    return found


def find_objcopy() -> str | None:
    """Locate an objcopy that understands RISC-V ELF, or `None`."""
    for candidate in OBJCOPY_CANDIDATES:
        found = shutil.which(candidate)
        if found:
            return found
    return None


def cargo_env(target_dir: Path = CARGO_TARGET_DIR) -> dict[str, str]:
    """The environment cargo is run with.

    `CARGO_TARGET_DIR` is forced (see the module docstring).  `RUSTFLAGS` is
    *removed* because setting it in the environment makes cargo ignore the
    `rustflags` in each package's `.cargo/config.toml` — which is where the
    linker script is wired in.  A build that quietly dropped `-Tlink.ld` would
    link at the wrong address and look fine until it was poked into a machine.
    """
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(target_dir)
    for name in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS"):
        env.pop(name, None)
    return env


def select_gate_platform(packages: list[Package], platform: str) -> list[Package]:
    """Give a non-default gate profile distinct artifacts and Cargo state.

    Cargo's final executable path does not include the feature set. Reusing one
    target directory while alternating platform features can therefore leave a
    fresh-but-wrong `release/gate` at that path. A physical profile gets both a
    distinct output name and a distinct target directory.
    """
    if platform not in GATE_PLATFORMS:
        raise BuildError(f"unknown gate platform: {platform}")
    if platform == "qemu-virt":
        return packages
    selected: list[Package] = []
    for package in packages:
        if package.kind == GATE_ROOT:
            selected.append(
                replace(
                    package,
                    name=f"{package.name}-{platform}",
                    features=(platform,),
                    target_dir=BUILD_DIR / f"cargo-{platform}",
                )
            )
        else:
            selected.append(package)
    return selected


def run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None,
        verbose: bool = False) -> None:
    """Run a subprocess, showing its output only when it matters."""
    if verbose:
        print("+", " ".join(cmd), file=sys.stderr)
    try:
        proc = subprocess.run(
            cmd,
            cwd=None if cwd is None else str(cwd),
            env=env,
            capture_output=not verbose,
            text=True,
        )
    except OSError as exc:  # missing cargo, missing objcopy, unreadable cwd
        raise BuildError(f"cannot run {cmd[0]}: {exc}") from exc
    if proc.returncode != 0:
        if not verbose:
            sys.stderr.write(proc.stdout or "")
            sys.stderr.write(proc.stderr or "")
        raise BuildError(f"{cmd[0]} failed with exit code {proc.returncode}")


def summary_line(package: Package) -> str | None:
    """The package README's title, used as the sidecar's `notes`.

    Keeps prose about a workload in the workload's own README instead of in a
    table inside this file.
    """
    readme = package.src / "README.md"
    if not readme.is_file():
        return None
    for line in readme.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return None


def install(built: Path, target: Path) -> None:
    """Put a built file in place in one step.

    A test that rebuilds runs beside tests that boot these files, so a reader
    must see the old image or the new one and never one half copied.
    """
    partial = target.with_name(f"{target.name}.{os.getpid()}.partial")
    try:
        shutil.copyfile(built, partial)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def build_package(package: Package, *, objcopy: str | None, verbose: bool = False) -> Result:
    """Compile, flatten, describe.  Every step is verified before the next."""
    result = Result(package=package)
    package.outdir.mkdir(parents=True, exist_ok=True)

    cargo_cmd = ["cargo", "build", "--release", "--target", TARGET_TRIPLE]
    if package.features:
        cargo_cmd += ["--no-default-features", "--features", ",".join(package.features)]
    target_dir = package.target_dir or CARGO_TARGET_DIR
    run(
        cargo_cmd,
        cwd=package.src,
        env=cargo_env(target_dir),
        verbose=verbose,
    )
    built = target_dir / TARGET_TRIPLE / "release" / package.bin_name
    if not built.is_file():
        raise BuildError(f"cargo reported success but {built} is missing")

    elf = package.outdir / f"{package.name}.elf"
    install(built, elf)
    result.elf = elf

    blob = package.outdir / f"{package.name}.bin"
    cross = package.outdir / f"{package.name}.objcopy.bin"
    if objcopy is not None:
        run([objcopy, "-O", "binary", str(elf), str(cross)], verbose=verbose)
    else:
        cross.unlink(missing_ok=True)

    if not BLOBPACK.is_file():
        # Do not invent a substitute: a second flattener written in a hurry is
        # exactly the kind of silent divergence this build is supposed to catch.
        result.detail = "tools/blobpack.py missing: no .bin, no sidecar"
        return result

    cmd = [
        sys.executable,
        str(BLOBPACK),
        str(elf),
        "-o",
        str(blob),
        "--sidecar",
        str(package.sidecar),
        "--name",
        package.name,
        "--built-from",
        package.rel_src,
        "--priv",
        package.priv,
    ]
    notes = summary_line(package)
    if notes:
        cmd += ["--notes", notes]
    run(cmd, verbose=verbose)
    result.blob = blob
    result.sidecar = json.loads(package.sidecar.read_text(encoding="utf-8"))

    if objcopy is not None and cross.is_file():
        packed = blob.read_bytes()
        objcopied = cross.read_bytes()
        # The two flatteners answer slightly different questions, and the
        # difference is deliberate on both sides rather than a bug in either:
        #
        #   objcopy  emits `filesz` — the bytes that exist in the file.
        #   blobpack emits `memsz`  — the bytes that must exist in *RAM*, so the
        #                             sidecar can document `.bss` as explicit zeros.
        #
        # An image with a `.bss` therefore legitimately packs longer, and a plain
        # equality check calls every such build broken. The gate has a `.bss`; the
        # workloads mostly do not, which is why this only ever fired on the gate.
        #
        # What must agree is the part they both claim to describe: the loaded
        # prefix. Beyond it, blobpack's extra bytes must be zeros — anything else
        # would mean it invented content.
        if packed[: len(objcopied)] != objcopied:
            result.detail = (
                f"blobpack and objcopy disagree on the loaded prefix: "
                f"{len(packed)} vs {len(objcopied)} bytes, sha256 "
                f"{hashlib.sha256(packed).hexdigest()[:12]} vs "
                f"{hashlib.sha256(objcopied).hexdigest()[:12]}"
            )
            return result
        tail = packed[len(objcopied):]
        if tail and tail.strip(b"\x00"):
            result.detail = (
                f"blobpack appended {len(tail)} bytes past objcopy's image and they "
                "are not all zero: it is inventing content, not describing .bss"
            )
            return result

    result.ok = True
    return result


def format_table(results: list[Result]) -> str:
    """The build report: what exists now, where it loads, and what it hashes to."""
    header = ("name", "load addr", "entry", "size", "sha256")
    rows: list[tuple[str, str, str, str, str]] = []
    for res in results:
        side = res.sidecar
        if side is None:
            rows.append((res.package.name, "?", "?", "?", "?"))
            continue
        rows.append(
            (
                res.package.name,
                f"0x{int(side['load_addr']):08x}",
                f"0x{int(side['entry']):08x}",
                str(side["size"]),
                str(side["sha256"]),
            )
        )
    widths = [max(len(header[i]), *(len(row[i]) for row in rows)) if rows else len(header[i])
              for i in range(len(header))]
    lines = ["  ".join(header[i].ljust(widths[i]) for i in range(len(header))).rstrip()]
    lines.append("  ".join("-" * widths[i] for i in range(len(header))))
    for row in rows:
        lines.append("  ".join(row[i].ljust(widths[i]) for i in range(len(header))).rstrip())
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="build.py",
        description="Build workloads, recipes and the gate into loadable images.",
    )
    parser.add_argument("names", nargs="*", help="package names to build (default: all)")
    parser.add_argument("--list", action="store_true", help="list packages and exit")
    parser.add_argument(
        "--platform",
        choices=(*GATE_PLATFORMS, "portable", "x86-uefi", "x86-link", "x86-ble", "x86-touch"),
        default="qemu-virt",
        help="hardware or workspace profile (default: qemu-virt)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="show every command")
    args = parser.parse_args(argv)

    if args.platform == "portable":
        if args.names not in ([], ["portable"]):
            parser.error("The portable platform builds the local workspace")
        if args.list:
            print("portable\tworlds/portable")
            return 0
        return subprocess.call([sys.executable, "-m", "tools.portable"], cwd=REPO)

    if args.platform in ("x86-uefi", "x86-link", "x86-ble", "x86-touch"):
        if args.names not in ([], ["gate"]):
            parser.error("x86 platforms build the gate only")
        if args.list:
            print("gate\tgate/x86")
            return 0
        options = {"x86-link": ["--link"], "x86-ble": ["--ble"], "x86-touch": ["--touch"]}.get(args.platform, [])
        return subprocess.call([sys.executable, "-m", "tools.build_x86", *options], cwd=REPO)

    try:
        packages = discover()
    except BuildError as exc:
        print(f"build.py: {exc}", file=sys.stderr)
        return 2
    if args.list:
        for pkg in packages:
            print(f"{pkg.name}\t{pkg.rel_src}")
        return 0

    if args.names:
        by_name = {pkg.name: pkg for pkg in packages}
        unknown = [name for name in args.names if name not in by_name]
        if unknown:
            known = ", ".join(sorted(by_name)) or "(none)"
            print(f"build.py: unknown package(s): {', '.join(unknown)}", file=sys.stderr)
            print(f"build.py: known packages: {known}", file=sys.stderr)
            return 2
        packages = [by_name[name] for name in args.names]

    packages = select_gate_platform(packages, args.platform)

    if not packages:
        print("build.py: nothing to build", file=sys.stderr)
        return 0

    objcopy = find_objcopy()
    if objcopy is None:
        print(
            "build.py: no objcopy found (tried "
            + ", ".join(OBJCOPY_CANDIDATES)
            + "); skipping the flat-image cross-check",
            file=sys.stderr,
        )

    results: list[Result] = []
    failures = 0
    for pkg in packages:
        try:
            results.append(build_package(pkg, objcopy=objcopy, verbose=args.verbose))
        except BuildError as exc:
            failures += 1
            print(f"build.py: {pkg.name}: {exc}", file=sys.stderr)
            results.append(Result(package=pkg, detail=str(exc)))

    print(format_table(results))
    for res in results:
        if res.detail:
            print(f"note: {res.package.name}: {res.detail}", file=sys.stderr)

    if failures:
        return 1
    if any(not res.ok for res in results):
        return 3  # built, but something downstream of the compiler is incomplete
    return 0


if __name__ == "__main__":
    sys.exit(main())
