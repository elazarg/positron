#!/usr/bin/env python3
"""Count what each arm loads, executes and depends on.

The counting rules are the ones in `PREDECLARATION.md`:

* loaded bytes: `PT_LOAD` file sizes of an ELF, the whole file of a flat
  kernel image or firmware binary, the allocated non-`NOBITS` sections of a
  kernel module;
* executed bytes: distinct guest instruction bytes in a QEMU `-d in_asm`
  translation log of one instrumented boot;
* construction-time host software: the repository and standard-library
  module files the POSITRON bring-up imports, and the interpreter with the
  shared objects it maps.

The pure functions take bytes or text. `measure()` is the only part that
runs an emulator, and it runs the same trial code as the timed runs with a
translation log switched on.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.specialization import arms as ARMS  # noqa: E402

SHT_NOBITS = 8
SHF_ALLOC = 2
PT_LOAD = 1

INSTRUMENTED_COUNTS = (20, 20, 20)


# -- loaded bytes -----------------------------------------------------------


def _elf64(data: bytes) -> tuple:
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ValueError("not a little-endian ELF64 file")
    return struct.unpack_from("<HHIQQQIHHHHHH", data, 16)


def elf_load_segments(data: bytes) -> list[dict]:
    """`PT_LOAD` segments: where they go and how many file bytes they carry."""
    header = _elf64(data)
    phoff, phentsize, phnum = header[4], header[8], header[9]
    out = []
    for index in range(phnum):
        kind, _flags, _offset, vaddr, paddr, filesz, memsz, _align = struct.unpack_from(
            "<IIQQQQQQ", data, phoff + index * phentsize
        )
        if kind == PT_LOAD:
            out.append({"vaddr": vaddr, "paddr": paddr, "filesz": filesz, "memsz": memsz})
    return out


def elf_loaded_bytes(data: bytes) -> int:
    return sum(segment["filesz"] for segment in elf_load_segments(data))


def module_loaded_bytes(data: bytes) -> int:
    """Allocated, file-backed section bytes of a relocatable kernel module."""
    header = _elf64(data)
    shoff, shentsize, shnum = header[5], header[10], header[11]
    total = 0
    for index in range(shnum):
        _name, kind, flags, _addr, _offset, size = struct.unpack_from(
            "<IIQQQQ", data, shoff + index * shentsize
        )
        if flags & SHF_ALLOC and kind != SHT_NOBITS:
            total += size
    return total


# -- executed bytes ---------------------------------------------------------

_INSTRUCTION = re.compile(r"^0x([0-9a-f]+):\s+([0-9a-f]+)\s")


def executed_instructions(lines) -> dict[int, int]:
    """Address to instruction length, for every instruction QEMU translated.

    The log repeats a block when it is translated again; an address is
    counted once. This QEMU's log carries no privilege level, so the
    address alone is the key.
    """
    seen: dict[int, int] = {}
    for line in lines:
        match = _INSTRUCTION.match(line)
        if match is None:
            continue
        digits = len(match.group(2))
        if digits not in (4, 8):
            raise ValueError(f"unexpected instruction width in {line!r}")
        seen[int(match.group(1), 16)] = digits // 2
    return seen


def classify_executed(seen: dict[int, int], regions: list[tuple[str, int, int]]) -> dict:
    """Total distinct instruction bytes, split by named address range."""
    by_region = {name: 0 for name, _low, _high in regions}
    by_region["elsewhere"] = 0
    for address, length in seen.items():
        for name, low, high in regions:
            if low <= address < high:
                by_region[name] += length
                break
        else:
            by_region["elsewhere"] += length
    return {
        "executed_bytes": sum(seen.values()),
        "instructions": len(seen),
        "by_region": by_region,
    }


#: Where things run in the QEMU `virt` machine as each arm sets it up.
#: The Linux rows are address-space facts of RV64 Linux: user space is the
#: low half, modules and the kernel image sit in the top 2 GiB of Sv39/48.
LINUX_REGIONS = [
    ("reset ROM", 0x1000, 0x2000),
    ("OpenSBI (M-mode, physical)", 0x8000_0000, 0x8020_0000),
    ("kernel before paging (physical)", 0x8020_0000, 0xC000_0000),
    ("user: /server", 0x1_0000, 0x8000_0000),
    ("kernel modules", 0xFFFF_FFFF_0000_0000, 0xFFFF_FFFF_8000_0000),
    ("kernel image", 0xFFFF_FFFF_8000_0000, 0x1_0000_0000_0000_0000),
]


def positron_regions() -> list[tuple[str, int, int]]:
    from bench import m2_service

    regions = [("reset ROM", 0x1000, 0x2000)]
    for name, path in (
        ("gate", m2_service.GATE),
        ("virtio-net", m2_service.DRIVER),
        ("http", m2_service.HTTP),
    ):
        for segment in elf_load_segments(path.read_bytes()):
            if segment["filesz"]:
                regions.append(
                    (name, segment["paddr"], segment["paddr"] + segment["memsz"])
                )
    return regions


# -- source lines and components -------------------------------------------


def counted_lines(path: Path) -> int:
    """`tools/kloc.py`'s rule for one Rust, C or assembly file."""
    from tools import kloc

    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".rs":
        return len(kloc.strip_rust(text))
    if path.suffix in (".c", ".h"):
        return len(kloc.strip_c(text))
    if path.suffix in (".s", ".S", ".asm"):
        return len(kloc.strip_asm(text, preprocessed=path.suffix == ".S"))
    return 0


