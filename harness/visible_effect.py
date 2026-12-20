"""Select visual predictors of a binary action effect from reversible examples.

One fixed grid per attachment. The caller binds a sample to a target and
time, and retains authority over the action. This module only predicts.
"""

from dataclasses import dataclass

Transition = tuple[int, int]
Pair = tuple[tuple[bytes, int], tuple[bytes, int], tuple[bytes, int]]


def _bit(value):
    if type(value) is not int or value not in (0, 1):
        raise ValueError("Expected a binary reading")
    return value


@dataclass(frozen=True)
class Cue:
    index: int
    table: tuple[tuple[bytes, Transition], ...]

    def lookup(self, grid):
        start = 3 * self.index
        current = grid[start : start + 3]
        return next((pair for color, pair in self.table if color == current), None)


@dataclass(frozen=True)
class VisibleEffect:
    size: int
    cues: tuple[Cue, ...]

    @classmethod
    def learn(cls, pairs: list[Pair]):
        """Keep positions that distinguish every demonstrated transition.

        Both directions matter. Different effects sharing a color are
        ambiguous. Different colors for the same effect are unstable here.
        """
        if not pairs or any(len(pair) != 3 for pair in pairs):
            raise ValueError("Expected pairs of actions with three observations")
        size = len(pairs[0][0][0])
        examples = []
        for (a, u), (b, v), (c, w) in pairs:
            if (
                not size
                or size % 3
                or any(type(g) is not bytes or len(g) != size for g in (a, b, c))
            ):
                raise ValueError("Inconsistent RGB grids")
            if _bit(u) != _bit(w):
                raise ValueError("The bit did not return to its initial state")
            examples.extend(((a, (u, _bit(v))), (b, (v, w))))
        if len({old == new for _, (old, new) in examples}) != 2:
            return cls(size, ())

        cues = []
        for i in range(0, size, 3):
            part = slice(i, i + 3)
            if any(a[part] != c[part] for (a, _), _, (c, _) in pairs):
                continue
            observations = {(frame[part], effect) for frame, effect in examples}
            colors, effects = zip(*observations, strict=True)
            if len(set(colors)) == len(observations) == len(set(effects)):
                cues.append(Cue(i // 3, tuple(sorted(observations))))
        return cls(size, tuple(cues))

    def predict(self, grid: bytes, current: int, *, missing=frozenset()) -> int | None:
        """Unknown colors abstain. A single conflict withholds a prediction."""
        if type(grid) is not bytes or len(grid) != self.size:
            raise ValueError("Wrong RGB grid")
        _bit(current)
        readings = {c.lookup(grid) for c in self.cues if c.index not in missing}
        readings.discard(None)
        if len(readings) != 1:
            return None
        before, after = readings.pop()
        return after if before == current else None
