"""Does the current desktop distinguish a retried report from a fresh sample?"""

import argparse
import asyncio
import json
import struct
import tempfile
from pathlib import Path
from unittest.mock import patch

from bench import touch_startup as boot
from bench.boot_cycle import rehearse
from bench.cockpit_witness import WHITE, reader
from bench.operator import body_context as context
from bench.operator.body_check import exact, require
from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import render
from tools import live_x86, touch_desktop, touch_observer, x86_ble_kit, x86_media
from tools.boot_cycle import build

VERSION = touch_desktop.REPORT_PREVIEW
ROOT = Path(__file__).parents[1] / "results/ganglion"
ARCHIVE = ROOT / "report-age-v1/guests.json"
PROFILES = (boot.PREDATOR, boot.THINKPAD)
ACCELS = ("kvm", "tcg")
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
    target = profile.name.upper()
    rows = []
    with boot.guest(accel, image, files, profile=profile) as (radio, raw, press):

        def frame():
            return profile.viewport(raw())

        radio.wait(lambda: radio.advertising, 60)
        await asyncio.sleep(1)
        shot = frame()
        rehearse.check_label(shot, VERSION)
        title = reader(shot)(29, 68, len(target), WHITE, 2)
        require(title == target, "Wrong laptop profile")
        op = await boot.connect(radio, receiver)
        protocol = (await op.request()).data.decode("ascii")
        version = await touch.revision(op)
        require(
            protocol == "PAD2"
            and version["generation"] == 13
            and version["digest"] == touch_observer.DESKTOP_SHA
            and not version["trial"]
            and not version["staged"],
            "Unexpected receiver or runtime",
        )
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
        require(await touch.revision(op) == version, "Runtime changed")
        return {
            "accel": accel,
            "title": title,
            "height": profile.height,
            "protocol": protocol,
            "generation": version["generation"],
            "runtime": version["digest"],
            "training_sha256": context.digest(prior),
            "lost_replies": op.retries,
            "cases": rows,
        }


async def run(tmp):
    key = tmp / "guest.pem"
    live_x86.generate(key)
    loader, manifest = touch_desktop.assemble(tmp, key, managed_version=VERSION)
    layout = build.check_layout(tmp / "dashboard.map")
    files = x86_ble_kit.inputs(Path("/lib/firmware/intel"))
    files.update({"AUDIO.KEY": bytes(range(16)), "UPDATE.PUB": live_x86.public(key)})
    image = x86_media.build(loader)
    guests = []
    for accel in ACCELS:
        for profile in PROFILES:
            result = await exercise(image, files, manifest["receiver"], accel, profile)
            guests.append(result)
            print(accel, profile.name, "completed", flush=True)
    return {
        "plan": "84f4214",
        "version": VERSION,
        "receiver": manifest["receiver"],
        "session": manifest["inputs"]["touch/session.c"],
        "lines": manifest["line_counts"],
        "services": layout,
        "guests": guests,
    }


def score(report):
    require(
        report["plan"] == "84f4214"
        and report["version"] == VERSION
        and report["receiver"] == "8b04ccb73df73e57"
        and report["session"]
        == "a5826b3b0913840f85a92656c949714f6f93a99ec3e57acbfdd93fd0f92bd979"
        and exact(report["services"], build.ABI),
        "Unexpected build or service layout",
    )
    lines = report["lines"]
    expected = lines["receiver"] + lines["runtime"] - lines["shared"] + lines["mouse"]
    require(lines["total"] == expected <= 4000, "Incorrect line count")
    results = {"guests": 0, "retrieved": 0, "outdated": 0, "predicted": 0}
    matrix = [(accel, profile) for accel in ACCELS for profile in PROFILES]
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
