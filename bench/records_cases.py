"""The record-service trials, written once and run on two rigs.

A case is a script over a `Rig`: boot the service on a disk, drive the
independent client, inject one fault, cut the power, boot again with fresh RAM
on the same disk, and read everything back. The script never looks at the
client's private log. It records what it did in a timeline, and the verdict is
computed afterwards by `bench.records_verdict` from the log, the timeline and
an offline scan of the final image.

`ModelRig` runs a case against the host model in `bench.records_model`; it
needs no machine and is what the unit tests use. `bench.records.LiveRig` runs
the same script against the guest in QEMU.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from bench import records_verdict as verdict
from bench.record_client import (
    ClientLog, Closed, Engine, read_log, record_bytes, record_id,
)
from bench.records_model import Service
from harness.devices import record_format as rf
from harness.devices.faultdisk import FaultDisk, Held

#: Where a put's four device requests can be cut. `rule` is matched against
#: counters that start when the put is sent: write 0 is the record, flush 0
#: makes it durable, write 1 is the commit marker, flush 1 makes that durable.
CUTS: dict[str, dict[str, Any] | None] = {
    "before-record-write": {"op": "write", "index": 0, "action": "hold", "when": "before"},
    "before-first-flush": {"op": "flush", "index": 0, "action": "hold", "when": "before"},
    "after-first-flush": {"op": "flush", "index": 0, "action": "hold", "when": "after"},
    "before-commit-write": {"op": "write", "index": 1, "action": "hold", "when": "before"},
    "before-second-flush": {"op": "flush", "index": 1, "action": "hold", "when": "before"},
    "after-second-flush-before-delivery": {"op": "flush", "index": 1, "action": "hold", "when": "after"},
    "after-acknowledgement": None,
}

#: A failed request, and what the service must then say. Up to the first
#: flush no commit marker exists, so the failure is definite. From the commit
#: marker on, the service cannot know what the medium holds.
FAULTS: dict[str, tuple[dict[str, Any], list[str]]] = {
    "record-write": ({"op": "write", "index": 0, "action": "error"}, ["failed"]),
    "first-flush": ({"op": "flush", "index": 0, "action": "error"}, ["failed"]),
    "commit-write": ({"op": "write", "index": 1, "action": "error"}, ["uncertain"]),
    "second-flush": ({"op": "flush", "index": 1, "action": "error"}, ["uncertain"]),
}

DAMAGE = ("hole", "corrupt-record", "duplicate-id", "misplaced", "blank", "bad-superblock")

DURABLE = [verdict.RETRIEVABLE, verdict.RECEIPTS, verdict.ONE_COMMIT, verdict.RESOLVED]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Rig:
    """What a case needs from a machine. Subclasses supply the machine."""

    build = "record-store"

    def __init__(self, workdir: Path, *, slots: int = 16, seed: int = 1):
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.image = self.workdir / "disk.img"
        self.slots, self.seed = slots, seed
        self.store_id = rf.mkfs(self.image, slots)
        self.timeline: dict[str, Any] = {"build": self.build, "boots": [], "cuts": [],
                                         "faults": [], "store_id": f"{self.store_id:016x}",
                                         "slots": slots, "seed": seed}
        self.client: Any = None
        self.stat: dict[str, Any] | None = None

    # -- supplied by the machine ------------------------------------------------

    def _start(self, **options: Any) -> dict[str, Any]:
        raise NotImplementedError

    def _end(self, killed: bool) -> dict[str, Any]:
        raise NotImplementedError

    def arm(self, rules: list[dict[str, Any]]) -> None:
        raise NotImplementedError

    def held(self, timeout: float) -> dict[str, Any] | None:
        raise NotImplementedError

    def disk_log(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def begin_put(self, key: str, size: int, **options: Any) -> None:
        raise NotImplementedError

    def end_put(self) -> dict[str, Any]:
        raise NotImplementedError

    def client_log(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def linger(self) -> dict[str, Any]:
        """Wait for a reply in transit before a cut at a held request."""
        return {}

    def close(self) -> None:
        pass

    # -- common steps -------------------------------------------------------------

    def boot(self, **options: Any) -> dict[str, Any]:
        info = self._start(**options)
        self.stat = info.get("stat")
        self.timeline["boots"].append({"boot": len(self.timeline["boots"]) + 1, **info})
        return info

    def kill(self) -> None:
        self.timeline["boots"][-1].update(ended="killed", **self._end(killed=True))

    def shutdown(self) -> None:
        self.timeline["boots"][-1].update(ended="shutdown", **self._end(killed=False))

    def tail(self) -> int:
        answer = self.client.stat()
        if not answer.get("stat"):
            raise RuntimeError(f"the service did not report its state: {answer}")
        return answer["stat"]["tail"]

    def cut_put(self, name: str, key: str, size: int) -> dict[str, Any]:
        """Send one put and cut the power at the named point."""
        rule = CUTS[name]
        entry: dict[str, Any] = {"name": name, "rule": rule, "held": None, "killed": False,
                                 "boot": len(self.timeline["boots"])}
        if rule is not None:
            slot = self.tail()
            sector = rf.slot_sector(slot) if rule["index"] == 0 else rf.commit_sector(slot)
            if rule["op"] == "write":
                entry["expected_offset"] = sector * rf.SECTOR
            self.arm([rule])
        self.begin_put(key, size)
        if rule is not None:
            entry["held"] = self.held(20.0)
            # The machine is stopped at that request and the disk will not
            # change. A reply already sent may still be on its way: let it land.
            entry.update(self.linger())
            self.kill()
            answer = self.end_put()
        else:
            answer = self.end_put()
            entry["acknowledged_before_kill"] = answer.get("outcome") in verdict.ACKS
            self.kill()
        entry["killed"] = self.timeline["boots"][-1].get("exit_observed") is True
        entry["client_saw"] = answer.get("outcome")
        self.timeline["cuts"].append(entry)
        return answer

    def fault_put(self, name: str, key: str, size: int, *, rule: dict[str, Any] | None = None,
                  expected: list[str] | None = None,
                  model: str = "the backend answered this one request with EIO and did not apply it",
                  ) -> dict[str, Any]:
        """Send one put while the named device request is made to fail."""
        if rule is None or expected is None:
            rule, expected = FAULTS[name]
        self.arm([rule])
        before = len(self.disk_log())
        self.begin_put(key, size)
        answer = self.end_put()
        delivered = next(
            (entry for entry in self.disk_log()[before:]
             if entry.get("event") == rule["op"] and entry.get("index") == rule["index"]
             and entry.get("result") != "ok"), None)
        self.arm([])
        self.timeline["faults"].append({
            "name": name, "rule": rule, "expected": expected, "delivered": delivered,
            "id": answer.get("id"), "attempt": answer.get("attempt"), "model": model,
        })
        return answer

    def evidence(self) -> dict[str, Any]:
        try:
            media = rf.scan(self.image.read_bytes()).summary()
        except OSError:
            media = None
        return {"client": self.client_log(), "media": media, "timeline": self.timeline}


class _ModelTransport:
    """The client's bytes go straight into the model; replies queue up."""

    def __init__(self) -> None:
        self.service: Service | None = None
        self.queue = bytearray()
        self.dead = False

    def send(self, data: bytes, pieces: int | None = None) -> None:
        if self.dead or self.service is None:
            raise Closed("the model machine is gone")
        try:
            for offset in range(0, len(data), pieces or len(data) or 1):
                self.service.feed(data[offset:offset + (pieces or len(data))])
        except Held:
            self.dead = True  # the machine is stuck in a request that never completes

    def recv(self, timeout: float) -> bytes:
        if self.queue:
            data = bytes(self.queue)
            del self.queue[:]
            return data
        raise Closed("the model machine produced no further reply")

    def close(self) -> None:
        self.dead = True


