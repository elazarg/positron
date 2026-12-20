"""One public turn of a hosted workspace worker. No document or store handles."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass

from harness.adviser import AdviserError, exchange
from harness.ganglion import Action, Worker


def decide(frame: dict) -> dict:
    """The reference policy uses selection, then the existing short route."""
    if frame["tool"] == "resolve":
        visible = frame["visible"]
        choice = frame["selected"] or (visible[0] if len(visible) == 1 else "ask")
    elif frame["tool"] == "route":
        actions = [Action(**item) for item in frame["offers"]]
        step = Worker().choose(frame["goal"], set(frame["known"]), actions)
        choice = str(actions.index(step)) if step else "wait"
    else:
        raise ValueError("Unsupported question")
    return {"turn": frame["turn"], "choice": choice}


def choice(frame: dict, answer: dict) -> str:
    """Accept exactly one offered alternative for this observation."""
    if (
        not isinstance(answer, dict)
        or answer.keys() != {"turn", "choice"}
        or answer["turn"] != frame["turn"]
        or not isinstance(answer["choice"], str)
        or answer["choice"] not in frame["choices"]
    ):
        raise AdviserError("Invalid or late workspace answer")
    return answer["choice"]


@dataclass(frozen=True)
class Local:
    name: str = "Local rule"

    def respond(self, frame):
        return decide(frame)


@dataclass(frozen=True)
class Process:
    """An explicit trusted command. A different process starts for every turn."""

    argv: tuple[str, ...]
    name: str = "External process"
    timeout: float = 5

    def respond(self, frame):
        return exchange(self.argv, frame, timeout=self.timeout)


def separate():
    return Process((sys.executable, "-m", __spec__.name), "Python process")


if __name__ == "__main__":
    print(json.dumps(decide(json.load(sys.stdin))))
