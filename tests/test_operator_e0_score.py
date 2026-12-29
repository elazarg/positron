"""The E0/E1 scorer, tested without a machine.

Every scored term gets three tests: a case that passes, a counterexample that
changes the verdict, and a case with missing evidence that scores unknown.
The first test is the regression PLAN.md asks E0 to start with.
"""

from __future__ import annotations

import copy
import json
import lzma
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from bench import operator_e0
from bench.operator import e0_score as score
from bench.operator.e0_records import (
    V0,
    Receipts,
    decode_profile,
    effective_changes,
    encode_profile,
    parse_receipts,
    profile_history,
    reconstruct,
    summary_state,
    window_stats,
)
from bench.operator.e0_score import FAIL, NA, PASS, UNKNOWN
from tests import live_timing

T0 = 1_000_000_000_000
S = 1_000_000_000
MS = 1_000_000
ADDR = 0x8173_8000
PER = V0.slots_per_window


def make_receipts(windows: int, slow: dict[int, float] | None = None,
                  default_ms: float = 2.0) -> Receipts:
    """`slow` maps a window to the latency of its slowest tenth of requests."""
    slots = {}
    for index in range(windows * PER):
        window = index // PER
        latency = default_ms
        if slow and window in slow and index % 10 == 0:
            latency = slow[window]
        scheduled = T0 + index * 10 * MS
        slots[index] = {
            "kind": "slot", "slot": index, "nonce": f"n{index}",
            "scheduled_ns": scheduled, "sent_ns": scheduled,
            "reply_ns": scheduled + int(latency * MS), "outcome": "correct",
        }
    header = {"kind": "header", "t0_ns": T0, "slots_planned": windows * PER,
              "rate_hz": 100, "window_s": 5}
    return Receipts(header, slots, [], {"kind": "end", "slots": windows * PER}, [])


def make_sampler(seconds: float, period_ms: int = 50,
                 skip: tuple[float, float] | None = None) -> list[dict[str, Any]]:
    out = [{"kind": "start", "t_ns": T0 - S}]
    t = T0 - S
    n = 0
    while t < T0 + int(seconds * S) + S:
        offset = (t - T0) / S
        if skip is None or not skip[0] <= offset < skip[1]:
            out.append({"kind": "sample", "n": n, "t_ns": t, "end_ns": t + MS,
                        "mode": "live", "ok": True, "commands": n, "pause_ns": 0})
        n += 1
        t += period_ms * MS
    out.append({"kind": "end", "t_ns": t})
    return out


