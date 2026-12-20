"""Learn which screen samples predict the effect of an input in disposable guests."""

import argparse
import asyncio
import json
import lzma
import tempfile
from hashlib import sha256
from pathlib import Path

from bench.cockpit_witness import HEADER, PITCH
from bench.operator import body_context as context
from bench.operator import desktop_guest as desktop
from bench.operator.body_check import exact, require
from harness.cockpit import render
from harness.visible_effect import VisibleEffect
from tools import touch_observer

PLAN = "a6f4145"
ARCHIVE = Path(__file__).parents[1] / "results/ganglion/visual-cue-v1/guests.json.xz"
TEACH = context.ORDER[:2]
WIDTH, HEIGHT = 240, 125


def grid(frame):
    require(
        frame.startswith(HEADER) and len(frame) == len(HEADER) + PITCH * 1080,
        "Invalid viewport",
    )
    data = memoryview(frame)[len(HEADER) :]
    return b"".join(
        data[i : i + 3]
        for y in range(40, 1040, 8)
        for i in range(y * PITCH, (y + 1) * PITCH, 24)
    )


def picture(sample):
    raw = bytes.fromhex(sample["rgb"])
    require(len(raw) == 3 * WIDTH * HEIGHT, "Incomplete grid")
    return raw


def learn(cases):
    # Only RGB bytes and the reported binary reading reach the cue selector.
    predictor = VisibleEffect.learn(
        [tuple((picture(s), s["held"]) for s in case["samples"]) for case in cases]
    )
    baseline = context.Comparison()
    for i, case in enumerate(cases):
        a, b, c = case["samples"]
        baseline.learn(i, a, b)
        baseline.learn(i, b, c)
    return predictor, baseline


def predict(models, sample):
    predictor, baseline = models
    other = baseline.predict(sample)
    return {
        "grid": predictor.predict(picture(sample), sample["held"]),
        **{k: other[k] for k in ("unchanged", "bit", "with_label")},
    }


async def collect(op, frame, press, cases, title, models=None):
    results = []
    start = op.state.next
    for view, card in cases:
        if context.VIEWS[(await render.status(op))["performance"]] != view:
            press("tab")
        press(str(card))
        frames, forecasts = [], []
        for step in range(3):
            shot = frame()
            visible = context.controls(shot, target=title)
            focus = await render.focus(op)
            sample = context.selection(visible, focus, op.state.next)
            require((sample["view"], sample["pin"]) == (view, card), "Wrong selection")
            sample["rgb"] = grid(shot).hex()
            frames.append(sample)
            if step < 2:
                if models:
                    forecasts.append(predict(models, sample))
                press("p")
        results.append({"samples": frames, "forecasts": forecasts})
    require(not op.retries, "Unscheduled retry")
    return {"start": start, "cases": results}


async def run(work):
    training = []
    tests = []
    for accel in desktop.ACCELS:
        temp = work / accel
        temp.mkdir()
        async with context.instrument(temp, accel, False) as info:
            op, capture, press, source, digest = info
            train = await collect(op, capture, press, TEACH, "PREDATOR")
            training.append(dict(train, accel=accel, receiver=source, runtime=digest))
            print(accel, "calibration complete", flush=True)

    tmp = work / "transfer"
    tmp.mkdir()
    image, files, description = desktop.assemble(tmp)
    for train in training:
        models = learn(train["cases"])
        for profile in desktop.PROFILES:
            async with desktop.guest(
                image, files, description["receiver"], train["accel"], profile
            ) as (op, capture, press, meta):
                observations = await collect(
                    op, capture, press, context.HELD_OUT, meta["title"], models
                )
                tests.append(
                    {
                        **meta,
                        "calibration": context.digest(train),
                        **observations,
                    }
                )
            print(train["accel"], profile.name, "complete", flush=True)
    return {"plan": PLAN, **description, "training": training, "tests": tests}


