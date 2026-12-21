"""Measure template reuse and variety at a matched training-label budget."""

from dataclasses import replace
from itertools import chain

from bench.hid import models, transfer


def repeat(report, copies):
    """Repeat a synthetic contact group. Keep the same header and trailer."""
    if report.labels != (*models.SLOT, *models.TRAILER) or not 1 <= copies <= 3:
        raise ValueError("Expected one synthetic contact and one to three copies")
    split = len(models.SLOT)
    span = report.signals[split][0] - 8
    if span % 8:
        raise ValueError("Expected a byte-aligned synthetic contact")
    signals = tuple(
        (start + i * span, *rest)
        for i in range(copies)
        for start, *rest in report.signals[:split]
    )
    signals += tuple(
        (start + (copies - 1) * span, *rest) for start, *rest in report.signals[split:]
    )
    return replace(
        report,
        signals=signals,
        labels=models.SLOT * copies + models.TRAILER,
        size=report.size + (copies - 1) * span // 8,
    )


def expand(pads, budget=None):
    result = []
    for i, pad in enumerate(pads):
        more = repeat(pad, 1 + i % 3)
        if budget is not None:
            if budget < len(more.labels):
                break
            budget -= len(more.labels)
        result.append(more)
    return result


def template(signals):
    """Give the human-authored generator's order to a zero-training baseline."""
    n, extra = divmod(len(signals) - len(models.TRAILER), len(models.SLOT))
    if extra or n < 1:
        return (None,) * len(signals)
    return models.SLOT * n + models.TRAILER


def measure(groups):
    """Descriptor-only experiment. No motion, no fitting on any known pad."""
    pads = groups["pad"]
    total = sum(len(r.labels) for r in pads)
    variants = {
        "fixed_template": [],
        "single": pads,
        "multiple": expand(pads),
        "matched_labels": expand(pads, total),
        "mouse": groups["mouse"],
        "stick": groups["stick"],
        "pooled": list(chain.from_iterable(groups[k] for k in models.TRAIN)),
    }
    result = {}
    for name, donors in variants.items():
        lookup = transfer.fit(donors)
        training = {r.layout for r in donors}
        scores = {}
        for r in groups["known"]:
            if r.layout in training:
                raise ValueError("Training layout matches an observed pad")
            answers = (
                tuple(transfer.predict(lookup, r.signals))
                if lookup
                else template(r.signals)
            )
            scores[r.device] = transfer.score(r.labels, answers)
        result[name] = transfer.summary(scores.values()) | {
            "reports": len(donors),
            "fields": sum(len(r.labels) for r in donors),
            "predator": scores[transfer.PREDATOR],
        }
    return result