def tree_lines(root: Path) -> int:
    return sum(
        counted_lines(path)
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.suffix in (".rs", ".c", ".h", ".s", ".S", ".asm")
    )


def lock_packages(lock_text: str) -> list[tuple[str, str]]:
    """(name, version) of every package in a Cargo.lock."""
    return re.findall(
        r'\[\[package\]\]\s*name = "([^"]+)"\s*version = "([^"]+)"', lock_text
    )


def registry_source(name: str, version: str) -> Path | None:
    home = Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo"))
    for candidate in sorted((home / "registry" / "src").glob(f"*/{name}-{version}")):
        if candidate.is_dir():
            return candidate
    return None


def positron_sources() -> dict:
    """Counted lines of everything compiled into the three POSITRON images."""
    own = {
        "gate": REPO / "gate" / "src",
        "virtio-net": REPO / "recipes" / "virtio-net" / "src",
        "http": REPO / "workloads" / "http" / "src",
    }
    rows = [
        {"component": name, "project": "this repository", "lines": tree_lines(path),
         "source": str(path.relative_to(REPO))}
        for name, path in own.items()
    ]
    crates = []
    for crate, root in (("gate", "gate"), ("virtio-net", "recipes/virtio-net"),
                        ("http", "workloads/http")):
        for name, version in lock_packages((REPO / root / "Cargo.lock").read_text()):
            if name != crate and (name, version) not in crates:
                crates.append((name, version))
    for name, version in sorted(crates):
        source = registry_source(name, version)
        rows.append({
            "component": f"{name} {version}",
            "project": f"crate {name}",
            "lines": tree_lines(source / "src") if source else None,
            "source": "cargo registry" if source else "not on this host",
            "note": "whole crate source; features compiled out are still counted",
        })
    rows.append({
        "component": "Rust core and compiler_builtins",
        "project": "Rust standard library",
        "lines": None,
        "source": "pinned toolchain",
        "note": "linked into each image; not counted",
    })
    return {"rows": rows}


# -- construction-time host software ---------------------------------------

