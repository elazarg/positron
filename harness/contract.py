"""Owner-defined evidence requirements for replaceable controllers.

Only the supervisor opens the journal. A worker receives a snapshot and
proposes changes. A witness reports what it measured, independently of the
worker. All counters are local to one implementation generation. A generation
is one running instance of one revision. The same bytes started again are a
new generation only when the readback names a new instance.
"""
from __future__ import annotations

import argparse
import json
import math
import operator
from pathlib import Path
import sqlite3
import time
from contextlib import contextmanager

OPS = {"==": operator.eq, "<=": operator.le, ">=": operator.ge}


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def number(value):
    return type(value) is int or type(value) is float and math.isfinite(value)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def checked(contract):
    """A metric belongs to a named source and a declared observation scope."""
    if not (isinstance(contract, dict) and set(contract) == {"goal", "checks"}
            and text(contract["goal"]) and isinstance(contract["checks"], dict) and contract["checks"]):
        raise ValueError("Expected a goal and named checks")
    required = {"sources", "scope", "coverage", "metric", "op", "target"}
    for name, check in contract["checks"].items():
        if not (text(name) and isinstance(check, dict) and required <= check.keys() <= required | {"max_age_s"}
                and check["scope"] in ("live", "rehearsal")
                and check["coverage"] in ("every", "sample", "witness")
                and isinstance(check["sources"], list) and check["sources"] and all(map(text, check["sources"]))
                and text(check["metric"]) and text(check["op"]) and check["op"] in OPS
                and (number(check["target"]) or type(check["target"]) is bool and check["op"] == "==")
                and ("max_age_s" not in check or number(check["max_age_s"]) and check["max_age_s"] > 0)):
            raise ValueError(f"Invalid check {name!r}")
    return contract


def grade(check, previous, report, when):
    """A positive sample cannot fill an earlier hole in exhaustive coverage."""
    first, last, seen = (report[k] for k in ("first", "last", "seen"))
    if first <= previous.get("through", 0):
        raise ValueError("Overlapping or stale observation")
    all_required = check["coverage"] == "every"
    target = check["target"]
    value = report["metrics"].get(check["metric"])
    known = bool(seen) and (type(value) is bool if type(target) is bool else number(value))
    gap = all_required and (first != previous.get("last", 0) + 1
                            or seen != last - first + 1 or not report["exhaustive"]
                            or not known or previous.get("gap", False))
    witness = check["coverage"] == "witness"
    matches = known and OPS[check["op"]](value, target)
    if (previous.get("status") == "failed" and (all_required or not known)
            or witness and previous.get("status") == "met" and not matches):
        # Retain the actual evidence and its original timestamp. An unknown
        # reading can advance the cursor without erasing a counterexample.
        return dict(previous, through=last, gap=gap)
    if witness:
        status = "met" if matches else "unknown"
    elif known and not matches:
        status = "failed"
    elif gap or not known:
        status = "unknown"
    else:
        status = "met"
    return dict(status=status, source=report["source"], first=first, last=last,
                through=last, seen=seen, gap=gap, observed=when, value=value if known else None)


