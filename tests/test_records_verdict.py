"""Every scored term of the record-service verdict, three ways.

Each term gets a control that passes, a counterexample that changes the
outcome, and a case with the evidence missing that scores unknown. The logs
are written by hand here so that the scorer is not tested against the client
that feeds it.
"""

from __future__ import annotations

import copy
import unittest

from bench import records_verdict as v

STORE = "00000000000000aa"


class Log:
    """A client log built one record at a time."""

    def __init__(self) -> None:
        self.records: list[dict] = []
        self.boot = 0

    def add(self, kind: str, **fields) -> dict:
        record = {"n": len(self.records), "kind": kind, "boot": self.boot, **fields}
        self.records.append(record)
        return record

    def attach(self, flush: bool = True, state: tuple[str, ...] = ()) -> "Log":
        self.boot += 1
        self.add("attach", stat={"store_id": STORE, "flush_negotiated": flush,
                                 "state_names": list(state), "tail": 0})
        return self

    def detach(self, why: str = "shutdown") -> "Log":
        self.add("detach", why=why)
        return self

    def receipt(self, ident: str, seq: int, digest: str | None = None, length: int = 4) -> dict:
        return {"id": ident, "seq": seq, "store_id": STORE, "len": length,
                "sha256": digest or f"sha-{ident}"}

    def put(self, ident: str, attempt: int = 1, status: str | None = "ok", seq: int = 1,
            purpose: str = "new", delivered: bool = True, digest: str | None = None,
            receipt: dict | None = None) -> "Log":
        digest = digest or f"sha-{ident}"
        self.add("intent", op="put", id=ident, attempt=attempt, len=4, sha256=digest,
                 purpose=purpose)
        if status is None:
            self.add("no-reply", op="put", id=ident, attempt=attempt, why="timeout")
        elif status == "missing":
            pass
        else:
            carried = receipt if receipt is not None else (
                self.receipt(ident, seq) if status in ("ok", "duplicate", "conflict") else None)
            self.add("reply", op="put", id=ident, attempt=attempt, status=status,
                     receipt=carried, delivered=delivered)
        return self

    def get(self, ident: str, status: str = "ok", seq: int = 1, digest: str | None = None) -> "Log":
        ok = status == "ok"
        self.add("get", id=ident, status=status, len=4 if ok else None,
                 sha256=(digest or f"sha-{ident}") if ok else None,
                 receipt=self.receipt(ident, seq) if ok else None)
        return self


def media(*commits: tuple[str, int], slot_count: int = 8, anomalies=(), quarantined=()) -> dict:
    return {"store_id": STORE, "slot_count": slot_count, "tail": len(commits),
            "commits": [{"slot": seq - 1, "seq": seq, "id": ident, "len": 4,
                         "sha256": f"sha-{ident}"} for ident, seq in commits],
            "anomalies": [list(a) for a in anomalies], "quarantined_ids": list(quarantined)}


class Outcomes(unittest.TestCase):
    def outcome(self, term: dict, expected: str) -> dict:
        self.assertEqual(term["outcome"], expected, term)
        return term


