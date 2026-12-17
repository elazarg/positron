"""Retire the Predator radio's page and reuse it once the unit refuses the radio."""

import asyncio
import json
import struct
from pathlib import Path

from bench import wifi_board as board
from bench import wifi_wake as wake
from bench.x86_ble import check

HEADER_SHA = "1a5aa20d975aa9ef12c5ab909e69e1b6575e100425637e77a92ca3989cfe1783"
STEPS = [
    "stage",
    "step",
    "timeout",
    "busy",
    "stopped",
    "stale",
    "revoked",
    "fault",
    "claimed",
    "late",
    "enabled",
]
REPORT = struct.Struct("<11I")
READ_REFUSED = 0xA3 | 6 << 16
ADOPTED = dict.fromkeys(STEPS, 0) | {"stage": 1, "enabled": 1}
# A deadline of zero found the read still running. Nothing else happened.
RESERVED = ADOPTED | {"stage": 2, "timeout": 1, "busy": 1}
# Hardware decides these. The host records them without requiring a value.
OBSERVED = ("busy", "stale")
REUSED = ADOPTED | {
    "stage": 3,
    "stopped": 1,
    "revoked": 2,
    "fault": READ_REFUSED,
    "claimed": 1,
}
KEPT = REUSED | {"stage": 4, "late": 2}


def decode(raw):
    return dict(zip(STEPS, REPORT.unpack(raw), strict=True))


def matches(seen, expected, free=()):
    return all(seen[k] == v for k, v in expected.items() if k not in free)


async def retire(op):
    async def step(n, expected, free=()):
        seen = decode((await op.request(offset=n)).data)
        check(matches(seen, expected, free), f"Unexpected retirement step {n}: {seen}")
        return seen

    await step(24, ADOPTED)
    reserved = await step(25, RESERVED)
    reused = await step(26, REUSED, OBSERVED)
    check(reused["stale"] in (1, 2), f"Control read gave no answer {reused}")
    kept = await step(27, KEPT, OBSERVED)
    check(kept == reused | {"stage": 4, "late": 2}, f"Report changed {kept}")
    return {"reserved": reserved, "reused": reused, "kept": kept}


async def observe(tmp, op, key, platform):
    source = Path(__file__)
    physical = platform == "physical"
    prior = await board.ready(op)
    before = await board.state(op)
    if not physical:
        await wake.prepare(tmp, op, key, prior)
    raw, meta = board.template(
        tmp,
        source.with_suffix(".c"),
        26,
        HEADER_SHA,
        prior=prior,
        includes=(source.with_name("wifi_live.h"), source.with_name("wifi_radio.h")),
    )

    async def refuse(op):
        # A guest has no radio. The program must do nothing at all.
        for n in (24, 25, 26, 27):
            seen = decode((await op.request(offset=n)).data)
            check(not any(seen.values()), f"Acted without a radio {seen}")

    steps, times = await board.trial(
        op, board.signed(key, raw), prior, collect=retire if physical else refuse
    )
    check(await board.touch.revision(op) == prior, "Unexpected live state")
    if not physical:
        check(wake.status(op) >> 30 == 3, "Guest unit changed")
    return {
        "platform": platform,
        "build": meta,
        "steps": steps,
        **times,
        "restored": True,
        "view_selection_and_mouse_preserved": before == await board.state(op),
        "retries": op.retries,
    }


async def run(args):
    args.off = False
    return await wake.run(args, observe)


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run(board.parser(__doc__).parse_args())), indent=2))