_PROBE = r"""
import json, os, sys, sysconfig, tempfile
from pathlib import Path
sys.path.insert(0, {repo!r})
os.environ["POSITRON_SPEC_QEMU_CPUS"] = {cpus!r}
from bench import m2_service
short = Path(tempfile.mkdtemp(prefix="spec-"))
result = m2_service.run(short / "p", short / "p" / "ledger.json",
                        requests=1, warmups=0, qemu={wrapper!r})
repo = os.path.realpath({repo!r}) + os.sep
stdlib = os.path.realpath(sysconfig.get_paths()["stdlib"]) + os.sep
modules = []
for name, module in sorted(sys.modules.items()):
    path = getattr(module, "__file__", None)
    if not path:
        modules.append({{"name": name, "kind": "built into the interpreter"}})
        continue
    real = os.path.realpath(path)
    kind = ("repository" if real.startswith(repo)
            else "extension" if not real.endswith(".py")
            else "standard library" if real.startswith(stdlib) else "other")
    modules.append({{"name": name, "kind": kind, "bytes": os.path.getsize(real),
                     "path": real[len(repo):] if kind == "repository"
                     else os.path.basename(real)}})
mapped = {{}}
for line in open("/proc/self/maps"):
    fields = line.split()
    if len(fields) >= 6 and "x" in fields[1] and fields[5].startswith("/"):
        if os.path.isfile(fields[5]):
            mapped[fields[5]] = os.path.getsize(fields[5])
json.dump({{"ok": result["ok"], "modules": modules,
           "executable_mappings": [{{"file": os.path.basename(k), "bytes": v}}
                                   for k, v in sorted(mapped.items())],
           "python": sys.version.split()[0]}}, sys.stdout)
"""


def construction_software(qemu_cpus: str = ARMS.QEMU_CPUS) -> dict:
    """What the POSITRON bring-up loads on the host, from a real bring-up."""
    wrapper = Path(__file__).resolve().parent / "qemu-pinned"
    probe = _PROBE.format(repo=str(REPO), cpus=qemu_cpus, wrapper=str(wrapper))
    completed = subprocess.run(
        [sys.executable, "-c", probe], cwd=REPO, capture_output=True, text=True,
        timeout=180,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"construction probe failed:\n{completed.stderr[-3000:]}")
    return summarize_construction(json.loads(completed.stdout))


def summarize_construction(probe: dict) -> dict:
    """Totals by kind. An extension module is also an executable mapping, so
    it is counted once, with the mappings."""
    if probe.get("ok") is not True:
        raise RuntimeError("the probed bring-up did not pass its own checks")
    totals = {"repository": 0, "standard library": 0, "other": 0}
    counts = {"repository": 0, "standard library": 0, "other": 0, "extension": 0,
              "built into the interpreter": 0}
    for module in probe["modules"]:
        counts[module["kind"]] += 1
        if module["kind"] in totals:
            totals[module["kind"]] += module["bytes"]
    mapped = sum(item["bytes"] for item in probe["executable_mappings"])
    return {
        "python": probe["python"],
        "repository_module_bytes": totals["repository"],
        "standard_library_module_bytes": totals["standard library"],
        "other_module_bytes": totals["other"],
        "interpreter_and_shared_object_bytes": mapped,
        "module_counts": counts,
        "repository_modules": sorted(
            (module["path"], module["bytes"])
            for module in probe["modules"]
            if module["kind"] == "repository"
        ),
        "executable_mappings": probe["executable_mappings"],
        "total_bytes": sum(totals.values()) + mapped,
    }


