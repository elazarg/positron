"""Read back the remapper fault and the retained command state.

Without options nothing on the Predator changes. --acknowledge clears
one pending fault, and only a refused write by the stopped radio to a
page it was given read-only. Translation stays on. Turn it off with
the off switch afterwards.
"""

import asyncio
import json
import struct
from pathlib import Path

from bench import wifi_board as board
from bench import wifi_wake as wake
from bench.x86_ble import check

HEADER_SHA = "0b516fd71969571f3b857ee5535362e168e9d4608d53bb86a8556501773eec1b"
REPORT = struct.Struct("<6I5Q11I4x")
FIELDS = [
    "board",
    "status",
    "faults",
    "root",
    "state",
    "mappings",
    "page",
    "record",
    "cmd",
    "tfd",
    "kw",
    "closed",
    "id",
]
MORE = ["writable", "cleared", "changed", "first"]
# The four words the command trial writes. The rest of the page is zero.
REQUEST = struct.pack("<4I", 0x0188, 8, 1 << 16, 4 << 16)


def decode(data):
    words = REPORT.unpack(data)
    result = dict(zip(FIELDS, words[:13], strict=True))
    for name in ("status", "page", "record", "cmd", "tfd", "kw"):
        result[name] = f"{result[name]:x}"
    result["response"] = [f"{word:08x}" for word in words[13:18]]
    result |= dict(zip(MORE, words[18:], strict=True))
    result["writable"] = f"{result['writable']:014b}"
    return result


def fault(seen):
    """The unit's one fault record, as the Intel specification lays it out."""
    record = int(seen["record"], 16)
    return {
        "pending": bool(record >> 63),
        "access": "read" if record >> 62 & 1 else "write",
        "reason": record >> 32 & 255,
        "requester": f"{record & 0xFFFF:04x}",
        "at_command_page": seen["root"] == 1 and seen["page"] == seen["cmd"],
    }


def refused_write(seen):
    """What the program itself requires before it clears anything."""
    return (
        seen["root"] == 1
        and seen["state"] == 4
        and seen["mappings"] == 14
        and seen["faults"] == 2
        and fault(seen) | {"at_command_page": True}
        == {
            "pending": True,
            "access": "write",
            "reason": 5,
            "requester": "00a3",
            "at_command_page": True,
        }
    )


async def collect(op, physical, acknowledge):
    seen = decode((await op.request(offset=24)).data)
    check(seen["board"] == (1 if physical else 2), "Wrong board")
    result = {"inspection": seen}
    if seen["faults"] & 2:
        result["fault"] = fault(seen)
    if physical:
        page = (await op.request(offset=26)).data
        # Where the page differs from the request, if anywhere.
        result["command_page"] = {
            "request_intact": page[:16] == REQUEST,
            "hex": page[:64].hex(),
        }
    if acknowledge:
        if physical:
            check(refused_write(seen), f"No fault this program may clear {seen}")
        after = decode((await op.request(offset=25)).data)
        if not physical:
            check(after == seen, "Acted without a radio")
            return result
        check(
            after["cleared"] == 1
            and after["faults"] == 0
            and {k: after[k] for k in after if k not in ("cleared", "faults")}
            == {k: seen[k] for k in seen if k not in ("cleared", "faults")},
            f"Fault not cleared {after}",
        )
        result["acknowledged"] = {"cleared": 1, "faults": 0}
    return result


async def observe(tmp, op, key, platform, acknowledge=False):
    prior = await board.ready(op)
    check(prior["generation"] == 13, "Need generation 13")
    source = Path(__file__)
    raw, meta = board.template(
        tmp,
        source.with_suffix(".c"),
        32,
        HEADER_SHA,
        prior=prior,
        includes=(source.with_name("wifi_live.h"), source.with_name("wifi_queues.h")),
    )
    physical = platform == "physical"
    seen, times = await board.trial(
        op,
        board.signed(key, raw),
        prior,
        collect=lambda op: collect(op, physical, acknowledge),
    )
    check(await board.touch.revision(op) == prior, "Unexpected live state")
    return {
        "platform": platform,
        "build": meta,
        **seen,
        "retries": op.retries,
        **times,
    }


async def run(args):
    return await wake.run(args, lambda *a: observe(*a, acknowledge=args.acknowledge))


if __name__ == "__main__":
    p = board.parser(__doc__)
    p.add_argument(
        "--acknowledge", action="store_true", help="clear the radio's refused write"
    )
    print(json.dumps(asyncio.run(run(p.parse_args())), indent=2))
