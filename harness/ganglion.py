"""A replaceable decision worker for known, single-input operations."""

from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Action:
    operation: str
    source: str
    requires: str
    produces: str


class Worker:
    """Return the first step of a shortest route, breaking ties in offer order.

    Facts describe this request alone. An advertised result is a prediction.
    Only the owner can establish it and supply it to the next decision.
    """

    def choose(self, goal: str, known: set[str], offers: list[Action]) -> Action | None:
        reached = set(known)
        if goal in reached:
            return None
        queue = deque((action, action) for action in offers if action.requires in known)
        while queue:
            action, first = queue.popleft()
            if action.produces in reached:
                continue
            if action.produces == goal:
                return first
            reached.add(action.produces)
            queue.extend(
                (step, first) for step in offers if step.requires == action.produces
            )
        return None