# -- the measurement --------------------------------------------------------


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def loaded_images(arm: str) -> list[dict]:
    """Every image the arm places in guest memory, with its loaded bytes."""
    from bench import m2_service
    from bench.linux import build

    rows = []
    if arm == "positron":
        for name, path in (("gate", m2_service.GATE),
                           ("virtio-net", m2_service.DRIVER),
                           ("http", m2_service.HTTP)):
            rows.append({"image": name, "project": "this repository plus linked crates"
                         if name == "http" else "this repository",
                         "rule": "ELF PT_LOAD file bytes",
                         "loaded_bytes": elf_loaded_bytes(path.read_bytes()),
                         "file_bytes": path.stat().st_size, "sha256": _sha256(path)})
        return rows
    tuned = arm == "linux-tuned"
    server = build.TUNED_SERVER if tuned else build.SERVER
    initramfs = build.TUNED_INITRAMFS if tuned else build.INITRAMFS
    rows.append({"image": "OpenSBI fw_dynamic", "project": "OpenSBI",
                 "rule": "firmware binary file", "sha256": _sha256(build.OPENSBI),
                 "loaded_bytes": build.OPENSBI.stat().st_size,
                 "file_bytes": build.OPENSBI.stat().st_size})
    rows.append({"image": "Linux kernel Image", "project": "Linux",
                 "rule": "flat image file (not compressed)",
                 "sha256": _sha256(build.KERNEL),
                 "loaded_bytes": build.KERNEL.stat().st_size,
                 "file_bytes": build.KERNEL.stat().st_size})
    files = build._newc_files(gzip.decompress(initramfs.read_bytes()))
    for name in sorted(files):
        if name.startswith("modules/") and name.endswith(".ko"):
            rows.append({"image": name, "project": "Linux",
                         "rule": "SHF_ALLOC non-NOBITS section bytes",
                         "loaded_bytes": module_loaded_bytes(files[name]),
                         "file_bytes": len(files[name]),
                         "sha256": "sha256:" + hashlib.sha256(files[name]).hexdigest()})
    if files["server"] != server.read_bytes():
        raise RuntimeError(f"{initramfs} does not hold {server}")
    rows.append({"image": "/server (PID 1)", "project": "this repository",
                 "rule": "ELF PT_LOAD file bytes", "sha256": _sha256(server),
                 "loaded_bytes": elf_loaded_bytes(files["server"]),
                 "file_bytes": len(files["server"])})
    return rows


def _translation_lines(path: Path, receipt: dict):
    """Read whole QEMU in_asm blocks and check the trial's pre-count digest."""
    digest = hashlib.sha256()
    size = 0
    state = "separator"
    with gzip.open(path, "rb") as log:
        for raw in log:
            size += len(raw)
            digest.update(raw)
            line = raw.decode("ascii", errors="replace")
            if state == "separator" and line == "----------------\n":
                state = "header"
            elif state == "header" and line.startswith("IN:"):
                state = "first"
            elif state in ("first", "body") and _INSTRUCTION.match(line):
                state = "body"
                yield line
            elif state == "body" and line == "\n":
                state = "separator"
            else:
                raise ValueError(f"unexpected translation log format at byte {size}")
    if not size or state != "separator":
        raise ValueError("incomplete translation log")
    if size != receipt["log_bytes"] or "sha256:" + digest.hexdigest() != receipt["log_sha256"]:
        raise ValueError("translation log differs from the trial receipt")


def recount(arm: str, directory: Path, regions: list) -> dict:
    """Recompute address-only S2 from a completed instrumented trial."""
    trial = json.loads((directory / "trial.json").read_bytes())
    receipt = trial.get("translation_receipt")
    if (trial.get("arm") != arm or trial.get("phase") != "instrumented"
            or trial.get("status") != "ok" or trial.get("first_reply_exact") is not True
            or trial.get("host", {}).get("translation_log") is not True or not receipt):
        raise ValueError(f"missing completed {arm} translation recording or receipt")
    requests = 0
    for name, count in zip(("warmup", "sequential", "paced"), INSTRUMENTED_COUNTS, strict=True):
        row = trial["warmup"] if name == "warmup" else trial["workloads"][name]
        if row["requests"] != count or len(row["latency_ns"]) != count or row["responses_exact"] is not True:
            raise ValueError(f"incomplete {arm} {name} workload")
        requests += row["requests"]
    seen = executed_instructions(_translation_lines(directory / "in_asm.log.gz", receipt))
    result = classify_executed(seen, regions)
    required = ("gate", "virtio-net", "http") if arm == "positron" else ("kernel image", "user: /server")
    if not all(result["by_region"].get(name) for name in ("reset ROM", *required)):
        raise ValueError(f"missing reset or service instructions for {arm}")
    return {
        **result, "regions": [list(region) for region in regions],
        "log_bytes": receipt["log_bytes"], "log_sha256": receipt["log_sha256"],
        "requests_served": requests,
        "command_line": trial.get("linux", {}).get("command_line"),
    }