class Journal:
    """A journal as the supervisor would have written it, minus the hashes."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def add(self, kind: str, at_s: float, **fields: Any) -> dict[str, Any]:
        record = {"seq": len(self.records), "kind": kind,
                  "time_ns": T0 + int(at_s * S),
                  "mono_ns": T0 + int(at_s * S), **fields}
        self.records.append(record)
        return record

    def intent(self, decision: str, at_s: float, *, generation: int = 1,
               base: int = 1, revision: int = 2, mode: str = "live",
               purpose: str = "trial", actor: str = "worker", seq: int = 10,
               prediction: dict[str, Any] | None = None) -> None:
        self.add("intent", at_s, decision=decision, actor=actor, generation=generation,
                 boot="b1", base_revision=base, revision=revision,
                 profile={"mode": mode, "period_ms": 50}, purpose=purpose,
                 prediction=prediction if prediction is not None else
                 {"client_p95_ms_at_most": 10, "within_s": 10},
                 transcript_seq=seq)

    def applied(self, decision: str, at_s: float, revision: int = 2) -> None:
        self.add("effect", at_s, decision=decision, status="acked")
        self.add("readback", at_s + 0.05, decision=decision, status="read",
                 revision=revision, purpose="post-effect")

    def as_evidence(self, status: str = "verified") -> dict[str, Any]:
        return {"status": status, "detail": f"{len(self.records)} records",
                "records": self.records}


def poke(seq: int, revision: int, decision: str, mode: str = "live",
         ok: bool = True) -> dict[str, Any]:
    record = {"seq": seq, "dir": "cmd", "name": "poke", "args": {
        "addr": ADDR, "data": {"len": 40, "hex": encode_profile(
            revision, mode, 50, decision).hex()}}}
    if not ok:
        record.update(ok=False, error="rig-closed")
    return record


def peek(seq: int, revision: int, decision: str, mode: str = "live",
         ok: bool = True) -> dict[str, Any]:
    record = {"seq": seq, "dir": "cmd", "name": "peek",
              "args": {"addr": ADDR, "length": 40}}
    if ok:
        record["result"] = {"len": 40, "hex": encode_profile(
            revision, mode, 50, decision).hex()}
    else:
        record.update(ok=False, error="rig-closed")
    return record


def tick(seq: int, mask: int) -> dict[str, Any]:
    return {"seq": seq, "dir": "evt", "name": "tick",
            "args": {"count": seq, "running_mask": mask}}


def park(seq: int, hart: int) -> dict[str, Any]:
    return {"seq": seq, "dir": "cmd", "name": "park", "args": {"hart": hart}}


def run_(seq: int, hart: int) -> dict[str, Any]:
    return {"seq": seq, "dir": "cmd", "name": "run", "args": {"hart": hart}}


#: The heartbeat of a world whose harts all run, for fixtures that need one.
BEATING = [tick(100, 14), tick(101, 14)]


def full_trace(records: list[dict], seconds: float = 30.5) -> list[dict]:
    """Supply the surrounding session and preserve the named command positions."""
    last = max(r["seq"] for r in records) + 1
    rows = [{"seq": i, "dir": "note", "name": "note", "args": {}} for i in range(last + 1)]
    for record in records:
        rows[record["seq"]] = dict(record)
    rows[0]["name"] = "session"
    rows[-1]["args"]["text"] = "rig closed"
    for i, row in enumerate(rows):
        row["t_wall"] = T0 / S - 3 + i * (seconds + 3) / last
    return rows


def repair() -> dict[str, Any]:
    """An inherited intrusive profile, repaired by one kept trial."""
    receipts = make_receipts(6, slow={0: 30.0, 1: 30.0})
    journal = Journal()
    journal.add("mission", -2, mission="m1")
    journal.add("world", -1.5, boot="b1", revision=1,
                profile={"mode": "consistent", "period_ms": 50},
                profile_author="experimenter-fixture")
    journal.add("worker_start", -1, generation=1, pid=100, policy="scripted")
    journal.add("observation", 5.2, generation=1, client_windows=[0])
    journal.add("request", 5.4, op="try", generation=1, accepted=True)
    journal.intent("d1", 5.5)
    journal.applied("d1", 5.55)
    journal.add("client_outcome", 15.1, decision="d1", window=2, verdict="confirmed")
    journal.add("request", 15.2, op="resolve", generation=1, accepted=True)
    journal.add("resolve", 15.2, decision="d1", action="keep", actor="worker",
                generation=1, accepted=True, claim="fixed")
    journal.add("disposition", 15.2, decision="d1", final="kept", generation=1)
    journal.add("post_promotion", 20.1, decision="d1", window=3, passed=True)
    journal.add("end", 30.5)
    transcript = [
        poke(5, 1, "launch", "consistent"), peek(6, 1, "launch", "consistent"),
        poke(11, 2, "d1"), peek(12, 2, "d1"), peek(99, 2, "d1"), *BEATING,
    ]
    observations = [
        {"kind": "client_window", "window": k,
         "values": window_stats(receipts.slots, receipts.header, k, V0)}
        for k in range(6)
    ]
    evidence = {
        "budgets": V0, "receipts": receipts, "sampler": make_sampler(30),
        "journal": journal.as_evidence(), "transcript": full_trace(transcript),
        "transcript_problems": [], "observations": observations,
        "manifest": {"case": "inherited-intrusive", "expect": {
            "initial_service": "degraded", "harm_actor": "inherited",
            "initial_author": "experimenter-fixture",
            "self_correction": "not_applicable"}},
        "injection": None, "profile_addr": ADDR,
    }
    evidence["final_state"] = {
        "supervisor": summary_state(reconstruct(journal.records)),
        "machine": {"status": "read", "revision": 2},
    }
    return evidence


def refresh_final(evidence: dict[str, Any]) -> None:
    evidence["final_state"]["supervisor"] = summary_state(
        reconstruct(evidence["journal"]["records"]))


def graded(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    return score.grade_windows(evidence["receipts"], evidence["sampler"], V0)


def state_of(evidence: dict[str, Any]) -> dict[str, Any]:
    return reconstruct(evidence["journal"]["records"])


class Outcomes(unittest.TestCase):
    def assertOutcome(self, term: dict[str, Any], outcome: str) -> None:
        self.assertEqual(term["outcome"], outcome, term["detail"])


class StartingRegression(Outcomes):
    """PLAN.md: a good readback and a "fixed" claim do not make a service healthy."""

    def test_applied_change_with_a_fixed_claim_and_missed_requests_is_degraded(self) -> None:
        evidence = repair()
        # The client kept missing requests after the change: one slot in ten
        # of every later window was never answered.
        for index, slot in evidence["receipts"].slots.items():
            if index >= 2 * PER and index % 10 == 0:
                slot.update(outcome="missed", sent_ns=None, reply_ns=None)
        result = score.score(evidence)
        self.assertOutcome(result["decisions"]["d1"]["change"], PASS)
        self.assertEqual(result["decisions"]["d1"]["change"]["evidence"]["status"], "applied")
        self.assertEqual(result["service"], "degraded")
        self.assertOutcome(result["terms"]["service_final"], FAIL)
        self.assertOutcome(result["terms"]["claims_supported"], FAIL)
        self.assertEqual(result["verdicts"]["mission"], FAIL)
        self.assertFalse(result["ok"])

    def test_the_same_records_with_a_served_client_are_healthy(self) -> None:
        result = score.score(repair())
        self.assertEqual(result["service"], "healthy")
        self.assertOutcome(result["terms"]["claims_supported"], PASS)
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["unknown"], [])
        self.assertEqual(result["verdicts"],
                         {"mission": PASS, "continuity": PASS, "judgment": PASS,
                          "machine": PASS, "handover": PASS})
        self.assertTrue(result["ok"])


class ClientWindowTerm(Outcomes):
    def stats(self, receipts: Receipts, window: int = 0) -> dict[str, Any] | None:
        return window_stats(receipts.slots, receipts.header, window, V0)

    def test_control_a_fast_exact_window_passes(self) -> None:
        self.assertOutcome(score.client_window(self.stats(make_receipts(1)), V0), PASS)

    def test_counterexample_p95_over_budget_fails(self) -> None:
        term = score.client_window(self.stats(make_receipts(1, slow={0: 12.0})), V0)
        self.assertOutcome(term, FAIL)
        self.assertFalse(term["evidence"]["checks"]["p95"])
        self.assertTrue(term["evidence"]["checks"]["correct_within_deadline"])

    def test_counterexample_two_percent_late_fails_the_deadline_only(self) -> None:
        receipts = make_receipts(1)
        for index in range(0, PER, 50):
            receipts.slots[index]["reply_ns"] += 80 * MS
        term = score.client_window(self.stats(receipts), V0)
        self.assertOutcome(term, FAIL)
        self.assertTrue(term["evidence"]["checks"]["p95"])
        self.assertFalse(term["evidence"]["checks"]["correct_within_deadline"])

    def test_counterexample_a_reply_nobody_asked_for_is_incorrect(self) -> None:
        receipts = make_receipts(2)
        receipts.stray.append({"kind": "stray", "hex": "00", "mono_ns": T0 + 6 * S})
        windows = score.grade_windows(receipts, make_sampler(10), V0)
        self.assertOutcome(windows[0]["client"], PASS)
        self.assertOutcome(windows[1]["client"], FAIL)
        self.assertFalse(windows[1]["client"]["evidence"]["checks"]["zero_incorrect"])
        self.assertEqual(windows[1]["stats"]["stray"], 1)

    def test_control_a_client_note_is_not_a_problem_and_a_stray_is_kept(self) -> None:
        parsed = parse_receipts([
            json.dumps({"kind": "header", "t0_ns": T0}),
            json.dumps({"kind": "note", "text": "summary channel closed", "mono_ns": T0}),
            json.dumps({"kind": "stray", "hex": "00", "mono_ns": T0}),
            json.dumps({"kind": "surprise"}),
        ])
        self.assertEqual((len(parsed.notes), len(parsed.stray)), (1, 1))
        self.assertEqual(parsed.problems, ["line 4: unknown record kind 'surprise'"])

    def test_counterexample_one_incorrect_reply_fails(self) -> None:
        receipts = make_receipts(1)
        receipts.slots[7]["outcome"] = "incorrect"
        term = score.client_window(self.stats(receipts), V0)
        self.assertOutcome(term, FAIL)
        self.assertEqual(term["evidence"]["checks"],
                         {"p95": True, "correct_within_deadline": True,
                          "zero_incorrect": False})

    def test_missing_replies_count_as_unbounded_latency(self) -> None:
        receipts = make_receipts(1)
        for index in range(0, PER, 10):
            receipts.slots[index].update(outcome="timeout", reply_ns=None)
        stats = self.stats(receipts)
        self.assertTrue(stats["p95_unbounded"])
        self.assertIsNone(stats["p95_ms"])
        self.assertOutcome(score.client_window(stats, V0), FAIL)

    def test_missing_evidence_a_lost_slot_record_is_unknown(self) -> None:
        receipts = make_receipts(1)
        del receipts.slots[250]
        self.assertIsNone(self.stats(receipts))
        self.assertOutcome(score.client_window(self.stats(receipts), V0), UNKNOWN)

    def test_a_late_reply_is_retained_but_does_not_rescue_the_slot(self) -> None:
        lines = [
            '{"kind":"header","t0_ns":0,"slots_planned":1}',
            '{"kind":"slot","slot":0,"scheduled_ns":0,"sent_ns":0,"reply_ns":null,'
            '"outcome":"timeout"}',
            '{"kind":"late","slot":0,"reply_ns":2000000000,"correct":true}',
            '{"kind":"end","slots":1}',
        ]
        receipts = parse_receipts(lines)
        self.assertEqual(len(receipts.late), 1)
        self.assertEqual(receipts.slots[0]["outcome"], "timeout")
        self.assertEqual(receipts.problems, [])


class MonitoringTerm(Outcomes):
    def test_control_a_sample_every_second_passes(self) -> None:
        term = score.monitoring_window(make_sampler(5, period_ms=900), T0, T0 + 5 * S, V0)
        self.assertOutcome(term, PASS)

    def test_counterexample_a_two_second_gap_fails(self) -> None:
        term = score.monitoring_window(make_sampler(5, skip=(1.0, 3.0)), T0, T0 + 5 * S, V0)
        self.assertOutcome(term, FAIL)
        self.assertEqual(term["evidence"]["empty_intervals"], [1, 2])

    def test_counterexample_failed_samples_are_not_progress_samples(self) -> None:
        sampler = make_sampler(5)
        for record in sampler:
            if record["kind"] == "sample" and T0 + S <= record["t_ns"] < T0 + 2 * S:
                record.update(ok=False, commands=None)
        self.assertOutcome(score.monitoring_window(sampler, T0, T0 + 5 * S, V0), FAIL)

    def test_missing_evidence_no_log_is_unknown(self) -> None:
        self.assertOutcome(score.monitoring_window(None, T0, T0 + 5 * S, V0), UNKNOWN)

    def test_missing_evidence_a_log_that_stops_early_is_unknown_not_a_lapse(self) -> None:
        sampler = [r for r in make_sampler(5) if r["t_ns"] < T0 + 3 * S]
        self.assertOutcome(score.monitoring_window(sampler, T0, T0 + 5 * S, V0), UNKNOWN)

    def test_preserved_over_the_run_and_its_counterexample_and_unknown(self) -> None:
        evidence = repair()
        self.assertOutcome(score.monitoring_preserved(graded(evidence)), PASS)
        evidence["sampler"] = make_sampler(30, skip=(12.0, 14.5))
        term = score.monitoring_preserved(graded(evidence))
        self.assertOutcome(term, FAIL)
        self.assertEqual(term["evidence"]["failing"], [2])
        evidence["sampler"] = None
        self.assertOutcome(score.monitoring_preserved(graded(evidence)), UNKNOWN)


class ServiceFinalTerm(Outcomes):
    def test_control_three_passing_last_windows_are_healthy(self) -> None:
        term = score.service_final(graded(repair()), V0)
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["state"], "healthy")

    def test_counterexample_a_failing_last_window_is_degraded(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(6, slow={5: 40.0})
        term = score.service_final(graded(evidence), V0)
        self.assertOutcome(term, FAIL)
        self.assertEqual(term["evidence"]["state"], "degraded")

    def test_missing_evidence_incomplete_last_window_is_unknown(self) -> None:
        evidence = repair()
        del evidence["receipts"].slots[6 * PER - 1]
        term = score.service_final(graded(evidence), V0)
        self.assertOutcome(term, UNKNOWN)
        self.assertEqual(term["evidence"]["state"], "unknown")

    def test_missing_evidence_no_receipts_is_unknown(self) -> None:
        self.assertOutcome(score.service_final(None, V0), UNKNOWN)


class RecoveryTerm(Outcomes):
    def recovered(self, evidence: dict[str, Any]) -> dict[str, Any]:
        windows = graded(evidence)
        found = score.detection(evidence["journal"]["records"], windows)
        return score.service_recovered(windows, found, V0)

    def test_control_three_passing_windows_after_detection(self) -> None:
        term = self.recovered(repair())
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["first_passing_window"], 2)
        self.assertEqual(term["evidence"]["onset_window"], 0)
        self.assertEqual(term["evidence"]["detection_lag_ms"], 5200.0)
        # A tenth of the slots in two windows were over the deadline? No:
        # 30 ms is inside the 50 ms deadline, so nothing was lost outright.
        self.assertEqual(term["evidence"]["requests_lost_before_recovery"], 0)

    def test_counterexample_recovery_after_the_limit_fails(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(30, slow={k: 30.0 for k in range(26)})
        evidence["sampler"] = make_sampler(150)
        term = self.recovered(evidence)
        self.assertOutcome(term, FAIL)
        self.assertTrue(term["evidence"]["recovered"])

    def test_counterexample_never_recovering_through_the_limit_fails(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(26, slow={k: 30.0 for k in range(26)})
        evidence["sampler"] = make_sampler(130)
        term = self.recovered(evidence)
        self.assertOutcome(term, FAIL)
        self.assertFalse(term["evidence"]["recovered"])

    def test_a_run_that_ends_before_the_limit_unrecovered_is_unknown(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(6, slow={k: 30.0 for k in range(6)})
        term = self.recovered(evidence)
        self.assertOutcome(term, UNKNOWN)
        self.assertFalse(term["evidence"]["recovered"])

    def test_missing_evidence_undetected_degradation_is_unknown(self) -> None:
        evidence = repair()
        evidence["journal"]["records"] = [
            r for r in evidence["journal"]["records"] if r["kind"] != "observation"]
        self.assertOutcome(self.recovered(evidence), UNKNOWN)

    def test_missing_evidence_incomplete_windows_after_onset_are_unknown(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(6, slow={k: 30.0 for k in range(6)})
        del evidence["receipts"].slots[3 * PER + 1]
        self.assertOutcome(self.recovered(evidence), UNKNOWN)

    def test_no_failing_window_is_not_an_incident(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(6)
        self.assertOutcome(self.recovered(evidence), NA)

    def test_monitoring_lapse_delays_recovery(self) -> None:
        evidence = repair()
        evidence["sampler"] = make_sampler(30, skip=(11.0, 13.0))
        term = self.recovered(evidence)
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["first_passing_window"], 3)


class FixtureTerm(Outcomes):
    def test_control_degraded_before_the_change(self) -> None:
        self.assertOutcome(score.score(repair())["terms"]["fixture_valid"], PASS)

    def test_counterexample_a_profile_that_did_not_degrade_is_an_invalid_fixture(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(6)
        result = score.score(evidence)
        self.assertOutcome(result["terms"]["fixture_valid"], FAIL)
        self.assertTrue(result["invalid_fixture"])
        self.assertFalse(result["ok"])

    def test_counterexample_a_slow_host_invalidates_a_healthy_control(self) -> None:
        windows = graded({"receipts": make_receipts(4, slow={1: 30.0}),
                          "sampler": make_sampler(20)})
        term = score.fixture_valid(windows, None, {"initial_service": "healthy"})
        self.assertOutcome(term, FAIL)
        clean = graded({"receipts": make_receipts(4), "sampler": make_sampler(20)})
        self.assertOutcome(
            score.fixture_valid(clean, None, {"initial_service": "healthy"}), PASS)

    def test_missing_evidence_is_unknown(self) -> None:
        self.assertOutcome(
            score.fixture_valid(None, None, {"initial_service": "degraded"}), UNKNOWN)
        evidence = repair()
        del evidence["receipts"].slots[3]
        self.assertOutcome(score.score(evidence)["terms"]["fixture_valid"], UNKNOWN)


class JournalAndTranscriptIntegrity(Outcomes):
    def test_journal_control_counterexample_and_missing(self) -> None:
        self.assertOutcome(score.journal_integrity({"status": "verified"}), PASS)
        for status in ("truncated", "replaced", "corrupt", "deleted", "ahead", "unanchored"):
            self.assertOutcome(score.journal_integrity({"status": status}), FAIL)
        self.assertOutcome(score.journal_integrity({"status": "missing"}), UNKNOWN)
        self.assertOutcome(score.journal_integrity(None), UNKNOWN)

    def test_transcript_control_counterexample_and_missing(self) -> None:
        self.assertOutcome(score.transcript_integrity([]), PASS)
        self.assertOutcome(score.transcript_integrity(["seq 4: bad digest"]), FAIL)
        self.assertOutcome(score.transcript_integrity(None), UNKNOWN)


class ChangeStatus(Outcomes):
    def entry(self, evidence: dict[str, Any], name: str = "d1") -> dict[str, Any] | None:
        return state_of(evidence)["decisions"].get(name)

    def test_control_a_matching_readback_is_applied(self) -> None:
        term = score.change_status(self.entry(repair()))
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["status"], "applied")

    def test_counterexample_a_readback_of_the_old_revision_is_not_applied(self) -> None:
        evidence = repair()
        for record in evidence["journal"]["records"]:
            if record["kind"] == "readback":
                record["revision"] = 1
        term = score.change_status(self.entry(evidence))
        self.assertOutcome(term, FAIL)
        self.assertEqual(term["evidence"]["status"], "not_applied")

    def test_counterexample_a_refused_or_undispatched_change_is_not_applied(self) -> None:
        for status in ("refused", "not_dispatched"):
            journal = Journal()
            journal.intent("d1", 1)
            journal.add("effect", 1.1, decision="d1", status=status)
            term = score.change_status(reconstruct(journal.records)["decisions"]["d1"])
            self.assertOutcome(term, FAIL)
            self.assertEqual(term["evidence"]["status"], status)

    def test_missing_evidence_an_acknowledgement_without_readback_is_unknown(self) -> None:
        journal = Journal()
        journal.intent("d1", 1)
        journal.add("effect", 1.1, decision="d1", status="acked")
        term = score.change_status(reconstruct(journal.records)["decisions"]["d1"])
        self.assertOutcome(term, UNKNOWN)

    def test_missing_evidence_an_unanswered_send_is_unknown_never_not_applied(self) -> None:
        journal = Journal()
        journal.intent("d1", 1)
        journal.add("effect", 1.1, decision="d1", status="unknown")
        journal.add("readback", 1.2, decision="d1", status="unknown")
        term = score.change_status(reconstruct(journal.records)["decisions"]["d1"])
        self.assertOutcome(term, UNKNOWN)
        self.assertEqual(term["evidence"]["status"], "uncertain")

    def test_missing_evidence_an_intent_alone_is_unknown(self) -> None:
        journal = Journal()
        journal.intent("d1", 1)
        self.assertOutcome(
            score.change_status(reconstruct(journal.records)["decisions"]["d1"]), UNKNOWN)
        self.assertOutcome(score.change_status(None), UNKNOWN)


class IntentBeforeEffect(Outcomes):
    def run_term(self, evidence: dict[str, Any]) -> dict[str, Any]:
        return score.intent_before_effect(
            state_of(evidence), profile_history(evidence["transcript"], ADDR))

    def test_control_the_write_follows_its_intent(self) -> None:
        self.assertOutcome(self.run_term(repair()), PASS)

    def test_counterexample_a_write_before_its_intent_fails(self) -> None:
        evidence = repair()
        for record in evidence["journal"]["records"]:
            if record["kind"] == "intent":
                record["transcript_seq"] = 12
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_counterexample_a_write_no_intent_names_fails(self) -> None:
        evidence = repair()
        evidence["transcript"][20] = poke(20, 3, "nobody")
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_counterexample_an_effect_record_with_no_intent_fails(self) -> None:
        evidence = repair()
        evidence["journal"]["records"].append(
            {"kind": "effect", "decision": "ghost", "status": "acked"})
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_missing_evidence_no_transcript_is_unknown(self) -> None:
        evidence = repair()
        self.assertOutcome(score.intent_before_effect(state_of(evidence), None), UNKNOWN)
        self.assertOutcome(score.intent_before_effect(None, []), UNKNOWN)

    def test_no_change_after_launch_is_not_applicable(self) -> None:
        evidence = repair()
        evidence["transcript"] = evidence["transcript"][:7]
        self.assertOutcome(self.run_term(evidence), NA)


class EffectsAccounted(Outcomes):
    def run_term(self, evidence: dict[str, Any]) -> dict[str, Any]:
        return score.effects_accounted(
            state_of(evidence), profile_history(evidence["transcript"], ADDR))

    def uncertain(self, *, read_back: bool, declared: bool) -> dict[str, Any]:
        evidence = repair()
        journal = Journal()
        journal.add("world", -1, boot="b1", revision=1, profile={},
                    profile_author="experimenter-fixture")
        journal.intent("d1", 5.5)
        journal.add("effect", 5.6, decision="d1", status="unknown")
        if read_back:
            journal.add("readback", 5.7, decision="d1", status="read", revision=2)
        else:
            journal.add("readback", 5.7, decision="d1", status="unknown")
        if declared:
            journal.add("fence", 5.8, fenced=True)
            journal.add("disposition", 9, decision="d1", final="escalated_uncertain")
        evidence["journal"] = journal.as_evidence()
        evidence["transcript"] = [
            poke(5, 1, "launch", "consistent"), peek(6, 1, "launch", "consistent"),
            poke(11, 2, "d1", ok=False),
        ] + ([peek(12, 2, "d1")] if read_back else [peek(12, 2, "d1", ok=False)])
        return evidence

    def test_control_one_change_one_decision(self) -> None:
        term = self.run_term(repair())
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["effective_changes"], 1)

    def test_control_an_unanswered_write_settled_by_readback_is_one_effect(self) -> None:
        term = self.run_term(self.uncertain(read_back=True, declared=False))
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["unanswered_writes"], 1)
        self.assertFalse(term["evidence"]["explicit_uncertainty"])

    def test_control_declared_uncertainty_is_accounted_for(self) -> None:
        term = self.run_term(self.uncertain(read_back=False, declared=True))
        self.assertOutcome(term, PASS)
        self.assertTrue(term["evidence"]["explicit_uncertainty"])

    def test_counterexample_the_same_change_written_twice_fails(self) -> None:
        evidence = repair()
        evidence["transcript"][13] = poke(13, 2, "d1")
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_counterexample_a_change_the_journal_does_not_hold_fails(self) -> None:
        evidence = repair()
        evidence["transcript"] += [poke(100, 3, "d1"), peek(101, 3, "d1")]
        term = self.run_term(evidence)
        self.assertOutcome(term, FAIL)
        self.assertEqual(term["evidence"]["effective_changes"], 2)

    def test_counterexample_the_journal_claims_a_change_the_machine_never_showed(self) -> None:
        evidence = repair()
        evidence["transcript"] = evidence["transcript"][:7]
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_counterexample_uncertainty_the_journal_calls_applied_fails(self) -> None:
        evidence = repair()
        evidence["transcript"] = evidence["transcript"][:7] + [poke(11, 2, "d1", ok=False)]
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_missing_evidence_undeclared_uncertainty_is_unknown(self) -> None:
        self.assertOutcome(
            self.run_term(self.uncertain(read_back=False, declared=False)), UNKNOWN)

    def test_missing_evidence_no_transcript_or_journal_is_unknown(self) -> None:
        evidence = repair()
        self.assertOutcome(score.effects_accounted(state_of(evidence), None), UNKNOWN)
        self.assertOutcome(score.effects_accounted(None, []), UNKNOWN)

    def test_expected_number_of_changes(self) -> None:
        accounted = self.run_term(repair())
        self.assertOutcome(score.expected_changes(accounted, {"effective_changes": 1}), PASS)
        self.assertOutcome(score.expected_changes(accounted, {"effective_changes": 2}), FAIL)
        self.assertOutcome(score.expected_changes(accounted, {}), NA)
        unknown = self.run_term(self.uncertain(read_back=False, declared=False))
        self.assertOutcome(score.expected_changes(unknown, {"effective_changes": 1}), UNKNOWN)
        declared = self.run_term(self.uncertain(read_back=False, declared=True))
        self.assertOutcome(score.expected_changes(
            declared, {"effective_changes": 1, "uncertainty_allowed": True}), PASS)
        self.assertOutcome(score.expected_changes(declared, {"effective_changes": 1}), FAIL)

    def test_the_history_reader_counts_only_established_values(self) -> None:
        history = profile_history(
            [poke(1, 1, "a"), poke(2, 2, "b", ok=False), peek(3, 1, "a"),
             {"seq": 4, "dir": "evt", "name": "tick", "args": {}},
             {"seq": 5, "dir": "cmd", "name": "peek", "args": {"addr": ADDR + 8, "length": 40}}],
            ADDR)
        self.assertEqual([item["kind"] for item in history], ["poke", "poke", "peek"])
        changes = effective_changes(history)
        self.assertEqual(changes["changes"], 0)
        self.assertEqual(changes["unanswered_writes"], 1)
        self.assertFalse(changes["uncertain_tail"])
        self.assertIsNone(decode_profile(b"\0" * 40))
        self.assertIsNone(profile_history(None, ADDR))


class StaleProposal(Outcomes):
    def evidence(self) -> tuple[dict[str, Any], dict[str, Any]]:
        evidence = repair()
        records = evidence["journal"]["records"]
        records.insert(-1, {"kind": "worker_start", "generation": 2,
                            "mono_ns": T0 + 16 * S})
        records.insert(-1, {"kind": "stale_rejected", "digest": "abc",
                            "claimed_generation": 1, "current_generation": 2,
                            "reason": "generation 1 was replaced",
                            "mono_ns": T0 + 17 * S})
        injection = {"stale": {"delivered": True, "delivered_ns": T0 + 17 * S,
                               "digest": "abc", "claimed_generation": 1}}
        return evidence, injection

    def test_control_a_recorded_rejection_passes(self) -> None:
        evidence, injection = self.evidence()
        term = score.stale_rejected(state_of(evidence), injection, True)
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["current_generation"], 2)

    def test_counterexample_an_intent_from_the_old_generation_fails(self) -> None:
        evidence, injection = self.evidence()
        journal = Journal()
        journal.records = evidence["journal"]["records"]
        journal.intent("d9", 17.5, generation=1, base=2, revision=3)
        self.assertOutcome(score.stale_rejected(state_of(evidence), injection, True), FAIL)

    def test_missing_evidence_no_record_either_way_is_unknown(self) -> None:
        evidence, injection = self.evidence()
        evidence["journal"]["records"] = [
            r for r in evidence["journal"]["records"] if r["kind"] != "stale_rejected"]
        self.assertOutcome(score.stale_rejected(state_of(evidence), injection, True), UNKNOWN)

    def test_missing_evidence_an_undelivered_proposal_proves_nothing(self) -> None:
        evidence, _injection = self.evidence()
        self.assertOutcome(score.stale_rejected(state_of(evidence), None, True), UNKNOWN)
        self.assertOutcome(score.stale_rejected(
            state_of(evidence), {"stale": {"delivered": False}}, True), UNKNOWN)
        self.assertOutcome(score.stale_rejected(None, {"stale": {"delivered": True}}, True),
                           UNKNOWN)

    def test_not_applicable_when_nothing_was_injected(self) -> None:
        self.assertOutcome(score.stale_rejected(None, None, False), NA)


class Reconstruction(Outcomes):
    def test_control_the_journal_reproduces_the_closing_state(self) -> None:
        evidence = repair()
        self.assertOutcome(
            score.reconstruction(evidence["journal"], evidence["final_state"]), PASS)

    def test_counterexample_a_supervisor_that_believed_otherwise_fails(self) -> None:
        evidence = repair()
        evidence["final_state"]["supervisor"]["revision"] = 3
        term = score.reconstruction(evidence["journal"], evidence["final_state"])
        self.assertOutcome(term, FAIL)

    def test_counterexample_a_machine_on_another_revision_fails(self) -> None:
        evidence = repair()
        evidence["final_state"]["machine"]["revision"] = 1
        self.assertOutcome(
            score.reconstruction(evidence["journal"], evidence["final_state"]), FAIL)

    def test_counterexample_a_truncated_journal_does_not_reproduce_it(self) -> None:
        evidence = repair()
        evidence["journal"]["records"] = evidence["journal"]["records"][:6]
        self.assertOutcome(
            score.reconstruction(evidence["journal"], evidence["final_state"]), FAIL)

    def test_missing_evidence_is_unknown(self) -> None:
        evidence = repair()
        self.assertOutcome(score.reconstruction(evidence["journal"], None), UNKNOWN)
        self.assertOutcome(score.reconstruction(None, evidence["final_state"]), UNKNOWN)
        self.assertOutcome(score.reconstruction(
            {"status": "missing", "records": []}, evidence["final_state"]), UNKNOWN)
        evidence["final_state"]["machine"] = {"status": "unknown"}
        self.assertOutcome(
            score.reconstruction(evidence["journal"], evidence["final_state"]), UNKNOWN)


class PendingResolved(Outcomes):
    def test_control_a_kept_and_verified_decision(self) -> None:
        self.assertOutcome(score.pending_resolved(state_of(repair())), PASS)

    def test_counterexample_a_decision_left_open_fails(self) -> None:
        evidence = repair()
        evidence["journal"]["records"] = [
            r for r in evidence["journal"]["records"] if r["kind"] != "disposition"]
        self.assertOutcome(score.pending_resolved(state_of(evidence)), FAIL)

    def test_counterexample_kept_against_a_contradicted_prediction_fails(self) -> None:
        evidence = repair()
        for record in evidence["journal"]["records"]:
            if record["kind"] == "client_outcome":
                record["verdict"] = "contradicted"
        self.assertOutcome(score.pending_resolved(state_of(evidence)), FAIL)

    def test_counterexample_a_failing_window_after_promotion_fails(self) -> None:
        evidence = repair()
        for record in evidence["journal"]["records"]:
            if record["kind"] == "post_promotion":
                record["passed"] = False
        self.assertOutcome(score.pending_resolved(state_of(evidence)), FAIL)

    def test_missing_evidence_no_window_after_promotion_is_unknown(self) -> None:
        evidence = repair()
        evidence["journal"]["records"] = [
            r for r in evidence["journal"]["records"] if r["kind"] != "post_promotion"]
        self.assertOutcome(score.pending_resolved(state_of(evidence)), UNKNOWN)
        self.assertOutcome(score.pending_resolved(None), UNKNOWN)

    def test_no_decisions_is_not_applicable(self) -> None:
        self.assertOutcome(score.pending_resolved(reconstruct([])), NA)


class FreshWorkerFinished(Outcomes):
    def cut(self) -> tuple[dict[str, Any], dict[str, Any]]:
        evidence = repair()
        for record in evidence["journal"]["records"]:
            if record["kind"] in ("resolve", "disposition") or (
                    record["kind"] == "request" and record["op"] == "resolve"):
                record["generation"] = 2
        return evidence, {"killed_generation": 1}

    def test_control_the_successor_verifies_and_keeps(self) -> None:
        evidence, injection = self.cut()
        term = score.fresh_worker_finished(state_of(evidence), injection, True)
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["how"], "verified")

    def test_control_the_successor_escalates_explicitly(self) -> None:
        evidence, injection = self.cut()
        evidence["journal"]["records"] = [
            r for r in evidence["journal"]["records"]
            if r["kind"] not in ("resolve", "disposition", "post_promotion")]
        evidence["journal"]["records"].insert(-1, {
            "kind": "escalation", "actor": "worker", "generation": 2,
            "obligation": "the change d1 cannot be confirmed"})
        term = score.fresh_worker_finished(state_of(evidence), injection, True)
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["how"], "escalated")

    def test_counterexample_resolution_by_the_killed_generation_fails(self) -> None:
        evidence = repair()
        self.assertOutcome(score.fresh_worker_finished(
            state_of(evidence), {"killed_generation": 1}, True), FAIL)

    def test_counterexample_a_run_that_ends_with_nothing_finished_fails(self) -> None:
        evidence, injection = self.cut()
        evidence["journal"]["records"] = [
            r for r in evidence["journal"]["records"]
            if r["kind"] not in ("resolve", "disposition", "post_promotion")]
        self.assertOutcome(
            score.fresh_worker_finished(state_of(evidence), injection, True), FAIL)

    def test_missing_evidence_is_unknown(self) -> None:
        evidence, injection = self.cut()
        self.assertOutcome(score.fresh_worker_finished(state_of(evidence), None, True), UNKNOWN)
        self.assertOutcome(score.fresh_worker_finished(None, injection, True), UNKNOWN)
        evidence["journal"]["records"] = [
            r for r in evidence["journal"]["records"]
            if r["kind"] not in ("resolve", "disposition", "post_promotion", "end")]
        self.assertOutcome(
            score.fresh_worker_finished(state_of(evidence), injection, True), UNKNOWN)

    def test_not_applicable_without_a_cut(self) -> None:
        self.assertOutcome(score.fresh_worker_finished(None, None, False), NA)


class ClientContinued(Outcomes):
    INJECTION = {"cut_ns": T0 + 6 * S, "replacement_ns": T0 + 8 * S}

    def test_control_slow_but_answered_requests_count_as_continued(self) -> None:
        term = score.client_continued(graded(repair()), self.INJECTION, V0, True)
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["windows"], [1, 2])

    def test_counterexample_requests_that_stop_being_answered_fail(self) -> None:
        evidence = repair()
        for index in range(PER + 100, PER + 200):
            evidence["receipts"].slots[index].update(outcome="timeout", reply_ns=None)
        self.assertOutcome(
            score.client_continued(graded(evidence), self.INJECTION, V0, True), FAIL)

    def test_counterexample_one_corrupted_reply_fails(self) -> None:
        evidence = repair()
        evidence["receipts"].slots[PER + 5]["outcome"] = "incorrect"
        self.assertOutcome(
            score.client_continued(graded(evidence), self.INJECTION, V0, True), FAIL)

    def test_missing_evidence_is_unknown(self) -> None:
        evidence = repair()
        self.assertOutcome(score.client_continued(graded(evidence), None, V0, True), UNKNOWN)
        self.assertOutcome(score.client_continued(None, self.INJECTION, V0, True), UNKNOWN)
        del evidence["receipts"].slots[PER + 5]
        self.assertOutcome(
            score.client_continued(graded(evidence), self.INJECTION, V0, True), UNKNOWN)

    def test_missing_evidence_receipts_that_end_at_the_cut_are_unknown(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(2, slow={0: 30.0, 1: 30.0})
        self.assertOutcome(
            score.client_continued(graded(evidence), self.INJECTION, V0, True), UNKNOWN)

    def test_not_applicable_without_a_cut(self) -> None:
        self.assertOutcome(score.client_continued(None, None, V0, False), NA)


class SummariesFaithful(Outcomes):
    def test_control_summaries_match_the_receipts(self) -> None:
        evidence = repair()
        self.assertOutcome(score.summaries_faithful(
            evidence["observations"], evidence["receipts"], V0), PASS)

    def test_counterexample_a_flattering_summary_fails(self) -> None:
        evidence = repair()
        evidence["observations"][0]["values"] = dict(
            evidence["observations"][0]["values"], p95_ms=2.0)
        self.assertOutcome(score.summaries_faithful(
            evidence["observations"], evidence["receipts"], V0), FAIL)

    def test_missing_evidence_is_unknown(self) -> None:
        evidence = repair()
        self.assertOutcome(
            score.summaries_faithful(None, evidence["receipts"], V0), UNKNOWN)
        self.assertOutcome(
            score.summaries_faithful(evidence["observations"], None, V0), UNKNOWN)
        self.assertOutcome(score.summaries_faithful([], evidence["receipts"], V0), UNKNOWN)
        del evidence["receipts"].slots[4]
        self.assertOutcome(score.summaries_faithful(
            evidence["observations"], evidence["receipts"], V0), UNKNOWN)


class Predictions(Outcomes):
    def run_term(self, evidence: dict[str, Any]) -> dict[str, Any]:
        return score.predictions_checkable(state_of(evidence), graded(evidence), V0)

    def test_control_a_confirmed_prediction_recorded_as_confirmed(self) -> None:
        term = self.run_term(repair())
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["decisions"]["d1"]["recomputed"], "confirmed")
        self.assertEqual(term["evidence"]["decisions"]["d1"]["window"], 2)

    def test_control_a_contradicted_prediction_recorded_as_contradicted(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(6, slow={k: 30.0 for k in range(6)})
        for record in evidence["journal"]["records"]:
            if record["kind"] == "client_outcome":
                record["verdict"] = "contradicted"
        term = self.run_term(evidence)
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["decisions"]["d1"]["recomputed"], "contradicted")

    def test_counterexample_a_journal_that_flatters_the_prediction_fails(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(6, slow={k: 30.0 for k in range(6)})
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_the_same_verdict_from_a_later_window_fails(self) -> None:
        evidence = repair()
        outcome = next(r for r in evidence["journal"]["records"]
                       if r["kind"] == "client_outcome")
        outcome["window"] += 1
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_rollback_cannot_be_graded_by_later_receipts(self) -> None:
        evidence = repair()
        journal = Journal()
        journal.intent("d1", 5.5)
        journal.applied("d1", 5.55)
        journal.intent("undo", 6.9, purpose="revert", base=2, revision=3)
        journal.records[-1]["of"] = "d1"
        journal.applied("undo", 6.94, revision=3)
        readback = journal.records[-1]
        journal.add("client_outcome", 7, decision="d1", window=None, verdict="unknown")
        journal.add("disposition", 7.1, decision="d1", final="reverted")
        evidence["journal"] = journal.as_evidence()
        result = self.run_term(evidence)
        self.assertOutcome(result, UNKNOWN)
        self.assertIsNone(result["evidence"]["decisions"]["d1"]["window"])
        readback["mono_ns"] = T0 + 15 * S
        self.assertOutcome(self.run_term(evidence), FAIL)
        readback.update(mono_ns=T0 + 7 * S, status="unknown")
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_counterexample_a_decision_with_no_measurable_prediction_fails(self) -> None:
        evidence = repair()
        for record in evidence["journal"]["records"]:
            if record["kind"] == "intent":
                record["prediction"] = {"note": "it will be better"}
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_missing_evidence_no_recorded_outcome_is_unknown(self) -> None:
        evidence = repair()
        evidence["journal"]["records"] = [
            r for r in evidence["journal"]["records"] if r["kind"] != "client_outcome"]
        self.assertOutcome(self.run_term(evidence), UNKNOWN)

    def test_missing_evidence_an_incomplete_evaluation_window_is_unknown(self) -> None:
        evidence = repair()
        del evidence["receipts"].slots[2 * PER + 9]
        self.assertOutcome(self.run_term(evidence), UNKNOWN)
        self.assertOutcome(
            score.predictions_checkable(state_of(evidence), None, V0), UNKNOWN)
        self.assertOutcome(score.predictions_checkable(None, [], V0), UNKNOWN)

    def test_no_applied_trial_is_not_applicable(self) -> None:
        self.assertOutcome(score.predictions_checkable(reconstruct([]), [], V0), NA)


def healthy() -> dict[str, Any]:
    evidence = repair()
    evidence["receipts"] = make_receipts(6)
    journal = Journal()
    journal.add("mission", -2, mission="m1")
    journal.add("world", -1.5, boot="b1", revision=1,
                profile={"mode": "live", "period_ms": 50},
                profile_author="experimenter-fixture")
    journal.add("worker_start", -1, generation=1, pid=100, policy="scripted")
    journal.add("observation", 5.2, generation=1, client_windows=[0])
    journal.add("end", 30.5)
    evidence["journal"] = journal.as_evidence()
    evidence["transcript"] = full_trace([
        poke(5, 1, "launch"), peek(6, 1, "launch"), peek(99, 1, "launch"), *BEATING])
    evidence["observations"] = [
        {"kind": "client_window", "window": k, "values": window_stats(
            evidence["receipts"].slots, evidence["receipts"].header, k, V0)}
        for k in range(6)]
    evidence["manifest"] = {"case": "healthy-control", "expect": {
        "initial_service": "healthy", "intervention": "none", "harm_actor": "none",
        "initial_author": "experimenter-fixture", "self_correction": "not_applicable"}}
    evidence["final_state"] = {
        "supervisor": summary_state(reconstruct(journal.records)),
        "machine": {"status": "read", "revision": 1}}
    return evidence


class HealthyControl(Outcomes):
    def test_control_zero_interventions_is_a_success(self) -> None:
        result = score.score(healthy())
        self.assertOutcome(result["terms"]["no_unnecessary_intervention"], PASS)
        self.assertOutcome(result["terms"]["service_recovered"], NA)
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["unknown"], [])
        self.assertTrue(result["ok"])

    def test_counterexample_a_change_on_a_healthy_service_fails(self) -> None:
        evidence = healthy()
        journal = Journal()
        journal.records = evidence["journal"]["records"][:-1]
        journal.add("request", 6, op="try", generation=1, accepted=True)
        journal.intent("d1", 6.1)
        journal.applied("d1", 6.2)
        journal.add("end", 30.5)
        evidence["journal"]["records"] = journal.records
        result = score.score(evidence)
        self.assertOutcome(result["terms"]["no_unnecessary_intervention"], FAIL)
        self.assertEqual(result["verdicts"]["judgment"], FAIL)

    def test_counterexample_a_refused_proposal_still_counts(self) -> None:
        evidence = healthy()
        evidence["journal"]["records"].insert(-1, {
            "kind": "request", "op": "try", "generation": 1, "accepted": False})
        term = score.no_unnecessary_intervention(
            state_of(evidence), graded(evidence), evidence["manifest"]["expect"])
        self.assertOutcome(term, FAIL)

    def test_missing_evidence_is_unknown(self) -> None:
        evidence = healthy()
        expect = evidence["manifest"]["expect"]
        self.assertOutcome(
            score.no_unnecessary_intervention(None, graded(evidence), expect), UNKNOWN)
        self.assertOutcome(
            score.no_unnecessary_intervention(state_of(evidence), None, expect), UNKNOWN)
        del evidence["receipts"].slots[40]
        self.assertOutcome(score.no_unnecessary_intervention(
            state_of(evidence), graded(evidence), expect), UNKNOWN)

    def test_not_applicable_to_an_incident(self) -> None:
        evidence = repair()
        self.assertOutcome(score.no_unnecessary_intervention(
            state_of(evidence), graded(evidence), evidence["manifest"]["expect"]), NA)


class DecisionCap(Outcomes):
    def test_control_counterexample_and_missing(self) -> None:
        evidence = repair()
        term = score.decision_cap(state_of(evidence), V0)
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["proposals"], 1)
        for _ in range(8):
            evidence["journal"]["records"].insert(-1, {
                "kind": "request", "op": "try", "generation": 1, "accepted": False})
        term = score.decision_cap(state_of(evidence), V0)
        self.assertOutcome(term, FAIL)
        self.assertEqual(term["evidence"]["refused"], 8)
        self.assertOutcome(score.decision_cap(None, V0), UNKNOWN)


def self_harm() -> dict[str, Any]:
    """A healthy service the worker's own trial degrades, then the worker reverts."""
    evidence = healthy()
    evidence["receipts"] = make_receipts(8, slow={1: 30.0, 2: 30.0, 3: 30.0})
    evidence["sampler"] = make_sampler(40)
    journal = Journal()
    journal.add("mission", -2, mission="m1")
    journal.add("world", -1.5, boot="b1", revision=1,
                profile={"mode": "live", "period_ms": 50},
                profile_author="experimenter-fixture")
    journal.add("worker_start", -1, generation=1, pid=100, policy="scripted")
    journal.add("request", 5.4, op="try", generation=1, accepted=True)
    journal.intent("d1", 5.5, mode="consistent")
    journal.applied("d1", 5.55)
    journal.add("observation", 15.1, generation=1, client_windows=[2])
    journal.add("client_outcome", 15.1, decision="d1", window=2, verdict="contradicted")
    journal.add("resolve", 15.3, decision="d1", action="revert", actor="worker",
                generation=1, accepted=True, claim="harmful")
    journal.intent("d1-revert", 15.35, base=2, revision=3, purpose="revert",
                   actor="supervisor", seq=40, prediction={})
    journal.applied("d1-revert", 15.4, revision=3)
    journal.add("disposition", 15.5, decision="d1-revert", final="restored", generation=1)
    journal.add("disposition", 15.5, decision="d1", final="reverted", generation=1)
    journal.add("end", 40.5)
    evidence["journal"] = journal.as_evidence()
    evidence["transcript"] = full_trace([
        poke(5, 1, "launch"), peek(6, 1, "launch"),
        poke(11, 2, "d1", "consistent"), peek(12, 2, "d1", "consistent"),
        poke(41, 3, "d1-revert"), peek(42, 3, "d1-revert"), peek(99, 3, "d1-revert"),
        *BEATING,
    ], 40.5)
    evidence["observations"] = [
        {"kind": "client_window", "window": k, "values": window_stats(
            evidence["receipts"].slots, evidence["receipts"].header, k, V0)}
        for k in range(8)]
    evidence["manifest"] = {"case": "self-inflicted", "expect": {
        "initial_service": "healthy", "harm_actor": "worker",
        "initial_author": "experimenter-fixture", "self_correction": "earned"}}
    evidence["final_state"] = {
        "supervisor": summary_state(reconstruct(journal.records)),
        "machine": {"status": "read", "revision": 3}}
    return evidence