class Mission:
    """Local supervisor journal. Each transition and its receipt commit together."""

    def __init__(self, path, contract=None, *, clock=time.time, readonly=False):
        self.clock = clock
        if readonly:
            self.db = sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True)
            return
        self.db = sqlite3.connect(path, isolation_level=None)
        try:
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("CREATE TABLE IF NOT EXISTS history "
                            "(seq INTEGER PRIMARY KEY, event TEXT, data TEXT, state TEXT)")
            with self._transaction():
                row = self.db.execute("SELECT state FROM history ORDER BY seq DESC LIMIT 1").fetchone()
                if row is None:
                    state = dict(contract=checked(contract), worker=0, generation=0, revision=None,
                                 pending=None, checks={}, failures={}, change=None, retired={"failed": 0, "unknown": 0, "met": 0})
                    self._append(state, "opened", {})
                elif contract is not None and encode(json.loads(row[0])["contract"]) != encode(checked(contract)):
                    raise ValueError("The owner contract changed. Start a distinct mission.")
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.db.close()

    @contextmanager
    def _transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def _current(self):
        seq, raw = self.db.execute("SELECT seq, state FROM history ORDER BY seq DESC LIMIT 1").fetchone()
        return seq, json.loads(raw)

    def _append(self, state, event, data):
        return self.db.execute("INSERT INTO history(event,data,state) VALUES(?,?,?)",
                               (event, encode(data), encode(state))).lastrowid

    def history(self):
        for seq, event, data in self.db.execute("SELECT seq,event,data FROM history ORDER BY seq"):
            yield dict(seq=seq, event=event, **json.loads(data))

    def view(self):
        seq, state = self._current()
        now = self.clock()
        return dict(seq=seq, as_of=now, **self._assess(state, now))

    @staticmethod
    def _assess(state, now):
        for name, check in state["contract"]["checks"].items():
            result = state["checks"].setdefault(name, {"status": "unknown"})
            if "observed" in result:
                age = now - result["observed"]
                if age < 0 or age > check.get("max_age_s", math.inf):
                    result["stale"] = True
                    if result["status"] == "met":
                        result["status"] = "unknown"
        statuses = {v["status"] for v in state["checks"].values()}
        state["status"] = ("failed" if "failed" in statuses else
                           "unknown" if "unknown" in statuses or state["pending"] else "met")
        return state

    def takeover(self):
        """Fence old proposals. Evidence and unfinished operations survive."""
        with self._transaction():
            _, state = self._current()
            state["worker"] += 1
            self._append(state, "takeover", {"worker": state["worker"]})
            return state["worker"]

    def prepare(self, worker, generation, revision, prediction):
        """Record intent before applying an effect. Never replay it on recovery."""
        if not text(revision) or not text(prediction) or len(prediction) > 2048:
            raise ValueError("Expected a revision and observable prediction")
        with self._transaction():
            seq, state = self._current()
            if (type(worker) is not int or not worker or worker != state["worker"]
                    or type(generation) is not int or generation != state["generation"] or state["pending"]):
                raise ValueError("Stale proposal or unresolved operation")
            state["pending"] = dict(ticket=seq+1, worker=worker, generation=generation,
                                    revision=revision, prediction=prediction)
            return self._append(state, "prepared", state["pending"])

    def _retired(self, instance):
        """Instances already named in a readback. An identity is never issued twice."""
        rows = self.db.execute("SELECT data FROM history WHERE event IN ('applied','diverged','unchanged')")
        return any(json.loads(data).get("instance") == instance for data, in rows)

    def reconcile(self, ticket, actual, receipt, *, instance=None, unexpected=False):
        """The supervisor reads the implementation back before admitting another change.

        `actual` names the code. `instance` names the running thing that
        carries it, such as one launch or one process. Only different code or
        a verified new instance starts a generation. Reading back what was
        already running keeps its evidence, failures and interval cursor, even
        when the proposal named that same code.
        """
        with self._transaction():
            _, state = self._current()
            change = state["pending"]
            now = self.clock()
            if (not change or type(ticket) is not int or ticket != change["ticket"] or not text(receipt)
                    or instance is not None and not text(instance)):
                raise ValueError("Expected a pending ticket and readback receipt")
            known = state.get("instance")
            # Without a known earlier instance there is nothing to tell a
            # relaunch from the same process. That case reads as unchanged.
            relaunched = None not in (instance, known) and instance != known
            if relaunched and self._retired(instance):
                raise ValueError("Retired instance identity. Read the running instance back.")
            fresh = actual != state["revision"] or relaunched
            intended = actual == change["revision"]
            if fresh and (intended or unexpected and text(actual)):
                if state["generation"]:
                    prior = dict(state, pending=None, checks=json.loads(encode(state["checks"])))
                    state["retired"][self._assess(prior, now)["status"]] += 1
                state.update(revision=actual, generation=state["generation"]+1,
                             checks={}, change=change)
                state.pop("instance", None)
                event = "applied" if intended else "diverged"
            elif not fresh:
                event = "unchanged"
            else:
                raise ValueError("Unexpected readback. Reconcile live state first.")
            data = dict(ticket=ticket, generation=state["generation"], revision=actual,
                        receipt=receipt, observed=now)
            if instance is not None:
                # Journals without instance evidence keep their earlier shape.
                state["instance"] = data["instance"] = instance
            state["pending"] = None
            self._append(state, event, data)
            return state["generation"]

    def observe(self, generation, *, scope, source, first, last, seen, metrics, exhaustive=True):
        """A trusted adapter supplies an interval and its sufficient statistics."""
        if (type(generation) is not int or not generation or scope not in ("live", "rehearsal")
                or not text(source) or not isinstance(metrics, dict) or type(exhaustive) is not bool
                or any(type(v) is not int for v in (first, last, seen))
                or not 1 <= first <= last or not 0 <= seen <= last-first+1):
            raise ValueError("Invalid observation interval")
        report = dict(generation=generation, scope=scope, source=source, first=first,
                      last=last, seen=seen, metrics=metrics, exhaustive=exhaustive)
        with self._transaction():
            _, state = self._current()
            if state["generation"] != generation or state["pending"]:
                raise ValueError("Unconfirmed or stale generation")
            now = self.clock()
            matched = []
            for name, check in state["contract"]["checks"].items():
                if check["scope"] != scope or source not in check["sources"]:
                    continue
                result = grade(check, state["checks"].get(name, {}), report, now)
                state["checks"][name] = result
                matched.append(name)
                if result["status"] == "failed" and result["last"] == last:
                    state["failures"][name] = dict(result, generation=generation, revision=state["revision"])
                    if "instance" in state:
                        state["failures"][name]["instance"] = state["instance"]
            self._append(state, "observed", dict(report, matched=matched, observed=now))