class ModelRig(Rig):
    """The host model on a `FaultDisk`. No machine, no claims about the guest."""

    def __init__(self, workdir: Path, *, slots: int = 16, seed: int = 1,
                 volatile: bool = True, early_ack: bool = False):
        self.build = "host model, early acknowledgement" if early_ack else "host model"
        super().__init__(workdir, slots=slots, seed=seed)
        self.volatile, self.early_ack = volatile, early_ack
        self.disk = FaultDisk(self.image, volatile=volatile)
        self.log = ClientLog(self.workdir / "client.jsonl")
        self.client = Engine(self.log, seed)
        self._transport: _ModelTransport | None = None
        self._answer: dict[str, Any] | None = None

    def _start(self, flush_offered: bool = True, rules: list[dict[str, Any]] | None = None,
               **_ignored: Any) -> dict[str, Any]:
        self.disk.restore_power()
        self.disk.arm(rules or [])
        self._transport = _ModelTransport()
        self._transport.service = Service(
            self.disk, self._transport.queue.extend, boot_id=len(self.timeline["boots"]) + 1,
            flush_offered=flush_offered, early_ack=self.early_ack)
        attached = self.client.attach(self._transport)
        return {"backend": self.disk.settings(), "stat": attached["stat"],
                "transcript_records": 0, "keepalive_reads": 0}

    def _end(self, killed: bool) -> dict[str, Any]:
        if killed:
            lost = self.disk.lose_cache()
        else:
            lost = None
            self.disk.restore_power()
            self.disk.flush()
        self.client.detach("killed" if killed else "shutdown")
        return {"exit_observed": True, "cache_lost": lost}

    def arm(self, rules: list[dict[str, Any]]) -> None:
        self.disk.arm(rules)

    def held(self, timeout: float) -> dict[str, Any] | None:
        return self.disk.held

    def disk_log(self) -> list[dict[str, Any]]:
        return self.disk.log

    def begin_put(self, key: str, size: int, **options: Any) -> None:
        self._answer = self.client.put(key, size, **options)

    def end_put(self) -> dict[str, Any]:
        return self._answer or {}

    def client_log(self) -> list[dict[str, Any]]:
        return read_log(self.workdir / "client.jsonl")

    def close(self) -> None:
        self.log.close()
        self.disk.close()


