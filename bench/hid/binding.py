"""Bind the first X, first Y and primary button from cued changes alone."""

from __future__ import annotations

from collections import defaultdict
from functools import cache

from bench.hid.models import ROLES


def truth(labels):
    if all(role in labels for role in ROLES):
        return tuple(labels.index(role) for role in ROLES)
    return None


def bind(classify, changes):
    """Resolve only unique, complete assignments. A second match is ambiguous."""
    return unique(tuple(map(classify, changes)))


def unique(classes):
    if all(classes.count(role) == 1 for role in ROLES):
        return truth(classes)
    return None


def rule(counts):
    """A simple alternative with no training examples."""
    for role, value in zip(ROLES, counts[:3], strict=True):
        if value >= 3 and value > sum(counts) - value:
            return role
    return None


def peak(counts):
    """Choose the largest change count if it is unique and outside idle."""
    high = max(counts)
    if counts.count(high) == 1 and high != counts[3]:
        return ROLES[counts.index(high)]
    return None


def fit(examples):
    """Nearest calibration by total absolute difference. A tie has no vote."""
    table = defaultdict(set)
    for changes, labels in examples:
        for i, (row, usage) in enumerate(zip(changes, labels, strict=True)):
            role = usage if usage in ROLES and labels.index(usage) == i else None
            table[row].add(role)
    if not table:
        raise ValueError("No training observations")

    @cache
    def nearest(query):
        best, choices = float("inf"), set()
        for row, roles in table.items():
            distance = sum(abs(a - b) for a, b in zip(query, row, strict=True))
            if distance < best:
                best = distance
                choices = set(roles)
            elif distance == best:
                choices.update(roles)
        return next(iter(choices)) if len(choices) == 1 else None

    return nearest
