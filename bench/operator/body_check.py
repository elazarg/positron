"""Replay the observations, controls and interventions specified in BODY.md."""

import argparse
import json
from dataclasses import replace
from itertools import permutations, product
from pathlib import Path

from bench.operator.body_trial import (
    HELD,
    SLOTS,
    STATES,
    TRAIN,
    WIRING,
    encode,
    ensure_blocked,
    settled,
)
from harness.sensorimotor import Body
from tools.touch_observer import GEN13_SHA, SOURCE


def require(condition, message):
    if not condition:
        raise ValueError(message)


def exact(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def canonical(state, goal):
    """A fully informed shortest path, independent of the learned search."""
    return [
        code
        for old, new, code in zip(
            state, goal, (0, 1 + goal[1], 3 + goal[2]), strict=True
        )
        if old != new
    ]


def simulate(table, start, path):
    state = start
    for slot in path:
        state = table[state, slot]
    return state


def sample(binding, row):
    require(set(row) == {"runtime", "pixels"}, "Unexpected observation format")
    for name, width in (("runtime", 5), ("pixels", 4)):
        values = row[name]
        require(
            isinstance(values, list)
            and len(values) == width
            and all(type(value) is int and value >= 0 for value in values),
            f"Invalid {name}",
        )
    result = settled(binding, row)
    require(result is not None, "Frame and runtime disagree")
    return result


def trial(binding, row, previous, state, pin):
    current = sample(binding, row["before"])
    require(
        current.features == state and current.protected == (pin,), "Incorrect setup"
    )
    if previous is not None:
        flip = int(previous.features[0] != state[0])
        require(
            current.sequence == previous.sequence + 1 + flip
            and current.counters
            == (previous.counters[0] + flip, previous.counters[1] + 1),
            "Unaccounted command between cases",
        )
    return current


def step(before, row):
    require(
        row["matched"] is True and type(row["slot"]) is int and row["slot"] in SLOTS,
        "Missing action or receipt",
    )
    after = sample(before.binding, row["after"])
    require(after.sequence == before.sequence + 1, "Unexpected number of commands")
    return after


def controls(model, data, previous):
    binding = model.binding
    start = trial(binding, data, previous, STATES[0], 6)
    model.observe(start)
    event = sample(binding, data["external"])
    require(
        event
        == replace(
            start,
            features=(1, 0, 0),
            counters=(start.counters[0] + 1, start.counters[1]),
        )
        and model.observe(event) == data["idle"] == "external change",
        "External event misattributed",
    )
    require(
        exact(data["offline"], {"pixels": data["external"]["pixels"], "runtime": None})
        and exact(data["restored"], data["external"]),
        "Missing disconnect or reconnect",
    )
    model.observe(settled(binding, data["offline"]))
    ensure_blocked(model)
    model.observe(sample(binding, data["restored"]))
    previous = data["restored"]
    for case, row in zip(
        ("missing frame", "old frame", "hidden receipt"), data["cases"], strict=True
    ):
        require(
            row["case"] == case and exact(previous, row["before"]),
            "Incorrect control sequence",
        )
        before = sample(binding, previous)
        goal = (1 - before.features[0], *before.features[1:])
        attempt = model.issue(goal, SLOTS)
        after = step(before, row)
        require(
            attempt and attempt.slot == row["slot"] and attempt.expected == after,
            "Unexpected intervention",
        )
        first = row["after"].copy()
        if case == "missing frame":
            first["pixels"] = None
        if case == "old frame":
            first["pixels"] = previous["pixels"]
        require(exact(first, row["initial"]), "Wrong evidence withheld")
        result = model.observe(
            settled(binding, first), matched=case != "hidden receipt"
        )
        require(
            result == row["early"] and model.pending == attempt, "Premature decision"
        )
        ensure_blocked(model)
        previous = row["fresh"]
        require(
            exact(previous, row["after"])
            and model.observe(sample(binding, previous), matched=True)
            == row["outcome"]
            == "verified"
            and model.issue(goal, SLOTS) is None,
            "Repeated or unresolved effect",
        )

    # A surface frozen at the last frame and an old capture have identical
    # inputs. Keep the conflict unresolved. No assertion about the cause.
    row = data["cases"][1]
    frozen = {"pixels": row["before"]["pixels"], "runtime": row["after"]["runtime"]}
    require(
        exact(frozen, row["initial"]) and settled(binding, frozen) is None,
        "Ambiguous pixels trusted",
    )
    fresh = Body(binding + "/reattached")
    require(
        fresh.observe(after) == "other attachment" and not fresh.effects,
        "Stale binding accepted",
    )
    require(
        fresh.plan(STATES[0], STATES[-1], SLOTS) is None, "Learning survived rebind"
    )


def replay(records):
    accel = records["binding"].split("/")[0]
    binding = f"{accel}/{SOURCE}/{GEN13_SHA}"
    wiring = WIRING[accel]
    require(
        exact(records["schema"], 1)
        and records["binding"] == binding
        and exact(records["slots"], wiring),
        "Unexpected receiver or controls",
    )
    model = Body(binding)
    previous = None
    table, traces = {}, {}
    covered = correct = 0
    for name, states, pin in (("calibration", TRAIN, 2), ("held_out", HELD, 6)):
        for row, (state, slot) in zip(
            records[name], product(states, SLOTS), strict=True
        ):
            before = trial(binding, row, previous, state, pin)
            require(row["slot"] == slot, "Missing intervention")
            previous = after = step(before, row)
            table[state, slot] = after.features
            traces[state, wiring[slot]] = (before, after)
            if name == "calibration":
                model.calibrate(slot, before, after, matched=row["matched"])
            else:
                guess = model.predict(slot, before)
                require(
                    exact(row["prediction"], encode(guess)),
                    "Prediction changed on replay",
                )
                covered += int(guess is not None)
                correct += int(guess == after)

    reached = commands = excess = oracle = static = memory = 0
    for row, (state, goal) in zip(records["goals"], product(HELD, STATES), strict=True):
        require(exact(row["goal"], list(goal)), "Goal changed")
        before = trial(binding, row, previous, state, 6)
        model.observe(before)
        shortest = canonical(state, goal)
        oracle += int(
            simulate(table, state, [wiring.index(i) for i in shortest]) == goal
        )
        static += int(simulate(table, state, shortest) == goal)
        # No training observation starts at this held-out state. A table
        # keyed by the whole state can only accept an already satisfied goal.
        memory += int(state == goal)
        for observation in row["steps"]:
            attempt = model.issue(goal, SLOTS)
            require(
                attempt
                and attempt.slot == observation["slot"]
                and exact(encode(attempt.expected), observation["prediction"]),
                "Plan changed on replay",
            )
            after = step(before, observation)
            result = model.observe(after, matched=observation["matched"])
            require(observation["outcome"] == result, "Outcome changed on replay")
            before = after
            commands += 1
        previous = before
        ok = before.features == goal and before.protected == (6,) and not model.pending
        reached += int(ok)
        if ok:
            excess += len(row["steps"]) - len(shortest)
            require(len(row["steps"]) >= len(shortest), "Impossible shortcut")
    controls(model, records["disturbances"], previous)
    require(exact(records["commands"], 10 + 30 + commands + 3), "Missing command")
    return {
        "accel": accel,
        "tested": 30,
        "predictions": covered,
        "correct": correct,
        "goals": 48,
        "reached": reached,
        "goal_commands": commands,
        "extra_on_success": excess,
        "known_wiring": oracle,
        "fixed_canonical": static,
        "whole_state_memory": memory,
        "receipt_or_frame_delays_resolved": 3,
        "transport_retries": records["transport_retries"],
    }, traces


def reorder(sample, order):
    return replace(sample, features=tuple(sample.features[i] for i in order))


def permute(traces):
    """Replay the measured table. No new boot or new physical wiring."""
    total = correct = goals = reached = 0
    for order in permutations(range(3)):
        data = {
            (state, action): (reorder(b, order), reorder(a, order))
            for (state, action), (b, a) in traces.items()
        }
        for wiring in permutations(SLOTS):
            model = Body(next(iter(data.values()))[0].binding)
            table = {}
            for state, slot in product((*TRAIN, *HELD), SLOTS):
                before, after = data[state, wiring[slot]]
                table[before.features, slot] = after.features
                if state in TRAIN:
                    model.calibrate(slot, before, after, matched=True)
                else:
                    total += 1
                    correct += int(model.predict(slot, before) == after)
            for state, goal in product(HELD, STATES):
                path = model.plan(state, goal, SLOTS)
                goals += 1
                reached += int(
                    path is not None
                    and simulate(table, state, path) == goal
                    and len(path) == len(canonical(state, goal))
                )
    return {
        "held_out": total,
        "correct": correct,
        "goals": goals,
        "shortest_solutions": reached,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--permutations", action="store_true")
    args = parser.parse_args()
    for path in args.paths:
        report, traces = replay(json.loads(path.read_bytes()))
        if args.permutations:
            report["reordered"] = permute(traces)
        print(json.dumps(report, indent=2))