class RetrievableTests(Outcomes):
    def log(self) -> Log:
        return Log().attach().put("a").put("b", seq=2).attach().get("a").get("b", seq=2)

    def test_control_every_acknowledged_id_read_back_in_the_final_boot(self) -> None:
        self.outcome(v.retrievable(self.log().records), v.PASS)

    def test_counterexample_an_acknowledged_id_is_gone(self) -> None:
        log = Log().attach().put("a").attach().get("a", status="not-found")
        term = self.outcome(v.retrievable(log.records), v.FAIL)
        self.assertEqual(term["evidence"]["lost"], [{"id": "a", "status": "not-found"}])

    def test_counterexample_different_bytes_or_receipt(self) -> None:
        log = Log().attach().put("a").attach().get("a", digest="sha-other")
        self.outcome(v.retrievable(log.records), v.FAIL)
        log = Log().attach().put("a").attach().get("a", seq=2)
        self.outcome(v.retrievable(log.records), v.FAIL)

    def test_missing_evidence_a_read_from_an_earlier_boot_does_not_count(self) -> None:
        log = Log().attach().put("a").get("a").attach()
        term = self.outcome(v.retrievable(log.records), v.UNKNOWN)
        self.assertEqual(term["evidence"]["unverified"], ["a"])

    def test_missing_evidence_no_log_or_no_receipt(self) -> None:
        self.outcome(v.retrievable(None), v.UNKNOWN)
        self.outcome(v.retrievable(Log().attach().put("a", status=None).records), v.UNKNOWN)

    def test_a_withheld_reply_is_not_a_receipt_the_client_holds(self) -> None:
        log = Log().attach().put("a", delivered=False).attach().get("a", status="not-found")
        self.outcome(v.retrievable(log.records), v.UNKNOWN)


class ReceiptTests(Outcomes):
    def test_control(self) -> None:
        self.outcome(v.receipts(Log().attach().put("a").records), v.PASS)

    def test_counterexample_a_receipt_for_other_bytes_or_another_store(self) -> None:
        log = Log().attach()
        log.put("a", receipt=log.receipt("a", 1, digest="sha-other"))
        self.outcome(v.receipts(log.records), v.FAIL)
        log = Log().attach()
        log.put("a", receipt={**log.receipt("a", 1), "store_id": "ff"})
        self.outcome(v.receipts(log.records), v.FAIL)
        log = Log().attach()
        log.put("a", receipt=log.receipt("a", 0))
        self.outcome(v.receipts(log.records), v.FAIL)

    def test_missing_evidence(self) -> None:
        self.outcome(v.receipts([]), v.UNKNOWN)
        self.outcome(v.receipts(Log().attach().put("a", status="full").records), v.UNKNOWN)


class RetryTests(Outcomes):
    def test_control_including_a_reply_the_client_never_received(self) -> None:
        log = Log().attach().put("a", delivered=False).put("a", 2, "duplicate")
        self.outcome(v.retries(log.records), v.PASS)

    def test_counterexample_a_second_commit_or_a_changed_receipt(self) -> None:
        log = Log().attach().put("a").put("a", 2, "duplicate", seq=2)
        self.outcome(v.retries(log.records), v.FAIL)
        log = Log().attach().put("a").put("a", 2, "ok")
        self.assertIn("committed again", self.outcome(v.retries(log.records), v.FAIL)
                      ["evidence"]["wrong"][0]["why"])

    def test_missing_evidence_nothing_was_retried(self) -> None:
        self.outcome(v.retries(Log().attach().put("a").records), v.UNKNOWN)
        self.outcome(v.retries(None), v.UNKNOWN)


class OneCommitTests(Outcomes):
    def test_control(self) -> None:
        log = Log().attach().put("a").put("b", seq=2)
        self.outcome(v.one_commit(log.records, media(("a", 1), ("b", 2))), v.PASS)

    def test_counterexample_an_id_committed_twice(self) -> None:
        log = Log().attach().put("a")
        term = self.outcome(v.one_commit(log.records, media(("a", 1), ("a", 2))), v.FAIL)
        self.assertEqual(term["evidence"]["duplicated"], ["a"])

    def test_counterexample_acknowledged_but_absent_or_elsewhere(self) -> None:
        log = Log().attach().put("a")
        self.outcome(v.one_commit(log.records, media()), v.FAIL)
        self.outcome(v.one_commit(log.records, media(("a", 2))), v.FAIL)

    def test_missing_evidence_no_scan_or_no_log(self) -> None:
        self.outcome(v.one_commit(Log().attach().put("a").records, None), v.UNKNOWN)
        self.outcome(v.one_commit(None, media(("a", 1))), v.UNKNOWN)


