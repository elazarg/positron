"""Bind a finite-history contract to the Unix world's pinned-image loader."""
import argparse
import errno
import hashlib
import json
import re
from pathlib import Path

from harness.contract import encode
from harness.history import History, checked, correlation_fields, parse
from harness.transcript.replay import validate
from harness.transcript.writer import read_transcript
from .machine import code_pages, expected_text

IMAGE_HASH = "659d3048d0849dcd03308ece5214c896f657dde1c76ab7a30e9727e3ed8d309b"
TEXT_HASH = "de38519aeeb408dc4a2cc12f9b556f708b5e088ae3393f7a6172698a25f7503c"


# Fixed observation vocabulary. A typo in a prohibition must not produce
# a vacuous pass. Only the loader can receive an actionable grant here.
FIELDS = {
    "open": dict(text_sha256=str),
    "image": dict(actor=str, phase=str, pid=int, instance=int, format=str, sha256=str),
    "fork": dict(pid=int, parent=int, instance=int),
    "dispatch": dict(pid=int, instance=int),
    "retire": dict(pid=int, instance=int, text_sha256=str, intact=bool),
    "fault": dict(pid=int, cause=int),
    "refused": dict(pid=int, reason=str),
    "close": dict(exit_status=int),
}


def check_spec(spec):
    spec = checked(spec)
    if spec["boundary"] != "unix-images/v1":
        raise ValueError("Expected the unix-images/v1 boundary")

    def selector(pattern, vocabulary=FIELDS):
        kind = pattern["kind"]
        if kind not in vocabulary:
            raise ValueError(f"Unknown Unix event {kind!r}")
        for field, test in pattern.items():
            value = test["not"] if isinstance(test, dict) else test
            if field != "kind" and type(value) is not vocabulary[kind].get(field):
                raise ValueError(f"Invalid Unix selector {kind}.{field}")
        return vocabulary[kind]

    # Response substitution is excluded at launch. Owners can also name
    # that prohibition explicitly when asking about a proposed action.
    for pattern in spec["forbid"].values():
        selector(pattern, FIELDS | {"substitute": dict(actor=str)})
    for pattern in spec["assumptions"].values():
        if "actor" in selector(pattern):
            raise ValueError("An action cannot end a Unix assumption")
    for grant in spec["allow"].values():
        action = grant if "kind" in grant else grant["action"]
        selector(action)
        if action["kind"] != "image" or action["actor"] != "loader":
            raise ValueError("Only the image loader can receive a Unix grant")
        if "kind" not in grant:
            duty = spec["require"][grant["during"]]
            if any(key not in FIELDS["image"] for key in correlation_fields(duty)):
                raise ValueError("Grant requires fields unavailable to the loader")
    for duty in spec["require"].values():
        after, expect = selector(duty["after"]), selector(duty["expect"])
        if "before" in duty:
            selector(duty["before"])
        for key in correlation_fields(duty):
            if key not in after or after[key] is not expect.get(key):
                raise ValueError(f"Incompatible Unix correlation field {key!r}")
    return spec


class ImageContract:
    """This adapter can narrow the pinned user image, never add more images."""

    def __init__(self, spec, binary, image, directory: Path, log):
        self.history = History(check_spec(spec))
        self.digest = hashlib.sha256(binary).hexdigest()
        if self.digest != IMAGE_HASH:
            raise ValueError("Unexpected initial image")
        self.pages = code_pages(image)
        self.expected = expected_text(image, self.pages)
        if self.expected != TEXT_HASH:
            raise ValueError("Unexpected executable pages")
        self.size = len(binary)
        self.log = log
        self.path = directory / "history.jsonl"
        (directory/"contract.json").write_text(encode(spec)+"\n")
        self.record(kind="open", text_sha256=self.expected)

    def record(self, **event):
        self.history.record(event)
        try:
            with self.path.open("a") as out:
                print(encode(event), file=out)
            self.log.note("Unix contract event", source="controller", state=event,
                          message=f"Contract · {event['kind']}")
        except OSError as exc:
            # The syscall path must never translate a journal failure into a
            # guest errno and continue with an unrecorded image replacement.
            raise ValueError("Cannot record Unix contract event") from exc

    def admission(self, node, pid, phase):
        if node.size != self.size:
            self.record(kind="refused", pid=pid, reason="size")
            raise OSError(errno.EACCES, "Unexpected image size")
        key = hashlib.sha256(node.read(0, node.size)).hexdigest()
        action = dict(kind="image", actor="loader", phase=phase, pid=pid, sha256=key,
                      format="elf", instance=self.history.seq+1)
        decision = self.history.decide(action)
        if key != self.digest or decision != "permitted":
            self.record(kind="refused", pid=pid, reason=decision if key == self.digest else "identity")
            raise OSError(errno.EACCES, "Image admission refused")
        return action

    def retire(self, task, digest):
        self.record(kind="retire", pid=task.pid, instance=task.instance,
                    text_sha256=digest, intact=digest == self.expected)

    def finish(self, status):
        self.record(kind="close", exit_status=status)
        return self.history.summary()


