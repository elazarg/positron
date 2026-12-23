"""Queue the rehearsed portable files for one paired development stick on Linux."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

from bench.dev_cycle import attached
from bench.input_lab import volume
from tools import build_x86
from tools.touch_media import check

HOME = Path.home() / ".local/share/positron/portable-refresh"
PACKAGE = HOME / "update.pyz"


def reviewed(report, entry):
    check(
        report["source"] == "candidate" and report["entry"] == entry,
        "Rehearse this exact development entry first",
    )
    for accelerator in ("kvm", "tcg"):
        rows = report["runs"][accelerator]
        check(
            [r["case"] for r in rows]
            == ["dashboard", "thinkpad", "portable", "ordinary", "no-files"]
            and all(r.get("unchanged", r.get("disks_unchanged")) for r in rows)
            and rows[0]["generation"] == 13
            and rows[0]["retries"] == 0
            and all(r["local_edit"] and not r["radio_commands"] for r in rows[1:3])
            and all(r["note_retained"] for r in rows[3:]),
            "Incomplete rehearsal",
        )


def stage(backup, checks, device):
    # Freeze just the runtime imports before importing the release builder.
    sources = [
        Path(module.__file__)
        for name, module in sys.modules.copy().items()
        if name.split(".")[0] in {"tools", "harness", "bench"}
        and getattr(module, "__file__", None)
    ]
    from . import medium

    record, wanted, _, manifest = medium.prepared(backup)
    reviewed(json.loads(checks.read_text()), manifest)
    target = volume.summary(wanted)
    check(
        set(record["study"]) == volume.DEVELOPMENT and "pending" not in record,
        "Expected a complete development installation",
    )
    if PACKAGE.exists():
        with ZipFile(PACKAGE) as current:
            prior = json.loads(current.read("plan.json"))
        check(
            prior["backup"] == str(backup)
            and prior["volume"] == record["volume"]
            and (device is None or str(device) == prior["device"]),
            "Cannot change the enrolled volume",
        )
        device = Path(prior["device"])
    else:
        check(
            device is not None
            and device.parent == Path("/dev/disk/by-id")
            and device.match("usb-*-part1")
            and device.is_symlink(),
            "First use requires the mounted USB partition's /dev/disk/by-id link",
        )
        mount = subprocess.check_output(
            ["findmnt", "-no", "TARGET", "--source", device.resolve(strict=True)],
            text=True,
        ).strip()
        attached.identify(
            Path(mount), {"volume": record["volume"], "device": str(device)}
        )
    plan = {
        "device": str(device),
        "backup": str(backup),
        "volume": record["volume"],
        "previous": record["study"],
        "target": target,
    }
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    check(not HOME.stat().st_mode & 0o077, "Expected private staging directory")
    with tempfile.TemporaryDirectory(dir=HOME) as temp:
        path = Path(temp) / PACKAGE.name
        with ZipFile(path, "x") as archive:
            for source in sources:
                archive.write(source, source.relative_to(build_x86.ROOT))
            archive.writestr(
                "__main__.py", "from bench.dev_cycle.attached import main\nmain()\n"
            )
            archive.writestr("plan.json", json.dumps(plan))
            for name in attached.CHANGES:
                archive.writestr(name, wanted[name])
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                "import sys; sys.path.insert(0, sys.argv[1]); from bench.dev_cycle import attached",
                path,
            ],
            check=True,
        )
        os.replace(path, PACKAGE)
        volume.sync(HOME)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--checks", type=Path, required=True)
    parser.add_argument("--device", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    stage(args.backup.resolve(strict=True), args.checks, args.device)
    print("Staged", PACKAGE)


if __name__ == "__main__":
    main()
