"""A teaching experiment for the workspace's known, checked operations.

The advisor sees a short history of one stalled request. It may suggest
one intermediate product to prepare. Only the owner sees the draft,
binds providers, decides when to use advice and performs any effects.
"""

from collections import deque
from dataclasses import dataclass

from harness.ganglion import Action, Worker


@dataclass(frozen=True)
class Observation:
    goal: str
    known: tuple[str, ...]
    offers: tuple[Action, ...]

    @classmethod
    def capture(cls, goal, known, offers):
        # The Keep owner uses attempt/<source> for an uncertain write.
        # Preserve the relationship between edges within a single window
        # without sending attachment names or tracking providers over time.
        labels = {}

        def alias(name):
            return labels.setdefault(name, str(len(labels)))

        def fact(value):
            if value.startswith("attempt/"):
                return "attempt/" + alias(value[8:])
            return value

        return cls(
            fact(goal),
            tuple(sorted(fact(k) for k in known)),
            tuple(
                Action(a.operation, alias(a.source), fact(a.requires), fact(a.produces))
                for a in offers
            ),
        )


class Recorder(Worker):
    """One recorder per request. Never advance it on behalf of the owner."""

    def __init__(self):
        self.stalled = deque(maxlen=8)

    def choose(self, goal, known, offers):
        result = super().choose(goal, known, offers)
        if result is None and goal not in known:
            self.stalled.append(Observation.capture(goal, known, offers))
        else:
            self.stalled.clear()
        return result


@dataclass(frozen=True)
class Lesson(Worker):
    """An optional subgoal. Resolve the provider from the live offers."""

    goal: str
    requires: str
    product: str

    def choose(self, goal, known, offers):
        usual = super().choose(goal, known, offers)
        if usual or goal != self.goal or goal in known or self.product in known:
            return usual
        for action in offers:
            if (
                action.operation == "compute"
                and action.requires == self.requires
                and action.requires in known
                and action.produces == self.product
            ):
                return action
        return None


def teach(windows: tuple[Observation, ...]) -> Lesson | None:
    """Would retaining one checked result have unlocked a later route?

    Replay observations in order, without calling a provider. Discard
    histories spanning a change of goal, a new fact or an existing route.
    Ambiguous products call for more evidence.
    """
    if len(windows) < 2:
        return None
    first = windows[0]
    planner = Worker()
    candidates = set()
    useful = set()
    for view in windows:
        goal, known, offers = view.goal, set(view.known), list(view.offers)
        if (
            goal != first.goal
            or view.known != first.known
            or goal in known
            or planner.choose(goal, known, offers)
        ):
            return None
        for candidate in candidates:
            if planner.choose(goal, known | {candidate.product}, offers):
                useful.add(candidate)
        for action in offers:
            if (
                action.operation == "compute"
                and action.requires in known
                and action.produces not in known
            ):
                candidates.add(Lesson(goal, action.requires, action.produces))
    return next(iter(useful)) if len(useful) == 1 else None
