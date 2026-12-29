"""Learn to read back a revision in disposable folders on two Linux filesystems."""

import argparse
import json
import tempfile
from hashlib import sha256
from pathlib import Path

from bench.portable_keep import build
from bench.reflex_lab import guest

from . import linux, study, workshop, workspace


def run(out, disk, ram, accelerators, *, live=False):
    out.mkdir(parents=True, exist_ok=False)
    roots = {"disk": disk, "ram": ram}
    info = {key: study.describe(root) for key, root in roots.items()}
    image, desktop = build.build()
    with (
        tempfile.TemporaryDirectory() as tmp,
        workshop.workshop(Path(tmp)) as (fresh, rv64),
    ):
        cases = study.live_models(fresh) if live else study.modeled(fresh)
        binary = linux.alignment(Path(tmp))
        files = {}
        for name, root in roots.items():
            rows = study.files(fresh, root, binary, live=live)
            files[name] = rows
            checked = sum(r["attempts"][0]["forwarded"] for r in rows)
            print(f"{name}   {checked}/{len(rows)} fresh reads forwarded", flush=True)
        runs = []
        scenarios = workspace.CASES + (workspace.REPLACEMENTS if live else ())
        for accel in accelerators:
            for case in scenarios:
                root = ram if case == "ram" else disk
                row = workspace.run(
                    image,
                    fresh,
                    accel,
                    case,
                    root,
                    out,
                    binary=binary if live else None,
                )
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
    if live:
        result["revision_only"] = True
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
    parser.add_argument(
        "--revision-only",
        action="store_true",
        help="Use the interactive storage check, without a calibration file",
    )
    args = parser.parse_args()
    accelerators = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    run(args.out, args.disk, args.ram, accelerators, live=args.revision_only)


if __name__ == "__main__":
    main()
