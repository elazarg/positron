"""Evidence for access to a running Unix world, independently of any shell."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

from harness.contract import encode
from harness.history import History, checked, correlation_fields, parse
from harness.transcript.replay import validate
from harness.transcript.writer import read_transcript

BOUNDARY = "owner-access/v1"


def expected(world, request):
    return f"{request} {world} 1000 1000\n".encode()


def proof_digest(proof):
    return hashlib.sha256(proof).hexdigest()


def identifier(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{32}", value))


IDENTITY = dict(owner=str, world=str, request=str)
FIELDS = {
    "open": dict(owner=str, world=str, budget_ms=int),
    "owner_request": dict(IDENTITY, authenticated=bool, started_ns=int, received_ns=int),
    "offer_console": dict(IDENTITY, actor=str),
    "refused": dict(IDENTITY, reason=str),
    "owner_timeout": dict(IDENTITY, observed_ns=int),
    "control": dict(IDENTITY, authorized=bool, fresh=bool, state_preserved=bool,
                    rights_preserved=bool, proof=str, client_ns=int, confirmed_ns=int),
    "disconnect": dict(IDENTITY, status=int, observed_ns=int),
    "close": dict(requests=int, confirmed=int),
}


def check_contract(spec):
    """Validate rules against observations available to the live console."""
    checked(spec)
    if spec["boundary"] != BOUNDARY:
        raise ValueError("Expected owner-access/v1")

    def selector(pattern, vocabulary=FIELDS):
        fields = vocabulary.get(pattern["kind"])
        if fields is None:
            raise ValueError(f"Unknown owner event {pattern['kind']!r}")
        for key, test in pattern.items():
            value = test["not"] if isinstance(test, dict) else test
            if key != "kind" and fields.get(key) is not type(value):
                raise ValueError(f"Invalid owner selector {key!r}")
        return fields

    for pattern in spec["forbid"].values():
        selector(pattern, FIELDS | {"restore": dict(actor=str)})
    for pattern in spec["assumptions"].values():
        if "actor" in selector(pattern, FIELDS | {"witness_lost": {}}):
            raise ValueError("An action cannot end an assumption")
    for duty in spec["require"].values():
        after, expect = selector(duty["after"]), selector(duty["expect"])
        if "before" in duty:
            selector(duty["before"])
        for key in correlation_fields(duty):
            if key not in after or after[key] is not expect.get(key):
                raise ValueError(f"Invalid owner correlation field {key!r}")
    for rule in spec["allow"].values():
        action = rule if "kind" in rule else rule["action"]
        selector(action)
        if action["kind"] != "offer_console" or action["actor"] != "controller":
            raise ValueError("Unsupported owner action")


class Access:
    """One owner, one running world and a separate obligation per request."""

    def __init__(self, directory, log, spec, world, budget_ms):
        self.log = log
        self.directory = directory
        self.history = History(spec)
        self.world = world
        self.budget_ms = budget_ms
        self.requests = set()
        self.deadlines = {}
        self.confirmed = 0
        (directory / "contract.json").write_text(encode(spec)+"\n")
        self.record(kind="open", world=world, budget_ms=budget_ms, owner="launcher")

    def record(self, **event):
        self.history.record(event)
        try:
            with (self.directory / "history.jsonl").open("a") as out:
                print(encode(event), file=out)
            self.log.note("Owner access", source="controller", state=event,
                          message=f"Access · {event['kind']}")
        except OSError as exc:
            raise RuntimeError("Lost owner access journal") from exc

    def fields(self, request):
        return dict(owner="launcher", world=self.world, request=request)

    def begin(self, request, started_ns, received_ns):
        if request in self.requests:
            raise ValueError("Reused access request")
        self.requests.add(request)
        self.deadlines[request] = started_ns + self.budget_ms*1_000_000
        fields = self.fields(request)
        self.record(kind="owner_request", **fields, authenticated=True,
                    started_ns=started_ns, received_ns=received_ns)
        action = dict(kind="offer_console", actor="controller", **fields)
        decision = self.history.decide(action)
        if decision != "permitted":
            self.record(kind="refused", reason=decision, **fields)
            return False
        self.record(**action)
        return True

    def tick(self, now):
        for request, deadline in list(self.deadlines.items()):
            if now > deadline:
                self.record(kind="owner_timeout", **self.fields(request), observed_ns=now)
                del self.deadlines[request]

    def confirm(self, request, proof, client_ns, now):
        self.tick(now)
        if proof != expected(self.world, request):
            raise ValueError("Unexpected guest identity")
        self.record(kind="control", **self.fields(request), fresh=True, authorized=True,
                    state_preserved=True, rights_preserved=True, proof=proof_digest(proof),
                    client_ns=client_ns, confirmed_ns=now)
        self.deadlines.pop(request, None)
        self.confirmed += 1

    def disconnect(self, request, status, now):
        self.tick(now)
        self.deadlines.pop(request, None)
        self.record(kind="disconnect", **self.fields(request), status=status, observed_ns=now)

    def finish(self):
        self.record(kind="close", requests=len(self.requests), confirmed=self.confirmed)
        return assessment(self.history, len(self.requests), self.confirmed)


def assessment(history, requests, confirmed):
    summary = history.summary()
    return dict(history=summary, requests=requests, confirmed=confirmed,
                status=summary["status"] if requests or summary["violations"] else "unknown",
                coverage="observed" if requests else "unexercised")


def replay(spec, events):
    """Check evidence independently of reported booleans and timeout events."""
    check_contract(spec)
    history = History(spec)
    active, seen = {}, set()
    confirmed = 0
    for event in events:
        history.record(event)
        kind = event["kind"]
        fields = FIELDS.get(kind)
        if (fields is None or set(event) != {"kind", *fields}
                or any(type(event[k]) is not t for k, t in fields.items())):
            raise ValueError("Invalid access event fields")
        if kind == "open":
            world = event.get("world")
            budget = event.get("budget_ms")
            if (not identifier(world) or type(budget) is not int or not 1 <= budget <= 300_000
                    or event.get("owner") != "launcher"):
                raise ValueError("Invalid access boundary")
            continue
        if kind == "close":
            if active or encode(event) != encode(dict(kind="close", requests=len(seen), confirmed=confirmed)):
                raise ValueError("Missing console outcome")
            continue
        key = event.get("request")
        if (not identifier(key) or event.get("world") != world or event.get("owner") != "launcher"):
            raise ValueError("Wrong access identity")
        if kind == "owner_request":
            start, received = event.get("started_ns"), event.get("received_ns")
            if (key in seen or type(start) is not int or type(received) is not int
                    or not 0 < start <= received or event.get("authenticated") is not True):
                raise ValueError("Invalid access request")
            seen.add(key)
            decision = history.decide(dict(kind="offer_console", actor="controller",
                                           request=key, owner="launcher", world=world))
            active[key] = dict(last=received, received=received, due=start+budget*1_000_000,
                               decision=decision, offered=False, late=False, confirmed=False)
            continue
        if key not in active:
            raise ValueError("No active request")
        state = active[key]
        if kind in ("offer_console", "refused"):
            permitted = state["decision"] == "permitted"
            if (state["offered"] or (kind == "offer_console") != permitted
                    or permitted and event["actor"] != "controller"
                    or not permitted and event["reason"] != state["decision"]):
                raise ValueError("Invalid console offer")
            state["offered"] = True
            continue
        now = event.get("confirmed_ns" if kind == "control" else "observed_ns")
        if type(now) is not int or now < state["last"] or not state["offered"]:
            raise ValueError("Invalid access ordering")
        if kind == "owner_timeout":
            if now <= state["due"] or state["late"] or state["confirmed"]:
                raise ValueError("Spurious access timeout")
            state["late"] = True
        elif kind in ("control", "disconnect"):
            if not state["confirmed"] and (now > state["due"]) != state["late"]:
                raise ValueError("Missing timeout")
            if kind == "control":
                client = event.get("client_ns")
                if (state["confirmed"] or state["decision"] != "permitted" or not state["received"] <= client <= now
                        or event.get("proof") != proof_digest(expected(world, key))
                        or any(event.get(k) is not True for k in
                               ("fresh", "authorized", "state_preserved", "rights_preserved"))):
                    raise ValueError("Invalid fresh control receipt")
                state["confirmed"] = True
                confirmed += 1
            else:
                if type(event.get("status")) is not int:
                    raise ValueError("Invalid console termination")
                del active[key]
        else:
            raise ValueError("Unknown access event")
        state["last"] = now
    if not history.closed:
        raise ValueError("Incomplete access history")
    return assessment(history, len(seen), confirmed)


def check_receiver(directory, events):
    """Reconcile client observations against the independently timed confirmations."""
    starts = {e["request"]: e["started_ns"] for e in events if e["kind"] == "owner_request"}
    controls = {e["request"]: e for e in events if e["kind"] == "control"}
    seen = set()
    for path in (directory / "receipts").glob("*.json"):
        key = path.stem
        if key not in starts:
            raise ValueError("Receiver has an unrecorded request")
        receipt = parse(path.read_text())
        control = controls.get(key)
        if control is None:
            # A client can die between recording the response and sending
            # the acknowledgement. Never upgrade that gap into success.
            continue
        expected_receipt = dict(request=key, world=control["world"], started_ns=starts[key],
                                client_ns=control["client_ns"],
                                reply=expected(control["world"], key).decode("ascii"))
        if encode(receipt) != encode(expected_receipt):
            raise ValueError("Receiver evidence disagrees with supervisor")
        seen.add(key)
    if seen != set(controls):
        raise ValueError("Missing receiver evidence")


def verify(directory, spec):
    from .identity import IMAGE_HASH

    transcript = str(directory / "transcript.jsonl")
    errors = validate(transcript)
    if errors:
        raise ValueError(errors[0])
    events = [parse(line) for line in (directory / "history.jsonl").read_text().splitlines()]
    notes = [r.args for r in read_transcript(transcript, tolerant=False) if r.dir == "note"]
    receipts = [r["state"] for r in notes if r.get("text") == "Owner access"]
    ends = [r for r in notes if r.get("text") == "Unix session ended"]
    result = replay(spec, events)
    check_receiver(directory, events)
    session = parse((directory / "session.json").read_text())
    descriptor = parse((directory / "owner.json").read_text())
    if (encode(descriptor) != encode(dict(world=events[0]["world"], budget_ms=events[0]["budget_ms"]))
            or encode(spec) != encode(parse((directory / "contract.json").read_text()))
            or encode(events) != encode(receipts) or session.pop("transcript_errors") != []
            or encode(ends) != encode([dict(session, text="Unix session ended")])
            or session["image_sha256"] != IMAGE_HASH or session["changes"] != []
            or session["exit_status"] != (0 if result["status"] == "met" else 125)
            or encode(result) != encode(session["access"])):
        raise ValueError("Access receipts disagree")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify owner access to a Unix world")
    parser.add_argument("contract", type=Path)
    parser.add_argument("session", type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.session, parse(args.contract.read_text()))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["status"] == "met" else 1)