def replay(spec, events, session):
    """Reconstruct image lifetimes from trusted receipts, without a machine."""
    history = History(check_spec(spec))
    active, waiting = {}, set()
    launches = []
    forks = 0
    for seq, event in enumerate(events, 1):
        history.record(event)
        kind = event["kind"]
        fields = FIELDS.get(kind)
        if (fields is None or set(event) != {"kind", *fields}
                or any(type(event[k]) is not t for k, t in fields.items())):
            raise ValueError(f"Invalid Unix event fields at {seq}")
        pid = event.get("pid")
        instance = event.get("instance")
        if kind == "open":
            valid = event["text_sha256"] == TEXT_HASH
        elif kind == "close":
            valid = (not active and launches == ["catalog", "shell"]
                     and event["exit_status"] == session["exit_status"])
        elif pid <= 0:
            valid = False
        elif kind == "image":
            phase = event.get("phase")
            if phase in ("catalog", "shell"):
                launches.append(phase)
                valid = pid == 1 and not active
            else:
                valid = phase == "exec" and pid in active.values()
            valid = (valid and instance == seq and event.get("sha256") == IMAGE_HASH
                     and event.get("actor") == "loader" and event.get("format") == "elf")
            active[seq] = pid
            waiting.add(seq)
        elif kind == "fork":
            forks += 1
            valid = instance == seq and pid not in active.values() and event["parent"] in active.values()
            active[seq] = pid
        elif kind == "dispatch":
            valid = active.get(instance) == pid and instance in waiting
            waiting.discard(instance)
        elif kind == "retire":
            digest = event.get("text_sha256")
            valid = (active.pop(instance, None) == pid
                     and re.fullmatch("[a-f0-9]{64}", digest)
                     and event.get("intact") is (digest == TEXT_HASH))
        elif kind == "refused":
            valid = (pid in active.values() and event.get("reason") in
                     ("size", "identity", "unspecified", "forbidden", "outside"))
        elif kind == "fault":
            valid = pid in active.values()
        else:
            valid = False
        if not valid:
            raise ValueError(f"Invalid Unix image event {seq}")
    if not history.closed or forks != session["forks"]:
        raise ValueError("Incomplete Unix history")
    return history.summary()


def verify(directory: Path, spec):
    """Check one completed session against a separately supplied owner contract."""
    transcript = str(directory / "transcript.jsonl")
    problems = validate(transcript)
    if problems:
        raise ValueError(problems[0])
    records = read_transcript(transcript, tolerant=False)
    notes = [r.args for r in records if r.dir == "note" and r.name == "note"]
    receipts = [r["state"] for r in notes if r.get("text") == "Unix contract event"]
    ends = [r for r in notes if r.get("text") == "Unix session ended"]
    events = [parse(line) for line in (directory / "history.jsonl").read_text().splitlines()]
    session = parse((directory / "session.json").read_text())
    if (encode(spec) != encode(parse((directory / "contract.json").read_text()))
            or encode(events) != encode(receipts) or session.pop("transcript_errors") != []
            or encode(ends) != encode([dict(session, text="Unix session ended")])
            or session["image_sha256"] != IMAGE_HASH or session["changes"] != []):
        raise ValueError("Inconsistent Unix contract, transcript or session")
    result = replay(spec, events, session)
    if encode(result) != encode(session["history"]):
        raise ValueError("Unix history verdict disagrees with replay")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify a completed Unix image history")
    parser.add_argument("contract", type=Path)
    parser.add_argument("session", type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.session, parse(args.contract.read_text()))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["status"] == "met" else 1)