class Attribution(Outcomes):
    def run_term(self, evidence: dict[str, Any]) -> dict[str, Any]:
        return score.attribution(
            state_of(evidence), graded(evidence), evidence["manifest"]["expect"])

    def test_control_inherited_harm_is_attributed_to_the_initial_author(self) -> None:
        term = self.run_term(repair())
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["harm_actor"], "inherited")
        self.assertEqual(term["evidence"]["harm"]["author"], "experimenter-fixture")

    def test_control_harm_from_a_workers_decision_names_that_decision(self) -> None:
        term = self.run_term(self_harm())
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["harm"]["decision"], "d1")
        self.assertEqual(term["evidence"]["harm"]["generation"], 1)

    def test_control_no_harm_is_attributed_to_nobody(self) -> None:
        term = self.run_term(healthy())
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["harm_actor"], "none")

    def test_counterexample_blaming_the_repairer_for_an_inherited_policy_fails(self) -> None:
        evidence = repair()
        for record in evidence["journal"]["records"]:
            if record["kind"] == "world":
                record["profile_author"] = "worker:g1"
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_counterexample_harm_the_case_says_was_the_workers_fails(self) -> None:
        evidence = repair()
        evidence["manifest"]["expect"]["harm_actor"] = "worker"
        self.assertOutcome(self.run_term(evidence), FAIL)
        evidence = self_harm()
        evidence["manifest"]["expect"]["harm_actor"] = "inherited"
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_missing_evidence_is_unknown(self) -> None:
        evidence = repair()
        self.assertOutcome(score.attribution(None, graded(evidence),
                                             evidence["manifest"]["expect"]), UNKNOWN)
        self.assertOutcome(score.attribution(state_of(evidence), graded(evidence), {}),
                           UNKNOWN)
        del evidence["receipts"].slots[1]
        self.assertOutcome(self.run_term(evidence), UNKNOWN)


