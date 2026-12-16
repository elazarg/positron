"""Evidence for access to a running Unix world, independently of any shell.

Each term of the contract is derived from a recorded measurement by its own
witness. A term with no measurement is absent and named in `unknown`. The
contract cannot match an absent term, so missing evidence never passes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

from harness.contract import encode
from harness.history import History, checked, correlation_fields, parse
from harness.transcript.replay import validate
from harness.transcript.writer import read_transcript

BOUNDARY = "owner-access/v1"
RIGHTS = (1000, 1000)
# Printable fields only. A noncanonical number would not hash back to the reply.
REPLY = re.compile(rb"([!-~]{1,64}) ([!-~]{1,64}) (0|[1-9][0-9]{0,9}) (0|[1-9][0-9]{0,9})\n")


def expected(world, request, rights=RIGHTS):
    return f"{request} {world} {rights[0]} {rights[1]}\n".encode()


def proof_digest(proof):
    return hashlib.sha256(proof).hexdigest()


def identifier(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{32}", value))


def measure(reply):
    """Split the guest's own answer. A malformed answer measures nothing."""
    match = REPLY.fullmatch(reply)
    if not match:
        return {}
    echo, boot, uid, gid = match.groups()
    return dict(echo=echo.decode("ascii"), boot=boot.decode("ascii"), uid=int(uid), gid=int(gid))


def judge(*checks):
    """One contrary measurement decides. Otherwise every measurement must exist."""
    return False if False in checks else None if None in checks else True


def terms(event, opened):
    """Derive each contract term from its own witness. None means unmeasured.

    authorized        the kernel's peer credential on the requesting socket
    fresh             the guest echoed this request's nonce, and the receiver
                      acknowledged the same answer the supervisor saw
    state_preserved   the launch marker read by guest code, and the same marker
                      read by the supervisor through that process's namespace
    rights_preserved  the numeric user and group the guest reported
    """
    def same(key, value):
        return event[key] == value if key in event else None

    return dict(authorized=judge(same("peer_uid", opened["owner_uid"])),
                fresh=judge(same("echo", event["request"]), same("receipt", event["proof"])),
                state_preserved=judge(same("boot", opened["world"]), same("namespace", opened["world"])),
                rights_preserved=judge(same("uid", opened["uid"]), same("gid", opened["gid"])))


IDENTITY = dict(owner=str, world=str, request=str)
TERMS = dict(authorized=bool, fresh=bool, state_preserved=bool, rights_preserved=bool)
MEASURED = dict(peer_uid=int, echo=str, receipt=str, boot=str, namespace=str, uid=int, gid=int)
FIELDS = {
    "open": dict(owner=str, world=str, budget_ms=int, owner_uid=int, uid=int, gid=int),
    "owner_request": dict(IDENTITY, started_ns=int, received_ns=int),
    "offer_console": dict(IDENTITY, actor=str),
    "refused": dict(IDENTITY, reason=str),
    "owner_timeout": dict(IDENTITY, observed_ns=int),
    "control": dict(IDENTITY, proof=str, client_ns=int, confirmed_ns=int, unknown=str),
    "disconnect": dict(IDENTITY, status=int, observed_ns=int),
    "close": dict(requests=int, confirmed=int),
}
# Present only when the witness produced a value.
OPTIONAL = {"owner_request": dict(peer_uid=int, authenticated=bool), "control": dict(MEASURED, **TERMS)}
VOCABULARY = {kind: fields | OPTIONAL.get(kind, {}) for kind, fields in FIELDS.items()}
# Recordings from before 16 December 2026 state the four terms as constants.
LEGACY = dict(FIELDS, open=dict(owner=str, world=str, budget_ms=int),
              owner_request=dict(IDENTITY, authenticated=bool, started_ns=int, received_ns=int),
              control=dict(IDENTITY, **TERMS, proof=str, client_ns=int, confirmed_ns=int))


def shaped(event, legacy):
    required = (LEGACY if legacy else FIELDS).get(event["kind"])
    if required is None:
        return False
    allowed = required if legacy else VOCABULARY[event["kind"]]
    return ({"kind", *required} <= set(event) <= {"kind", *allowed}
            and all(type(event[k]) is allowed[k] for k in event if k != "kind"))


