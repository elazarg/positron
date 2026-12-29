"""Check the ACPI power reader in disposable x86 guests. Only synthetic tables."""

import argparse
import json
import os
import re
import select
import subprocess
import tempfile
import time
from hashlib import sha256
from pathlib import Path

from bench.power.study import CASES, ROOT, check_reference, compile_table
from harness.worlds.portable import command, firmware
from tools import portable, x86_media


def application():
    units = (
        "gate/x86/boot.h",
        "gate/x86/portable/efi.h",
        "bench/power/power.h",
        "bench/power/aml.c",
        "bench/power/power.c",
        "bench/power/guest.c",
    )
    return portable._compile({name: (ROOT / name).read_bytes() for name in units})


def receive(vm, seconds):
    deadline = time.monotonic() + seconds
    data = b""
    while len(data) < 16384:
        wait = deadline - time.monotonic()
        if wait <= 0 or not select.select([vm.stdout], [], [], wait)[0]:
            break
        part = os.read(vm.stdout.fileno(), 4096)
        if not part:
            break
        data += part
        match = re.search(rb"@([^@#]*)#", data)
        if match:
            return match[1].decode("ascii")
    raise ValueError(f"Missing console reply after {seconds}s. Tail {data[-180:]!r}")


def exercise(work, accel, tables, *, supported):
    firmware(work)
    args = command(accel, console=True)
    for table in tables:
        args += ["-acpitable", f"file={table.name}"]
    extended = bool(tables and tables[0].stem == "extended")
    with subprocess.Popen(
        args, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as vm:
        try:
            prompt = receive(vm, 35)
            expected = "_BIX 32+20" if extended else "_BIF 32+20"
            if prompt != (expected if supported else "unsupported"):
                raise ValueError(f"Unexpected binding in {accel}: {prompt!r}")
            answers = {}
            for index, case in enumerate(CASES if supported else (), start=1):
                vm.stdin.write(case.wire(extended, index * 10_000))
                vm.stdin.flush()
                answer = receive(vm, 4)
                if answer != case.expected:
                    raise ValueError(
                        f"{accel} {prompt} {case.name}: {answer!r} != {case.expected!r}"
                    )
                answers[case.name] = answer
            return prompt, answers
        finally:
            vm.terminate()
            vm.wait(timeout=6)


def run(work, modes):
    efi = application()
    (work / "usb.img").write_bytes(x86_media.build(efi))
    regular, extended, indirect, oracle = [
        compile_table(work, name)
        for name in ("regular", "extended", "indirect", "oracle")
    ]
    observed = check_reference(work, regular, oracle)
    if check_reference(work, extended, oracle) != observed:
        raise ValueError("ACPICA gave different readings on the two layouts")
    boots = {}
    replies = {}
    for accel in modes:
        for label, tables, supported in (
            ("basic", [regular], True),
            ("moved fields", [extended], True),
            ("missing", [], False),
            ("expression", [indirect], False),
            ("ambiguous", [regular, extended], False),
        ):
            prompt, answers = exercise(work, accel, tables, supported=supported)
            if supported:
                if replies and answers != replies:
                    raise ValueError("Guest answers disagree")
                replies = answers
            boots[f"{accel} {label}"] = {"prompt": prompt, "samples": len(answers)}
    return {
        "source": "Synthetic SSDTs and supplied controller snapshots only",
        "efi_bytes": len(efi),
        "efi_sha256": sha256(efi).hexdigest(),
        "table_sha256": {
            t.stem: sha256(t.read_bytes()).hexdigest()
            for t in (regular, extended, indirect, oracle)
        },
        "acpica_both_layouts": observed,
        "boots": boots,
        "console": replies,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    args = parser.parse_args()
    modes = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(run(Path(directory), modes), indent=2))


if __name__ == "__main__":
    main()