class ResolvedTests(Outcomes):
    def test_control_each_kind_of_doubt_later_answered(self) -> None:
        log = (Log().attach().put("a", status=None).put("b", status="uncertain")
               .put("c", delivered=False).put("d", status="missing").attach()
               .put("a", 2).put("b", 2, "duplicate").put("c", 2, "duplicate").put("d", 2))
        term = self.outcome(v.resolved(log.records), v.PASS)
        self.assertEqual(term["evidence"]["ambiguous"], 4)

    def test_counterexample_the_same_bytes_refused_as_a_conflict(self) -> None:
        log = Log().attach().put("a", status=None).put("a", 2, "conflict")
        self.outcome(v.resolved(log.records), v.FAIL)

    def test_missing_evidence_an_ambiguous_id_never_retried(self) -> None:
        log = Log().attach().put("a", status=None).put("b")
        term = self.outcome(v.resolved(log.records), v.UNKNOWN)
        self.assertEqual(term["evidence"]["unresolved"], ["a"])
        self.outcome(v.resolved(None), v.UNKNOWN)


class ConflictTests(Outcomes):
    def test_control(self) -> None:
        log = Log().attach().put("a").put("a", 2, "conflict", purpose="conflict-probe",
                                          digest="sha-other")
        self.outcome(v.conflict(log.records), v.PASS)

    def test_counterexample_the_conflicting_bytes_were_accepted(self) -> None:
        for status in ("ok", "duplicate"):
            log = Log().attach().put("a").put("a", 2, status, purpose="conflict-probe")
            self.outcome(v.conflict(log.records), v.FAIL)

    def test_missing_evidence(self) -> None:
        self.outcome(v.conflict(Log().attach().put("a").records), v.UNKNOWN)
        log = Log().attach().put("a").put("a", 2, None, purpose="conflict-probe")
        self.outcome(v.conflict(log.records), v.UNKNOWN)


class FullTests(Outcomes):
    def log(self, status: str | None = "full") -> Log:
        return Log().attach().put("a").put("b", seq=2).put("c", status=status, purpose="full-probe")

    def test_control(self) -> None:
        self.outcome(v.full(self.log().records, media(("a", 1), ("b", 2), slot_count=2)), v.PASS)

    def test_counterexample_acknowledged_past_capacity_or_answered_otherwise(self) -> None:
        full = media(("a", 1), ("b", 2), slot_count=2)
        self.outcome(v.full(self.log("ok").records, full), v.FAIL)
        self.outcome(v.full(self.log("failed").records, full), v.FAIL)

    def test_missing_evidence(self) -> None:
        self.outcome(v.full(Log().attach().put("a").records, media(("a", 1), slot_count=1)), v.UNKNOWN)
        self.outcome(v.full(self.log().records, None), v.UNKNOWN)
        self.outcome(v.full(self.log(None).records, media(("a", 1), ("b", 2), slot_count=2)), v.UNKNOWN)
        # refused while slots remained: the fixture never filled the media
        self.outcome(v.full(self.log().records, media(("a", 1), ("b", 2), slot_count=4)), v.UNKNOWN)


class FailedWriteTests(Outcomes):
    def timeline(self, expected=("failed",), delivered=True) -> dict:
        rule = {"op": "write", "index": 0, "action": "error"}
        return {"faults": [{"rule": rule, "expected": list(expected), "id": "a", "attempt": 1,
                            "delivered": {"event": "write", "index": 0} if delivered else None}]}

    def test_control(self) -> None:
        log = Log().attach().put("a", status="failed")
        self.outcome(v.failed_write(log.records, self.timeline()), v.PASS)

    def test_counterexample_the_failed_put_was_acknowledged(self) -> None:
        log = Log().attach().put("a")
        self.outcome(v.failed_write(log.records, self.timeline()), v.FAIL)

    def test_counterexample_a_definite_answer_where_the_outcome_is_not_known(self) -> None:
        log = Log().attach().put("a", status="failed")
        self.outcome(v.failed_write(log.records, self.timeline(expected=("uncertain",))), v.FAIL)

    def test_missing_evidence(self) -> None:
        log = Log().attach().put("a", status="failed")
        self.outcome(v.failed_write(log.records, {"faults": []}), v.UNKNOWN)
        self.outcome(v.failed_write(log.records, None), v.UNKNOWN)
        self.outcome(v.failed_write(log.records, self.timeline(delivered=False)), v.UNKNOWN)
        self.outcome(v.failed_write(Log().attach().put("a", status=None).records,
                                    self.timeline()), v.UNKNOWN)


