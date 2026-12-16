"""blobpack — turn a linked ELF into a flat blob plus a cargo manifest.

PLAN.md §0 fixes the workload format as "flat blobs with a small metadata
sidecar (load addr, entry, arg registers)".  This is that packer.

The sidecar is the *operator's* document, not a kernel format.  Nothing on the
machine reads it; no loader consumes it; the gate has never heard of it (§9.3:
no persistent state or formats).  It exists so that a mind — or a human reading
`workloads/` six months later — can answer "where does this go, where does it
start, what did it come from, and is this the blob I think it is" without
running a tool.  Hence: explicit integers, addresses that are addresses, a
content hash, and provenance.

Usage::

    python3 tools/blobpack.py build/workloads/hello.elf \\
        -o workloads/hello/hello.bin --sidecar workloads/hello/hello.json

Importable too — `tools/build.py` calls `pack()` directly.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Mapping, Sequence

# Running this as a script puts `tools/` on sys.path, not the repo root, and
# the whole point of the harness is that everything imports as `harness.*`
# (SPEC ground rule 2).  Fix it here rather than requiring a wrapper.
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from harness.elf import ElfError, ElfImage  # noqa: E402
from harness.protocol.schema import XREGS  # noqa: E402
from harness.transcript.record import sha256  # noqa: E402

#: Bump when the field set changes incompatibly.  Sidecars outlive the tool
#: that wrote them; a reader deserves to know which shape it is holding.
SIDECAR_VERSION = 1

#: Privilege levels a workload may be launched at, as `run` spells them.
PRIVS = ("M", "S", "U")

#: Symbol-name prefixes dropped from the sidecar: `$x`/`$d` are ELF mapping
#: symbols and `.L*` are compiler-local labels.  Both are real entries in
#: `.symtab` and both are noise to an operator.  `harness/elf.py` keeps them —
#: filtering is a presentation choice, so it belongs here.
NOISE_PREFIXES = ("$", ".L")


class PackError(Exception):
    """The ELF cannot be packed, or the arguments do not make sense."""


def parse_args_spec(pairs: Sequence[str]) -> dict[str, int]:
    """Turn `["a0=0x8000_0000", "a1=3"]` into `{"a0": ..., "a1": 3}`.

    Register *names*, not numbers: a sidecar that says `a0` survives a reader
    who does not remember that a0 is x10.
    """
    out: dict[str, int] = {}
    for pair in pairs:
        if "=" not in pair:
            raise PackError(f"--arg needs REG=VALUE, got {pair!r}")
        reg, _, value = pair.partition("=")
        reg = reg.strip()
        if reg not in XREGS:
            raise PackError(f"{reg!r} is not a RISC-V register name")
        try:
            out[reg] = int(value.strip().replace("_", ""), 0)
        except ValueError:
            raise PackError(f"{value!r} is not an integer") from None
    return out


def visible_symbols(symbols: Mapping[str, int], all_symbols: bool = False) -> dict[str, int]:
    """Symbols worth writing down, sorted for a stable, diffable sidecar."""
    items = symbols.items()
    if not all_symbols:
        items = [(n, v) for n, v in items
                 if not n.startswith(NOISE_PREFIXES)]
    return {name: value for name, value in sorted(items)}


def sidecar(image: ElfImage, blob: bytes, *, name: str, priv: str = "M",
            args: Mapping[str, int] | None = None, built_from: str = "",
            notes: str = "", elf_sha: str | None = None,
            all_symbols: bool = False) -> dict:
    """Build the manifest for an already-flattened image.

    `size` is the blob's length, which is `end_addr - load_addr`: the flat form
    includes the `.bss` zeros, so "size" is how much RAM this workload claims,
    not how much of it came out of a file.
    """
    if priv not in PRIVS:
        raise PackError(f"priv must be one of {PRIVS}, got {priv!r}")
    out = {
        "sidecar_version": SIDECAR_VERSION,
        "name": name,
        "machine": image.machine_name,
        "load_addr": image.load_addr,
        "entry": image.entry,
        "size": len(blob),
        "sha256": sha256(blob),
        "priv": priv,
        "args": dict(args or {}),
        "segments": [
            {"paddr": seg.paddr, "len": seg.memsz,
             "zeros": seg.zero_len, "perm": seg.perm}
            for seg in image.segments
        ],
        "bss_bytes": sum(seg.zero_len for seg in image.segments),
        "symbols": visible_symbols(image.symbols, all_symbols),
        "built_from": built_from,
        "notes": notes,
    }
    if elf_sha is not None:
        out["elf_sha256"] = elf_sha
    if image.relocated:
        # The link addresses and the load addresses differ, so this workload
        # expects a translation the bare machine will not provide.  Say so
        # loudly rather than letting a mind discover it by crashing.
        out["relocated"] = True
    if not image.entry_loaded:
        out["entry_loaded"] = False
    return out


def pack(elf_path: str, *, bin_path: str | None = None,
         sidecar_path: str | None = None, name: str | None = None,
         priv: str = "M", args: Mapping[str, int] | None = None,
         built_from: str | None = None, notes: str = "",
         all_symbols: bool = False) -> dict:
    """Read `elf_path`, write the blob and/or the sidecar, return the manifest.

    Writing is optional: with neither path given this is a pure inspection,
    which is how `tools/build.py` prints its table without touching the tree.
    """
    with open(elf_path, "rb") as f:
        raw = f.read()
    image = ElfImage.parse(raw)
    _, blob = image.flat()

    if name is None:
        name = os.path.splitext(os.path.basename(elf_path))[0]
    if built_from is None:
        built_from = _repo_relative(elf_path)

    manifest = sidecar(image, blob, name=name, priv=priv, args=args,
                       built_from=built_from, notes=notes,
                       elf_sha=sha256(raw), all_symbols=all_symbols)

    if bin_path:
        _write(bin_path, blob)
    if sidecar_path:
        text = json.dumps(manifest, indent=1, sort_keys=True) + "\n"
        _write(sidecar_path, text.encode("utf-8"))
    return manifest


def summary_line(manifest: Mapping) -> str:
    """One line for a build table: name, where, where it starts, how big."""
    return (f"{manifest['name']:<16} load=0x{manifest['load_addr']:08x} "
            f"entry=0x{manifest['entry']:08x} size={manifest['size']:<8} "
            f"{manifest['sha256'][:19]}")


def _repo_relative(path: str) -> str:
    """Provenance the way a reader will want to type it: repo-relative."""
    abspath = os.path.abspath(path)
    try:
        rel = os.path.relpath(abspath, _ROOT)
    except ValueError:  # different drive on Windows
        return abspath
    return abspath if rel.startswith("..") else rel.replace(os.sep, "/")


def _write(path: str, data: bytes) -> None:
    """Replace `path` in one step.

    A test that rebuilds runs beside tests that boot these files, so a reader
    must see the old image or the new one and never a truncated one.
    """
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    partial = f"{path}.{os.getpid()}.partial"
    try:
        with open(partial, "wb") as f:
            f.write(data)
        os.replace(partial, path)
    finally:
        if os.path.exists(partial):
            os.unlink(partial)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="blobpack",
        description="Flatten a linked ELF into a blob plus a sidecar manifest.")
    p.add_argument("elf", help="linked ELF64 RISC-V executable")
    p.add_argument("-o", "--output", help="write the flat blob here")
    p.add_argument("--sidecar", help="write the JSON manifest here")
    p.add_argument("--name", help="workload name (default: the ELF's basename)")
    p.add_argument("--priv", default="M", choices=PRIVS,
                   help="privilege level `run` should use (default: M)")
    p.add_argument("--arg", action="append", default=[], metavar="REG=VALUE",
                   help="entry register, repeatable, e.g. --arg a0=0x80100000")
    p.add_argument("--built-from", help="provenance string (default: the ELF path)")
    p.add_argument("--notes", default="", help="one sentence for a human")
    p.add_argument("--all-symbols", action="store_true",
                   help="keep compiler-local and mapping symbols too")
    p.add_argument("--json", action="store_true",
                   help="print the manifest to stdout instead of a summary line")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    ns = build_parser().parse_args(argv)
    try:
        manifest = pack(ns.elf, bin_path=ns.output, sidecar_path=ns.sidecar,
                        name=ns.name, priv=ns.priv,
                        args=parse_args_spec(ns.arg),
                        built_from=ns.built_from, notes=ns.notes,
                        all_symbols=ns.all_symbols)
    except PackError as exc:
        print(f"blobpack: {exc}", file=sys.stderr)
        return 2
    except (ElfError, OSError) as exc:
        print(f"blobpack: {ns.elf}: {exc}", file=sys.stderr)
        return 2

    if ns.json or not (ns.output or ns.sidecar):
        print(json.dumps(manifest, indent=1, sort_keys=True))
    else:
        print(summary_line(manifest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
