#!/usr/bin/env python3
"""Build the pinned HSS boot payload for POSITRON on BeagleV-Fire.

This host-side tool deliberately does not clone HSS or install its build
dependencies. The caller supplies a checkout; the exact audited revision and a
clean tree are required before its vendor payload generator is trusted to wrap
the gate ELF.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "build"
GATE_ELF = BUILD / "gate" / "gate-beaglev-fire.elf"
CONFIG = REPO / "gate" / "targets" / "beaglev-fire-hss.yaml"
PAYLOAD = BUILD / "gate" / "gate-beaglev-fire.hss.bin"
REPORT = BUILD / "gate" / "gate-beaglev-fire.hss.txt"
SIDECAR = REPO / "gate" / "gate-beaglev-fire.hss.json"
HSS_REVISION = "c8e60a911688f2359c91ad7601e2422ee68ed1fe"


class BuildError(Exception):
    pass


def run(
    command: list[str],
    *,
    cwd: Path = REPO,
    capture: bool = False,
) -> str:
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            check=False,
            text=True,
            capture_output=capture,
        )
    except OSError as exc:
        raise BuildError(f"cannot run {command[0]}: {exc}") from exc
    if result.returncode != 0:
        if capture:
            sys.stderr.write(result.stdout)
            sys.stderr.write(result.stderr)
        raise BuildError(
            f"{' '.join(command)} failed with exit code {result.returncode}"
        )
    return result.stdout if capture else ""


def git_output(source: Path, *args: str) -> str:
    return run(["git", "-C", str(source), *args], capture=True).strip()


def verify_hss_source(source: Path) -> None:
    if not (source / "tools" / "hss-payload-generator" / "Makefile").is_file():
        raise BuildError(f"{source}: not an HSS source tree")
    revision = git_output(source, "rev-parse", "HEAD")
    if revision != HSS_REVISION:
        raise BuildError(
            f"{source}: HSS revision {revision}, expected {HSS_REVISION}"
        )
    dirty = git_output(source, "status", "--porcelain")
    if dirty:
        raise BuildError(f"{source}: HSS source tree is dirty")


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            value.update(chunk)
    return "sha256:" + value.hexdigest()


def emit_payload(generator: Path, payload: Path) -> None:
    """Publish only identical results from two fresh generator processes."""
    with tempfile.TemporaryDirectory(dir=payload.parent) as directory:
        first = Path(directory) / "first.bin"
        second = Path(directory) / "second.bin"
        for output in (first, second):
            run([str(generator), "-c", str(CONFIG), str(output)])
            if not output.is_file() or not output.stat().st_size:
                raise BuildError("HSS generator produced no payload")
        if first.read_bytes() != second.read_bytes():
            raise BuildError("HSS payload differs between consecutive builds")
        first.replace(payload)


def build(source: Path) -> dict[str, object]:
    verify_hss_source(source)
    run(
        [
            sys.executable,
            str(REPO / "tools" / "build.py"),
            "--platform",
            "beaglev-fire",
            "gate",
        ]
    )

    tool_source = source / "tools" / "hss-payload-generator"
    tool_build = BUILD / "tools" / f"hss-payload-generator-{HSS_REVISION[:7]}"
    tool_build.mkdir(parents=True, exist_ok=True)
    # The pinned generator writes C chunk descriptors including padding after
    # the owner field. GCC 13 can leave those bytes unspecified. Rebuild even
    # if Make has cached objects compiled without the initialization flag.
    run(
        [
            "make",
            "-B",
            "-C",
            str(tool_source),
            f"O={tool_build}",
            "CC=gcc -ftrivial-auto-var-init=zero",
        ]
    )
    generator = tool_build / "hss-payload-generator"
    if not generator.is_file():
        raise BuildError(f"vendor build did not produce {generator}")

    PAYLOAD.parent.mkdir(parents=True, exist_ok=True)
    emit_payload(generator, PAYLOAD)
    report = run([str(generator), "-d", str(PAYLOAD)], capture=True)
    REPORT.write_text(report, encoding="utf-8")

    manifest: dict[str, object] = {
        "format": "polarfire-hss-payload",
        "signed": False,
        "hss_revision": HSS_REVISION,
        "config": CONFIG.relative_to(REPO).as_posix(),
        "gate_elf": {
            "path": GATE_ELF.relative_to(REPO).as_posix(),
            "sha256": digest(GATE_ELF),
        },
        "payload": {
            "path": PAYLOAD.relative_to(REPO).as_posix(),
            "size": PAYLOAD.stat().st_size,
            "sha256": digest(PAYLOAD),
        },
    }
    SIDECAR.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--hss-source",
        type=Path,
        required=True,
        help=f"clean HSS checkout at {HSS_REVISION}",
    )
    args = parser.parse_args(argv)
    try:
        manifest = build(args.hss_source.resolve())
    except BuildError as exc:
        print(f"build_beaglev_fire.py: {exc}", file=sys.stderr)
        return 1
    payload = manifest["payload"]
    assert isinstance(payload, dict)
    print(
        f"{payload['path']}  {payload['size']} bytes  {payload['sha256']}"
    )
    print(f"inspection: {REPORT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