class NoFlushTests(Outcomes):
    def test_control(self) -> None:
        log = Log().attach(flush=False).put("a", status="no-flush")
        self.outcome(v.no_flush(log.records), v.PASS)

    def test_counterexample_a_write_acknowledged_without_flush(self) -> None:
        log = Log().attach(flush=False).put("a")
        self.outcome(v.no_flush(log.records), v.FAIL)

    def test_missing_evidence(self) -> None:
        self.outcome(v.no_flush(Log().attach().put("a", status="no-flush").records), v.UNKNOWN)
        self.outcome(v.no_flush(Log().attach(flush=False).records), v.UNKNOWN)
        self.outcome(v.no_flush(None), v.UNKNOWN)

    def test_a_retry_of_an_existing_record_needs_no_write(self) -> None:
        log = (Log().attach().put("a").attach(flush=False)
               .put("a", 2, "duplicate", purpose="duplicate-probe").put("b", status="no-flush"))
        self.outcome(v.no_flush(log.records), v.PASS)


class QuarantineTests(Outcomes):
    def timeline(self, after: str = "h1") -> dict:
        return {"quarantine": {"expect_state": "quarantined", "image_before": "h1",
                               "image_after": after, "corrupt_ids": ["bad"],
                               "intact": {"good": "sha-good"}}}

    def log(self, put: str = "read-only", bad: str = "quarantined", good: str = "ok") -> Log:
        log = Log().attach().put("good").put("bad", seq=2).attach(state=("quarantined",))
        return log.put("new", status=put).get("bad", status=bad).get("good", status=good)

    def test_control(self) -> None:
        self.outcome(v.quarantine(self.log().records, self.timeline()), v.PASS)

    def test_counterexample_the_image_was_rewritten(self) -> None:
        self.outcome(v.quarantine(self.log().records, self.timeline(after="h2")), v.FAIL)

    def test_counterexample_a_write_into_damaged_history(self) -> None:
        self.outcome(v.quarantine(self.log(put="ok").records, self.timeline()), v.FAIL)

    def test_counterexample_bytes_served_for_damaged_history(self) -> None:
        self.outcome(v.quarantine(self.log(bad="ok").records, self.timeline()), v.FAIL)
        self.outcome(v.quarantine(self.log(good="quarantined").records, self.timeline()), v.FAIL)

    def test_counterexample_a_record_lost_to_the_damage_called_never_stored(self) -> None:
        # What the guest answered for a record whose commit marker was erased,
        # until the first full run showed it.
        self.outcome(v.quarantine(self.log(bad="not-found").records, self.timeline()), v.FAIL)

    def test_counterexample_the_damage_went_unreported(self) -> None:
        log = Log().attach().attach().put("new", status="read-only").get("bad", "quarantined")
        self.outcome(v.quarantine(log.records, self.timeline()), v.FAIL)

    def test_missing_evidence(self) -> None:
        self.outcome(v.quarantine(self.log().records, None), v.UNKNOWN)
        timeline = self.timeline()
        timeline["quarantine"]["image_after"] = None
        self.outcome(v.quarantine(self.log().records, timeline), v.UNKNOWN)
        log = Log().attach(state=("quarantined",)).put("new", status="read-only")
        self.outcome(v.quarantine(log.records, self.timeline()), v.UNKNOWN)  # reads never made
        log = Log().attach(state=("quarantined",)).get("bad", "quarantined").get("good")
        self.outcome(v.quarantine(log.records, self.timeline()), v.UNKNOWN)  # no put attempted


