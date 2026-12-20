"""Recheck recorded latencies and compare alternative scopes of local decisions."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import combinations
from pathlib import Path

from bench import ganglion, wifi_rates

RESULTS = Path(__file__).resolve().parents[1] / "results"
DEADLINE = 50_000
DEVICES = ("pointer", "surface", "store")
NEED = {
    "move": ("pointer",),
    "pin": ("pointer", "surface"),
    "copy": ("surface", "store"),
    "release": ("pointer", "store"),
}


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def timing(latencies):
    check(len(latencies) == ganglion.COUNT, "Incomplete edit series")
    return {
        "late": sum(x >= DEADLINE for x in latencies),
        "p95_us": sorted(latencies)[(95 * len(latencies) - 1) // 100],
    }


def replay(record, trips):
    baseline = ganglion.score(record)
    check(all(baseline["checks"].values()), "Failed dashboard evidence")
    check(
        len(trips) == 40 and all(type(t) is int and t > 0 for t in trips),
        "Bad trip series",
    )
    col = record["columns"].index("latency_us")
    local = [r[col] for r in record["trace"][ganglion.WARM :]]
    no_wait = timing(local)
    check(all(no_wait[k] == baseline[k] for k in no_wait), "Baseline mismatch")
    offsets = [
        timing([us + trips[(i + shift) % len(trips)] for i, us in enumerate(local)])
        for shift in range(len(trips))
    ]
    return {
        "no_wait": no_wait,
        "round_trip": {
            k: [min(r[k] for r in offsets), max(r[k] for r in offsets)] for k in no_wait
        },
        "offsets": offsets,
    }


@dataclass(frozen=True)
class Device:
    interface: int = 1
    attachment: int = 1
    revision: int = 1
    idle: bool = True


@dataclass(frozen=True)
class Proposal:
    request: str
    via: str
    evidence: tuple[tuple[str, Device], ...]


# Each entry is a set of observations available to one local decision.
# The peer case permits direct delivery to the relevant effect owner.
LEAVES = tuple((d,) for d in DEVICES)
PAIRS = tuple(combinations(DEVICES, 2))
PLACEMENTS = {
    "parent": (),
    "leaves": LEAVES,
    **{"+".join(pair): (*LEAVES, pair) for pair in PAIRS},
    "peers": (*LEAVES, *PAIRS),
    "local_all": (DEVICES,),
}


class Trial:
    """One serialized effect owner per operation. No physical operation is issued."""

    def __init__(self, placement):
        self.local = PLACEMENTS[placement]
        self.parent = False
        self.devices = {d: Device() for d in DEVICES}
        self.effects = {}
        self.usb = None

    def observe(self, request):
        return tuple((d, self.devices[d]) for d in NEED[request])

    def propose(self, request):
        evidence = self.observe(request)
        if any(d.interface != 1 for _, d in evidence):
            return None
        if request == "release" and any(not d.idle for _, d in evidence):
            return None
        for group in self.local:
            if set(NEED[request]) <= set(group):
                return Proposal(request, "+".join(group), evidence)
        if self.parent:
            return Proposal(request, "parent", evidence)
        return None

    def grant(self, claimant):
        if self.usb is not None:
            return False
        self.usb = claimant
        return True

    def apply(self, proposal):
        if proposal is None or proposal.request in self.effects:
            return False
        if proposal != self.propose(proposal.request):
            return False
        if proposal.request == "release" and not self.grant("maintenance"):
            return False
        self.effects[proposal.request] = proposal.via
        return True


def coordination(placement):
    trial = Trial(placement)
    # Interrupt an in-flight turn that previously had enough information.
    trial.parent = True
    old = trial.propose("copy")
    check(old is not None, "Missing positive control")
    store = trial.devices["store"]
    trial.devices["store"] = replace(store, attachment=2)
    check(not trial.apply(old), "Accepted old attachment")
    again = trial.propose("copy")
    check(again is not None, "Same interface did not rebind")
    trial.devices["store"] = replace(store, attachment=2, interface=2)
    check(not trial.apply(again) and trial.propose("copy") is None, "Unknown interface")
    trial.devices["store"] = replace(store, attachment=3)
    trial.devices["pointer"] = replace(Device(), idle=False)
    check(trial.propose("release") is None, "Busy mouse")
    trial.devices["pointer"] = Device()
    pending = trial.propose("release")
    check(pending and trial.grant("transfer"), "Missing competition")
    check(not trial.apply(pending) and trial.usb == "transfer", "Double grant")
    trial.usb = None
    trial.parent = False
    for request in NEED:
        trial.apply(trial.propose(request))
    during = list(trial.effects)
    trial.parent = True
    for request in NEED:
        proposal = trial.propose(request)
        trial.apply(proposal)
        check(not trial.apply(proposal), "Duplicate effect")
    check(
        set(trial.effects) == set(NEED) and trial.usb == "maintenance", "Lost request"
    )
    return {"while_stalled": during, "after_recovery": trial.effects}


def run():
    sources = {}

    def load(path):
        raw = (RESULTS / path).read_bytes()
        sources[path] = sha256(raw).hexdigest()
        return json.loads(raw)

    linked = load("x86-touch/wifi-linked-physical.json")
    rates = wifi_rates.linked_rates(linked)
    trips = [
        t[0]
        for row in linked["runs"]
        if row["mode"] == "linked"
        for t in row["load"]["join"]["series"]["times_us"]
    ]
    check(rates["objects"] == len(trips) == 40, "Incomplete link evidence")
    rows = {}
    for platform in ("kvm", "tcg"):
        for arm in ("fixed", "cleared", "retained"):
            key = f"{platform}-{arm}"
            record = load(f"ganglion/{key}.json")
            check(
                record["arm"] == arm and record["platform"] == platform, "Wrong trace"
            )
            rows[key] = replay(record, trips)
    return {
        "v": 1,
        "source_sha256": sources,
        "deadline_us": DEADLINE,
        "challenge_us": trips,
        "timing": rows,
        "scope": {name: coordination(name) for name in PLACEMENTS},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path)
    args = parser.parse_args()
    result = run()
    if args.check:
        check(result == json.loads(args.check.read_text()), "Replay differs")
    else:
        print(json.dumps(result, indent=2))
