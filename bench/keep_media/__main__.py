"""Run the offline USB checkpoint test in fresh disposable virtual machines."""

import argparse
import json
from pathlib import Path

from bench.keep_media.trial import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="new directory for evidence")
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    result = run(args.accel, args.folder)
    (args.folder / "trial.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