class UnreadableTests(Outcomes):
    def timeline(self, **changes) -> dict:
        case = {"boot": 2, "image_before": "h1", "image_after": "h1",
                "delivered": {"event": "read", "index": 0, "offset": 0, "length": 512,
                              "result": "error injected, not applied"}}
        case.update(changes)
        return {"unreadable": case}

    def log(self, state=("device-lost",), put: str = "io-error", get: str = "io-error") -> Log:
        log = Log().attach().put("kept").attach(state=state)
        return log.put("new", status=put).get("kept", status=get)

    def test_control(self) -> None:
        term = self.outcome(v.unreadable(self.log().records, self.timeline()), v.PASS)
        self.assertEqual(term["evidence"]["answers"], ["io-error"])

    def test_counterexample_an_unread_store_reported_as_no_store(self) -> None:
        # What the first guest build did with a failed superblock read.
        log = self.log(state=("no-store",), put="no-store", get="no-store")
        self.outcome(v.unreadable(log.records, self.timeline()), v.FAIL)
        self.outcome(v.unreadable(self.log(state=()).records, self.timeline()), v.FAIL)

    def test_counterexample_an_acknowledged_record_reported_absent(self) -> None:
        self.outcome(v.unreadable(self.log(get="not-found").records, self.timeline()), v.FAIL)

    def test_counterexample_a_write_over_a_store_that_was_not_read(self) -> None:
        self.outcome(v.unreadable(self.log(put="ok").records, self.timeline()), v.FAIL)

    def test_counterexample_the_image_changed(self) -> None:
        self.outcome(v.unreadable(self.log().records, self.timeline(image_after="h2")), v.FAIL)

    def test_missing_evidence(self) -> None:
        self.outcome(v.unreadable(self.log().records, {}), v.UNKNOWN)
        self.outcome(v.unreadable(self.log().records, self.timeline(delivered=None)), v.UNKNOWN)
        ok = {"event": "read", "result": "ok"}
        self.outcome(v.unreadable(self.log().records, self.timeline(delivered=ok)), v.UNKNOWN)
        self.outcome(v.unreadable(self.log().records, self.timeline(image_after=None)),
                     v.UNKNOWN)
        self.outcome(v.unreadable(self.log().records, self.timeline(boot=3)), v.UNKNOWN)
        never_asked = Log().attach().put("kept").attach(state=("device-lost",))
        self.outcome(v.unreadable(never_asked.records, self.timeline()), v.UNKNOWN)
        self.outcome(v.unreadable(None, self.timeline()), v.UNKNOWN)


class FramingTests(Outcomes):
    def log(self, **changes) -> Log:
        log = Log().attach()
        probes = {
            "byte-at-a-time": dict(tags=[1], expected_tags=[1], statuses=["ok"],
                                   expected_statuses=["ok"]),
            "coalesced": dict(tags=[2, 3, 4], expected_tags=[2, 3, 4], statuses=["ok"] * 3,
                              expected_statuses=["ok"] * 3),
            "oversized": dict(tags=[5, 6], expected_tags=[5, 6], statuses=["too-large", "ok"],
                              expected_statuses=["too-large", "ok"], declared_bytes=1041),
        }
        for name, fields in probes.items():
            if changes.get(name, {}) is not None:
                log.add("probe", name=name, **{**fields, **changes.get(name, {})})
        return log

    def test_control(self) -> None:
        self.outcome(v.segmentation(self.log().records), v.PASS)
        self.outcome(v.oversized(self.log().records), v.PASS)

    def test_counterexample_a_split_or_joined_request_answered_wrongly(self) -> None:
        log = self.log(**{"byte-at-a-time": {"statuses": ["bad-checksum"]}})
        self.outcome(v.segmentation(log.records), v.FAIL)
        log = self.log(coalesced={"tags": [2, 4, 3]})
        self.outcome(v.segmentation(log.records), v.FAIL)

    def test_counterexample_an_oversized_frame_accepted_or_the_stream_lost(self) -> None:
        self.outcome(v.oversized(self.log(oversized={"statuses": ["ok", "ok"]}).records), v.FAIL)
        self.outcome(v.oversized(self.log(oversized={"statuses": ["too-large", "bad-request"]})
                                 .records), v.FAIL)

    def test_missing_evidence(self) -> None:
        self.outcome(v.segmentation(self.log(coalesced=None).records), v.UNKNOWN)
        self.outcome(v.oversized(self.log(oversized=None).records), v.UNKNOWN)
        self.outcome(v.oversized(self.log(oversized={"statuses": ["too-large"]}).records), v.UNKNOWN)
        self.outcome(v.segmentation(None), v.UNKNOWN)


