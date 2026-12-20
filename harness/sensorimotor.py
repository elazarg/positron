"""Small, action-conditioned model over binary observations of one attachment.

The adapter supplies settled, cross-checked samples. The model never performs
I/O or decides which controls the owner may issue.
"""

from collections import deque
from dataclasses import dataclass

Bits = tuple[int, ...]


def shortest_plan(start, target, offered, transition):
    """Unit-cost search over a finite set of observable states.

    Only the adapter supplies available controls. An unknown transition
    contributes no edge. Retain predecessors instead of complete paths.
    """
    slots = sorted({i for i in offered if type(i) is int})
    queue, prior = deque([start]), {start: None}
    while queue:
        state = queue.popleft()
        if state == target:
            path = []
            while state != start:
                state, slot = prior[state]
                path.append(slot)
            return tuple(reversed(path))
        for slot in slots:
            result = transition(state, slot)
            if result is not None and result not in prior:
                prior[result] = state, slot
                queue.append(result)
    return None


def _check(bits):
    if (
        not isinstance(bits, tuple)
        or not 0 < len(bits) <= 12
        or any(type(x) is not int or x not in (0, 1) for x in bits)
    ):
        raise ValueError("Expected one to twelve binary features")


@dataclass(frozen=True)
class Sample:
    binding: str
    sequence: int
    features: Bits
    counters: tuple[int, ...]
    protected: tuple[int, ...]

    def __post_init__(self):
        _check(self.features)
        if (
            not isinstance(self.binding, str)
            or not self.binding
            or any(
                not isinstance(values, tuple) or not values
                for values in (self.counters, self.protected)
            )
        ):
            raise ValueError("Missing attachment or observations")
        if any(
            type(i) is not int or i < 0
            for i in (self.sequence, *self.counters, *self.protected)
        ):
            raise ValueError("Invalid reading")


@dataclass(frozen=True)
class Effect:
    # Each factor maps its input bit to the corresponding output bit.
    factors: tuple[tuple[int | None, int | None], ...]
    delta: tuple[int, ...]

    def apply(self, features: Bits) -> Bits | None:
        _check(features)
        out = tuple(table[x] for x, table in zip(features, self.factors, strict=True))
        return None if None in out else out

    def learn(self, before, after):
        tables = []
        for x, y, table in zip(before, after, self.factors, strict=True):
            if table[x] not in (None, y):
                raise ValueError("Contradictory observation")
            tables.append((table[0], y) if x else (y, table[1]))
        return Effect(tuple(tables), self.delta)


@dataclass(frozen=True)
class Attempt:
    slot: int
    before: Sample
    expected: Sample


class Body:
    """Keep learned effects, expectations and unresolved work with their owner."""

    def __init__(self, binding):
        if not isinstance(binding, str) or not binding:
            raise ValueError("Missing attachment")
        self.binding = binding
        self.effects: dict[int, Effect] = {}
        self.conflicts: set[int] = set()
        self.pending: Attempt | None = None
        self.current: Sample | None = None
        self._last: Sample | None = None

    def calibrate(self, slot, before: Sample, after: Sample, *, matched):
        """Observe one controlled, receipted intervention during calibration."""
        if self.pending or self._last:
            raise ValueError("Calibration requires a fresh owner")
        if (
            type(slot) is not int
            or slot < 0
            or slot in self.conflicts
            or matched is not True
            or before.binding != self.binding
            or after.binding != self.binding
            or before.sequence + 1 != after.sequence
            or before.protected != after.protected
        ):
            raise ValueError("Unverified intervention")
        delta = tuple(
            b - a for a, b in zip(before.counters, after.counters, strict=True)
        )
        prior = self.effects.get(
            slot, Effect(((None, None),) * len(before.features), delta)
        )
        try:
            if prior.delta != delta or any(n < 0 for n in delta):
                raise ValueError("Inconsistent counter change")
            self.effects[slot] = prior.learn(before.features, after.features)
        except ValueError:
            # Contradictory examples invalidate this factorization for the
            # attachment. Continuing with either prediction would be arbitrary.
            self.effects.pop(slot, None)
            self.conflicts.add(slot)
            raise

    def predict(self, slot: int, before: Sample) -> Sample | None:
        effect = self.effects.get(slot)
        if not effect or before.binding != self.binding:
            return None
        features = effect.apply(before.features)
        if features is None:
            return None
        counters = tuple(
            a + b for a, b in zip(before.counters, effect.delta, strict=True)
        )
        return Sample(
            self.binding, before.sequence + 1, features, counters, before.protected
        )

    def plan(self, start: Bits, target: Bits, offered) -> tuple[int, ...] | None:
        """Unit-cost breadth-first search over effects supported by evidence."""
        _check(start)
        _check(target)
        if len(start) != len(target):
            raise ValueError("Incompatible goal")
        return shortest_plan(
            start,
            target,
            (s for s in offered if type(s) is int and s in self.effects),
            lambda state, slot: self.effects[slot].apply(state),
        )

    def observe(self, sample: Sample | None, *, matched=False):
        """Lose readiness on missing evidence. A pending action remains pending."""
        self.current = None
        if sample is None:
            return "unobserved"
        if sample.binding != self.binding:
            return "other attachment"
        if self._last and (
            sample.sequence < self._last.sequence
            or any(
                a < b for a, b in zip(sample.counters, self._last.counters, strict=True)
            )
        ):
            return "stale"
        if self.pending is not None:
            if matched is not True:
                return "unconfirmed"
            if sample != self.pending.expected:
                return "disagreement"
            self.pending = None
            result = "verified"
        elif self._last and sample != self._last:
            result = "external change"
        else:
            result = "observed"
        self.current = self._last = sample
        return result

    def issue(self, goal: Bits, offered) -> Attempt | None:
        """Reserve a single action before handing it to the adapter."""
        if self.pending or self.current is None:
            raise ValueError("Need a settled observation first")
        path = self.plan(self.current.features, goal, offered)
        if path is None:
            raise ValueError("No supported path")
        if not path:
            return None
        predicted = self.predict(path[0], self.current)
        if predicted is None:
            raise ValueError("Missing effect")
        self.pending = Attempt(path[0], self.current, predicted)
        self.current = None
        return self.pending
