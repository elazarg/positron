"""Predict both sides of each interruption from message sizes and ownership."""

import argparse
import json
from pathlib import Path

from bench.input_lab.wire import check
from bench.portable_keep.service import HEADER, MAX_TEXT

from .protocol import BLOCK, PAGE

POLICIES = ("prepare", "handoff", "resume", "recheck")


def schedule(size):
    # H, Q, W, R. Only W carries the note outbound, only R brings it back.
    for turn in range(1, 5):
        yield [0, "poll", 0]
        request = HEADER.size + (size if turn == 3 else 0)
        response = HEADER.size + (size if turn == 4 else 0)
        for offset in range(0, request, PAGE):
            yield [turn, "pull", offset]
        for offset in range(0, response, BLOCK):
            yield [turn, "reply", offset]


def replay(report, policy="recheck"):
    check(policy in POLICIES, "Unknown write policy")
    size = report["size"] if policy != "prepare" else 3
    check(1 <= size <= MAX_TEXT, "Invalid note size")
    frame = size + HEADER.size
    wire = list(schedule(size))
    check(report["exchanges"] == wire, "Unexpected message schedule")
    check(len(report["cuts"]) == 2 * len(wire), "Missing or extra cuts")
    announced = wire.index([2, "reply", 0]) + 1
    first = wire.index([3, "pull", 0]) + 1

    def verify(row, handoff, sent, published, reread, retried=False):
        expected = {
            "handed_to_link": int(handoff) + retried,
            "puts": int(published),
            "reads": int(published) + int(reread),
            "final": "verified" if published else "uncertain",
        }
        if policy in ("resume", "recheck"):
            expected["write_frame_bytes"] = sent + (frame if retried else 0)
        if policy == "recheck":
            expected["confirmed_no_attempt"] = int(retried)
        check(
            all(row[key] == value for key, value in expected.items()),
            f"Unexpected outcome at {row['cut']}",
        )

    check(report["baseline"]["cut"] is None, "Interrupted control")
    verify(report["baseline"], True, frame, True, False)
    verified = 0
    for i, row in enumerate(report["cuts"]):
        index, after = i // 2 + 1, i % 2 == 1
        side = "after" if after else "before"
        check(tuple(row["cut"]) == (index, side), "Missing or reordered cut")
        turn, kind, offset = wire[index - 1]
        delivered = index if after else index - 1
        early = policy == "prepare" and announced <= delivered < first
        writing = turn == 3 and kind == "pull"
        lost = writing and after
        stranded = (
            writing and not after and offset > 0 and policy in ("prepare", "handoff")
        )
        retried = policy == "recheck" and lost
        published = retried or not (early or lost or stranded)
        # A read happens before the first answer block. A new read is
        # necessary until the editor has accepted the entire answer.
        reread = turn == 4 and kind == "reply" and not (after and index == len(wire))
        sent = min(frame, offset + PAGE) if lost else frame
        verify(row, not early, sent, published, reread, retried)
        verified += published
    return {"verified": verified, "uncertain": len(report["cuts"]) - verified}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--policy", choices=POLICIES, default="recheck")
    args = parser.parse_args()
    print(json.dumps(replay(json.loads(args.report.read_text()), args.policy)))
