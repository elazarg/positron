"""Predict a bounded movement from device reports and a separately read view.

The adapter supplies ordered observations from a disposable surface. Only
the adapter can declare that all work from a step has settled. This model
cannot read devices, generate user input or grant itself another action.
"""

from dataclasses import dataclass, replace

from harness.sensorimotor import shortest_plan

Position = tuple[int, int]
Counter = tuple[int, int]  # attachment, total


@dataclass(frozen=True)
class Report:
    position: Position
    counters: tuple[Counter, ...]
    protected: tuple[int, ...]


@dataclass(frozen=True)
class View:
    position: Position | None
    ink: str
    panel: str


@dataclass(frozen=True)
class Reading:
    sequence: int
    report: Report | None
    view: View | None

    def __post_init__(self):
        if type(self.sequence) is not int or self.sequence < 0:
            raise ValueError("Invalid observation sequence")
        for source in (self.report, self.view):
            if source is None or (source is self.view and source.position is None):
                continue
            position = source.position
            if len(position) != 2 or any(type(x) is not int for x in position):
                raise ValueError("Invalid position")
        if self.report and any(
            len(pair) != 2 or any(type(x) is not int or x < 0 for x in pair)
            for pair in self.report.counters
        ):
            raise ValueError("Invalid report count")

    def coherent(self):
        return (
            self.report is not None
            and self.view is not None
            and self.report.position == self.view.position
        )

    def compatible(self, other):
        """Check all available evidence. Missing readings provide no support."""
        return (self.report is None or self.report == other.report) and (
            self.view is None or self.view == other.view
        )


@dataclass(frozen=True)
class Motion:
    channel: int
    step: int

    def apply(self, before: Reading):
        if not before.coherent() or not 0 <= self.channel < len(before.report.counters):
            raise ValueError("Need a consistent starting observation")
        x, y = before.report.position
        position = (x + self.step, y)
        counters = list(before.report.counters)
        epoch, count = counters[self.channel]
        counters[self.channel] = (epoch, count + 1)
        return Reading(
            before.sequence + 1,
            replace(before.report, position=position, counters=tuple(counters)),
            replace(before.view, position=position),
        )


def infer(before: Reading, after: Reading) -> Motion:
    """Constant horizontal step and a single corresponding input counter."""
    if not before.coherent() or not after.coherent():
        raise ValueError("Incomplete calibration")
    dx = after.report.position[0] - before.report.position[0]
    if dx > 0:
        for index in range(len(before.report.counters)):
            candidate = Motion(index, dx)
            if candidate.apply(before) == after:
                return candidate
    raise ValueError("Outside the motion model")


@dataclass(frozen=True)
class Forecast:
    slot: int
    expected: Reading


class Unreachable(ValueError):
    """The current scope of evidence contains no path to this target."""


class Reach:
    """Reserve one motion. Keep it outstanding across partial observations."""

    def __init__(self, start: Reading, effects: tuple[Motion, ...]):
        if not start.coherent() or not effects:
            raise ValueError("Missing initial evidence")
        if any(
            type(e.step) is not int
            or e.step <= 0
            or type(e.channel) is not int
            or not 0 <= e.channel < len(start.report.counters)
            for e in effects
        ) or len({e.channel for e in effects}) != len(effects):
            raise ValueError("Invalid motion bindings")
        self.effects = effects
        self.current = start
        self.sequence = start.sequence
        self.unavailable = set()
        self.pending = None
        self._changed = False
        self._conflict = False

    @classmethod
    def learn(cls, start: Reading, demonstrations):
        """Require two identical effects per slot on this attachment."""
        samples = {}
        for slot, after in demonstrations:
            if type(slot) is not int or slot < 0:
                raise ValueError("Invalid slot")
            samples.setdefault(slot, []).append(infer(start, after))
            start = after
        if sorted(samples) != list(range(len(samples))) or any(
            len(series) < 2 or len(set(series)) != 1 for series in samples.values()
        ):
            raise ValueError("Need repeated, consistent demonstrations")
        return cls(start, tuple(samples[i][0] for i in sorted(samples)))

    def issue(self, target: int, offered) -> Forecast | None:
        if self.pending:
            raise ValueError("Previous movement unresolved")
        if type(target) is not int:
            raise ValueError("Expected an integer target")
        distance = target - self.current.report.position[0]
        if not 0 <= distance <= 4096:
            raise ValueError("Goal outside the motion range")
        if not distance:
            return None

        def advance(x, slot):
            reached = x + self.effects[slot].step
            return reached if reached <= distance else None

        allowed = (
            i
            for i in offered
            if type(i) is int
            and 0 <= i < len(self.effects)
            and i not in self.unavailable
        )
        plan = shortest_plan(0, distance, allowed, advance)
        if not plan:
            raise Unreachable("Goal unreachable with the observed controls")
        slot = plan[0]
        self.pending = Forecast(slot, self.effects[slot].apply(self.current))
        self._changed = False
        return self.pending

    def observe(self, reading: Reading, *, settled=False) -> str:
        """A partial match can rule out a no-op, but cannot confirm the goal."""
        if not self.pending:
            raise ValueError("No reserved movement")
        if self._conflict:
            return "conflict"
        if reading.sequence <= self.sequence:
            return "stale"
        if reading.sequence != self.sequence + 1:
            self._conflict = True
            return "gap"
        self.sequence = reading.sequence
        expected = reading.compatible(self.pending.expected)
        unchanged = reading.compatible(self.current)
        if not unchanged:
            self._changed = True
        if not expected and (not unchanged or self._changed):
            self._conflict = True
            return "conflict"
        if not reading.coherent():
            if not reading.report and not reading.view:
                return "need both"
            return "need report" if not reading.report else "need view"
        if expected:
            result = "verified"
        elif settled is True:
            self.unavailable.add(self.pending.slot)
            result = "no motion"
        else:
            return "wait"
        self.pending = None
        self.current = reading
        return result
