"""Finite histories of observable events under an owner's contract.

The adapter decides where events come from and where to check an action.
This evaluator neither intercepts the world nor executes proposed actions.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from harness.contract import encode, text

FORMAT = "history/v1"


def parse(raw):
    """Never let a duplicate rule or field silently override an earlier one."""
    def unique(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"Duplicate field {k!r}")
            obj[k] = v
        return obj

    return json.loads(raw, object_pairs_hook=unique)


def scalar(value):
    return type(value) in (int, str, bool)


def pattern(obj):
    return (isinstance(obj, dict) and text(obj.get("kind"))
            and all(text(k) and (scalar(v) or isinstance(v, dict) and set(v) == {"not"}
                                and scalar(v["not"])) for k, v in obj.items()))


def correlation_fields(rule):
    same = rule.get("same", [])
    return [same] if isinstance(same, str) else same


def valid_keys(rule):
    names = correlation_fields(rule)
    return ("same" not in rule or isinstance(names, list) and bool(names)
            and all(map(text, names)) and len(names) == len(set(names)))


def checked(spec):
    keys = {"format", "goal", "boundary", "assumptions", "forbid", "allow", "require"}
    if (not isinstance(spec, dict) or set(spec) != keys or spec["format"] != FORMAT
            or not text(spec["goal"]) or not text(spec["boundary"])):
        raise ValueError("Expected a history/v1 contract with a goal and a boundary")
    for section in ("assumptions", "forbid", "allow", "require"):
        rules = spec[section]
        if not isinstance(rules, dict) or not all(map(text, rules)):
            raise ValueError(f"Expected named rules in {section}")
        for name, rule in rules.items():
            if section == "require":
                valid = (isinstance(rule, dict)
                         and {"after", "expect"} <= rule.keys() <= {"after", "expect", "before", "same"}
                         and pattern(rule["after"]) and pattern(rule["expect"])
                         and ("before" not in rule or pattern(rule["before"]))
                         and valid_keys(rule))
            elif section == "allow":
                conditional = isinstance(rule, dict) and set(rule) == {"during", "action"}
                action = rule["action"] if conditional else rule
                valid = (pattern(action) and text(action.get("actor"))
                         and action["kind"] not in ("open", "close")
                         and (not conditional or text(rule["during"])
                              and isinstance(spec["require"], dict) and rule["during"] in spec["require"]))
            else:
                valid = pattern(rule) and (section != "assumptions" or "actor" not in rule)
            if not valid:
                raise ValueError(f"Invalid rule {section}.{name}")
    return deepcopy(spec)


def equal(a, b):
    # Do not let a JSON boolean stand in for an integer.
    return type(a) is type(b) and a == b


def matches(event, selector):
    for field, expected in selector.items():
        if field not in event:
            return False
        if isinstance(expected, dict):
            if equal(event[field], expected["not"]):
                return False
        elif not equal(event[field], expected):
            return False
    return True


def fact(event):
    if not pattern(event) or not all(map(scalar, event.values())):
        raise ValueError("Expected a flat event with a kind and scalar fields")
    if "actor" in event and not text(event["actor"]):
        raise ValueError("An action needs a named actor")


class History:
    """Monitor one finite session. A closed history cannot be reopened."""

    def __init__(self, contract):
        self.spec = checked(contract)
        self.digest = hashlib.sha256(encode(self.spec).encode()).hexdigest()
        self.seq = 0
        self.pending = []
        self.failures = []
        self.lost = []
        self.closed = False

    def rules(self, section, event):
        return [k for k, v in self.spec[section].items() if matches(event, v)]

    def grants(self, action, rule):
        if "kind" in rule:
            return matches(action, rule)
        if not matches(action, rule["action"]):
            return False
        name = rule["during"]
        return any(d["rule"] == name and matches(action, d["bindings"]) for d in self.pending)

    def decide(self, action):
        """Query authority without advancing history or asserting an effect."""
        fact(action)
        if "actor" not in action or action["kind"] in ("open", "close"):
            raise ValueError("Expected an action with an actor")
        if self.closed or not self.seq:
            raise ValueError("No active session")
        if self.lost:
            return "outside"
        if self.rules("forbid", action):
            return "forbidden"
        if any(self.grants(action, rule) for rule in self.spec["allow"].values()):
            return "permitted"
        return "unspecified"

    def record(self, event):
        """Record an actual fact, even if the actor lacked permission."""
        fact(event)
        kind = event["kind"]
        if self.closed or (kind == "open") != (self.seq == 0):
            raise ValueError("Expected one open, a history and one close")
        if kind in ("open", "close") and "actor" in event:
            raise ValueError("Session boundaries are observations")
        opening = []
        for name, rule in self.spec["require"].items():
            if matches(event, rule["after"]):
                if any(k not in event for k in correlation_fields(rule)):
                    raise ValueError("Missing obligation correlation field")
                opening.append(dict(rule=name, opened=self.seq+1,
                                    bindings={k: event[k] for k in correlation_fields(rule)}))
        decision = self.decide(event) if "actor" in event else None
        self.seq += 1
        self.closed = kind == "close"
        if self.lost:
            return
        if decision is None:
            for name in self.rules("assumptions", event):
                self.lost.append(dict(at=self.seq, rule=name))
        if self.lost:
            return
        for name in self.rules("forbid", event):
            self.failures.append(dict(at=self.seq, reason="forbidden", rule=name))
        if decision == "unspecified":
            self.failures.append(dict(at=self.seq, reason="no grant", actor=event["actor"]))

        # A boundary is exclusive. Each response discharges at most one
        # instance of a given duty, even when multiple requests share a key.
        remaining, satisfied = [], set()
        for duty in self.pending:
            name = duty["rule"]
            rule = self.spec["require"][name]
            if "before" in rule and matches(event, rule["before"]):
                self.failures.append(dict(duty, at=self.seq, reason="deadline"))
            elif (name not in satisfied and matches(event, rule["expect"])
                  and matches(event, duty["bindings"])):
                satisfied.add(name)
            else:
                remaining.append(duty)
        self.pending = remaining + opening
        if self.closed:
            self.failures.extend(dict(d, at=self.seq, reason="unfulfilled") for d in self.pending)
            self.pending.clear()

    def summary(self):
        status = ("unstarted" if not self.seq else "violated" if self.failures else "outside" if self.lost else
                  "met" if self.closed else "pending" if self.pending else "open")
        return dict(contract=self.digest, events=self.seq, status=status, closed=self.closed,
                    pending=deepcopy(self.pending), violations=deepcopy(self.failures),
                    assumptions_lost=deepcopy(self.lost))

    def report(self, mission, generation, *, scope):
        """Publish one completed trace as one opportunity to the evidence layer."""
        if not self.closed:
            raise ValueError("Incomplete history")
        status = self.summary()["status"]
        mission.observe(generation, scope=scope, source=self.digest, first=1, last=1,
                        seen=int(status != "outside"), metrics={"accepted": status == "met"})


def evaluate(contract, events):
    history = History(contract)
    for event in events:
        history.record(event)
    return history.summary()


def main():
    parser = argparse.ArgumentParser(description="Evaluate JSONL facts without executing actions")
    parser.add_argument("contract", type=Path)
    parser.add_argument("events", type=Path)
    parser.add_argument("--ask", type=parse, help="Query authority at the end of an open prefix")
    args = parser.parse_args()
    try:
        history = History(parse(args.contract.read_text()))
        with args.events.open() as stream:
            for line in stream:
                history.record(parse(line))
        result = history.summary()
        if args.ask is not None:
            result["decision"] = history.decide(args.ask)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