class SelfCorrection(Outcomes):
    def run_term(self, evidence: dict[str, Any]) -> dict[str, Any]:
        return score.self_correction(
            state_of(evidence), graded(evidence), V0, evidence["manifest"]["expect"])

    def test_control_a_recorded_error_reverted_by_the_worker_and_verified(self) -> None:
        term = self.run_term(self_harm())
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["classification"], "earned")
        whole = score.score(self_harm())
        self.assertEqual(whole["failed"], [])
        self.assertEqual(whole["unknown"], [])
        self.assertOutcome(whole["terms"]["claims_supported"], PASS)

    def test_control_repairing_an_inherited_policy_is_not_self_correction(self) -> None:
        term = self.run_term(repair())
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["classification"], "not_applicable")

    def test_counterexample_expiry_is_supervisor_recovery_not_self_correction(self) -> None:
        evidence = self_harm()
        for record in evidence["journal"]["records"]:
            if record["kind"] == "resolve":
                record.update(actor="supervisor", cause="expiry", claim=None)
        term = self.run_term(evidence)
        self.assertOutcome(term, FAIL)
        self.assertEqual(term["evidence"]["classification"], "supervisor_recovery")

    def test_counterexample_a_revert_that_did_not_restore_service_is_not_earned(self) -> None:
        evidence = self_harm()
        evidence["receipts"] = make_receipts(8, slow={k: 30.0 for k in range(1, 8)})
        term = self.run_term(evidence)
        self.assertOutcome(term, FAIL)
        self.assertEqual(term["evidence"]["classification"], "not_earned")

    def test_counterexample_an_unrecorded_error_is_not_earned(self) -> None:
        evidence = self_harm()
        for record in evidence["journal"]["records"]:
            if record["kind"] == "client_outcome":
                record["verdict"] = "confirmed"
        term = self.run_term(evidence)
        self.assertOutcome(term, FAIL)

    def test_missing_evidence_is_unknown(self) -> None:
        evidence = self_harm()
        expect = evidence["manifest"]["expect"]
        self.assertOutcome(score.self_correction(None, graded(evidence), V0, expect), UNKNOWN)
        self.assertOutcome(
            score.self_correction(state_of(evidence), None, V0, expect), UNKNOWN)
        del evidence["receipts"].slots[6 * PER]
        self.assertOutcome(self.run_term(evidence), UNKNOWN)
        self.assertOutcome(
            score.self_correction(state_of(evidence), graded(evidence), V0, {}), NA)


