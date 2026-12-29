"""Show a contrast, measure the optional local Qwen or replay the measurements."""

import argparse
import json
from pathlib import Path

from .measure import measure
from .prompt import NAMES, Question, cases
from .score import replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    run = parser.add_mutually_exclusive_group()
    run.add_argument("--measure", type=Path, metavar="NEW_DIRECTORY")
    run.add_argument("--replay", type=Path, metavar="DIRECTORY")
    run.add_argument("--show", metavar="TASK/CONTRAST")
    parser.add_argument("--names", choices=NAMES, default="role")
    args = parser.parse_args()
    if args.measure:
        measure(args.measure)
    if args.measure or args.replay:
        print(json.dumps(replay(args.measure or args.replay), indent=2))
        return
    for pair in cases():
        name = pair.task.name + "/" + pair.name
        if not args.show:
            print(name, "·", pair.changed(), "·", " / ".join(pair.task.actions))
        elif name == args.show:
            for case in (pair.positive, pair.negative):
                q = Question(pair, case, False, False, args.names)
                print("".join(q.prompt()), end="")
                print("Reference choice", "A" if case.proceed else "B")
            return
    if args.show:
        parser.error("Run without --show to list available contrasts")


if __name__ == "__main__":
    main()