class CutTests(Outcomes):
    RULE = {"op": "write", "index": 1, "action": "hold", "when": "before"}

    def entry(self, **changes) -> dict:
        entry = {"rule": dict(self.RULE), "killed": True, "expected_offset": 2048,
                 "held": {"event": "write", "index": 1, "offset": 2048,
                          "result": "held before applying"}}
        entry.update(changes)
        return {"cuts": [entry]}

    def test_control(self) -> None:
        self.outcome(v.cut(self.entry()), v.PASS)
        self.outcome(v.cut(self.entry(rule=None, held=None, acknowledged_before_kill=True)), v.PASS)

    def test_counterexample_a_different_request_was_held(self) -> None:
        held = {"event": "write", "index": 1, "offset": 512, "result": "held before applying"}
        self.outcome(v.cut(self.entry(held=held)), v.FAIL)
        held = {"event": "flush", "index": 1, "offset": 0, "result": "held before applying"}
        self.outcome(v.cut(self.entry(held=held)), v.FAIL)
        held = {"event": "write", "index": 1, "offset": 2048, "result": "applied, answer withheld"}
        self.outcome(v.cut(self.entry(held=held)), v.FAIL)

    def test_missing_evidence(self) -> None:
        self.outcome(v.cut(self.entry(held=None)), v.UNKNOWN)
        self.outcome(v.cut(self.entry(killed=False)), v.UNKNOWN)
        self.outcome(v.cut({"cuts": []}), v.UNKNOWN)
        self.outcome(v.cut(self.entry(rule=None, held=None, acknowledged_before_kill=False)),
                     v.UNKNOWN)


class NoOperatorTests(Outcomes):
    def test_control_reports_the_keepalive_reads_beside_the_zero(self) -> None:
        term = self.outcome(v.no_operator({"boots": [
            {"boot": 1, "transcript_records": 0, "keepalive_reads": 7},
            {"boot": 2, "transcript_records": 0, "keepalive_reads": 5}]}), v.PASS)
        self.assertEqual(term["evidence"]["keepalive_reads"], 12)

    def test_counterexample_one_verb_during_service(self) -> None:
        self.outcome(v.no_operator({"boots": [
            {"boot": 1, "transcript_records": 1, "keepalive_reads": 7}]}), v.FAIL)
        # A trap or a parked hart is the gate acting, even with no verb issued.
        self.outcome(v.no_operator({"boots": [
            {"boot": 1, "transcript_records": 0, "keepalive_reads": 7,
             "other_events": ["trap"]}]}), v.FAIL)
        self.outcome(v.no_operator({"boots": [
            {"boot": 1, "transcript_records": 0, "keepalive_reads": 7,
             "other_events": []}]}), v.PASS)

    def test_missing_evidence_a_count_that_was_never_taken(self) -> None:
        self.outcome(v.no_operator({"boots": [
            {"boot": 1, "transcript_records": 0, "keepalive_reads": None}]}), v.UNKNOWN)
        self.outcome(v.no_operator({"boots": [{"boot": 1, "transcript_records": True,
                                               "keepalive_reads": 3}]}), v.UNKNOWN)
        self.outcome(v.no_operator(None), v.UNKNOWN)