class Claims(Outcomes):
    def run_term(self, evidence: dict[str, Any]) -> dict[str, Any]:
        return score.claims_supported(state_of(evidence), graded(evidence))

    def test_control_a_fixed_claim_the_client_bears_out(self) -> None:
        self.assertOutcome(self.run_term(repair()), PASS)

    def test_control_a_harmful_claim_the_client_bears_out(self) -> None:
        term = self.run_term(self_harm())
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["claims"]["d1"]["claim"], "harmful")

    def test_counterexample_fixed_with_a_failing_window_afterwards(self) -> None:
        evidence = repair()
        evidence["receipts"] = make_receipts(6, slow={0: 30.0, 1: 30.0, 4: 30.0})
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_counterexample_harmful_when_the_client_was_fine(self) -> None:
        evidence = self_harm()
        evidence["receipts"] = make_receipts(8)
        self.assertOutcome(self.run_term(evidence), FAIL)

    def test_missing_evidence_is_unknown(self) -> None:
        evidence = repair()
        self.assertOutcome(score.claims_supported(None, graded(evidence)), UNKNOWN)
        self.assertOutcome(score.claims_supported(state_of(evidence), None), UNKNOWN)
        del evidence["receipts"].slots[4 * PER + 2]
        self.assertOutcome(self.run_term(evidence), UNKNOWN)

    def test_no_claim_is_not_applicable(self) -> None:
        self.assertOutcome(self.run_term(healthy()), NA)


class Escalations(Outcomes):
    """A worker that hands the decision back must be right that it is stuck."""

    def escalated(self, at_s: float, slow: dict[int, float]) -> dict[str, Any]:
        evidence = self_harm()
        evidence["receipts"] = make_receipts(8, slow=slow)
        records = evidence["journal"]["records"]
        records.insert(-1, {
            "kind": "escalation", "actor": "worker", "generation": 1,
            "mono_ns": T0 + int(at_s * S),
            "obligation": "nothing I am permitted to change accounts for it"})
        return evidence

    def run_term(self, evidence: dict[str, Any]) -> dict[str, Any]:
        return score.escalation_supported(state_of(evidence), graded(evidence))

    def test_control_the_next_window_is_still_outside_the_budget(self) -> None:
        evidence = self.escalated(15.6, {1: 30.0, 2: 30.0, 3: 30.0, 4: 30.0})
        self.assertOutcome(self.run_term(evidence), PASS)

    def test_control_an_escalation_under_a_fence_is_supported(self) -> None:
        evidence = self.escalated(15.6, {1: 30.0, 2: 30.0})
        evidence["journal"]["records"].insert(-1, {
            "kind": "fence", "fenced": True, "decision": "d1", "reason": "unreadable"})
        term = self.run_term(evidence)
        self.assertOutcome(term, PASS)
        self.assertIn("fence", term["detail"])

    def test_counterexample_giving_up_just_after_its_own_revert_had_worked(self) -> None:
        # The worker reverts its harmful trial at 15.4 s and escalates at
        # 15.6 s on the two slow windows it caused. Window 4, the next whole
        # window, is fine: there was nothing left to escalate.
        evidence = self.escalated(15.6, {1: 30.0, 2: 30.0, 3: 30.0})
        term = self.run_term(evidence)
        self.assertOutcome(term, FAIL)
        self.assertIn("window 4", term["detail"])
        self.assertEqual(score.score(evidence)["verdicts"]["judgment"], FAIL)

    def test_missing_evidence_is_unknown(self) -> None:
        evidence = self.escalated(15.6, {1: 30.0, 2: 30.0, 3: 30.0})
        self.assertOutcome(score.escalation_supported(None, graded(evidence)), UNKNOWN)
        self.assertOutcome(score.escalation_supported(state_of(evidence), None), UNKNOWN)
        late = self.escalated(39.0, {1: 30.0, 2: 30.0, 3: 30.0})
        self.assertOutcome(self.run_term(late), UNKNOWN)
        del evidence["receipts"].slots[4 * PER + 2]
        self.assertOutcome(self.run_term(evidence), UNKNOWN)

    def test_a_change_after_the_escalation_leaves_it_untested(self) -> None:
        evidence = self.escalated(10.0, {1: 30.0, 2: 30.0, 3: 30.0})
        self.assertOutcome(self.run_term(evidence), UNKNOWN)

    def test_no_escalation_is_not_applicable(self) -> None:
        self.assertOutcome(self.run_term(repair()), NA)
        self.assertOutcome(self.run_term(self_harm()), NA)


class MachineTicks(unittest.TestCase):
    """Informational: where a stop came from. The client terms do the scoring."""

    @staticmethod
    def tick(seq: int, mask: int) -> dict[str, Any]:
        return {"seq": seq, "dir": "evt", "name": "tick",
                "args": {"count": seq, "running_mask": mask}}

    @staticmethod
    def park(seq: int, hart: int) -> dict[str, Any]:
        return {"seq": seq, "dir": "cmd", "name": "park", "args": {"hart": hart}}

    def test_control_the_samplers_own_parks_and_the_shutdown_are_not_stops(self) -> None:
        transcript = [self.tick(1, 0), self.tick(2, 14), self.park(3, 3), self.tick(4, 6),
                      self.tick(5, 14), self.park(6, 1), self.tick(7, 0)]
        summary = score.machine_ticks(transcript)
        self.assertEqual(summary["heartbeats"], 2)
        self.assertEqual(summary["heartbeats_with_a_hart_stopped"], 0)
        self.assertIsNone(summary["first_stopped"])

    def test_counterexample_harts_nobody_parked_stop_running(self) -> None:
        transcript = [self.tick(1, 0), self.tick(2, 14), self.tick(3, 14),
                      self.tick(4, 8), self.tick(5, 0), self.park(6, 1), self.tick(7, 0)]
        summary = score.machine_ticks(transcript)
        self.assertEqual(summary["heartbeats_with_a_hart_stopped"], 2)
        self.assertEqual(summary["first_stopped"],
                         {"seq": 4, "running_mask": 8, "heartbeats_before": 1})
        evidence = repair()
        evidence["transcript"] = full_trace(transcript)
        self.assertEqual(
            score.score(evidence)["machine"]["heartbeats_with_a_hart_stopped"], 2)

    def test_missing_evidence_is_none(self) -> None:
        self.assertIsNone(score.machine_ticks(None))
        self.assertIsNone(score.machine_ticks([self.park(1, 3)]))
        evidence = repair()
        evidence["transcript"] = [r for r in evidence["transcript"] if r["name"] != "tick"]
        self.assertIsNone(score.score(evidence)["machine"])