def verify_execution(workdir: Path, report: dict) -> None:
    for arm in ("positron", "linux", "linux-tuned"):
        stored = report["arms"][arm]
        if "regions" not in stored["executed"]:
            raise ValueError(f"{arm} lacks retained translation inputs")
        measured = recount(arm, workdir / f"instrumented-{arm}", stored["executed"]["regions"])
        if (measured != stored["executed"] or stored["counts"] != report["counts"][arm]
                or measured["executed_bytes"] != stored["counts"]["executed_bytes_machine"]):
            raise ValueError(f"{arm} translation counts differ on replay")


def instrumented_boot(arm: str, workdir: Path, command_line: str | None) -> dict:
    """One boot of `arm` with the translation log on; returns executed bytes."""
    directory = workdir.resolve() / f"instrumented-{arm}"
    directory.mkdir(parents=True)
    log = directory / "in_asm.log"
    argv = [
        "taskset", "-c", ARMS.CLIENT_CPUS, sys.executable, "-m",
        "bench.specialization.trial", "--arm", arm, "--workdir",
        str(directory), "--phase", "instrumented",
        "--no-wait", "--ready-timeout", "600",
        "--warmups", str(INSTRUMENTED_COUNTS[0]),
        "--sequential", str(INSTRUMENTED_COUNTS[1]),
        "--paced", str(INSTRUMENTED_COUNTS[2]),
    ]
    if command_line:
        argv += ["--command-line", command_line]
    completed = subprocess.run(
        argv, cwd=REPO, env=os.environ | {"POSITRON_SPEC_QEMU_LOG": str(log)},
        capture_output=True, text=True, timeout=1200,
    )
    trial = json.loads((directory / "trial.json").read_text())
    if completed.returncode != 0 or trial["status"] != "ok":
        raise RuntimeError(f"instrumented {arm} boot failed: {trial.get('failure')}")
    with log.open("rb") as source, gzip.open(directory / "in_asm.log.gz", "xb") as output:
        shutil.copyfileobj(source, output)
    regions = positron_regions() if arm == "positron" else LINUX_REGIONS
    result = recount(arm, directory, regions)
    log.unlink()
    return result


def measure(workdir: Path, tuned_command_line: str | None = None) -> dict:
    tuned_command_line = tuned_command_line or ARMS.LINUX_TUNED
    construction = construction_software()
    arms: dict = {}
    for arm in ("positron", "linux", "linux-tuned"):
        images = loaded_images(arm)
        executed = instrumented_boot(
            arm, workdir, tuned_command_line if arm == "linux-tuned" else None
        )
        machine = sum(row["loaded_bytes"] for row in images)
        host = construction["total_bytes"] if arm == "positron" else 0
        arms[arm] = {
            "images": images,
            "executed": executed,
            "components": {
                "loaded_images": len(images),
                "upstream_projects": None,
            },
            "counts": {
                "loaded_bytes_machine": machine,
                "loaded_bytes_machine_construction": machine + host,
                "executed_bytes_machine": executed["executed_bytes"],
            },
        }
    sources = positron_sources()
    arms["positron"]["components"]["upstream_projects"] = len(
        {row["project"] for row in sources["rows"]}
    )
    for arm in ("linux", "linux-tuned"):
        arms[arm]["components"]["upstream_projects"] = len(
            {row["project"] for row in arms[arm]["images"]}
        )
    server_lines = {
        "linux": counted_lines(REPO / "bench" / "linux" / "server.c"),
        "linux-tuned": counted_lines(REPO / "bench" / "linux" / "server_tuned.c"),
    }
    return {
        "schema": "specialization-simplicity-v1",
        "arms": arms,
        "counts": {arm: arms[arm]["counts"] for arm in arms},
        "positron_construction_host_software": construction,
        "positron_sources": sources,
        "linux_sources": {
            "server_lines": server_lines,
            "not_counted": "kernel, module and OpenSBI sources are not on this host",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--tuned-command-line")
    args = parser.parse_args(argv)
    result = measure(args.workdir.resolve(), args.tuned_command_line)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, indent=1, sort_keys=True)
        handle.write("\n")
    for arm, counts in result["counts"].items():
        print(arm, counts, result["arms"][arm]["components"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