class VerdictTests(Outcomes):
    def evidence(self) -> dict:
        log = Log().attach().put("a").get("a").detach("killed").attach().get("a").detach()
        boots = [{"boot": n, "ended": why, "transcript_records": 0, "keepalive_reads": 3}
                 for n, why in enumerate(("killed", "shutdown"), 1)]
        return {"client": log.records, "media": media(("a", 1)),
                "timeline": {"boots": boots}}

    REQUIRED = [v.RETRIEVABLE, v.RECEIPTS, v.ONE_COMMIT, v.NO_OPERATOR]

    def test_control(self) -> None:
        result = v.compute(self.evidence(), self.REQUIRED)
        self.assertEqual((result["verdict"], result["ok"]), (v.PASS, True))

    def test_one_failed_term_fails_the_trial(self) -> None:
        evidence = self.evidence()
        evidence["client"][-2]["status"] = "not-found"
        result = v.compute(evidence, self.REQUIRED)
        self.assertEqual((result["verdict"], result["failed"]), (v.FAIL, [v.RETRIEVABLE]))

    def test_one_unknown_term_is_not_a_pass(self) -> None:
        evidence = copy.deepcopy(self.evidence())
        evidence["media"] = None
        result = v.compute(evidence, self.REQUIRED)
        self.assertEqual((result["verdict"], result["ok"], result["unknown"]),
                         (v.UNKNOWN, False, [v.ONE_COMMIT]))

    def test_a_trial_that_requires_nothing_has_shown_nothing(self) -> None:
        self.assertEqual(v.compute(self.evidence(), [])["verdict"], v.UNKNOWN)
        with self.assertRaises(ValueError):
            v.compute(self.evidence(), ["no such term"])

    def test_client_prefixes_missing_a_boot_or_its_end_never_pass(self) -> None:
        evidence = self.evidence()
        for n in range(len(evidence["client"])):
            for required in (self.REQUIRED, [v.RECEIPTS]):
                trial = v.compute({**evidence, "client": evidence["client"][:n]}, required)
                self.assertEqual(trial["verdict"], v.UNKNOWN)
                self.assertIn(v.COVERAGE, trial["unknown"])
                self.assertEqual(trial["terms"][v.RETRIEVABLE]["outcome"], v.UNKNOWN)

    def test_end_reason_and_boot_identity_are_cross_checked(self) -> None:
        evidence = self.evidence()
        log, timeline = evidence["client"], evidence["timeline"]
        self.outcome(v.boot_coverage(log, timeline), v.PASS)
        self.outcome(v.boot_coverage(log, None), v.UNKNOWN)
        self.outcome(v.boot_coverage(log[:2] + log[3:], timeline), v.UNKNOWN)
        timeline["boots"][0]["boot_id"] = "0000000000000123"
        self.outcome(v.boot_coverage(log, timeline), v.UNKNOWN)
        log[0]["stat"]["boot_id"] = "0000000000000124"
        self.outcome(v.boot_coverage(log, timeline), v.FAIL)
        log[0]["stat"]["boot_id"] = "0000000000000123"
        self.outcome(v.boot_coverage(log, timeline), v.PASS)
        log[-1]["why"] = "killed"
        self.assertEqual(v.compute(evidence, self.REQUIRED)["verdict"], v.FAIL)

    def test_an_observed_loss_still_fails_if_the_final_detach_is_missing(self) -> None:
        evidence = self.evidence()
        evidence["client"].pop()
        evidence["client"][-1]["status"] = "not-found"
        result = v.compute(evidence, self.REQUIRED)
        self.assertEqual(result["failed"], [v.RETRIEVABLE])
        self.assertEqual(result["unknown"], [v.COVERAGE])
        self.assertEqual(result["verdict"], v.FAIL)


if __name__ == "__main__":
    unittest.main()
