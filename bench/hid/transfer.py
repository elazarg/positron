"""Leave one touchpad out. Predict HID field usages from layout alone."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from bench.hid.corpus import PREDATOR

DATA = Path(__file__).resolve().parents[1] / "results/hid-transfer"
DOMAINS = {
    "pads": {"pad"},
    "screens": {"screen"},
    "mice": {"mouse"},
    "games": {"game"},
    "nonpads": {"screen", "mouse", "game"},
    "all": {"pad", "screen", "mouse", "game"},
}


@dataclass(frozen=True)
class Report:
    device: str
    domain: str
    number: int
    size: int
    signals: tuple[tuple[int, ...], ...]
    labels: tuple[int, ...]

    @property
    def layout(self):
        return tuple(row[:2] for row in self.signals)


def load(raw):
    reports = []
    seen = set()
    for line in raw.splitlines():
        device, domain, number, size, fields = json.loads(line)
        if (
            not device
            or domain not in DOMAINS["all"]
            or (device, number) in seen
            or not fields
            or not -1 <= number <= 255
            or not 0 < size <= 4096
        ):
            raise ValueError("Invalid or duplicate report")
        seen.add((device, number))
        end = 8 if number >= 0 else 0
        for row in fields:
            start, width, low, high, relative, usage = row
            if (
                not all(type(x) is int for x in row)
                or start < end
                or not 0 < width <= 32
                or start + width > size * 8
                or low > high
                or relative not in (0, 1)
                or usage < 0
            ):
                raise ValueError(f"Invalid field on {device}")
            end = start + width
        reports.append(
            Report(
                device,
                domain,
                number,
                size,
                tuple(tuple(f[:-1]) for f in fields),
                tuple(f[-1] for f in fields),
            )
        )
    return reports


def features(signals):
    """No usage, report ID, device identity, application, or collection name."""
    widths = [0, 0] + [s[1] for s in signals] + [0, 0]
    for i, (start, width, low, high, relative) in enumerate(signals):
        yield (
            width,
            start % 8,
            low < 0,
            high.bit_length(),
            relative,
            widths[i],
            widths[i + 1],
            widths[i + 3],
            widths[i + 4],
        )


def fit(donors):
    # A repeated slot or a duplicate fixture cannot win by voting more often.
    lookup = defaultdict(set)
    for report in donors:
        for x, label in zip(features(report.signals), report.labels, strict=True):
            lookup[x].add(label)
    return dict(lookup)


def predict(lookup, signals):
    for x in features(signals):
        best = len(x) + 1
        candidates = set()
        for y, labels in lookup.items():
            distance = sum(a != b for a, b in zip(x, y, strict=True))
            if distance < best:
                best = distance
                candidates = set(labels)
            elif distance == best:
                candidates.update(labels)
        yield next(iter(candidates)) if len(candidates) == 1 else None


def score(labels, predictions):
    correct = sum(a == b for a, b in zip(labels, predictions, strict=True))
    unknown = predictions.count(None)
    return [correct, len(labels) - correct - unknown, unknown]


def fold(reports, target, domains, key):
    # Remove whole devices, including secondary reports of any excluded
    # source. Only the scorer, never the classifier, can form label groups.
    excluded = {target.device}
    if key:
        excluded.update(r.device for r in reports if key(r) == key(target))
    return [r for r in reports if r.device not in excluded and r.domain in domains]


def trial(donors, pad):
    table = fit(donors)
    labels = set().union(*table.values())
    predictions = tuple(predict(table, pad.signals))
    return {
        "donors": len({r.device for r in donors}),
        "labels_seen": sum(x in labels for x in pad.labels),
        "counts": score(pad.labels, predictions),
        "predictions": predictions,
    }


def summary(scores):
    return {
        "cases": len(scores),
        "counts": list(map(sum, zip(*scores, strict=True))),
        "exact": sum(wrong + unknown == 0 for _, wrong, unknown in scores),
    }


def one_source(reports, pads):
    """Match the training budget by fixture, including all reports on that fixture."""
    donors = defaultdict(list)
    for r in reports:
        donors[r.domain, r.device].append(r)
    scores = defaultdict(list)
    detail = {}
    for (domain, device), source in donors.items():
        table = fit(source)
        for pad in pads:
            if device == pad.device:
                continue
            result = score(pad.labels, tuple(predict(table, pad.signals)))
            scores[domain].append(result)
            if domain == "pad" and pad.device == PREDATOR:
                detail[device] = result
    return {
        "by_domain": {k: summary(v) for k, v in scores.items()},
        "to_predator": detail,
    }


def compare(reports, pads):
    out = {}
    for group, key in [
        ("device", None),
        ("layout", lambda r: r.layout),
        ("bytes", lambda r: r.size),
        ("prefix", lambda r: r.labels[:5]),
    ]:
        arms = {}
        for name, domains in DOMAINS.items():
            if key and name not in ("pads", "all"):
                continue
            trials = {}
            for pad in pads:
                result = trial(fold(reports, pad, domains, key), pad)
                if key and pad.device != PREDATOR:
                    del result["predictions"]
                trials[pad.device] = result
            scores = [t["counts"] for t in trials.values()]
            arms[name] = summary(scores) | {"trials": trials}
        out[group] = arms
    return out


def evaluate(raw):
    reports = load(raw)
    pads = [r for r in reports if r.domain == "pad"]
    if len({r.device for r in pads}) != len(pads) or len(pads) < 2:
        raise ValueError("Expected one report per pad")
    (target,) = [r for r in pads if r.device == PREDATOR]
    peers = [r for r in pads if r.device != PREDATOR]
    short = [r for r in peers if r.size != target.size]
    learned = trial(short, target)["predictions"]
    # Negative control. Hide the same bit structure behind different semantics.
    swap = {0xD0042: 0xD0047, 0xD0047: 0xD0042}
    swapped = [swap.get(k, k) for k in target.labels]
    return {
        "sha256": sha256(raw).hexdigest(),
        "counts": ["correct", "wrong", "unknown"],
        "devices": Counter(
            domain for domain, _ in {(r.domain, r.device) for r in reports}
        ),
        "layout_twins": [r.device for r in peers if r.layout == target.layout],
        "order_twins": [r.device for r in peers if r.labels == target.labels],
        "one_source": one_source(reports, pads),
        "folds": compare(reports, pads),
        "swapped_tip_confidence": score(swapped, learned),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA / "fields.jsonl")
    parser.add_argument("--check", type=Path)
    args = parser.parse_args()
    result = (
        json.dumps(evaluate(args.data.read_bytes()), sort_keys=True, indent=2) + "\n"
    )
    if args.check:
        if args.check.read_bytes() != result.encode():
            parser.error("HID transfer result differs from replay")
        print("HID transfer replay matched")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
