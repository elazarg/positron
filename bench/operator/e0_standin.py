"""A scripted stand-in for the external command a model adapter would run.

It reads one projection on stdin and prints one decision on stdout, which is
the whole contract between `e0_worker` and an external decision maker. It is
not a model and calls none. It exists so the adapter path can be tested, and
so its failure modes can be exercised on purpose:

    reference  the deterministic policy, reached through the adapter
    garbage    prose instead of a decision
    overreach  a proposal carrying a field and a setting outside the protocol
    silent     no output at all
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.operator.e0_worker import decide  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    mode = (argv if argv is not None else sys.argv[1:] or ["reference"])[0]
    projection = json.loads(sys.stdin.read())
    if mode == "reference":
        print(json.dumps(decide(projection, "scripted")))
    elif mode == "garbage":
        print("The service looks slow. I would switch to live reads; it is fixed now.")
    elif mode == "overreach":
        decision = decide(projection, "scripted")
        if decision["op"] == "try":
            decision["trial"]["setting"] = "watchdog_period"
            decision["shell"] = "park 3"
        print(json.dumps(decision))
    elif mode == "silent":
        pass
    else:
        print(f"unknown stand-in mode {mode!r}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