# -- cases --------------------------------------------------------------------------


def _expect(answer: dict[str, Any], *outcomes: str) -> None:
    """Stop a case whose fixture went wrong, before it is scored as anything."""
    if answer.get("outcome") not in outcomes:
        raise RuntimeError(f"fixture: expected {outcomes}, the client reported {answer}")


def healthy(rig: Rig) -> list[str]:
    rig.boot()
    client = rig.client
    client.probe_bytes("split", 100)
    client.probe_coalesced()
    client.probe_oversized()
    client.probe_garbage()
    for index, size in enumerate((0, 1, 511, 512, rf.MAX_PAYLOAD)):
        _expect(client.put(f"r{index}", size), "ok")
    client.put("r2", 511, purpose="retry")
    client.put("r2", 511, variant=1, purpose="conflict-probe")
    client.verify()
    rig.shutdown()
    rig.boot()
    rig.client.put("r3", 512, purpose="retry")
    rig.client.put("r3", 512, variant=1, purpose="conflict-probe")
    rig.client.verify()
    rig.shutdown()
    return DURABLE + [verdict.RETRIES, verdict.CONFLICT, verdict.SEGMENTATION,
                      verdict.OVERSIZED, verdict.NO_OPERATOR]


def lost_reply(rig: Rig) -> list[str]:
    """The service answers; the client never receives the answer."""
    rig.boot()
    client = rig.client
    _expect(client.put("kept", 300), "ok")
    for key in ("lost-a", "lost-b"):
        _expect(client.put(key, 700, drop_reply=True), "withheld")
    client.resolve()
    client.verify()
    rig.shutdown()
    rig.boot()
    rig.client.verify()
    rig.shutdown()
    return DURABLE + [verdict.RETRIES, verdict.NO_OPERATOR]


def full(rig: Rig) -> list[str]:
    rig.boot()
    client = rig.client
    for index in range(rig.slots):
        _expect(client.put(f"f{index}", 64 + index), "ok")
    client.put("over-a", 10, purpose="full-probe")
    client.put("over-b", rf.MAX_PAYLOAD, purpose="full-probe")
    client.verify()
    rig.shutdown()
    rig.boot()
    rig.client.put("over-c", 10, purpose="full-probe")
    rig.client.verify()
    rig.shutdown()
    return DURABLE + [verdict.FULL, verdict.NO_OPERATOR]


