"""Run generated report producers in RV32 QEMU and measure transfer to unseen layouts."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from hashlib import sha256
from itertools import batched
from pathlib import Path

from bench.hid import binding, diversity, models, transfer, usb
from bench.hid import firmware as fw
from bench.hid.corpus import PREDATOR

HISTORY = models.CALIBRATE * fw.STRIDE
SERIES = fw.FRAMES * fw.STRIDE


def banks(seed, count, known):
    if count < 1:
        raise ValueError("Need at least one example per family")
    groups = {}
    for family in models.TRAIN + models.CHALLENGES:
        size = count if family in (*models.TRAIN, "packed") else max(1, count // 16)
        groups[family] = [models.generated(family, i, seed) for i in range(size)]
    groups["known"] = known
    train = {r.layout for f in models.TRAIN for r in groups[f]}
    if any(
        r.layout in train for f, v in groups.items() if f not in models.TRAIN for r in v
    ):
        raise ValueError("A test layout appeared in training")
    return groups


def record(reports, seed, folder, *, debounce=False):
    sensors = [b"".join(models.samples(r, seed)) for r in reports]
    raw = b"".join(sensors)
    code, out = fw.run(reports, raw, debounce=debounce)
    packets = [out[i : i + SERIES] for i in range(0, len(out), SERIES)]
    targets = [
        models.check(r, src, data, debounce=debounce)
        for r, src, data in zip(reports, sensors, packets, strict=True)
    ]

    files = {"device.bin": code, "sensor.bin": raw, "reports.bin": out}
    for name, rows in (
        ("layout", ([r.number, r.size, r.layout] for r in reports)),
        ("truth", ([r.device, r.signals, r.labels] for r in reports)),
    ):
        files[name + ".jsonl"] = b"".join(
            (json.dumps(row, separators=(",", ":")) + "\n").encode() for row in rows
        )
    if folder:
        folder.mkdir()
        for filename, data in files.items():
            (folder / filename).write_bytes(data)
    return packets, targets, {k: sha256(v).hexdigest() for k, v in files.items()}


def readout(layout, selection, future):
    """Decode the three raw fields on the withheld frames."""
    for i in range(0, len(future), fw.STRIDE):
        packed = int.from_bytes(future[i : i + fw.STRIDE], "little")
        for k in selection:
            start, width = layout[k]
            yield (packed >> start) & ((1 << width) - 1)


def grade(cases, learner):
    correct = wrong = unknown = absent = false_binding = future_exact = 0
    target = {}
    for report, changes, future, desired in cases:
        guess = binding.bind(learner, changes)
        expected = binding.truth(report.labels)
        if report.device == PREDATOR:
            target = {"expected": expected, "prediction": guess}
        if expected is None:
            absent += 1
            false_binding += int(guess is not None)
            continue
        if guess is None:
            unknown += 1
            continue
        if expected == guess:
            correct += 1
        else:
            wrong += 1
        values = tuple(readout(report.layout, guess, future))
        future_exact += int(values == desired)
    return {
        "correct": correct,
        "wrong": wrong,
        "unknown": unknown,
        "absent": absent,
        "false_binding": false_binding,
        "future_exact": future_exact,
        **target,
    }


def learners(train):
    yield "rule", binding.rule
    yield "peak", binding.peak
    for f, examples in train.items():
        for n in sorted({1, min(16, len(examples)), len(examples)}):
            yield f"{f}-{n}", binding.fit(examples[:n])
    yield "pooled", binding.fit(pair for rows in train.values() for pair in rows)


def run(seed=137, count=1024, export=None):
    raw = (transfer.DATA / "fields.jsonl").read_bytes()
    known = [r for r in transfer.load(raw) if r.domain == "pad"]
    groups = banks(seed, count, known)
    if export:
        export.mkdir(parents=True, exist_ok=False)
    train = defaultdict(list)
    test = defaultdict(list)
    manifest = {}
    all_programs = set()
    for name, reports in groups.items():
        debounce = name in models.SWITCH
        batches = []
        for index, batch in enumerate(batched(reports, fw.BATCH)):
            folder = export / f"{name}-{index}" if export else None
            packets, targets, digests = record(batch, seed, folder, debounce=debounce)
            batches.append(digests)
            for r, packet, desired in zip(batch, packets, targets, strict=True):
                changes = tuple(models.observations(r.layout, packet[:HISTORY]))
                if name in models.TRAIN:
                    train[name].append((changes, r.labels))
                else:
                    test[name].append((r, changes, packet[HISTORY:], desired))
        programs = {fw.compile_loop(r, debounce=debounce) for r in reports}
        all_programs.update(programs)
        manifest[name] = {
            "devices": len(reports),
            "layouts": len({r.layout for r in reports}),
            "programs": len(programs),
            "batches": batches,
        }
        if name in train:
            manifest[name]["distinct_change_patterns"] = len(
                {row for changes, _ in train[name] for row in changes}
            )
    independent = {
        a: usb.load((transfer.DATA / f"usb-{a}.json").read_bytes())
        for a in ("kvm", "tcg")
    }
    scores, external = {}, {}
    for name, learner in learners(train):
        scores[name] = {group: grade(cases, learner) for group, cases in test.items()}
        external[name] = {
            a: usb.grade(trial, learner) for a, trial in independent.items()
        }
    return {
        "fields_sha256": sha256(raw).hexdigest(),
        "seed": seed,
        "per_family": count,
        "frames": fw.FRAMES,
        "calibration": models.CALIBRATE,
        "reports": sum(map(len, groups.values())) * fw.FRAMES,
        "distinct_programs": len(all_programs),
        "banks": manifest,
        "scores": scores,
        "independent_mouse": external,
        "layout_transfer": diversity.measure(groups),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=137)
    parser.add_argument("--per-family", type=int, default=1024)
    parser.add_argument(
        "--export",
        type=Path,
        help="Write programs, samples and reports to a new directory",
    )
    parser.add_argument(
        "--check", type=Path, help="Compare this run with a saved result"
    )
    args = parser.parse_args()
    data = (
        json.dumps(
            run(args.seed, args.per_family, args.export), sort_keys=True, indent=2
        )
        + "\n"
    ).encode()
    if args.export:
        (args.export / "manifest.json").write_bytes(data)
    if args.check:
        if args.check.read_bytes() != data:
            parser.error(
                "Generated program, sample, report or score differs from replay"
            )
        print("HID synthetic replay matched")
    else:
        print(data.decode(), end="")


if __name__ == "__main__":
    main()