def check_contract(spec):
    """Validate rules against observations available to the live console."""
    checked(spec)
    if spec["boundary"] != BOUNDARY:
        raise ValueError("Expected owner-access/v1")

    def selector(pattern, vocabulary=VOCABULARY):
        fields = vocabulary.get(pattern["kind"])
        if fields is None:
            raise ValueError(f"Unknown owner event {pattern['kind']!r}")
        for key, test in pattern.items():
            value = test["not"] if isinstance(test, dict) else test
            if key != "kind" and fields.get(key) is not type(value):
                raise ValueError(f"Invalid owner selector {key!r}")
        return fields

    for pattern in spec["forbid"].values():
        selector(pattern, VOCABULARY | {"restore": dict(actor=str)})
    for pattern in spec["assumptions"].values():
        if "actor" in selector(pattern, VOCABULARY | {"witness_lost": {}}):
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


def count(tally, verdict):
    for name, value in verdict.items():
        tally[name]["unknown" if value is None else "held" if value else "failed"] += 1


class Access:
    """One owner, one running world and a separate obligation per request."""

    def __init__(self, directory, log, spec, world, budget_ms, owner_uid, rights=RIGHTS):
        self.log = log
        self.directory = directory
        self.history = History(spec)
        self.world = world
        self.budget_ms = budget_ms
        self.requests = set()
        self.deadlines = {}
        self.confirmed = self.duties = 0
        self.tally = {name: dict(held=0, failed=0, unknown=0) for name in TERMS}
        # The baseline each later measurement is compared with.
        self.opened = dict(kind="open", world=world, budget_ms=budget_ms, owner="launcher",
                           owner_uid=owner_uid, uid=rights[0], gid=rights[1])
        (directory / "contract.json").write_text(encode(spec)+"\n")
        self.record(**self.opened)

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

    def begin(self, request, started_ns, received_ns, peer_uid=None):
        if request in self.requests:
            raise ValueError("Reused access request")
        self.requests.add(request)
        fields = self.fields(request)
        # Only a peer measured to be the launcher opens a duty and a deadline.
        seen = {} if peer_uid is None else dict(peer_uid=peer_uid,
                                                authenticated=peer_uid == self.opened["owner_uid"])
        if seen.get("authenticated"):
            self.duties += 1
            self.deadlines[request] = started_ns + self.budget_ms*1_000_000
        self.record(kind="owner_request", **fields, **seen,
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

    def confirm(self, request, reply, client_ns, now, *, receipt=None, peer_uid=None, namespace=None):
        """Record what each witness measured. Return True only if every term held.

        `reply` is the guest's answer. `receipt` is the digest the receiver
        acknowledged. `peer_uid` is the kernel's credential for the socket.
        `namespace` is the marker the supervisor read through the answering
        process. Pass None for a witness that produced nothing.
        """
        self.tick(now)
        seen = dict(measure(reply), receipt=receipt, peer_uid=peer_uid, namespace=namespace)
        event = dict(kind="control", **self.fields(request), proof=proof_digest(reply),
                     client_ns=client_ns, confirmed_ns=now,
                     **{k: v for k, v in seen.items() if v is not None})
        verdict = terms(event, self.opened)
        event.update({k: v for k, v in verdict.items() if v is not None})
        event["unknown"] = ",".join(sorted(k for k, v in verdict.items() if v is None))
        self.record(**event)
        count(self.tally, verdict)
        if not all(verdict.values()):
            return False
        self.deadlines.pop(request, None)
        self.confirmed += 1
        return True

    def disconnect(self, request, status, now):
        self.tick(now)
        self.deadlines.pop(request, None)
        self.record(kind="disconnect", **self.fields(request), status=status, observed_ns=now)

    def finish(self):
        self.record(kind="close", requests=len(self.requests), confirmed=self.confirmed)
        return assessment(self.history, len(self.requests), self.confirmed, self.tally, self.duties)


def assessment(history, requests, confirmed, tally=None, duties=None):
    """A world that never received an authenticated request proved nothing."""
    summary = history.summary()
    exercised = requests if duties is None else duties
    result = dict(history=summary, requests=requests, confirmed=confirmed,
                  status=summary["status"] if exercised or summary["violations"] else "unknown",
                  coverage="observed" if exercised else "unexercised")
    if tally is not None:
        # Absent for recordings whose terms were stated and not measured.
        result["terms"] = tally
    return result


def replay(spec, events):
    """Recompute each term and timeout from its evidence. Reported values are only compared."""
    check_contract(spec)
    history = History(spec)
    active, seen = {}, set()
    confirmed = duties = 0
    opened = legacy = tally = None
    for event in events:
        history.record(event)
        kind = event["kind"]
        if opened is None:
            legacy = "owner_uid" not in event
        if not shaped(event, legacy):
            raise ValueError("Invalid access event fields")
        if kind == "open":
            opened, world, budget = event, event["world"], event["budget_ms"]
            if (not identifier(world) or not 1 <= budget <= 300_000 or event["owner"] != "launcher"
                    or not legacy and min(event["owner_uid"], event["uid"], event["gid"]) < 0):
                raise ValueError("Invalid access boundary")
            tally = None if legacy else {name: dict(held=0, failed=0, unknown=0) for name in TERMS}
            continue
        if kind == "close":
            if active or encode(event) != encode(dict(kind="close", requests=len(seen), confirmed=confirmed)):
                raise ValueError("Missing console outcome")
            continue
        key = event["request"]
        if not identifier(key) or event["world"] != world or event["owner"] != "launcher":
            raise ValueError("Wrong access identity")
        if kind == "owner_request":
            start, received = event["started_ns"], event["received_ns"]
            if legacy:
                authenticated = event["authenticated"]
                valid = authenticated is True
            else:
                authenticated = event["peer_uid"] == opened["owner_uid"] if "peer_uid" in event else None
                valid = event.get("authenticated") is authenticated
            if key in seen or not 0 < start <= received or not valid:
                raise ValueError("Invalid access request")
            seen.add(key)
            duties += bool(authenticated)
            decision = history.decide(dict(kind="offer_console", actor="controller",
                                           request=key, owner="launcher", world=world))
            # No duty and no deadline without a measured owner.
            active[key] = dict(last=received, received=received, decision=decision,
                               due=start+budget*1_000_000 if authenticated else None,
                               offered=False, late=False, answered=False, confirmed=False)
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
        now = event["confirmed_ns" if kind == "control" else "observed_ns"]
        if now < state["last"] or not state["offered"]:
            raise ValueError("Invalid access ordering")
        overdue = state["due"] is not None and now > state["due"]
        if kind == "owner_timeout":
            if not overdue or state["late"] or state["confirmed"]:
                raise ValueError("Spurious access timeout")
            state["late"] = True
        elif kind in ("control", "disconnect"):
            if not state["confirmed"] and overdue != state["late"]:
                raise ValueError("Missing timeout")
            if kind == "control":
                if (state["answered"] or state["decision"] != "permitted"
                        or not state["received"] <= event["client_ns"] <= now):
                    raise ValueError("Invalid fresh control receipt")
                if legacy:
                    held = (event["proof"] == proof_digest(expected(world, key))
                            and all(event[k] is True for k in TERMS))
                    if not held:
                        raise ValueError("Invalid fresh control receipt")
                else:
                    verdict = terms(event, opened)
                    answer = [event.get(k) for k in ("echo", "boot", "uid", "gid")]
                    if (any(event.get(k) is not v for k, v in verdict.items())
                            or event["unknown"] != ",".join(sorted(k for k, v in verdict.items() if v is None))
                            or None in answer and answer != [None]*4
                            or None not in answer and event["proof"] != proof_digest(
                                "{} {} {} {}\n".format(*answer).encode())):
                        raise ValueError("Control terms disagree with their measurements")
                    count(tally, verdict)
                    held = all(verdict.values())
                state["answered"] = True
                if held:
                    state["confirmed"] = True
                    confirmed += 1
            else:
                del active[key]
        else:
            raise ValueError("Unknown access event")
        state["last"] = now
    if not history.closed:
        raise ValueError("Incomplete access history")
    return assessment(history, len(seen), confirmed, tally, duties)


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
        reply = receipt.get("reply") if isinstance(receipt, dict) else None
        expected_receipt = dict(request=key, world=control["world"], started_ns=starts[key],
                                client_ns=control["client_ns"], reply=reply)
        # The receiver's stored answer must hash to what it acknowledged.
        # Older recordings kept only the supervisor's digest of that answer.
        claimed = control.get("receipt") if "unknown" in control else control["proof"]
        if (encode(receipt) != encode(expected_receipt) or not isinstance(reply, str)
                or claimed is not None and proof_digest(reply.encode()) != claimed):
            raise ValueError("Receiver evidence disagrees with supervisor")
        seen.add(key)
    if not {k for k, c in controls.items() if all(c.get(t) is True for t in TERMS)} <= seen:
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
    if "terms" not in result:
        print("This recording states its control terms as constants. Authorization and preserved "
              "state were not measured.", file=sys.stderr)
    raise SystemExit(0 if result["status"] == "met" else 1)