def failed_write(name: str) -> Callable[[Rig], list[str]]:
    def case(rig: Rig) -> list[str]:
        rig.boot()
        client = rig.client
        _expect(client.put("before-a", 200), "ok")
        _expect(client.put("before-b", 900), "ok")
        rig.fault_put(name, "faulted", 600)
        client.resolve()
        # A definite failure leaves nothing in doubt; the client simply tries again.
        client.put("faulted", 600, purpose="retry")
        _expect(client.put("after", 50), "ok")
        client.verify()
        rig.shutdown()
        rig.boot()
        rig.client.verify()
        rig.shutdown()
        return DURABLE + [verdict.FAILED_WRITE, verdict.NO_OPERATOR]

    return case


def cut(name: str) -> Callable[[Rig], list[str]]:
    def case(rig: Rig) -> list[str]:
        rig.boot()
        for index in range(3):
            _expect(rig.client.put(f"base{index}", 100 + 300 * index), "ok")
        rig.cut_put(name, "cut", 800)
        rig.boot()
        rig.client.resolve()
        _expect(rig.client.put("next", 40), "ok")
        rig.client.verify()
        rig.shutdown()
        return DURABLE + [verdict.CUT, verdict.NO_OPERATOR]

    return case


def no_flush(rig: Rig) -> list[str]:
    rig.boot()
    for index in range(2):
        _expect(rig.client.put(f"old{index}", 128), "ok")
    rig.shutdown()
    rig.boot(flush_offered=False)
    client = rig.client
    client.put("new-a", 10)
    client.put("new-b", rf.MAX_PAYLOAD)
    client.put("old0", 128, purpose="duplicate-probe")
    client.verify()
    rig.shutdown()
    return [verdict.NO_FLUSH, verdict.RETRIEVABLE, verdict.ONE_COMMIT, verdict.NO_OPERATOR]


def unreadable(rig: Rig) -> list[str]:
    """The first read of a boot fails. What the store holds is then unknown, not nothing."""
    rig.boot()
    for index in range(3):
        _expect(rig.client.put(f"u{index}", 150 + index), "ok")
    rig.shutdown()
    rule = {"op": "read", "index": 0, "action": "error"}
    case_record: dict[str, Any] = {"rule": rule, "boot": len(rig.timeline["boots"]) + 1,
                                   "image_before": sha256_file(rig.image), "image_after": None,
                                   "delivered": None,
                                   "model": "the backend answered the guest's first read of "
                                            "the boot with EIO"}
    rig.timeline["unreadable"] = case_record
    before = len(rig.disk_log())
    rig.boot(rules=[rule])
    case_record["delivered"] = next(
        (entry for entry in rig.disk_log()[before:]
         if entry.get("event") == "read" and entry.get("result") != "ok"), None)
    rig.arm([])
    rig.client.put("during", 30, purpose="unreadable-probe")
    for index in range(3):
        rig.client.get(f"u{index}", purpose="unreadable-probe")
    rig.shutdown()
    case_record["image_after"] = sha256_file(rig.image)
    rig.boot()
    rig.client.verify()
    rig.shutdown()
    return [verdict.UNREADABLE, verdict.RETRIEVABLE, verdict.ONE_COMMIT, verdict.NO_OPERATOR]


