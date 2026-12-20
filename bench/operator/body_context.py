"""Measure conditional input effects in disposable generation 13 guests."""

import argparse
import asyncio
import json
import tempfile
from contextlib import asynccontextmanager
from hashlib import sha256
from itertools import product
from pathlib import Path

from bench import touch_startup
from bench.boot_cycle import rehearse
from bench.cockpit_focus import AMBER, BLUE, GREEN
from bench.cockpit_witness import observe, reader
from bench.operator.body_check import exact, require
from bench.touch_observer import dashboard
from harness.cockpit import render
from tools import live_x86, x86_ble_kit, x86_media
from tools.boot_cycle import build, release
from tools.touch_observer import GEN13_SHA, MANAGED_BUILDS, SOURCE

VIEWS = ("map", "performance")
HELD_OUT = tuple(product(VIEWS, (1, 3, 5, 6, 7, 8)))
ORDER = (("map", 2), ("map", 4), *HELD_OUT)


class Forecast:
    """Learn possible outcomes. Conflicting outcomes leave a prediction open."""

    def __init__(self):
        self.outputs = {}

    def learn(self, inputs, outcome):
        self.outputs.setdefault(inputs, set()).add(outcome)

    def predict(self, inputs):
        outcomes = self.outputs.get(inputs, set())
        return next(iter(outcomes)) if len(outcomes) == 1 else None


class Comparison:
    def __init__(self):
        self.initial = Forecast()
        self.bit = Forecast()
        self.context = Forecast()

    def predict(self, before):
        value = before["held"]
        inputs = (value, bool(before["label"]))
        return {
            "unchanged": value,
            "original": self.initial.predict(value),
            "bit": self.bit.predict(value),
            "with_label": self.context.predict(inputs),
        }

    def learn(self, index, before, after):
        if index < 2:
            value, label = before["held"], before["label"]
            if index == 0:
                self.initial.learn(value, after["held"])
            self.bit.learn(value, after["held"])
            self.context.learn((value, bool(label)), after["held"])


def controls(frame, *, target="PREDATOR"):
    read = reader(frame)
    candidates = [read(555, 477, 6, color) for color in (BLUE, AMBER)]
    require(any(s is not None for s in candidates), "Unreadable control label")
    label = next((s for s in candidates if s), "")
    require(label in ("P HOLD", "P LIVE", ""), "Unexpected control")
    pin = int(read(454, 406, 1, GREEN))
    return {
        "view": observe(frame, "HANDOFF 000000", target=target)["view"],
        "pin": pin,
        "label": label,
    }


async def sample(op, capture, *, target="PREDATOR"):
    visible = controls(capture(), target=target)
    focus = await render.focus(op)
    return selection(visible, focus, op.state.next)


def selection(visible, focus, sequence):
    require(focus["pin"] == visible["pin"], "Different cards reported")
    return {
        "view": visible["view"],
        "pin": visible["pin"],
        "held": focus["held"],
        "label": visible["label"],
        "sequence": sequence,
    }


@asynccontextmanager
async def instrument(tmp, accel, transfer):
    if not transfer:
        async with dashboard(tmp, accel, 13) as (_, op, capture, press, meta, _, _):
            yield op, capture, press, meta["source"], meta["sha256"]
        return
    # Boot the released desktop directly. No updater, firmware settings or
    # host storage. The guest key, firmware copies and disk are disposable.
    key = tmp / "guest.pem"
    live_x86.generate(key)
    image, meta = build.desktop(key, release.TARGET)
    files = x86_ble_kit.inputs(Path("/lib/firmware/intel"))
    files.update({"AUDIO.KEY": bytes(range(16)), "UPDATE.PUB": live_x86.public(key)})
    with touch_startup.guest(
        accel, x86_media.build(image), files, profile=touch_startup.PREDATOR
    ) as vm:
        radio, capture, press = vm
        radio.wait(lambda: radio.advertising, 60)
        await asyncio.sleep(0.75)
        rehearse.check_label(capture())
        op = await touch_startup.connect(radio, release.TARGET)
        yield op, capture, press, meta["receiver"], meta["runtime_sha256"]


