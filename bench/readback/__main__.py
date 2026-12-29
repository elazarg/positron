"""Learn to read back a revision in disposable folders on two Linux filesystems."""

import argparse
import json
import tempfile
from hashlib import sha256
from pathlib import Path

from bench.portable_keep import build
from bench.reflex_lab import guest

from . import study, workshop, workspace


def run(out, disk, ram, accelerators):
    out.mkdir(parents=True, exist_ok=False)
    roots = {"disk": disk, "ram": ram}
    info = {key: study.describe(root) for key, root in roots.items()}
    image, desktop = build.build()
    with (
        tempfile.TemporaryDirectory() as tmp,
        workshop.workshop(Path(tmp)) as (fresh, rv64),
    ):
        cases = study.modeled(fresh)
        binary = study.alignment(Path(tmp))
        files = {}
        for name, root in roots.items():
            rows = study.files(fresh, root, binary)
            files[name] = rows
            checked = sum(r["attempts"][0]["forwarded"] for r in rows)
            print(f"{name}   {checked}/{len(rows)} fresh reads forwarded", flush=True)
        runs = []
        for accel in accelerators:
            for case in workspace.CASES:
                root = ram if case == "ram" else disk
                row = workspace.run(image, fresh, accel, case, root, out)
                print(accel, case, row["observed"][-1][1], flush=True)
                runs.append(row)
    result = {
        "desktop": desktop,
        "resident": rv64,
        "stores": info,
        "modeled": cases,
        "files": files,
        "runs": runs,
        "screens": {
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in sorted(out.glob("*.png"))
        },
    }
    (out / "trial.json").write_text(json.dumps(result, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="New directory for measurements")
    parser.add_argument(
        "--disk",
        type=Path,
        default=guest.ROOT / "build",
        help="Parent for temporary folders on a block-backed filesystem",
    )
    parser.add_argument(
        "--ram",
        type=Path,
        default=Path("/dev/shm"),
        help="Parent for temporary folders on tmpfs",
    )
    parser.add_argument("--accel", choices=("tcg", "kvm", "both"), default="both")
    args = parser.parse_args()
    accelerators = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    run(args.out, args.disk, args.ram, accelerators)


if __name__ == "__main__":
    main()