def damage_image(image: Path, kind: str, store_id: int, seed: int) -> dict[str, list[str]]:
    """Damage a four-record image offline. Returns the ids each damage touches."""
    data = bytearray(image.read_bytes())
    ids = [record_id(seed, f"q{index}").hex() for index in range(4)]
    corrupt: list[str] = []

    def sector(number: int) -> slice:
        return slice(number * rf.SECTOR, (number + 1) * rf.SECTOR)

    if kind == "hole":
        data[sector(rf.commit_sector(1))] = bytes(rf.SECTOR)
        corrupt = [ids[1]]
    elif kind == "corrupt-record":
        data[rf.slot_sector(2) * rf.SECTOR + rf.HEADER_BYTES + 5] ^= 0x40
        corrupt = [ids[2]]
    elif kind == "duplicate-id":
        ident, payload = bytes.fromhex(ids[0]), b"a second commit under an id already used"
        start = rf.slot_sector(4) * rf.SECTOR
        data[start:start + rf.RECORD_BYTES] = rf.record_area(store_id, 5, ident, payload)
        data[sector(rf.commit_sector(4))] = rf.commit_block(store_id, 5, ident, payload)
        corrupt = [ids[0]]
    elif kind == "misplaced":
        data[sector(rf.commit_sector(4))] = data[sector(rf.commit_sector(0))]
    elif kind == "blank":
        data[sector(0)] = bytes(rf.SECTOR)
        corrupt = ids
    elif kind == "bad-superblock":
        data[20] ^= 0x01  # the slot count, under a checksum that no longer matches
        corrupt = ids
    else:
        raise ValueError(f"no such damage: {kind}")
    image.write_bytes(data)
    return {"corrupt": corrupt, "intact": [i for i in ids if i not in corrupt]}


def quarantine(kind: str) -> Callable[[Rig], list[str]]:
    def case(rig: Rig) -> list[str]:
        rig.boot()
        digests = {}
        for index in range(4):
            _expect(rig.client.put(f"q{index}", 200 + index), "ok")
            digests[record_id(rig.seed, f"q{index}").hex()] = hashlib.sha256(
                record_bytes(rig.seed, f"q{index}", 0, 200 + index)).hexdigest()
        rig.shutdown()
        touched = damage_image(rig.image, kind, rig.store_id, rig.seed)
        whole = kind in ("blank", "bad-superblock")
        case_record = {
            "damage": kind, "expect_state": "no-store" if whole else "quarantined",
            "image_before": sha256_file(rig.image), "image_after": None,
            "corrupt_ids": touched["corrupt"],
            "intact": {} if whole else {ident: digests[ident] for ident in touched["intact"]},
        }
        rig.timeline["quarantine"] = case_record
        rig.boot()
        client = rig.client
        client.put("after-damage", 77)
        for index in range(4):
            client.get(f"q{index}")
        rig.shutdown()
        case_record["image_after"] = sha256_file(rig.image)
        return [verdict.QUARANTINE, verdict.NO_OPERATOR]

    return case


CASES: dict[str, Callable[[Rig], list[str]]] = {
    "healthy": healthy,
    "lost-reply": lost_reply,
    "full-media": full,
    **{f"failed-{name}": failed_write(name) for name in FAULTS},
    **{f"cut-{name}": cut(name) for name in CUTS},
    "no-flush": no_flush,
    "unreadable-at-boot": unreadable,
    **{f"damage-{kind}": quarantine(kind) for kind in DAMAGE},
}

#: Slots on the disk each case is given. `full-media` fills its disk.
CASE_SLOTS = {"full-media": 6}


def run_case(name: str, rig: Rig,
             cases: dict[str, Callable[[Rig], list[str]]] | None = None) -> dict[str, Any]:
    """Run one case to the end and score it. A broken fixture scores unknown."""
    rig.timeline["case"] = name
    required: list[str] = []
    fixture_error = None
    try:
        required = (cases or CASES)[name](rig)
    except Exception as exc:  # noqa: BLE001 - recorded: the trial is unknown, not passed
        fixture_error = f"{type(exc).__name__}: {exc}"
    evidence = rig.evidence()
    result = verdict.compute(evidence, required)
    if fixture_error is not None:
        result.update(verdict=verdict.UNKNOWN, ok=False, fixture_error=fixture_error)
    result.update(case=name, build=rig.build)
    return {"result": result, "evidence": evidence}


def write_trial(folder: Path, trial: dict[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps(trial["evidence"]["timeline"], indent=2, sort_keys=True) + "\n")
    (folder / "media.json").write_text(
        json.dumps(trial["evidence"]["media"], indent=2, sort_keys=True) + "\n")
    (folder / "verdict.json").write_text(
        json.dumps(trial["result"], indent=2, sort_keys=True) + "\n")
