"""Does the current desktop distinguish a retried report from a fresh sample?"""

import argparse
import asyncio
import json
import struct
import tempfile
from pathlib import Path
from unittest.mock import patch

from bench.operator import body_context as context
from bench.operator import desktop_guest as desktop
from bench.operator.body_check import exact, require
from harness import x86_ble as ble
from harness.cockpit import render
from tools import touch_observer

ROOT = Path(__file__).parents[1] / "results/ganglion"
ARCHIVE = ROOT / "report-age-v1/guests.json"
CARDS = (2, 2, 4)


def training(accel):
    return json.loads((ROOT / "body-v1" / f"{accel}-context.json").read_text())


async def lose_reply(op, press, frame, target):
    """Only the fixture sees the withheld raw reply. Keep no packet or tag."""
    transfer = op.transport.transfer
    attempts = []
    between = {}

    async def drop_first(packet):
        raw = await transfer(packet)
        attempts.append((packet, raw))
        if len(attempts) == 1:
            press("p")
            between.update(context.controls(frame(), target=target))
            raise ConnectionError("Delayed observation")
        return raw

    request = op.request
    passive = []
    replies = []

    async def record(*, offset):
        require(offset == 20, "Unexpected dashboard operation")
        if replies:
            state = await request(offset=offset)
        else:
            with patch.object(op.transport, "transfer", drop_first):
                state = await request(offset=offset)
            for page in ble.PAD_STATUS:
                status = await request(offset=page)
                require(
                    (state.next, state.receipt) == (status.next, status.receipt),
                    "Receipt changed",
                )
                passive.append([page, status.next])
        replies.append(state)
        return state

    with patch.object(op, "request", record):
        focus = await render.focus(op)
    require(len(attempts) == 2 and attempts[0] == attempts[1], "Different retry")
    cached, fresh = replies
    require(cached.retried_report and not fresh.retried_report, "Uncertain delivery")
    visible = context.controls(frame(), target=target)

    def fields(state):
        pin, held = struct.unpack_from("<II", state.data)
        return {"pin": pin, "held": held, "sequence": state.next}

    return {
        "withheld": fields(ble.decode(op.key, *attempts[0])),
        "during_loss": between,
        "retry": fields(cached),
        "passive": passive,
        "fresh": context.selection(visible, focus, fresh.next),
    }


async def exercise(image, files, receiver, accel, profile):
    prior = training(accel)
    model = context.reference(prior, accel)
    rows = []
    async with desktop.guest(image, files, receiver, accel, profile) as (
        op,
        frame,
        press,
        meta,
    ):
        target = meta["title"]
        for pin in CARDS:
            # Reselecting a card clears its hold. Leave the second event
            # on the card exactly as the first local event left it.
            if not rows or rows[-1]["fresh"]["pin"] != pin:
                press(str(pin))
            before = await context.sample(op, frame, target=target)
            forecast = model.predict(before)["with_label"]
            readings = await lose_reply(op, press, frame, target)
            rows.append(
                {
                    "before": before,
                    "forecast": forecast,
                    **readings,
                }
            )
        return {
            **meta,
            "training_sha256": context.digest(prior),
            "lost_replies": op.retries,
            "cases": rows,
        }


async def run(tmp):
    image, files, description = desktop.assemble(tmp)
    guests = []
    for accel in desktop.ACCELS:
        for profile in desktop.PROFILES:
            result = await exercise(
                image, files, description["receiver"], accel, profile
            )
            guests.append(result)
            print(accel, profile.name, "completed", flush=True)
    return {"plan": "84f4214", **description, "guests": guests}


def score(report):
    require(report["plan"] == "84f4214", "Unexpected plan")
    desktop.check_build(report)
    results = {"guests": 0, "retrieved": 0, "outdated": 0, "predicted": 0}
    matrix = [
        (accel, profile) for accel in desktop.ACCELS for profile in desktop.PROFILES
    ]
    for guest, (accel, profile) in zip(report["guests"], matrix, strict=True):
        prior = training(accel)
        require(
            guest["accel"] == accel
            and guest["title"] == profile.name.upper()
            and guest["height"] == profile.height
            and guest["protocol"] == "PAD2"
            and guest["generation"] == 13
            and guest["runtime"] == touch_observer.DESKTOP_SHA
            and guest["training_sha256"] == context.digest(prior)
            and guest["lost_replies"] == len(CARDS),
            "Guest, training or lost reply count changed",
        )
        model = context.reference(prior, accel)
        results["guests"] += 1
        for index, (case, pin) in enumerate(zip(guest["cases"], CARDS, strict=True)):
            before = case["before"]
            seq = 3 + 3 * index
            initial = int(index == 1)
            require(
                exact(
                    before,
                    {
                        "view": "map",
                        "pin": pin,
                        "held": initial,
                        "sequence": seq,
                        "label": ("P HOLD", "P LIVE", "")[index],
                    },
                ),
                "Changed starting control",
            )
            old = {"pin": pin, "held": initial, "sequence": seq + 1}
            require(
                exact(case["withheld"], old)
                and exact(case["retry"], old)
                and exact(
                    case["passive"], [[page, seq + 1] for page in ble.PAD_STATUS]
                ),
                "Missing reply, extra dispatch or changed status",
            )
            results["retrieved"] += 1
            label = ("P LIVE", "P HOLD", "")[index]
            visible = {"view": "map", "pin": pin, "label": label}
            forecast = model.predict(before)["with_label"]
            fresh = case["fresh"]
            require(
                exact(case["during_loss"], visible)
                and exact(
                    fresh,
                    {**visible, "held": int(label == "P LIVE"), "sequence": seq + 2},
                )
                and exact(case["forecast"], forecast),
                "Inconsistent prediction, pixels or fresh sample",
            )
            results["predicted"] += int(forecast == fresh["held"])
            results["outdated"] += int(case["retry"]["held"] != fresh["held"])
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", type=Path)
    mode.add_argument("--record", type=Path)
    args = parser.parse_args()
    if args.replay:
        report = json.loads(args.replay.read_text())
    else:
        with tempfile.TemporaryDirectory() as work:
            report = asyncio.run(run(Path(work)))
    print(json.dumps(score(report), indent=2))
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        with args.record.open("x") as out:
            print(json.dumps(report, indent=2), file=out)
    elif not args.replay:
        require(exact(report, json.loads(ARCHIVE.read_text())), "Different result")


if __name__ == "__main__":
    main()