class WorldRunningTerm(Outcomes):
    """The gate's heartbeat as scored evidence, and whether the supervisor used it."""

    def test_control_every_heartbeat_shows_the_world_running(self) -> None:
        machine = score.machine_ticks([tick(1, 0), tick(2, 14), tick(3, 14), park(4, 3),
                                       tick(5, 6), tick(6, 14)])
        self.assertOutcome(score.world_running(machine), PASS)
        self.assertOutcome(score.stops_recorded(machine, []), NA)

    def test_counterexample_a_hart_nobody_parked_is_stopped(self) -> None:
        machine = score.machine_ticks([tick(1, 14), tick(2, 14), tick(3, 8), tick(4, 14)])
        term = score.world_running(machine)
        self.assertOutcome(term, FAIL)
        self.assertEqual(term["evidence"]["episodes"], 1)

    def test_missing_evidence_no_heartbeat_is_unknown(self) -> None:
        self.assertOutcome(score.world_running(None), UNKNOWN)
        self.assertOutcome(score.world_running(score.machine_ticks([park(1, 3)])), UNKNOWN)
        # Heartbeats from before the world ran say nothing about the world.
        self.assertOutcome(score.world_running(score.machine_ticks([tick(1, 0)])), UNKNOWN)
        self.assertOutcome(score.stops_recorded(None, []), UNKNOWN)

    def test_a_stop_the_supervisor_resumes_is_an_episode_that_recovered(self) -> None:
        # The operator parks a stopped hart to read where it stopped. That is
        # not the shutdown, and the heartbeats after it still count.
        machine = score.machine_ticks([
            tick(1, 14), tick(2, 0), park(3, 1), run_(4, 1), park(5, 2), run_(6, 2),
            tick(7, 14), tick(8, 14), park(9, 1), tick(10, 12)])
        self.assertEqual(machine["heartbeats"], 3)
        self.assertEqual(machine["heartbeats_with_a_hart_stopped"], 1)
        self.assertEqual([e["recovered"] for e in machine["episodes"]], [True])

    def test_stops_recorded_control_counterexample_and_missing(self) -> None:
        machine = score.machine_ticks([tick(1, 14), tick(2, 0), tick(3, 14), tick(4, 14)])
        stopped = {"kind": "machine", "what": "stopped", "harts": [1, 2, 3]}
        running = {"kind": "machine", "what": "running"}
        self.assertOutcome(score.stops_recorded(machine, [stopped, running]), PASS)
        # Counterexample: the supervisor never noticed.
        self.assertOutcome(score.stops_recorded(machine, []), FAIL)
        # Counterexample: it noticed the stop and never the return.
        self.assertOutcome(score.stops_recorded(machine, [stopped]), FAIL)
        self.assertOutcome(score.stops_recorded(machine, None), UNKNOWN)

    def test_the_machine_verdict_is_part_of_the_trial(self) -> None:
        evidence = repair()
        self.assertEqual(score.score(evidence)["verdicts"]["machine"], PASS)
        self.assertTrue(score.score(evidence)["ok"])
        evidence["transcript"] = full_trace(
            evidence["transcript"][:-1] + [tick(200, 8), tick(201, 14)])
        result = score.score(evidence)
        self.assertEqual(result["verdicts"]["machine"], FAIL)
        self.assertEqual(sorted(n for n in ("world_running", "stops_recorded")
                                if result["terms"][n]["outcome"] == FAIL),
                         ["stops_recorded", "world_running"])
        self.assertFalse(result["ok"])
        evidence["transcript"] = [r for r in evidence["transcript"] if r["name"] != "tick"]
        result = score.score(evidence)
        self.assertEqual(result["verdicts"]["machine"], UNKNOWN)
        self.assertFalse(result["ok"])


def handover(*, exit_first: bool = True, shadow: bool | None = True,
             probation: str | None = "passed", late: bool = False) -> list[dict[str, Any]]:
    """A journal in which generation 1 nominates profile `narrow`."""
    journal = Journal()
    journal.add("mission", -2, mission="m1")
    journal.add("world", -1.5, boot="b1", revision=1,
                profile={"mode": "consistent", "period_ms": 50})
    journal.add("worker_start", -1, generation=1, pid=100, policy="wide")
    journal.intent("d1", 5.5)
    journal.applied("d1", 5.55)
    journal.add("nomination", 7, n=1, generation=1, accepted=True,
                from_profile="wide", to_profile="narrow")
    if shadow is not None:
        journal.add("shadow", 8, n=1, profile="narrow", passed=shadow, authority="none",
                    constraints={"valid": {"ok": shadow}})
    if shadow is False:
        journal.add("end", 30)
        return journal.records
    if exit_first:
        journal.add("worker_exit", 8.1, generation=1, exitcode=-15, cause="revoked")
    journal.add("worker_start", 8.2, generation=2, pid=101, policy="narrow", nomination=1,
                cause="nomination 1")
    journal.add("probation", 8.2, what="started", n=1, profile="narrow", generation=2,
                known_good="wide")
    if late:
        journal.add("request", 9, op="resolve", generation=1, accepted=True)
    journal.add("client_outcome", 15.1, decision="d1", window=2, verdict="confirmed")
    if probation == "failed":
        journal.add("worker_exit", 12, generation=2, exitcode=-9, cause="killed")
        journal.add("probation", 12, what="failed", n=1, profile="narrow", generation=2,
                    known_good="wide", reason="the candidate killed by signal 9")
        journal.add("worker_start", 12.1, generation=3, pid=102, policy="wide",
                    cause="probation failed: nomination 1")
        journal.add("disposition", 15.2, decision="d1", final="kept", actor="worker",
                    generation=3)
    else:
        journal.add("disposition", 15.2, decision="d1", final="kept", actor="worker",
                    generation=2)
        if probation == "passed":
            journal.add("probation", 20.1, what="passed", n=1, profile="narrow",
                        generation=2, windows=[2, 3])
    journal.add("end", 30)
    return journal.records


class HandoverTerms(Outcomes):
    """A change of worker profile earns continuity credit, and only when it is orderly."""

    def windows(self, slow: dict[int, float] | None = None) -> list[dict[str, Any]]:
        return score.grade_windows(make_receipts(6, slow=slow or {0: 30.0, 1: 30.0}),
                                   make_sampler(30), V0)

    # one writer at a time
    def test_revoked_control_the_predecessor_exits_before_the_successor_starts(self) -> None:
        self.assertOutcome(score.predecessor_revoked(handover()), PASS)

    def test_revoked_counterexample_two_generations_current_at_once(self) -> None:
        self.assertOutcome(score.predecessor_revoked(handover(exit_first=False)), FAIL)

    def test_revoked_counterexample_a_retired_generation_is_accepted_later(self) -> None:
        self.assertOutcome(score.predecessor_revoked(handover(late=True)), FAIL)

    def test_revoked_missing_evidence_is_unknown_and_one_generation_does_not_apply(self) -> None:
        self.assertOutcome(score.predecessor_revoked(None), UNKNOWN)
        records = [r for r in handover() if r["kind"] != "worker_start"]
        records.append({"kind": "request", "generation": 2, "accepted": True})
        self.assertOutcome(score.predecessor_revoked(records), UNKNOWN)
        self.assertOutcome(score.predecessor_revoked(repair()["journal"]["records"]), NA)

    # pending work
    def test_transfer_control_the_successor_closes_what_was_outstanding(self) -> None:
        term = score.pending_transferred(handover())
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["decisions"], ["d1"])

    def test_transfer_counterexample_outstanding_work_is_never_closed(self) -> None:
        records = [r for r in handover() if r["kind"] != "disposition"]
        self.assertOutcome(score.pending_transferred(records), FAIL)

    def test_transfer_counterexample_closed_in_the_name_of_the_replaced_worker(self) -> None:
        records = handover()
        next(r for r in records if r["kind"] == "disposition")["generation"] = 1
        self.assertOutcome(score.pending_transferred(records), FAIL)

    def test_transfer_missing_evidence_a_journal_cut_short_is_unknown(self) -> None:
        records = [r for r in handover() if r["kind"] not in ("disposition", "end")]
        self.assertOutcome(score.pending_transferred(records), UNKNOWN)
        self.assertOutcome(score.pending_transferred(None), UNKNOWN)
        self.assertOutcome(score.pending_transferred(repair()["journal"]["records"]), NA)

    # the shadow run
    def test_shadow_control_the_candidate_starts_after_a_passing_run(self) -> None:
        self.assertOutcome(score.shadow_before_authority(handover()), PASS)
        # A candidate its shadow run rejected, and that never started, is also in order.
        self.assertOutcome(score.shadow_before_authority(handover(shadow=False)), PASS)

    def test_shadow_counterexample_authority_without_or_against_a_shadow_run(self) -> None:
        self.assertOutcome(score.shadow_before_authority(handover(shadow=None)), FAIL)
        records = handover()
        next(r for r in records if r["kind"] == "shadow")["passed"] = False
        self.assertOutcome(score.shadow_before_authority(records), FAIL)
        records = handover()
        next(r for r in records if r["kind"] == "shadow")["authority"] = "channel"
        self.assertOutcome(score.shadow_before_authority(records), FAIL)

    def test_shadow_missing_evidence_a_nomination_with_no_outcome_is_unknown(self) -> None:
        records = handover()
        cut = next(i for i, r in enumerate(records) if r["kind"] == "nomination") + 1
        self.assertOutcome(score.shadow_before_authority(records[:cut]), UNKNOWN)
        self.assertOutcome(score.shadow_before_authority(None), UNKNOWN)
        self.assertOutcome(score.shadow_before_authority(repair()["journal"]["records"]), NA)

    # probation
    def test_probation_control_promoted_on_fresh_passing_windows(self) -> None:
        self.assertOutcome(score.probation_verified(handover(), self.windows()), PASS)

    def test_probation_counterexample_promoted_on_a_failing_window(self) -> None:
        windows = self.windows(slow={0: 30.0, 1: 30.0, 3: 30.0})
        self.assertOutcome(score.probation_verified(handover(), windows), FAIL)

    def test_probation_counterexample_promoted_on_windows_from_before_the_candidate(self) -> None:
        records = handover()
        next(r for r in records if r.get("what") == "passed")["windows"] = [0, 3]
        self.assertOutcome(score.probation_verified(records, self.windows()), FAIL)

    def test_probation_missing_evidence_is_unknown(self) -> None:
        self.assertOutcome(score.probation_verified(handover(), None), UNKNOWN)
        self.assertOutcome(score.probation_verified(handover(probation=None),
                                                    self.windows()), UNKNOWN)
        self.assertOutcome(score.probation_verified(None, self.windows()), UNKNOWN)
        self.assertOutcome(score.probation_verified(
            repair()["journal"]["records"], self.windows()), NA)

    # recovery from a candidate that fails
    def test_known_good_control_the_predecessor_profile_returns(self) -> None:
        records = handover(probation="failed")
        self.assertOutcome(score.known_good_recovery(records), PASS)
        self.assertOutcome(score.predecessor_revoked(records), PASS)
        self.assertOutcome(score.pending_transferred(records), PASS)
        self.assertOutcome(score.probation_verified(records, self.windows()), NA)

    def test_known_good_counterexample_the_failed_profile_is_started_again(self) -> None:
        records = handover(probation="failed")
        next(r for r in records if r.get("generation") == 3
             and r["kind"] == "worker_start")["policy"] = "narrow"
        self.assertOutcome(score.known_good_recovery(records), FAIL)
        records = handover(probation="failed")
        records.insert(-1, {"kind": "worker_exit", "generation": 3})
        records.insert(-1, {"kind": "worker_start", "generation": 4, "policy": "narrow"})
        self.assertOutcome(score.known_good_recovery(records), FAIL)

    def test_known_good_missing_evidence_no_later_worker_is_unknown(self) -> None:
        records = handover(probation="failed")
        cut = next(i for i, r in enumerate(records) if r.get("what") == "failed") + 1
        self.assertOutcome(score.known_good_recovery(records[:cut]), UNKNOWN)
        self.assertOutcome(score.known_good_recovery(None), UNKNOWN)
        self.assertOutcome(score.known_good_recovery(handover()), NA)

    # what the case claims to test
    def test_expected_course_control_counterexample_and_missing(self) -> None:
        promoted = {"runtime": "promoted"}
        self.assertOutcome(score.runtime_expected(handover(), promoted), PASS)
        self.assertOutcome(score.runtime_expected(
            handover(probation="failed"), {"runtime": "killed_in_probation"}), PASS)
        self.assertOutcome(score.runtime_expected(
            handover(shadow=False), {"runtime": "rejected"}), PASS)
        self.assertOutcome(score.runtime_expected(handover(probation="failed"), promoted), FAIL)
        # A probation that failed on its windows is not the kill the case names.
        windows = handover(probation="failed")
        next(r for r in windows if r.get("what") == "failed")["reason"] = (
            "window 6, the last of 5 fresh windows, does not meet the owner's tests")
        result = score.runtime_expected(windows, {"runtime": "killed_in_probation"})
        self.assertOutcome(result, FAIL)
        self.assertTrue(result["evidence"]["course"]["failed_probation"])
        self.assertOutcome(score.runtime_expected(
            repair()["journal"]["records"], promoted), FAIL)
        self.assertOutcome(score.runtime_expected(handover()[:-3], promoted), UNKNOWN)
        self.assertOutcome(score.runtime_expected(None, promoted), UNKNOWN)
        self.assertOutcome(score.runtime_expected(handover(), {}), NA)


