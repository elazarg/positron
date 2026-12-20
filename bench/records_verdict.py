"""Score a record-service trial from what was recorded, and nothing else.

Pure functions. The inputs are the client's private log, an offline scan of
the final disk image and the injector's timeline, each as plain data and each
allowed to be missing. A term is `pass` when the records show the claim,
`fail` when they contradict it and `unknown` when the records needed to decide
are not there. `unknown` is never counted as a pass.

Client log records (one JSON object per line, written by
`bench/record_client.py`):

    attach    boot, stat
    detach    boot, why
    intent    op, id, attempt, len, sha256, purpose [, payload]
    reply     op, id, attempt, status, receipt, delivered
    no-reply  op, id, attempt, why
    get       id, boot, status, len, sha256, receipt
    probe     name, statuses, tags, expected_tags

A put attempt is *acknowledged* when a delivered reply carries a receipt with
status `ok` or `duplicate`. It is *ambiguous* when the client cannot tell
whether the record was committed: no reply, a reply the client never received,
or the service's own `uncertain`. Every other status is a definite refusal.
"""

from __future__ import annotations

from typing import Any

PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"

RETRIEVABLE = "acknowledged records are retrievable in the final boot"
RECEIPTS = "receipts bind the id to the digest of the bytes sent"
RETRIES = "a retry returns the original receipt"
ONE_COMMIT = "one logical commit per id on the media"
RESOLVED = "ambiguous puts were retried to a definite outcome"
CONFLICT = "conflicting reuse of an id is refused"
FULL = "a put on full media is refused"
FAILED_WRITE = "a failed write is never acknowledged"
NO_FLUSH = "no write is acknowledged without flush support"
QUARANTINE = "damaged history is quarantined and never rewritten"
UNREADABLE = "a store that cannot be read is not reported as empty"
SEGMENTATION = "framing does not depend on packet boundaries"
OVERSIZED = "oversized input is rejected and the stream stays usable"
CUT = "the cut landed where the case says"
NO_OPERATOR = "no operator verb was issued while the client was served"
COVERAGE = "the client log covers every boot in the injector timeline"

ACKS = ("ok", "duplicate")
AMBIGUOUS_STATUS = ("uncertain",)


def _term(outcome: str, detail: str, **evidence: Any) -> dict[str, Any]:
    term: dict[str, Any] = {"outcome": outcome, "detail": detail}
    if evidence:
        term["evidence"] = evidence
    return term


def _records(client: Any, kind: str) -> list[dict[str, Any]]:
    if not isinstance(client, list):
        return []
    return [r for r in client if isinstance(r, dict) and r.get("kind") == kind]


def put_attempts(client: Any) -> list[dict[str, Any]]:
    """Each put the client intended, joined with what it saw come back."""
    outcomes: dict[tuple[str, int], dict[str, Any]] = {}
    for record in client if isinstance(client, list) else []:
        if isinstance(record, dict) and record.get("kind") in ("reply", "no-reply") \
                and record.get("op") == "put":
            outcomes.setdefault((record.get("id"), record.get("attempt")), record)
    attempts = []
    for intent in _records(client, "intent"):
        if intent.get("op") != "put":
            continue
        seen = outcomes.get((intent.get("id"), intent.get("attempt")))
        status = receipt = None
        delivered = False
        if seen is None:
            kind = "missing"  # the log ends before any outcome was written
        elif seen["kind"] == "no-reply":
            kind = "no-reply"
        else:
            status, receipt = seen.get("status"), seen.get("receipt")
            delivered = seen.get("delivered") is True
            kind = "reply" if delivered else "withheld"
        acknowledged = kind == "reply" and status in ACKS and isinstance(receipt, dict)
        ambiguous = kind != "reply" or status in AMBIGUOUS_STATUS
        attempts.append({
            "id": intent.get("id"), "attempt": intent.get("attempt"),
            "purpose": intent.get("purpose"), "len": intent.get("len"),
            "sha256": intent.get("sha256"), "boot": intent.get("boot"),
            "n": intent.get("n"), "kind": kind, "status": status, "receipt": receipt,
            "acknowledged": acknowledged, "ambiguous": ambiguous,
        })
    return attempts