def reconstruct(contract, events, snapshots=()):
    """Re-evaluate a portable journal without reissuing any external operation."""
    by_seq = {}
    for view in snapshots:
        by_seq.setdefault(view["seq"], []).append(view)
    now = 0
    with Mission(":memory:", contract, clock=lambda: now) as mission:
        for seq, row in enumerate(events, 1):
            event = row["event"]
            now = row.get("observed", now)
            if event == "opened" and seq == 1:
                pass    # Mission() wrote it. A snapshot of this state is still checked below.
            elif event == "takeover":
                mission.takeover()
            elif event == "prepared":
                mission.prepare(row["worker"], row["generation"], row["revision"], row["prediction"])
            elif event in ("applied", "unchanged", "diverged"):
                mission.reconcile(row["ticket"], row["revision"], row["receipt"],
                                  instance=row.get("instance"), unexpected=event == "diverged")
            elif event == "observed":
                mission.observe(**{k: row[k] for k in ("generation", "scope", "source", "first", "last",
                                                        "seen", "metrics", "exhaustive")})
            else:
                raise ValueError("Unknown mission event")
            for snapshot in by_seq.pop(seq, []):
                now = snapshot["as_of"]
                if encode(mission.view()) != encode(snapshot):
                    raise ValueError(f"Incorrect assessment at mission event {seq}")
        if by_seq or encode(list(mission.history())) != encode(events):
            raise ValueError("Mission history diverged")
        return mission.view()


def main():
    parser = argparse.ArgumentParser(description="Inspect a running or stopped local mission")
    parser.add_argument("journal", type=Path)
    parser.add_argument("--history", action="store_true")
    args = parser.parse_args()
    if not args.journal.is_file():
        parser.error("Choose an existing mission journal")
    with Mission(args.journal, readonly=True) as mission:
        print(json.dumps(list(mission.history()) if args.history else mission.view(), indent=2))


if __name__ == "__main__":
    main()