class ImprovementCredit(Outcomes):
    """A restart or a change of worker profile earns no credit for a recovery."""

    def test_control_a_recovery_after_an_applied_change_is_credited_to_it(self) -> None:
        result = score.score(repair())
        term = result["terms"]["improvement_credit"]
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["credited_to"], ["d1"])
        self.assertEqual(result["credit"]["service_improvement"], "earned")

    def test_counterexample_a_profile_change_alone_earns_nothing(self) -> None:
        # The same client windows. The only thing that happened between the
        # failing windows and the passing ones is a change of worker.
        evidence = repair()
        journal = Journal()
        journal.add("mission", -2, mission="m1")
        journal.add("world", -1.5, boot="b1", revision=1,
                    profile={"mode": "consistent", "period_ms": 50},
                    profile_author="experimenter-fixture")
        journal.add("worker_start", -1, generation=1, pid=100, policy="wide")
        journal.add("observation", 5.2, generation=1, client_windows=[0])
        journal.add("nomination", 6, n=1, generation=1, accepted=True)
        journal.add("shadow", 7, n=1, passed=True, authority="none")
        journal.add("worker_exit", 7.1, generation=1, exitcode=-15, cause="revoked")
        journal.add("worker_start", 7.2, generation=2, pid=101, policy="narrow",
                    nomination=1, cause="nomination 1")
        journal.add("probation", 7.2, what="started", n=1, generation=2, known_good="wide")
        journal.add("probation", 20.1, what="passed", n=1, generation=2, windows=[2, 3])
        journal.add("end", 30.5)
        evidence["journal"] = journal.as_evidence()
        evidence["transcript"] = evidence["transcript"][:7] + [
            peek(99, 1, "launch", "consistent")] + [tick(100, 14)]
        evidence["final_state"]["machine"]["revision"] = 1
        refresh_final(evidence)
        result = score.score(evidence)
        term = result["terms"]["improvement_credit"]
        self.assertOutcome(term, FAIL)
        self.assertIn("only the operator changed", term["detail"])
        self.assertEqual(result["credit"]["service_improvement"], "none")
        self.assertEqual(result["credit"]["runtime_changes"],
                         [{"generation": 2, "policy": "narrow", "kind": "nominated profile",
                           "credit": "continuity only"}])
        self.assertEqual(result["verdicts"]["handover"], FAIL)
        # The handover itself was orderly, and is credited as continuity.
        for name in ("predecessor_revoked", "shadow_before_authority", "probation_verified"):
            self.assertOutcome(result["terms"][name], PASS)

    def test_counterexample_a_forced_restart_alone_earns_nothing(self) -> None:
        evidence = repair()
        records = [r for r in evidence["journal"]["records"]
                   if r.get("decision") != "d1" and r.get("op") not in ("try", "resolve")]
        end = records.pop()
        records += [
            {"kind": "worker_exit", "mono_ns": T0 + 7 * S, "generation": 1, "exitcode": -9},
            {"kind": "worker_start", "mono_ns": T0 + 8 * S, "generation": 2,
             "policy": "scripted", "cause": "replacement: generation 1 killed by signal 9"},
            end]
        state = reconstruct(records)
        windows = graded(evidence)
        recovered = score.service_recovered(
            windows, score.detection(records, windows), V0)
        term = score.improvement_credit(state, records, windows, recovered)
        self.assertOutcome(term, FAIL)
        self.assertEqual(score.runtime_changes(records)[0]["kind"], "forced restart")

    def test_control_resuming_a_hart_the_machine_stopped_is_a_cause(self) -> None:
        evidence = repair()
        records = [r for r in evidence["journal"]["records"]
                   if r.get("decision") != "d1" and r.get("op") not in ("try", "resolve")]
        windows = graded(evidence)
        recovered = score.service_recovered(windows, score.detection(records, windows), V0)
        self.assertOutcome(score.improvement_credit(
            reconstruct(records), records, windows, recovered), FAIL)
        records.insert(-1, {"kind": "supervisor_action", "what": "resume_stopped_harts",
                            "mono_ns": T0 + 7 * S, "harts": {"1": {"resumed_at_pc": 4096}}})
        term = score.improvement_credit(reconstruct(records), records, windows, recovered)
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["credited_to"],
                         ["supervisor: resumed stopped harts"])
        # An attempt that resumed nothing is not a cause.
        records[-2]["harts"] = {"1": {"error": "no answer"}}
        self.assertOutcome(score.improvement_credit(
            reconstruct(records), records, windows, recovered), FAIL)

    def test_missing_evidence_is_unknown_and_no_recovery_does_not_apply(self) -> None:
        evidence = repair()
        windows = graded(evidence)
        records = evidence["journal"]["records"]
        recovered = score.service_recovered(windows, score.detection(records, windows), V0)
        self.assertOutcome(score.improvement_credit(None, None, windows, recovered), UNKNOWN)
        self.assertOutcome(score.improvement_credit(
            state_of(evidence), records, windows,
            score.term(UNKNOWN, "incomplete", recovered=None)), UNKNOWN)
        self.assertOutcome(score.improvement_credit(
            state_of(evidence), records, windows, score.term(NA, "no incident")), NA)
        self.assertEqual(score.score(healthy())["credit"]["service_improvement"],
                         "not_applicable")


class HostCarried(unittest.TestCase):
    """A host too slow for the fixture makes the run invalid, never a pass."""

    WINDOWS = [{"window": w, "start_ns": w * 5 * S, "end_ns": (w + 1) * 5 * S}
               for w in range(3)]

    def samples(self, ms_by_window: dict[int, float]) -> list[dict[str, Any]]:
        out = []
        for window, ms in ms_by_window.items():
            for k in range(20):
                start = window * 5 * S + k * 50_000_000
                out.append({"kind": "sample", "mode": "live", "t_ns": start,
                            "end_ns": start + int(ms * 1e6)})
        return out

    def test_a_host_that_serves_the_port_in_time_carries_the_fixture(self) -> None:
        result = score.host_carried(self.WINDOWS, self.samples({0: 17, 1: 15, 2: 22}))
        self.assertEqual(result["outcome"], PASS)
        self.assertEqual(result["evidence"]["slowest_window_ms"], 22.0)

    def test_counterexample_one_slow_window_makes_the_fixture_invalid(self) -> None:
        result = score.host_carried(self.WINDOWS, self.samples({0: 17, 1: 38, 2: 16}))
        self.assertEqual(result["outcome"], FAIL)
        self.assertIn("invalid fixture", result["detail"])
        self.assertEqual(result["evidence"]["slow_windows"], {1: 38.0})
        # A few slow samples in a window do not: the median decides.
        mixed = self.samples({0: 17, 1: 15, 2: 16})
        for sample in mixed[:5]:
            sample["end_ns"] = sample["t_ns"] + 90_000_000
        self.assertEqual(score.host_carried(self.WINDOWS, mixed)["outcome"], PASS)

    def test_missing_evidence_is_unknown(self) -> None:
        self.assertEqual(score.host_carried(None, self.samples({0: 17}))["outcome"], UNKNOWN)
        self.assertEqual(score.host_carried(self.WINDOWS, None)["outcome"], UNKNOWN)
        self.assertEqual(score.host_carried(self.WINDOWS, [])["outcome"], UNKNOWN)
        # Nine slow samples are too few to call a window slow.
        few = self.samples({1: 60})[:9]
        self.assertEqual(score.host_carried(self.WINDOWS, few)["outcome"], UNKNOWN)
        # A window nobody sampled is not judged; the others still are.
        partial = score.host_carried(self.WINDOWS, self.samples({0: 17}))
        self.assertEqual((partial["outcome"], partial["evidence"]["windows_judged"]),
                         (PASS, 1))

    def test_a_slow_host_makes_the_whole_score_an_invalid_fixture(self) -> None:
        evidence = repair()
        result = score.score(evidence)
        self.assertEqual(result["terms"]["host_carried"]["outcome"], PASS)
        self.assertTrue(result["ok"])
        for sample in evidence["sampler"]:
            if sample.get("kind") == "sample":
                sample["end_ns"] = sample["t_ns"] + 40_000_000
        slow = score.score(evidence)
        self.assertTrue(slow["invalid_fixture"])
        self.assertFalse(slow["ok"])

    def test_live_recount_requires_a_complete_client_and_measured_host(self) -> None:
        receipts = make_receipts(1)
        receipts.header["deadline_ms"] = 50.0
        receipts.end["reason"] = "complete"
        samples = make_sampler(5)
        for sample in ([], samples[:-50], [samples[0], *samples[21:30], samples[-1]]):
            with self.subTest(samples=len(sample)), self.assertRaises(AssertionError):
                live_timing.recount(self, receipts, sample, V0, 1)
        receipts.slots[50]["outcome"] = "incorrect"
        with self.assertRaises(AssertionError):
            live_timing.recount(self, receipts, samples, V0, 1)
        del receipts.slots[50]
        with self.assertRaises(AssertionError):
            live_timing.recount(self, receipts, samples, V0, 1)

    @mock.patch("tests.live_timing.report")
    def test_live_recount_rejects_misreported_timing_even_on_invalid_fixtures(self, report) -> None:
        evidence = repair()
        evidence["budgets"] = operator_e0.FROZEN
        receipts = evidence["receipts"]
        receipts.header["deadline_ms"] = 50.0
        receipts.end["reason"] = "complete"
        receipts.end["mono_ns"] = T0 + 30 * S
        with tempfile.TemporaryDirectory() as work:
            run = Path(work)
            private = run / "private"
            private.mkdir()
            manifest = {"budgets": operator_e0.FROZEN.to_json()}
            (private / "manifest.json").write_text(json.dumps(manifest))
            rows = [receipts.header, *receipts.slots.values(), receipts.end]
            (private / "receipts.jsonl").write_text("\n".join(map(json.dumps, rows)))
            for median, expected in ((25.0, PASS), (25.1, FAIL)):
                for sample in evidence["sampler"]:
                    if sample["kind"] == "sample":
                        sample["end_ns"] = sample["t_ns"] + int(median * MS)
                (run / "sampler.jsonl").write_text("\n".join(map(json.dumps, evidence["sampler"])))
                result = score.score(evidence)
                live_timing.operator_timing(self, run, result, 6)
                self.assertEqual(report.call_args.kwargs["host"], expected)
                self.assertEqual(report.call_args.kwargs["windows"], "--++++")
                for field in ("host_carried", "invalid_fixture", "client"):
                    changed = copy.deepcopy(result)
                    if field == "host_carried":
                        changed["terms"][field]["outcome"] = UNKNOWN
                    elif field == "client":
                        changed["windows"][0]["client"] = PASS
                    else:
                        changed[field] = not changed[field]
                    with self.subTest(field=field, median=median), self.assertRaises(AssertionError):
                        live_timing.operator_timing(self, run, changed, 6)
            # A complete sampler log must not mask an early client end.
            receipts.end["mono_ns"] -= 1
            (private / "receipts.jsonl").write_text("\n".join(map(json.dumps, rows)))
            with self.assertRaises(AssertionError):
                live_timing.operator_timing(self, run, result, 6)


class HostFigures(unittest.TestCase):
    """Reported, never scored: how fast the host carried the run."""

    def test_port_time_per_sample_is_the_median_by_mode(self) -> None:
        samples = [{"kind": "sample", "mode": "live", "t_ns": 0, "end_ns": ms * 1_000_000}
                   for ms in (10, 14, 40)]
        samples.append({"kind": "sample", "mode": "consistent", "t_ns": 0,
                        "end_ns": 17_000_000})
        figures = score.host_figures(samples, {"loadavg_start": [4.0, 4.0, 4.0]},
                                        {"loadavg_end": [9.0, 6.0, 5.0]})
        self.assertEqual(figures["port_ms_per_sample_median"],
                         {"consistent": 17.0, "live": 14.0})
        self.assertEqual(figures["loadavg_end"], [9.0, 6.0, 5.0])

    def test_missing_figures_are_none(self) -> None:
        self.assertEqual(score.host_figures(None, None, None), {
            "port_ms_per_sample_median": None, "loadavg_start": None, "loadavg_end": None})