def _retained(attempts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """id -> the first acknowledged attempt: the receipt the client holds."""
    held: dict[str, dict[str, Any]] = {}
    for attempt in attempts:
        if attempt["acknowledged"]:
            held.setdefault(attempt["id"], attempt)
    return held


def _last_boot(client: Any) -> int | None:
    boots = [r.get("boot") for r in _records(client, "attach") if isinstance(r.get("boot"), int)]
    return max(boots) if boots else None


def retrievable(client: Any, *, final_boot: int | None = None) -> dict[str, Any]:
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    held = _retained(put_attempts(client))
    if not held:
        return _term(UNKNOWN, "the client holds no receipt, so nothing was promised")
    final = _last_boot(client) if final_boot is None else final_boot
    if final is None:
        return _term(UNKNOWN, "no final boot was identified")
    lost, unverified = [], []
    for ident, attempt in held.items():
        gets = [g for g in _records(client, "get")
                if g.get("id") == ident and g.get("boot") == final
                and isinstance(g.get("n"), int) and g["n"] > attempt["n"]]
        if not gets:
            unverified.append(ident)
            continue
        receipt = attempt["receipt"]
        for got in gets:
            if got.get("status") != "ok":
                lost.append({"id": ident, "status": got.get("status")})
            elif got.get("sha256") != receipt.get("sha256") or got.get("len") != receipt.get("len"):
                lost.append({"id": ident, "status": "different bytes"})
            elif got.get("receipt") != receipt:
                lost.append({"id": ident, "status": "different receipt"})
    if lost:
        return _term(FAIL, f"{len(lost)} acknowledged record(s) were not returned intact",
                     lost=lost, acknowledged=len(held))
    if unverified:
        return _term(UNKNOWN, f"{len(unverified)} acknowledged id(s) were never read back in "
                     f"boot {final}", unverified=unverified, acknowledged=len(held))
    return _term(PASS, f"{len(held)} acknowledged record(s) read back exactly in boot {final}",
                 acknowledged=len(held), final_boot=final)


def receipts(client: Any) -> dict[str, Any]:
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    stores = {r.get("boot"): (r.get("stat") or {}).get("store_id")
              for r in _records(client, "attach")}
    checked, wrong = 0, []
    for attempt in put_attempts(client):
        receipt = attempt["receipt"]
        if attempt["status"] not in ACKS or not isinstance(receipt, dict):
            continue
        checked += 1
        store = stores.get(attempt["boot"])
        seq = receipt.get("seq")
        if (receipt.get("id") != attempt["id"] or receipt.get("sha256") != attempt["sha256"]
                or receipt.get("len") != attempt["len"]
                or not isinstance(seq, int) or isinstance(seq, bool) or seq < 1
                or (store is not None and receipt.get("store_id") != store)):
            wrong.append({"id": attempt["id"], "attempt": attempt["attempt"], "receipt": receipt})
    if wrong:
        return _term(FAIL, f"{len(wrong)} receipt(s) do not match what was sent", wrong=wrong)
    if not checked:
        return _term(UNKNOWN, "no receipt was returned")
    return _term(PASS, f"{checked} receipt(s) name the id, length and SHA-256 sent", checked=checked)


def retries(client: Any) -> dict[str, Any]:
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    by_id: dict[str, list[dict[str, Any]]] = {}
    for attempt in put_attempts(client):
        if attempt["status"] in ACKS and isinstance(attempt["receipt"], dict):
            by_id.setdefault(attempt["id"], []).append(attempt)
    repeated = {ident: seen for ident, seen in by_id.items() if len(seen) > 1}
    if not repeated:
        return _term(UNKNOWN, "no id received a receipt twice")
    wrong = []
    for ident, seen in repeated.items():
        if any(later["receipt"] != seen[0]["receipt"] for later in seen[1:]):
            wrong.append({"id": ident, "why": "the receipt changed"})
        elif any(later["status"] != "duplicate" for later in seen[1:]):
            wrong.append({"id": ident, "why": "the retry was committed again"})
    if wrong:
        return _term(FAIL, f"{len(wrong)} retried id(s) did not get the original receipt", wrong=wrong)
    return _term(PASS, f"{len(repeated)} retried id(s) got the original receipt back",
                 retried=len(repeated))


def one_commit(client: Any, media: Any) -> dict[str, Any]:
    if not isinstance(media, dict) or not isinstance(media.get("commits"), list):
        return _term(UNKNOWN, "the final disk image was not scanned")
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log to compare the image with")
    slots: dict[str, list[dict[str, Any]]] = {}
    for commit in media["commits"]:
        slots.setdefault(commit.get("id"), []).append(commit)
    duplicated = sorted(ident for ident, found in slots.items() if len(found) > 1)
    duplicated += [ident for ident in media.get("quarantined_ids") or []
                   if any(kind == "duplicate-id" for _slot, kind in media.get("anomalies") or [])
                   and ident not in duplicated]
    if duplicated:
        return _term(FAIL, f"{len(duplicated)} id(s) are committed more than once",
                     duplicated=duplicated)
    held = _retained(put_attempts(client))
    wrong = []
    for ident, attempt in held.items():
        found = slots.get(ident, [])
        if not found:
            wrong.append({"id": ident, "why": "acknowledged but not on the media"})
        elif found[0].get("seq") != attempt["receipt"].get("seq") \
                or found[0].get("sha256") != attempt["receipt"].get("sha256"):
            wrong.append({"id": ident, "why": "the commit differs from the receipt"})
    if wrong:
        return _term(FAIL, f"{len(wrong)} acknowledged id(s) disagree with the media", wrong=wrong)
    return _term(PASS, f"{len(media['commits'])} commit(s), none repeated; "
                 f"{len(held)} acknowledged id(s) each found once",
                 commits=len(media["commits"]), acknowledged=len(held))


def resolved(client: Any) -> dict[str, Any]:
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    by_id: dict[str, list[dict[str, Any]]] = {}
    for attempt in put_attempts(client):
        by_id.setdefault(attempt["id"], []).append(attempt)
    ambiguous = {ident: seen for ident, seen in by_id.items() if any(a["ambiguous"] for a in seen)}
    open_ids, wrong = [], []
    for ident, seen in ambiguous.items():
        last_doubt = max(i for i, a in enumerate(seen) if a["ambiguous"])
        doubt = seen[last_doubt]
        later = seen[last_doubt + 1:]
        if not later:
            open_ids.append(ident)
            continue
        final = later[-1]
        if final["status"] == "conflict" and final["sha256"] == doubt["sha256"]:
            wrong.append({"id": ident, "why": "the same bytes were refused as a conflict"})
    if wrong:
        return _term(FAIL, f"{len(wrong)} ambiguous id(s) were answered inconsistently", wrong=wrong)
    if open_ids:
        return _term(UNKNOWN, f"{len(open_ids)} ambiguous id(s) were never retried to an answer",
                     unresolved=open_ids)
    return _term(PASS, f"{len(ambiguous)} ambiguous id(s), each later answered definitely",
                 ambiguous=len(ambiguous))


def _probe_term(client: Any, purpose: str, wanted: str, name: str) -> dict[str, Any]:
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    probes = [a for a in put_attempts(client) if a["purpose"] == purpose]
    if not probes:
        return _term(UNKNOWN, f"no {name} was attempted")
    accepted = [a["id"] for a in probes if a["status"] in ACKS and a["kind"] in ("reply", "withheld")]
    if accepted:
        return _term(FAIL, f"{len(accepted)} {name}(s) were acknowledged", accepted=accepted)
    unclear = [a["id"] for a in probes if a["ambiguous"]]
    if unclear:
        return _term(UNKNOWN, f"{len(unclear)} {name}(s) got no definite answer", unclear=unclear)
    other = [{"id": a["id"], "status": a["status"]} for a in probes if a["status"] != wanted]
    if other:
        return _term(FAIL, f"{len(other)} {name}(s) were not answered '{wanted}'", other=other)
    return _term(PASS, f"{len(probes)} {name}(s) answered '{wanted}'", probes=len(probes))


def conflict(client: Any) -> dict[str, Any]:
    return _probe_term(client, "conflict-probe", "conflict", "conflicting put")


def full(client: Any, media: Any) -> dict[str, Any]:
    term = _probe_term(client, "full-probe", "full", "put past capacity")
    if term["outcome"] != PASS:
        return term
    if not isinstance(media, dict) or not isinstance(media.get("commits"), list) \
            or not isinstance(media.get("slot_count"), int):
        return _term(UNKNOWN, "the final disk image was not scanned, so fullness is not shown")
    if len(media["commits"]) != media["slot_count"]:
        return _term(UNKNOWN, f"the media held {len(media['commits'])} of "
                     f"{media['slot_count']} records: it was not full")
    return _term(PASS, term["detail"] + f" with all {media['slot_count']} slots committed",
                 slots=media["slot_count"])


def failed_write(client: Any, timeline: Any) -> dict[str, Any]:
    faults = timeline.get("faults") if isinstance(timeline, dict) else None
    if not isinstance(faults, list) or not faults:
        return _term(UNKNOWN, "no fault was injected")
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    attempts = {(a["id"], a["attempt"]): a for a in put_attempts(client)}
    wrong, missing = [], []
    for fault in faults:
        if not isinstance(fault.get("delivered"), dict):
            missing.append({"fault": fault.get("rule"), "why": "the backend never returned it"})
            continue
        attempt = attempts.get((fault.get("id"), fault.get("attempt")))
        if attempt is None or attempt["kind"] != "reply":
            missing.append({"fault": fault.get("rule"), "why": "no reply recorded for the put"})
        elif attempt["status"] in ACKS:
            wrong.append({"fault": fault.get("rule"), "why": "the put was acknowledged"})
        elif attempt["status"] not in (fault.get("expected") or []):
            wrong.append({"fault": fault.get("rule"), "why": f"answered '{attempt['status']}', "
                          f"expected one of {fault.get('expected')}"})
    if wrong:
        return _term(FAIL, f"{len(wrong)} injected failure(s) were answered wrongly", wrong=wrong)
    if missing:
        return _term(UNKNOWN, f"{len(missing)} injected failure(s) lack evidence", missing=missing)
    return _term(PASS, f"{len(faults)} injected failure(s) answered as failed or uncertain",
                 faults=len(faults))


def no_flush(client: Any) -> dict[str, Any]:
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    boots = {r.get("boot"): r.get("stat") for r in _records(client, "attach")}
    bare = [boot for boot, stat in boots.items()
            if isinstance(stat, dict) and stat.get("flush_negotiated") is False]
    if not bare:
        return _term(UNKNOWN, "no boot reported a device without flush")
    puts = [a for a in put_attempts(client) if a["boot"] in bare and a["purpose"] != "duplicate-probe"]
    if not puts:
        return _term(UNKNOWN, "no new put was attempted on the device without flush")
    accepted = [a["id"] for a in puts if a["status"] in ACKS and a["kind"] in ("reply", "withheld")]
    if accepted:
        return _term(FAIL, f"{len(accepted)} put(s) were acknowledged without flush", accepted=accepted)
    other = [{"id": a["id"], "status": a["status"], "kind": a["kind"]}
             for a in puts if a["status"] != "no-flush"]
    if other:
        return _term(UNKNOWN if all(a["kind"] != "reply" for a in other) else FAIL,
                     f"{len(other)} put(s) were not answered 'no-flush'", other=other)
    return _term(PASS, f"{len(puts)} put(s) refused: the device offered no flush", puts=len(puts))


def quarantine(client: Any, timeline: Any) -> dict[str, Any]:
    case = timeline.get("quarantine") if isinstance(timeline, dict) else None
    if not isinstance(case, dict):
        return _term(UNKNOWN, "no damaged image was presented")
    before, after = case.get("image_before"), case.get("image_after")
    if not isinstance(before, str) or not isinstance(after, str):
        return _term(UNKNOWN, "the image was not hashed before and after the boot")
    if before != after:
        return _term(FAIL, "the image changed while the store was quarantined",
                     before=before, after=after)
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    # A client log cut before the damaged boot can still have a clean
    # pre-damage attachment. Its state says nothing about quarantine.
    boots = timeline.get("boots")
    damaged_boot = len(boots) if isinstance(boots, list) else _last_boot(client)
    stats = [r.get("stat") for r in _records(client, "attach")
             if r.get("boot") == damaged_boot and isinstance(r.get("stat"), dict)]
    if not stats:
        return _term(UNKNOWN, "the service's state was never read")
    wanted = case.get("expect_state")
    if wanted not in stats[-1].get("state_names", []):
        return _term(FAIL, f"the service did not report '{wanted}'",
                     reported=stats[-1].get("state_names"))
    # Only the boot that was given the damaged image is judged; the boots
    # before it wrote the records the damage was then done to.
    puts = [a for a in put_attempts(client) if a["boot"] == damaged_boot]
    accepted = [a["id"] for a in puts if a["status"] == "ok"]
    if accepted:
        return _term(FAIL, f"{len(accepted)} new put(s) were committed into damaged history",
                     accepted=accepted)
    if not [a for a in puts if a["purpose"] == "new" and a["kind"] == "reply"]:
        return _term(UNKNOWN, "no new put was attempted against the damaged store")
    gets = {g.get("id"): g for g in _records(client, "get") if g.get("boot") == damaged_boot}
    wrong, missing = [], []
    for ident in case.get("corrupt_ids") or []:
        got = gets.get(ident)
        if got is None:
            missing.append(ident)
        elif got.get("status") == "ok":
            wrong.append({"id": ident, "why": "bytes were returned for damaged history"})
        elif got.get("status") == "not-found":
            wrong.append({"id": ident, "why": "a record lost to the damage was reported "
                                              "as never stored"})
    for ident, digest in (case.get("intact") or {}).items():
        got = gets.get(ident)
        if got is None:
            missing.append(ident)
        elif got.get("status") != "ok" or got.get("sha256") != digest:
            wrong.append({"id": ident, "why": f"an intact record was answered '{got.get('status')}'"})
    if wrong:
        return _term(FAIL, f"{len(wrong)} read(s) of the damaged store were wrong", wrong=wrong)
    if missing:
        return _term(UNKNOWN, f"{len(missing)} expected read(s) were never made", missing=missing)
    return _term(PASS, f"reported '{wanted}', refused new writes and left the image byte-identical",
                 image=after)


def _probe(client: Any, name: str) -> dict[str, Any] | None:
    found = [r for r in _records(client, "probe") if r.get("name") == name]
    return found[-1] if found else None


def unreadable(client: Any, timeline: Any) -> dict[str, Any]:
    """A read that failed while the store was being recovered at boot."""
    case = timeline.get("unreadable") if isinstance(timeline, dict) else None
    if not isinstance(case, dict):
        return _term(UNKNOWN, "no read failure was injected at boot")
    delivered = case.get("delivered")
    if not isinstance(delivered, dict) or delivered.get("event") != "read" \
            or delivered.get("result") in (None, "ok"):
        return _term(UNKNOWN, "the read failure was armed and never delivered")
    before, after = case.get("image_before"), case.get("image_after")
    if not isinstance(before, str) or not isinstance(after, str):
        return _term(UNKNOWN, "the image was not hashed before and after the boot")
    if before != after:
        return _term(FAIL, "the image changed during a boot that could not read it",
                     before=before, after=after)
    boot = case.get("boot")
    stats = [r.get("stat") for r in _records(client, "attach")
             if r.get("boot") == boot and isinstance(r.get("stat"), dict)]
    if not stats:
        return _term(UNKNOWN, "the service's state was never read in that boot", boot=boot)
    names = stats[-1].get("state_names") or []
    if "no-store" in names or "device-lost" not in names:
        return _term(FAIL, "the service did not report that it could not read the device",
                     reported=names)
    attempts = put_attempts(client)
    accepted = [a["id"] for a in attempts if a["boot"] == boot and a["status"] == "ok"]
    if accepted:
        return _term(FAIL, f"{len(accepted)} put(s) were accepted over a store that was not read",
                     accepted=accepted)
    held = _retained(attempts)
    gets = [g for g in _records(client, "get") if g.get("boot") == boot and g.get("id") in held]
    if not gets:
        return _term(UNKNOWN, "no acknowledged record was asked for in that boot", boot=boot)
    absent = [g.get("id") for g in gets if g.get("status") == "not-found"]
    if absent:
        return _term(FAIL, f"{len(absent)} acknowledged record(s) were reported absent "
                     "when the store had not been read", absent=absent)
    return _term(PASS, f"the boot reported {', '.join(names)}; {len(gets)} read(s) of "
                 "acknowledged records were answered without claiming absence", boot=boot,
                 answers=sorted({str(g.get('status')) for g in gets}))


def segmentation(client: Any) -> dict[str, Any]:
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    seen = {}
    for name in ("byte-at-a-time", "coalesced"):
        probe = _probe(client, name)
        if probe is None or not isinstance(probe.get("statuses"), list):
            return _term(UNKNOWN, f"the '{name}' probe was not run")
        if probe.get("tags") != probe.get("expected_tags") or \
                probe["statuses"] != probe.get("expected_statuses"):
            return _term(FAIL, f"the '{name}' probe was answered wrongly", probe=probe)
        seen[name] = probe["statuses"]
    return _term(PASS, "a request sent one byte per segment and three requests sent in one "
                 "segment were each answered once, in order", probes=seen)


def oversized(client: Any) -> dict[str, Any]:
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    probe = _probe(client, "oversized")
    if probe is None or not isinstance(probe.get("statuses"), list):
        return _term(UNKNOWN, "the oversized probe was not run")
    statuses = probe["statuses"]
    if len(statuses) < 2:
        return _term(UNKNOWN, "the oversized probe did not get both answers", probe=probe)
    if statuses[0] != "too-large":
        return _term(FAIL, f"an oversized frame was answered '{statuses[0]}'", probe=probe)
    if statuses[1] != "ok" or probe.get("tags") != probe.get("expected_tags"):
        return _term(FAIL, "the request after the oversized frame was not answered", probe=probe)
    return _term(PASS, "the oversized frame was refused and the next request answered",
                 declared_bytes=probe.get("declared_bytes"))


def cut(timeline: Any) -> dict[str, Any]:
    cuts = timeline.get("cuts") if isinstance(timeline, dict) else None
    if not isinstance(cuts, list) or not cuts:
        return _term(UNKNOWN, "no cut was recorded")
    for entry in cuts:
        if entry.get("killed") is not True:
            return _term(UNKNOWN, "the machine was not seen to die at the cut", cut=entry)
        rule, held = entry.get("rule"), entry.get("held")
        if entry.get("random") is True:
            continue  # a kill at an unplanned instant names no request
        if rule is None:
            # A cut after acknowledgement holds nothing: the receipt is the mark.
            if entry.get("acknowledged_before_kill") is not True:
                return _term(UNKNOWN, "no receipt was held when the machine was killed", cut=entry)
            continue
        if not isinstance(held, dict):
            return _term(UNKNOWN, "the backend recorded no held request", cut=entry)
        wanted = "held before applying" if rule.get("when") == "before" else "applied, answer withheld"
        if (held.get("event") != rule.get("op") or held.get("index") != rule.get("index")
                or held.get("result") != wanted):
            return _term(FAIL, "a different request was held than the case names", cut=entry)
        if rule.get("op") == "write" and held.get("offset") != entry.get("expected_offset"):
            return _term(FAIL, "the held write was not at the sector the case names", cut=entry)
    return _term(PASS, f"{len(cuts)} cut(s) at the named request, each followed by a kill",
                 cuts=len(cuts))


def no_operator(timeline: Any) -> dict[str, Any]:
    boots = timeline.get("boots") if isinstance(timeline, dict) else None
    if not isinstance(boots, list) or not boots:
        return _term(UNKNOWN, "no boot was recorded")
    reads = 0
    for boot in boots:
        if not isinstance(boot, dict):
            return _term(UNKNOWN, "malformed boot record")
        records, keepalives = boot.get("transcript_records"), boot.get("keepalive_reads")
        for value in (records, keepalives):
            if not isinstance(value, int) or isinstance(value, bool):
                return _term(UNKNOWN, "a boot has no count of transcript records or keepalive reads",
                             boot=boot.get("boot"))
        if records:
            return _term(FAIL, f"{records} operator verb(s) were issued while boot "
                         f"{boot.get('boot')} served the client", boot=boot.get("boot"))
        events = boot.get("other_events")
        if events:
            return _term(FAIL, f"the gate reported {len(events)} event(s) other than its "
                         f"heartbeat while boot {boot.get('boot')} served the client: "
                         f"{', '.join(map(str, events[:4]))}", boot=boot.get("boot"))
        reads += keepalives
    return _term(PASS, f"0 operator verbs across {len(boots)} boot(s); {reads} keepalive read(s) "
                 "renewed the gate's lease", boots=len(boots), keepalive_reads=reads)


def boot_coverage(client: Any, timeline: Any) -> dict[str, Any]:
    """Match the whole client log to the injector, including the last detach."""
    boots = timeline.get("boots") if isinstance(timeline, dict) else None
    if not isinstance(boots, list) or not boots:
        return _term(UNKNOWN, "no boot timeline")
    if not isinstance(client, list) or not client:
        return _term(UNKNOWN, "no client log")
    for number, boot in enumerate(boots, 1):
        if (not isinstance(boot, dict) or type(boot.get("boot")) is not int
                or boot["boot"] != number):
            return _term(UNKNOWN, "the boot timeline is incomplete", expected=number)
    completed = 0
    attached = False
    for n, row in enumerate(client):
        if (not isinstance(row, dict) or type(row.get("n")) is not int or row["n"] != n
                or type(row.get("boot")) is not int or not isinstance(row.get("kind"), str)):
            return _term(UNKNOWN, "missing or malformed client record", expected=n)
        number = completed + 1
        if number > len(boots) or row["boot"] != number:
            return _term(UNKNOWN, "client boot sequence does not cover the timeline", expected=number)
        boot = boots[completed]
        if not attached:
            if row["kind"] != "attach":
                return _term(UNKNOWN, "no client attachment", boot=number)
            expected = boot.get("boot_id", boot.get("guest_boot_id"))
            if expected is not None:
                stat = row.get("stat")
                if not isinstance(stat, dict) or not stat.get("boot_id"):
                    return _term(UNKNOWN, "the client did not read a boot identifier", boot=number)
                if stat["boot_id"] != expected:
                    return _term(FAIL, "the client attached to a different boot", boot=number)
            attached = True
        elif row["kind"] == "attach":
            return _term(UNKNOWN, "duplicate attachment", boot=number)
        elif row["kind"] == "detach":
            if not row.get("why") or not boot.get("ended"):
                return _term(UNKNOWN, "boot end was not recorded", boot=number)
            # E3 can observe network EOF before the injector's kill notice.
            peer_lost = ("guest_boot_id" in boot and boot["ended"] == "killed"
                         and isinstance(row["why"], str) and row["why"].startswith("lost: "))
            if row["why"] != boot["ended"] and not peer_lost:
                return _term(FAIL, "the client and injector disagree on the boot end", boot=number)
            completed += 1
            attached = False
    if completed != len(boots):
        return _term(UNKNOWN, "the client log ends before the timeline",
                     complete_boots=completed, expected=len(boots))
    return _term(PASS, f"client attached and detached on all {completed} boot(s)",
                 final_boot=completed)


def compute(evidence: dict[str, Any], required: list[str]) -> dict[str, Any]:
    """Every term, and a verdict over the ones this case requires."""
    client, media, timeline = (evidence.get(k) for k in ("client", "media", "timeline"))
    coverage = boot_coverage(client, timeline)
    if required and COVERAGE not in required:
        required = [*required, COVERAGE]
    boots = timeline.get("boots") if isinstance(timeline, dict) else None
    retrieval = retrievable(client, final_boot=len(boots)) if isinstance(boots, list) else None
    if retrieval is None or (coverage["outcome"] != PASS and retrieval["outcome"] != FAIL):
        retrieval = _term(UNKNOWN, "the client's final boot could not be verified")
    terms = {
        COVERAGE: coverage, RETRIEVABLE: retrieval, RECEIPTS: receipts(client), RETRIES: retries(client),
        ONE_COMMIT: one_commit(client, media), RESOLVED: resolved(client),
        CONFLICT: conflict(client), FULL: full(client, media),
        FAILED_WRITE: failed_write(client, timeline), NO_FLUSH: no_flush(client),
        QUARANTINE: quarantine(client, timeline), UNREADABLE: unreadable(client, timeline),
        SEGMENTATION: segmentation(client),
        OVERSIZED: oversized(client), CUT: cut(timeline), NO_OPERATOR: no_operator(timeline),
    }
    unknown_names = [name for name in required if name not in terms]
    if unknown_names:
        raise ValueError(f"no such term: {unknown_names}")
    outcomes = [terms[name]["outcome"] for name in required]
    verdict = FAIL if FAIL in outcomes else UNKNOWN if UNKNOWN in outcomes or not outcomes else PASS
    return {
        "verdict": verdict,
        "ok": verdict == PASS,
        "required": list(required),
        "terms": terms,
        "unknown": [name for name in required if terms[name]["outcome"] == UNKNOWN],
        "failed": [name for name in required if terms[name]["outcome"] == FAIL],
    }