def reference(prior, accel):
    model = Comparison()
    if prior is not None:
        require(
            prior["accel"] == accel and prior["receiver"] == SOURCE,
            "Wrong teaching run",
        )
        score(prior)
        for index, rows in enumerate(prior["cases"][:2]):
            for row in rows:
                model.learn(index, row["before"], row["after"])
    return model


def digest(record):
    return sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


async def run(accel, prior=None):
    model = reference(prior, accel)
    cases = []
    with tempfile.TemporaryDirectory() as tmp:
        async with instrument(Path(tmp), accel, prior is not None) as (
            op,
            capture,
            press,
            source,
            runtime,
        ):
            receipt = op.state.receipt
            for index, (view, pin) in enumerate(ORDER):
                if VIEWS[(await render.status(op))["performance"]] != view:
                    press("tab")
                press(str(pin))
                before = await sample(op, capture)
                rows = []
                for _ in range(2):
                    predicted = model.predict(before)
                    # Only the external QEMU fixture owns the synthetic keyboard.
                    press("p")
                    after = await sample(op, capture)
                    require(receipt == op.state.receipt, "Command receipt changed")
                    rows.append(
                        {
                            "before": before,
                            "forecast": predicted,
                            "after": after,
                            "receipt_preserved": True,
                        }
                    )
                    if prior is None:
                        model.learn(index, before, after)
                    before = after
                cases.append(rows)
    return {
        "accel": accel,
        "receiver": source,
        "runtime": runtime,
        **({"training_sha256": digest(prior)} if prior is not None else {}),
        "cases": cases,
    }


def score(report, prior=None):
    source, runtime = (
        (SOURCE, GEN13_SHA)
        if prior is None
        else (release.TARGET, MANAGED_BUILDS[release.TARGET][1])
    )
    expected = None if prior is None else digest(prior)
    require(report.get("training_sha256") == expected, "Wrong training data")
    require(
        report["accel"] in ("kvm", "tcg")
        and report["receiver"] == source
        and report["runtime"] == runtime,
        "Unknown dashboard",
    )
    model, totals = reference(prior, report["accel"]), {}
    sequence = report["cases"][0][0]["before"]["sequence"]
    require(type(sequence) is int and sequence > 0, "Invalid sequence")
    initial_error = None
    for index, (rows, (view, pin)) in enumerate(
        zip(report["cases"], ORDER, strict=True)
    ):
        require(
            len(rows) == 2
            and rows[0]["before"]["held"] == 0
            and exact(rows[0]["after"], rows[1]["before"]),
            "Missing input pair",
        )
        for step, row in enumerate(rows):
            before, after = row["before"], row["after"]
            for sample in (before, after):
                require(
                    exact(
                        [sample["view"], sample["pin"], sample["sequence"]],
                        [view, pin, sequence],
                    )
                    and type(sample["held"]) is int
                    and sample["held"] in (0, 1)
                    and sample["label"] in ("", "P HOLD", "P LIVE"),
                    "Changed selection or invalid sample",
                )
            require(row["receipt_preserved"] is True, "Command receipt changed")
            prediction = model.predict(before)
            require(exact(prediction, row["forecast"]), "Forecast changed on replay")
            if index == 1 and step == 0:
                initial_error = prediction["original"] != after["held"]
            if index >= 2:
                for name, guess in prediction.items():
                    counts = totals.setdefault(
                        name, {"correct": 0, "wrong": 0, "unknown": 0}
                    )
                    counts[
                        "unknown"
                        if guess is None
                        else "correct"
                        if guess == after["held"]
                        else "wrong"
                    ] += 1
            if prior is None:
                model.learn(index, before, after)
    return {
        "accel": report["accel"],
        "first_card_4_error": initial_error,
        "test": totals,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--accel", choices=("kvm", "tcg"))
    mode.add_argument("--check", type=Path)
    parser.add_argument(
        "--transfer-from",
        type=Path,
        help="Freeze calibration from an original run and use the v0.13.4 desktop",
    )
    args = parser.parse_args()
    prior = json.loads(args.transfer_from.read_bytes()) if args.transfer_from else None
    result = (
        score(json.loads(args.check.read_bytes()), prior)
        if args.check
        else asyncio.run(run(args.accel, prior))
    )
    print(json.dumps(result, indent=2))