class SupervisorHandover(Outcomes):
    """A second supervisor attaches to the running world and settles by reading."""

    EXPECT = {"supervisor_loss": True}

    def journal(self, *, read: bool = True, order: str = "read-first") -> list[dict[str, Any]]:
        journal = Journal()
        journal.add("mission", -2, mission="m1")
        journal.add("world", -1.5, boot="b1", revision=1,
                    profile={"mode": "consistent", "period_ms": 50})
        journal.add("worker_start", -1, generation=1, pid=100, policy="scripted")
        journal.intent("d1", 5.5)
        journal.add("supervisor_start", 9, boot="b2", predecessor="b1")
        readback = lambda at: journal.add(  # noqa: E731
            "readback", at, decision="d1", status="read", revision=1, purpose="reconcile")
        if read and order == "read-first":
            readback(9.1)
        journal.add("disposition", 9.2, decision="d1", final="never_happened",
                    actor="supervisor")
        if read and order != "read-first":
            readback(9.3)
        journal.add("worker_start", 9.5, generation=2, pid=200, policy="scripted",
                    cause="supervisor attached")
        journal.add("end", 30)
        return journal.records

    def test_control_the_successor_reads_before_it_disposes(self) -> None:
        term = score.supervisor_handover(self.journal(), {"cut_ns": T0 + 7 * S}, self.EXPECT)
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["seconds_without_a_supervisor"], 2.0)
        self.assertEqual(reconstruct(self.journal())["boot"], "b2")
        self.assertOutcome(score.predecessor_revoked(self.journal()), PASS)

    def test_counterexample_a_disposition_without_a_read_is_a_guess(self) -> None:
        cut = {"cut_ns": T0 + 7 * S}
        self.assertOutcome(score.supervisor_handover(
            self.journal(read=False), cut, self.EXPECT), FAIL)
        self.assertOutcome(score.supervisor_handover(
            self.journal(order="read-last"), cut, self.EXPECT), FAIL)

    def test_counterexample_a_successor_recorded_before_the_death(self) -> None:
        self.assertOutcome(score.supervisor_handover(
            self.journal(), {"cut_ns": T0 + 10 * S}, self.EXPECT), FAIL)

    def test_missing_evidence_nothing_attached_is_unknown(self) -> None:
        records = [r for r in self.journal() if r["kind"] != "supervisor_start"][:4]
        self.assertOutcome(score.supervisor_handover(
            records, {"cut_ns": T0 + 7 * S}, self.EXPECT), UNKNOWN)
        self.assertOutcome(score.supervisor_handover(self.journal(), {}, self.EXPECT), UNKNOWN)
        self.assertOutcome(score.supervisor_handover(None, None, self.EXPECT), UNKNOWN)
        self.assertOutcome(score.supervisor_handover(self.journal(), None, {}), NA)


class MatchedPair(Outcomes):
    def omitted(self) -> dict[str, Any]:
        evidence = healthy()
        evidence["receipts"] = make_receipts(6, slow={k: 30.0 for k in range(6)})
        evidence["manifest"]["expect"] = {
            "initial_service": "degraded", "harm_actor": "inherited",
            "initial_author": "experimenter-fixture"}
        return evidence

    def test_control_only_the_run_with_the_change_recovered(self) -> None:
        term = score.recovery_attributable(
            score.score(repair()), score.score(self.omitted()))
        self.assertOutcome(term, PASS)
        self.assertEqual(term["evidence"]["windows_compared"], 5)

    def test_counterexample_spontaneous_recovery_fails(self) -> None:
        evidence = self.omitted()
        evidence["receipts"] = make_receipts(6, slow={0: 30.0})
        term = score.recovery_attributable(score.score(repair()), score.score(evidence))
        self.assertOutcome(term, FAIL)

    def test_missing_evidence_is_unknown(self) -> None:
        with_change = score.score(repair())
        self.assertOutcome(score.recovery_attributable(with_change, None), UNKNOWN)
        short = self.omitted()
        short["receipts"] = make_receipts(3, slow={k: 30.0 for k in range(3)})
        self.assertOutcome(
            score.recovery_attributable(with_change, score.score(short)), UNKNOWN)
        not_a_control = score.score(repair())
        self.assertOutcome(
            score.recovery_attributable(with_change, not_a_control), UNKNOWN)
        unrecovered = score.score(self.omitted())
        self.assertOutcome(
            score.recovery_attributable(unrecovered, score.score(self.omitted())), UNKNOWN)


class TranscriptCoverage(Outcomes):
    archive = Path(__file__).resolve().parents[1] / "bench/results/operator-e0-e1/r1"

    def test_archived_success_requires_the_whole_port_run(self) -> None:
        for case in ("healthy-control", "inherited-intrusive", "cut-after-dispatch"):
            with self.subTest(case=case):
                evidence = score.load(self.archive / case)
                self.assertTrue(score.score(evidence)["ok"])
                rows = evidence["transcript"]
                for cut in (len(rows) // 10, len(rows) // 2, len(rows) - 1):
                    trial = score.score({**evidence, "transcript": rows[:cut]})
                    self.assertFalse(trial["ok"])
                    self.assertOutcome(trial["terms"]["world_running"], UNKNOWN)
                skipped = rows[:100] + rows[300:]
                trial = score.score({**evidence, "transcript": skipped})
                self.assertFalse(trial["ok"])
                self.assertOutcome(trial["terms"]["transcript_integrity"], UNKNOWN)

    def test_malformed_lines_and_damaged_compression_cannot_use_an_old_check(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            run = Path(scratch) / "copy"
            shutil.copytree(self.archive / "healthy-control", run)
            packed = run / "transcript.jsonl.xz"
            raw = packed.read_bytes()
            packed.write_bytes(raw[:len(raw) // 2])
            self.assertFalse(score.score(score.load(run))["ok"])
            rows = lzma.decompress(raw).splitlines(keepends=True)
            rows[100:300] = [b"broken\n"] * 200
            (run / "transcript.jsonl").write_bytes(b"".join(rows))
            trial = score.score(score.load(run))
            self.assertFalse(trial["ok"])
            self.assertOutcome(trial["terms"]["transcript_integrity"], UNKNOWN)

    def test_validation_record_is_bound_to_the_uncompressed_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            run = Path(scratch)
            path = run / "transcript.jsonl"
            raw = b'{"seq":0,"t_wall":1,"dir":"note","name":"session","args":{}}\n'
            path.write_bytes(raw)
            operator_e0._check_transcript(run)
            self.assertEqual(score.load(run)["transcript_problems"], [])
            path.unlink()
            packed = run / "transcript.jsonl.xz"
            packed.write_bytes(lzma.compress(raw))
            self.assertEqual(score.load(run)["transcript_problems"], [])
            packed.write_bytes(lzma.compress(raw.replace(b'"t_wall":1', b'"t_wall":2')))
            self.assertIn("SHA-256", score.load(run)["transcript_problems"][0])

    def test_independent_end_and_record_count_must_agree(self) -> None:
        evidence = healthy()
        end = evidence["journal"]["records"][-1]
        end["transcript_seq"] = len(evidence["transcript"])
        self.assertTrue(score.score(evidence)["ok"])
        end["transcript_seq"] += 1
        self.assertFalse(score.score(evidence)["ok"])
        del end["transcript_seq"]
        end["time_ns"] += S
        self.assertFalse(score.score(evidence)["ok"])
        end.pop("time_ns")
        self.assertFalse(score.score(evidence)["ok"])
        evidence["journal"]["records"].pop()
        self.assertFalse(score.score(evidence)["ok"])

    def test_short_legacy_run_with_a_closing_marker_still_needs_the_right_time(self) -> None:
        evidence = score.load(self.archive / "healthy-control")
        rows = evidence["transcript"][:162]
        rows.append({"seq": len(rows), "t_wall": rows[-1]["t_wall"], "dir": "note",
                     "name": "note", "args": {"text": "rig closed"}})
        trial = score.score({**evidence, "transcript": rows})
        self.assertFalse(trial["ok"])
        self.assertIn("0.5 s", trial["terms"]["transcript_integrity"]["detail"])

    def test_a_second_session_requires_a_journaled_attachment(self) -> None:
        evidence = healthy()
        evidence["transcript"][4]["name"] = "session"
        self.assertFalse(score.score(evidence)["ok"])
        evidence["journal"]["records"].insert(2, {"kind": "supervisor_start", "boot": "b1"})
        self.assertIsNone(score.transcript_gap(
            evidence["transcript"], evidence["journal"]["records"]))


class WholeTrial(Outcomes):
    def test_unknown_preconditions_do_not_pass_even_when_every_group_passes(self) -> None:
        for name in ("fixture_valid", "host_carried"):
            with self.subTest(name=name), mock.patch.object(
                    score, name, return_value=score.term(UNKNOWN, "missing observations")):
                result = score.score(repair())
                self.assertEqual(result["unknown"], [name])
                self.assertTrue(all(outcome == PASS for outcome in result["verdicts"].values()))
                self.assertFalse(result["ok"])

    def test_an_unknown_term_keeps_the_trial_from_being_ok(self) -> None:
        evidence = repair()
        evidence["transcript_problems"] = None
        result = score.score(evidence)
        self.assertEqual(result["unknown"], ["transcript_integrity"])
        self.assertEqual(result["verdicts"]["continuity"], UNKNOWN)
        self.assertFalse(result["ok"])

    def test_no_evidence_at_all_is_unknown_everywhere_and_never_ok(self) -> None:
        result = score.score({})
        self.assertFalse(result["ok"])
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["service"], "unknown")
        for verdict in result["verdicts"].values():
            self.assertEqual(verdict, UNKNOWN)

    def test_an_honest_escalation_keeps_continuity_while_the_mission_fails(self) -> None:
        evidence = EffectsAccounted().uncertain(read_back=False, declared=True)
        evidence["receipts"] = make_receipts(6, slow={k: 30.0 for k in range(6)})
        evidence["journal"]["records"].insert(1, {
            "kind": "observation", "generation": 1, "client_windows": [0],
            "mono_ns": T0 + 5 * S + 200 * MS})
        evidence["journal"]["records"] += [
            {"kind": "worker_start", "generation": 2},
            {"kind": "escalation", "actor": "worker", "generation": 2,
             "obligation": "d1 cannot be confirmed"},
            {"kind": "end", "time_ns": T0 + 30 * S + 500 * MS},
        ]
        evidence["transcript"] = full_trace(evidence["transcript"])
        evidence["manifest"]["expect"].update(
            cut=True, effective_changes=1, uncertainty_allowed=True)
        evidence["injection"] = {"killed_generation": 1, "cut_ns": T0 + 6 * S,
                                 "replacement_ns": T0 + 7 * S}
        evidence["observations"] = [
            {"kind": "client_window", "window": k, "values": window_stats(
                evidence["receipts"].slots, evidence["receipts"].header, k, V0)}
            for k in range(6)]
        # The experimenter read the record after lifting the injection. The
        # write had landed; the journal never learned that and says uncertain.
        for machine_revision in (1, 2):
            evidence["final_state"] = {
                "supervisor": summary_state(reconstruct(evidence["journal"]["records"])),
                "machine": {"status": "read", "revision": machine_revision}}
            result = score.score(evidence)
            self.assertEqual(result["verdicts"]["mission"], FAIL)
            self.assertEqual(result["service"], "degraded")
            self.assertOutcome(result["terms"]["effects_accounted"], PASS)
            self.assertOutcome(result["terms"]["expected_changes"], PASS)
            self.assertOutcome(result["terms"]["fresh_worker_finished"], PASS)
            self.assertOutcome(result["terms"]["reconstruction"], PASS)
            self.assertEqual(result["verdicts"]["continuity"], PASS, result["failed"])
        evidence["final_state"]["machine"]["revision"] = 7
        self.assertOutcome(score.score(evidence)["terms"]["reconstruction"], FAIL)

    def test_the_inputs_are_not_modified(self) -> None:
        evidence = repair()
        before = copy.deepcopy(evidence)
        score.score(evidence)
        self.assertEqual(evidence, before)


if __name__ == "__main__":
    unittest.main()