def checked_cases(record, *, training):
    order = TEACH if training else context.HELD_OUT
    seq = record["start"]
    require(type(seq) is int and seq > 0, "Invalid initial sequence")
    if not training:
        require(seq == 2, "Unrecognized desktop start")
    for case, (view, card) in zip(record["cases"], order, strict=True):
        samples = case["samples"]
        require(len(samples) == 3 and samples[0]["held"] == 0, "Invalid action pair")
        seq += int(not training)  # status, then three focus reports
        for sample in samples:
            seq += int(not training)
            require(
                exact(
                    [sample["view"], sample["pin"], sample["sequence"]],
                    [view, card, seq],
                )
                and type(sample["held"]) is int
                and sample["held"] in (0, 1)
                and sample["label"] in ("", "P HOLD", "P LIVE"),
                "Invalid sample or selection",
            )
            picture(sample)
        require(len(case["forecasts"]) == (0 if training else 2), "Missing prediction")
    return record["cases"]


def tally(totals, name, guess, outcome):
    row = totals.setdefault(name, {"correct": 0, "wrong": 0, "unknown": 0})
    row["unknown" if guess is None else "correct" if guess == outcome else "wrong"] += 1


def evaluate(models, cases):
    predictor, _ = models
    covered = frozenset(cue.index for cue in predictor.cues)
    totals = {}
    previous = None
    for case in cases:
        samples = case["samples"]
        for i, forecast in enumerate(case["forecasts"]):
            sample, actual = samples[i], samples[i + 1]["held"]
            require(exact(forecast, predict(models, sample)), "Prediction changed")
            for name, guess in forecast.items():
                tally(totals, name, guess, actual)
            masked = predictor.predict(picture(sample), sample["held"], missing=covered)
            tally(totals, "masked", masked, actual)
            if i == 0 and previous is not None:
                stale = predictor.predict(picture(previous), sample["held"])
                tally(totals, "stale", stale, actual)
                same = (previous["pin"], previous["view"]) == (
                    sample["pin"],
                    sample["view"],
                )
                tally(totals, "selection_checked", stale if same else None, actual)
        previous = samples[-1]
    return totals


def score(report):
    require(report["plan"] == PLAN, "Unexpected plan")
    desktop.check_build(report)
    tests = iter(report["tests"])
    results = {}
    for train, accel in zip(report["training"], desktop.ACCELS, strict=True):
        require(
            train["accel"] == accel
            and train["receiver"] == touch_observer.SOURCE
            and train["runtime"] == touch_observer.GEN13_SHA,
            "Unexpected calibration",
        )
        models = learn(checked_cases(train, training=True))
        result = {"cues": len(models[0].cues)}
        for profile in desktop.PROFILES:
            test = next(tests, None)
            require(
                test is not None
                and test["accel"] == accel
                and test["calibration"] == context.digest(train)
                and test["title"] == profile.name.upper()
                and test["height"] == profile.height
                and test["protocol"] == "PAD2"
                and test["generation"] == 13
                and test["runtime"] == touch_observer.DESKTOP_SHA,
                "Wrong guest or calibration",
            )
            result[profile.name] = evaluate(models, checked_cases(test, training=False))
        results[accel] = result
    require(not list(tests), "Extra guest")
    return results


def load(path):
    with lzma.open(path, "rt") as f:
        return json.load(f)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", type=Path)
    mode.add_argument("--record", type=Path)
    args = parser.parse_args()
    if args.replay:
        report = load(args.replay)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            report = asyncio.run(run(Path(tmp)))
    results = score(report)
    print(json.dumps(results, indent=2))
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        with lzma.open(args.record, "xt", preset=3) as out:
            json.dump(report, out, separators=(",", ":"))
        print("recorded", sha256(args.record.read_bytes()).hexdigest())
    elif not args.replay:
        require(exact(results, score(load(ARCHIVE))), "Results changed")


if __name__ == "__main__":
    main()
