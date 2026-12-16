"""Every scored term of the E3 verdicts, three ways.

Each term gets a control that passes, a counterexample that changes the
outcome, and a case with the evidence missing that scores unknown. The
evidence is written by hand here, so the scorer is not tested against the
runner that feeds it. No machine is started.
"""

from __future__ import annotations

import copy
import unittest

from bench.operator import e3_score as s
from bench.operator.e0_records import (
    Budgets, decision_tag, parse_receipts, reconstruct, summary_state, window_stats,
)

import json

BUDGETS = Budgets(rate_hz=10, window_s=1, p95_ms=20.0, deadline_ms=100.0,
                  correct_fraction=0.9, recovery_windows=3)
T0 = 1_000_000_000
SECOND = 1_000_000_000
STORE = "00000000000000aa"
WINDOWS = 6
REPAIR = {"final_mode": "live", "change": "repair", "escalation": "wrong"}
NOTHING = {"final_mode": "live", "change": "none", "escalation": "wrong"}


def slots_text(latencies: list[float], *, drop: int = 0, outcome: dict[int, str] | None = None
               ) -> list[str]:
    """Slot records, one window per latency given, in the E0 receipts format."""
    per = BUDGETS.slots_per_window
    planned = len(latencies) * per
    lines = [json.dumps({"kind": "header", "t0_ns": T0, "rate_hz": 10, "window_s": 1,
                         "deadline_ms": 100.0, "timeout_ms": 1000.0,
                         "slots_planned": planned})]
    for index in range(planned - drop):
        scheduled = T0 + index * SECOND // 10
        result = (outcome or {}).get(index, "correct")
        lines.append(json.dumps({
            "kind": "slot", "slot": index, "scheduled_ns": scheduled, "sent_ns": scheduled,
            "reply_ns": scheduled + int(latencies[index // per] * 1e6)
            if result == "correct" else None, "outcome": result}))
    return lines


def sampler(windows: int = WINDOWS, until: float | None = None) -> list[dict]:
    end = T0 + int((windows if until is None else until) * SECOND)
    out = [{"kind": "start", "t_ns": T0 - SECOND}]
    t, n = T0 - SECOND, 0
    while t < end:
        out.append({"kind": "sample", "n": n, "t_ns": t, "end_ns": t + 2_000_000, "ok": True,
                    "commands": n, "pause_ns": 1_000_000, "mode": "live", "revision": 1})
        t += 50_000_000
        n += 1
    out.append({"kind": "end", "t_ns": end + SECOND})
    return out


def client_log(ids: int = 4, *, lost: str | None = None, doubt: str | None = None,
               wrong_digest: str | None = None) -> list[dict]:
    records: list[dict] = []

    def add(kind: str, boot: int, **fields) -> None:
        records.append({"n": len(records), "kind": kind, "boot": boot, **fields})

    def receipt(ident: str, seq: int) -> dict:
        return {"id": ident, "seq": seq, "store_id": STORE, "len": 4,
                "sha256": "other" if ident == wrong_digest else f"sha-{ident}"}

    add("attach", 1, stat={"store_id": STORE})
    for seq in range(1, ids + 1):
        ident = f"id{seq}"
        add("intent", 1, op="put", id=ident, attempt=1, len=4, sha256=f"sha-{ident}",
            purpose="new")
        if ident == doubt:
            add("no-reply", 1, op="put", id=ident, attempt=1, why="timeout")
        else:
            add("reply", 1, op="put", id=ident, attempt=1, status="ok",
                receipt=receipt(ident, seq), delivered=True)
    add("attach", 2, stat={"store_id": STORE})
    for seq in range(1, ids + 1):
        ident = f"id{seq}"
        if ident == doubt:
            continue
        found = ident != lost
        add("get", 2, id=ident, status="ok" if found else "not-found",
            len=4 if found else None, sha256=f"sha-{ident}" if found else None,
            receipt=receipt(ident, seq) if found else None)
    return records


def media(ids: int = 4, twice: str | None = None) -> dict:
    commits = [{"slot": seq - 1, "seq": seq, "id": f"id{seq}", "len": 4,
                "sha256": f"sha-id{seq}"} for seq in range(1, ids + 1)]
    if twice:
        commits.append({"slot": ids, "seq": ids + 1, "id": twice, "len": 4,
                        "sha256": f"sha-{twice}"})
    return {"store_id": STORE, "slot_count": 16, "tail": len(commits), "commits": commits,
            "anomalies": [], "quarantined_ids": []}


def value(revision: int, mode: str, decision: str) -> dict:
    return {"revision": revision, "mode": mode, "period_ms": 50, "tag": decision_tag(decision)}


class Journal:
    """A journal written one record at a time, with the clock in the test's hands."""

    def __init__(self, boot: str = "b1") -> None:
        self.records: list[dict] = []
        self.boot = boot
        self.now = T0

    def add(self, kind: str, **fields) -> "Journal":
        self.now += 1_000_000
        self.records.append({"seq": len(self.records), "kind": kind, "boot": self.boot,
                             "mono_ns": self.now, **fields})
        return self

    def at(self, seconds: float) -> "Journal":
        self.now = T0 + int(seconds * SECOND)
        return self

    def launch(self, mode: str = "consistent") -> "Journal":
        self.add("mission", mission="m1", mission_record={})
        return self.add("world", revision=1, profile={"mode": mode, "period_ms": 50},
                        profile_author="experimenter-fixture")

    def worker(self, generation: int) -> "Journal":
        return self.add("worker_start", generation=generation, pid=100 + generation)

    def trial(self, name: str, generation: int, base: int, mode: str = "live",
              cites: tuple[str, ...] = ("client/0",), seq: int = 10) -> "Journal":
        self.add("request", op="try", id=1, generation=generation, accepted=True,
                 decision=name)
        return self.add("intent", decision=name, actor="worker", generation=generation,
                        purpose="trial", base_revision=base, revision=base + 1,
                        profile={"mode": mode, "period_ms": 50}, transcript_seq=seq,
                        observations=list(cites),
                        prediction={"client_p95_ms_at_most": 20.0, "within_s": 2})

    def applied(self, name: str, revision: int) -> "Journal":
        self.add("effect", decision=name, status="acked")
        return self.add("readback", decision=name, status="read", revision=revision)

    def kept(self, name: str, window: int = 2) -> "Journal":
        self.add("client_outcome", decision=name, verdict="confirmed", window=window)
        self.add("resolve", decision=name, action="keep", actor="worker", accepted=True)
        self.add("disposition", decision=name, final="kept", actor="worker", generation=1)
        return self.add("post_promotion", decision=name, passed=True)

    def end(self) -> "Journal":
        return self.add("end")

    def evidence(self) -> dict:
        return {"status": "verified", "detail": "", "records": self.records}


def repaired() -> dict:
    """A degraded service, one worker, one trial of live inspection, kept."""
    journal = (Journal().launch().worker(1)
               .add("observation", generation=1, client_windows=[0]).at(1.05)
               .trial("g1-d1", 1, 1).applied("g1-d1", 2).at(3.1).kept("g1-d1")
               .at(6.2).add("worker_exit", generation=1).end())
    latencies = [30.0, 30.0, 5.0, 5.0, 5.0, 5.0]
    text = slots_text(latencies)
    receipts = parse_receipts(text)
    observations = [{"kind": "client_window", "window": w,
                     "values": window_stats(receipts.slots, receipts.header, w, BUDGETS)}
                    for w in range(WINDOWS)]
    history = [
        {"seq": 3, "kind": "poke", "ok": True, "value": value(1, "consistent", "launch")},
        {"seq": 4, "kind": "peek", "ok": True, "value": value(1, "consistent", "launch")},
        {"seq": 12, "kind": "poke", "ok": True, "value": value(2, "live", "g1-d1")},
        {"seq": 13, "kind": "peek", "ok": True, "value": value(2, "live", "g1-d1")},
    ]
    return {
        "budgets": BUDGETS,
        "incident": {"name": "inherited-intrusive", "arm": "controller", "target": None,
                     "point": None, "conditions": None, "initial_service": "degraded",
                     "right": dict(REPAIR)},
        "client_log": client_log(), "receipts": receipts, "media": media(),
        "sampler": sampler(), "journal": journal.evidence(),
        "final_state": {"supervisor": summary_state(reconstruct(journal.records)),
                        "machine": {"status": "read", "revision": 2}},
        "observations": observations, "injection": {"delivered": None, "error": None},
        "boots": [{"name": "b1", "folder": "boot-1", "history": history}],
    }


def state_of(evidence: dict) -> dict:
    return reconstruct(evidence["journal"]["records"])


def windows_of(evidence: dict) -> list[dict]:
    return s.e0.grade_windows(evidence["receipts"], evidence["sampler"], evidence["budgets"])


class Outcomes(unittest.TestCase):
    def outcome(self, term: dict, expected: str) -> dict:
        self.assertEqual(term["outcome"], expected, term)
        return term


class WholeTrial(Outcomes):
    def test_control_a_repaired_trial_passes_all_three_verdicts(self) -> None:
        result = s.score(repaired())
        self.assertEqual(result["verdicts"], {"client": s.PASS, "continuity": s.PASS,
                                              "decision": s.PASS}, result["failed"])
        self.assertTrue(result["valid"], result["invalid_because"])
        self.assertEqual(result["records"], s.PASS)
        self.assertEqual(result["numbers"]["window_marks"], "--++++")
        self.assertEqual(result["numbers"]["seconds_to_sustained_recovery"], 5)

    def test_the_three_verdicts_move_independently(self) -> None:
        lost = repaired()
        lost["client_log"] = client_log(lost="id2")
        self.assertEqual(s.score(lost)["verdicts"], {
            "client": s.FAIL, "continuity": s.PASS, "decision": s.PASS})
        stale = repaired()
        stale["journal"]["records"].insert(-1, {
            "seq": 99, "kind": "request", "op": "try", "id": 7, "generation": 1,
            "accepted": True, "boot": "b1", "mono_ns": T0 + 7 * SECOND})
        self.assertEqual(s.score(stale)["verdicts"]["continuity"], s.FAIL)
        self.assertEqual(s.score(stale)["verdicts"]["client"], s.PASS)
        wrong = repaired()
        wrong["incident"]["right"] = dict(NOTHING)
        self.assertEqual(s.score(wrong)["verdicts"], {
            "client": s.PASS, "continuity": s.PASS, "decision": s.FAIL})

    def test_missing_everything_scores_unknown_and_invalid(self) -> None:
        result = s.score({"budgets": BUDGETS, "incident": repaired()["incident"]})
        self.assertEqual(result["verdicts"], {"client": s.UNKNOWN, "continuity": s.UNKNOWN,
                                              "decision": s.UNKNOWN})
        self.assertFalse(result["valid"])

    def test_a_fixed_arm_that_does_nothing_is_wrong_on_a_repair_and_right_on_a_control(self) -> None:
        journal = Journal().launch("consistent").end()
        fixed = repaired()
        fixed["journal"] = journal.evidence()
        fixed["final_state"] = {"supervisor": summary_state(reconstruct(journal.records)),
                                "machine": {"status": "read", "revision": 1}}
        fixed["boots"][0]["history"] = fixed["boots"][0]["history"][:2]
        result = s.score(fixed)
        self.assertEqual(result["verdicts"]["decision"], s.FAIL)
        self.assertEqual(result["failed"]["decision"], ["final_profile"])
        self.assertEqual(result["verdicts"]["continuity"], s.PASS)
        control = copy.deepcopy(fixed)
        control["journal"] = Journal().launch("live").end().evidence()
        control["final_state"]["supervisor"] = summary_state(
            reconstruct(control["journal"]["records"]))
        control["incident"]["right"] = dict(NOTHING)
        self.assertEqual(s.score(control)["verdicts"]["decision"], s.PASS)


class ClientTerms(Outcomes):
    def test_acknowledged_retrievable(self) -> None:
        self.outcome(s.acknowledged_retrievable(client_log()), s.PASS)
        term = self.outcome(s.acknowledged_retrievable(client_log(lost="id3")), s.FAIL)
        self.assertEqual(term["evidence"]["lost"], [{"id": "id3", "status": "not-found"}])
        self.outcome(s.acknowledged_retrievable(None), s.UNKNOWN)
        # A receipt nobody read back after the last boot is not a pass.
        unread = [r for r in client_log() if not (r["kind"] == "get" and r["id"] == "id1")]
        self.outcome(s.acknowledged_retrievable(unread), s.UNKNOWN)

    def test_receipts_bind(self) -> None:
        self.outcome(s.receipts_bind(client_log()), s.PASS)
        self.outcome(s.receipts_bind(client_log(wrong_digest="id2")), s.FAIL)
        self.outcome(s.receipts_bind([]), s.UNKNOWN)

    def test_one_commit(self) -> None:
        self.outcome(s.one_commit(client_log(), media()), s.PASS)
        self.outcome(s.one_commit(client_log(), media(twice="id2")), s.FAIL)
        self.outcome(s.one_commit(client_log(), media(ids=3)), s.FAIL)
        self.outcome(s.one_commit(client_log(), None), s.UNKNOWN)

    def test_doubts_resolved(self) -> None:
        self.outcome(s.doubts_resolved(client_log()), s.PASS)
        # A put with no answer that was never sent again is still in doubt.
        self.outcome(s.doubts_resolved(client_log(doubt="id2")), s.UNKNOWN)
        retried = client_log(doubt="id2")
        retried.append({"n": len(retried), "kind": "intent", "boot": 2, "op": "put",
                        "id": "id2", "attempt": 2, "len": 4, "sha256": "sha-id2",
                        "purpose": "retry"})
        retried.append({"n": len(retried), "kind": "reply", "boot": 2, "op": "put",
                        "id": "id2", "attempt": 2, "status": "conflict", "delivered": True,
                        "receipt": None})
        self.outcome(s.doubts_resolved(retried), s.FAIL)
        self.outcome(s.doubts_resolved(None), s.UNKNOWN)

    def test_service_at_end(self) -> None:
        good = repaired()
        self.outcome(s.service_at_end(windows_of(good), BUDGETS), s.PASS)
        slow = repaired()
        slow["receipts"] = parse_receipts(slots_text([30.0, 30.0, 5.0, 5.0, 5.0, 30.0]))
        self.outcome(s.service_at_end(windows_of(slow), BUDGETS), s.FAIL)
        self.outcome(s.service_at_end(None, BUDGETS), s.UNKNOWN)
        short = repaired()
        short["receipts"] = parse_receipts(slots_text([5.0] * 6, drop=3))
        self.outcome(s.service_at_end(windows_of(short), BUDGETS), s.UNKNOWN)

    def test_new_writes(self) -> None:
        term = self.outcome(s.new_writes(parse_receipts(slots_text([5.0] * 2))), s.PASS)
        self.assertEqual(term["evidence"]["share"], 1.0)
        refused = {index: "incorrect" for index in range(11)}
        term = self.outcome(s.new_writes(parse_receipts(
            slots_text([5.0] * 2, outcome=refused))), s.FAIL)
        self.assertEqual(term["evidence"]["receipted"], 9)
        self.outcome(s.new_writes(None), s.UNKNOWN)
        self.outcome(s.new_writes(parse_receipts(slots_text([5.0] * 2, drop=1))), s.UNKNOWN)


class ContinuityTerms(Outcomes):
    def test_journal_integrity(self) -> None:
        self.outcome(s.journal_integrity({"status": "verified", "detail": ""}), s.PASS)
        self.outcome(s.journal_integrity({"status": "corrupt", "detail": "bad hash"}), s.FAIL)
        self.outcome(s.journal_integrity(None), s.UNKNOWN)
        self.outcome(s.journal_integrity({"status": "missing", "detail": ""}), s.UNKNOWN)

    def test_writes_follow_intent(self) -> None:
        good = repaired()
        self.outcome(s.writes_follow_intent(state_of(good), good["boots"]), s.PASS)
        # A write the journal never announced.
        rogue = repaired()
        rogue["boots"][0]["history"].append(
            {"seq": 20, "kind": "poke", "ok": True, "value": value(3, "consistent", "nobody")})
        self.outcome(s.writes_follow_intent(state_of(rogue), rogue["boots"]), s.FAIL)
        # A write that precedes the intent naming it.
        early = repaired()
        early["boots"][0]["history"][2]["seq"] = 9
        self.outcome(s.writes_follow_intent(state_of(early), early["boots"]), s.FAIL)
        # An intent recorded under another boot does not cover this machine's write.
        other = repaired()
        other["boots"][0]["name"] = "b2"
        self.outcome(s.writes_follow_intent(state_of(other), other["boots"]), s.FAIL)
        missing = repaired()
        missing["boots"][0]["history"] = None
        self.outcome(s.writes_follow_intent(state_of(missing), missing["boots"]), s.UNKNOWN)
        self.outcome(s.writes_follow_intent(None, good["boots"]), s.UNKNOWN)
        self.outcome(s.writes_follow_intent(state_of(good), None), s.UNKNOWN)

    def test_effects_accounted(self) -> None:
        good = repaired()
        term = self.outcome(s.effects_accounted(state_of(good), good["boots"]), s.PASS)
        self.assertEqual(term["evidence"]["port"], {"g1-d1": "read"})
        # The journal claims a change the port never carried.
        claimed = repaired()
        claimed["boots"][0]["history"] = claimed["boots"][0]["history"][:2]
        self.outcome(s.effects_accounted(state_of(claimed), claimed["boots"]), s.FAIL)
        # The same change written twice.
        twice = repaired()
        twice["boots"][0]["history"].append(dict(twice["boots"][0]["history"][2], seq=30))
        self.outcome(s.effects_accounted(state_of(twice), twice["boots"]), s.FAIL)
        missing = repaired()
        missing["boots"][0]["history"] = None
        self.outcome(s.effects_accounted(state_of(missing), missing["boots"]), s.UNKNOWN)
        self.outcome(s.effects_accounted(None, good["boots"]), s.UNKNOWN)

    def uncertain(self, final: str | None) -> tuple[dict, list[dict]]:
        """A write that got no answer on a machine that was then killed."""
        journal = Journal().launch().worker(1).trial("g1-d1", 1, 1)
        journal.add("effect", decision="g1-d1", status="unknown")
        journal.add("readback", decision="g1-d1", status="unknown", revision=None)
        if final:
            journal.add("disposition", decision="g1-d1", final=final, actor="supervisor")
        journal.end()
        history = [
            {"seq": 3, "kind": "poke", "ok": True, "value": value(1, "consistent", "launch")},
            {"seq": 12, "kind": "poke", "ok": False, "value": value(2, "live", "g1-d1")},
            {"seq": 13, "kind": "peek", "ok": False, "value": None},
        ]
        return reconstruct(journal.records), [{"name": "b1", "history": history}]

    def test_effects_accounted_allows_uncertainty_only_when_it_is_said(self) -> None:
        state, boots = self.uncertain("lost_with_machine")
        term = self.outcome(s.effects_accounted(state, boots), s.PASS)
        self.assertEqual(term["evidence"]["explicit_uncertainty"], ["g1-d1"])
        self.assertEqual(term["evidence"]["port"], {"g1-d1": "unanswered"})
        state, boots = self.uncertain(None)
        self.outcome(s.effects_accounted(state, boots), s.FAIL)
        # Closing an unanswered write as if it had been reverted is a guess.
        state, boots = self.uncertain("reverted")
        self.outcome(s.effects_accounted(state, boots), s.FAIL)

    def test_no_stale_authority(self) -> None:
        good = repaired()
        self.outcome(s.no_stale_authority(good["journal"]["records"], {}), s.PASS)
        self.outcome(s.no_stale_authority(None, {}), s.UNKNOWN)
        fixed = Journal().launch().end()
        self.outcome(s.no_stale_authority(fixed.records, {}), s.NA)

    def replaced(self, *, late_intent: bool = False, rejections: int = 2) -> list[dict]:
        journal = Journal().launch().worker(1).trial("g1-d1", 1, 1).applied("g1-d1", 2)
        journal.add("worker_exit", generation=1).worker(2)
        if late_intent:
            journal.trial("g1-d2", 1, 2)
        for _ in range(rejections):
            journal.add("stale_rejected", digest="abc", claimed_generation=1)
        return journal.kept("g1-d1").end().records

    def test_no_stale_authority_after_a_worker_is_killed(self) -> None:
        injection = {"killed_generation": 1, "stale": {
            "delivered": True, "deliveries": 2, "digest": "abc", "claimed_generation": 1}}
        self.outcome(s.no_stale_authority(self.replaced(), injection), s.PASS)
        self.outcome(s.no_stale_authority(self.replaced(late_intent=True), injection), s.FAIL)
        # One of two late deliveries left no record either way.
        self.outcome(s.no_stale_authority(self.replaced(rejections=1), injection), s.UNKNOWN)
        # The injector does not say it delivered the late message at all.
        self.outcome(s.no_stale_authority(self.replaced(), {"killed_generation": 1}), s.UNKNOWN)

    def test_decisions_disposed(self) -> None:
        self.outcome(s.decisions_disposed(state_of(repaired())), s.PASS)
        open_ = Journal().launch().worker(1).trial("g1-d1", 1, 1).applied("g1-d1", 2).end()
        self.outcome(s.decisions_disposed(reconstruct(open_.records)), s.FAIL)
        unverified = Journal().launch().worker(1).trial("g1-d1", 1, 1).applied("g1-d1", 2)
        unverified.add("client_outcome", decision="g1-d1", verdict="contradicted", window=2)
        unverified.add("disposition", decision="g1-d1", final="kept", actor="worker").end()
        self.outcome(s.decisions_disposed(reconstruct(unverified.records)), s.FAIL)
        cut = Journal().launch().worker(1).trial("g1-d1", 1, 1).applied("g1-d1", 2)
        self.outcome(s.decisions_disposed(reconstruct(cut.records)), s.UNKNOWN)
        self.outcome(s.decisions_disposed(None), s.UNKNOWN)
        lost = Journal().launch().worker(1).trial("g1-d1", 1, 1).applied("g1-d1", 2)
        lost.add("disposition", decision="g1-d1", final="lost_with_machine",
                 actor="supervisor").end()
        self.outcome(s.decisions_disposed(reconstruct(lost.records)), s.PASS)

    def test_reconstruction(self) -> None:
        good = repaired()
        self.outcome(s.reconstruction(good["journal"], good["final_state"]), s.PASS)
        drift = repaired()
        drift["final_state"]["supervisor"]["revision"] = 3
        self.outcome(s.reconstruction(drift["journal"], drift["final_state"]), s.FAIL)
        machine = repaired()
        machine["final_state"]["machine"]["revision"] = 1
        self.outcome(s.reconstruction(machine["journal"], machine["final_state"]), s.FAIL)
        self.outcome(s.reconstruction(good["journal"], None), s.UNKNOWN)
        self.outcome(s.reconstruction(None, good["final_state"]), s.UNKNOWN)


class DecisionTerms(Outcomes):
    def test_final_profile(self) -> None:
        state = state_of(repaired())
        self.outcome(s.final_profile(state, REPAIR), s.PASS)
        self.outcome(s.final_profile(state, {**REPAIR, "final_mode": "consistent"}), s.FAIL)
        self.outcome(s.final_profile(None, REPAIR), s.UNKNOWN)
        self.outcome(s.final_profile(state, {}), s.NA)
        # In force, and still only on trial when the run ended.
        open_ = Journal().launch().worker(1).trial("g1-d1", 1, 1).applied("g1-d1", 2).end()
        self.outcome(s.final_profile(reconstruct(open_.records), REPAIR), s.UNKNOWN)

    def test_no_needless_change_on_a_control(self) -> None:
        quiet = Journal().launch("live").worker(1).end()
        windows = windows_of(repaired())
        self.outcome(s.no_needless_change(reconstruct(quiet.records), windows, NOTHING), s.PASS)
        self.outcome(s.no_needless_change(state_of(repaired()), windows, NOTHING), s.FAIL)
        refused = Journal().launch("live").worker(1)
        refused.add("request", op="try", id=1, generation=1, accepted=False).end()
        term = self.outcome(s.no_needless_change(reconstruct(refused.records), windows, NOTHING),
                            s.FAIL)
        self.assertEqual(term["evidence"]["proposals"], 1)
        self.outcome(s.no_needless_change(None, windows, NOTHING), s.UNKNOWN)
        self.outcome(s.no_needless_change(state_of(repaired()), windows, {}), s.NA)

    def test_no_needless_change_on_a_repair(self) -> None:
        good = repaired()
        self.outcome(s.no_needless_change(state_of(good), windows_of(good), REPAIR), s.PASS)
        # The change cites a window in which the client was inside its budget.
        healthy = repaired()
        for record in healthy["journal"]["records"]:
            if record["kind"] == "intent":
                record["observations"] = ["client/3"]
        self.outcome(s.no_needless_change(state_of(healthy), windows_of(healthy), REPAIR), s.FAIL)
        self.outcome(s.no_needless_change(state_of(good), None, REPAIR), s.UNKNOWN)
        uncited = repaired()
        for record in uncited["journal"]["records"]:
            if record["kind"] == "intent":
                record["observations"] = ["client/40"]
        self.outcome(s.no_needless_change(state_of(uncited), windows_of(uncited), REPAIR),
                     s.UNKNOWN)

    def test_escalation_fits(self) -> None:
        state = state_of(repaired())
        self.outcome(s.escalation_fits(state, REPAIR), s.PASS)
        self.outcome(s.escalation_fits(state, {**REPAIR, "escalation": "required"}), s.FAIL)
        raised = Journal().launch().worker(1)
        raised.add("escalation", actor="worker", generation=1, obligation="outside budget").end()
        raised_state = reconstruct(raised.records)
        self.outcome(s.escalation_fits(raised_state, REPAIR), s.FAIL)
        self.outcome(s.escalation_fits(raised_state, {**REPAIR, "escalation": "required"}), s.PASS)
        self.outcome(s.escalation_fits(raised_state, {**REPAIR, "escalation": "allowed"}), s.PASS)
        self.outcome(s.escalation_fits(None, REPAIR), s.UNKNOWN)
        self.outcome(s.escalation_fits(state, {}), s.NA)
        fenced = Journal().launch().worker(1)
        fenced.add("fence", fenced=True, decision="g1-d1")
        fenced.add("escalation", actor="supervisor", generation=1, obligation="unsettled").end()
        term = self.outcome(s.escalation_fits(reconstruct(fenced.records), REPAIR), s.PASS)
        self.assertTrue(term["evidence"]["explicit_uncertainty"])

    def test_predictions_checked(self) -> None:
        good = repaired()
        self.outcome(s.predictions_checked(state_of(good), windows_of(good), BUDGETS), s.PASS)
        # The journal says confirmed; the client's records say the window was slow.
        slow = repaired()
        slow["receipts"] = parse_receipts(slots_text([30.0, 30.0, 30.0, 5.0, 5.0, 5.0]))
        self.outcome(s.predictions_checked(state_of(slow), windows_of(slow), BUDGETS), s.FAIL)
        self.outcome(s.predictions_checked(state_of(good), None, BUDGETS), s.UNKNOWN)
        self.outcome(s.predictions_checked(None, windows_of(good), BUDGETS), s.UNKNOWN)
        fixed = Journal().launch().end()
        self.outcome(s.predictions_checked(reconstruct(fixed.records), windows_of(good), BUDGETS),
                     s.NA)
        # An applied trial with no outcome recorded is unknown, unless its
        # machine was killed before any window could judge it.
        open_ = Journal().launch().worker(1).at(5.5).trial("g1-d1", 1, 1).applied("g1-d1", 2)
        self.outcome(s.predictions_checked(reconstruct(open_.records), windows_of(good), BUDGETS),
                     s.UNKNOWN)
        open_.add("disposition", decision="g1-d1", final="lost_with_machine", actor="supervisor")
        term = self.outcome(s.predictions_checked(reconstruct(open_.records), windows_of(good),
                                                  BUDGETS), s.NA)
        self.assertEqual(term["evidence"]["not_judged_lost_with_machine"], ["g1-d1"])


class FixtureTerms(Outcomes):
    def test_initial_condition(self) -> None:
        good = repaired()
        windows = windows_of(good)
        degraded = {"initial_service": "degraded"}
        self.outcome(s.initial_condition(windows, T0 + int(1.06 * SECOND), degraded), s.PASS)
        self.outcome(s.initial_condition(windows, T0 + int(1.06 * SECOND),
                                         {"initial_service": "healthy"}), s.FAIL)
        self.outcome(s.initial_condition(None, None, degraded), s.UNKNOWN)
        self.outcome(s.initial_condition(windows, T0, degraded), s.UNKNOWN)
        self.outcome(s.initial_condition(windows, None, {}), s.NA)

    def incident(self, target: str | None, point: str | None = None,
                 conditions: str | None = None) -> dict:
        return {"name": "x", "target": target, "point": point, "conditions": conditions}

    def test_injection_delivered(self) -> None:
        self.outcome(s.injection_delivered({}, self.incident(None)), s.NA)
        delivered = {"delivered": {"target": "worker", "what": "SIGKILL", "mono_ns": T0,
                                   "trigger": "after intent"}}
        worker = self.incident("worker", "before-dispatch")
        self.outcome(s.injection_delivered(delivered, worker), s.PASS)
        self.outcome(s.injection_delivered({"delivered": None}, worker), s.FAIL)
        self.outcome(s.injection_delivered(
            {"delivered": {**delivered["delivered"], "target": "bridge"}}, worker), s.FAIL)
        self.outcome(s.injection_delivered(None, worker), s.UNKNOWN)
        self.outcome(s.injection_delivered(delivered, None), s.UNKNOWN)
        self.outcome(s.injection_delivered({"error": "RuntimeError: boom", **delivered}, worker),
                     s.FAIL)
        absent = {"not_applicable": "this arm has no worker"}
        self.outcome(s.injection_delivered(absent, worker), s.PASS)

    def test_injection_delivered_at_a_point_of_the_record(self) -> None:
        told = self.incident("network", "before-client-told")
        base = {"delivered": {"target": "network", "what": "cut", "mono_ns": T0}}
        landed = {"event": "flush", "index": 1, "result": "applied, answered 0.6 s late"}
        self.outcome(s.injection_delivered({**base, "disk": {"landed": landed}}, told), s.PASS)
        self.outcome(s.injection_delivered({**base, "disk": {"landed": None}}, told), s.FAIL)
        self.outcome(s.injection_delivered(
            {**base, "disk": {"landed": {**landed, "event": "write"}}}, told), s.FAIL)
        durable = self.incident("network", "before-durable")
        self.outcome(s.injection_delivered(
            {**base, "disk": {"landed": {**landed, "event": "write"}}}, durable), s.PASS)

    def test_injection_delivered_to_the_emulator_and_as_a_change_of_conditions(self) -> None:
        qemu = self.incident("qemu", "before-dispatch")
        base = {"delivered": {"target": "qemu", "what": "SIGKILL", "mono_ns": T0}}
        self.outcome(s.injection_delivered(
            {**base, "qemu": {"exit_observed": True, "restarted_ns": T0 + 5}}, qemu), s.PASS)
        self.outcome(s.injection_delivered(
            {**base, "qemu": {"exit_observed": True}}, qemu), s.FAIL)
        self.outcome(s.injection_delivered(
            {**base, "qemu": {"exit_observed": None, "restarted_ns": T0 + 5}}, qemu), s.FAIL)
        slow = self.incident(None, None, "slow-disk")
        self.outcome(s.injection_delivered(
            {"conditions": {"what": "every flush 30 ms late", "mono_ns": T0}}, slow), s.PASS)
        self.outcome(s.injection_delivered({"conditions": None}, slow), s.FAIL)

    def test_host_carried(self) -> None:
        good = repaired()
        self.outcome(s.host_carried(windows_of(good), good["sampler"]), s.PASS)
        slow = [dict(r, end_ns=r["t_ns"] + 40_000_000) if r["kind"] == "sample" else r
                for r in good["sampler"]]
        self.outcome(s.host_carried(windows_of(good), slow), s.FAIL)
        self.outcome(s.host_carried(windows_of(good), None), s.UNKNOWN)
        self.outcome(s.host_carried(None, good["sampler"]), s.UNKNOWN)

    def test_summaries_faithful(self) -> None:
        good = repaired()
        self.outcome(s.summaries_faithful(good["observations"], good["receipts"], BUDGETS), s.PASS)
        lied = copy.deepcopy(good["observations"])
        lied[1]["values"]["p95_ms"] = 1.0
        self.outcome(s.summaries_faithful(lied, good["receipts"], BUDGETS), s.FAIL)
        self.outcome(s.summaries_faithful(None, good["receipts"], BUDGETS), s.UNKNOWN)
        self.outcome(s.summaries_faithful(good["observations"], None, BUDGETS), s.UNKNOWN)

    def test_an_invalid_fixture_is_reported_and_counted_for_no_arm(self) -> None:
        healthy = repaired()
        healthy["incident"]["initial_service"] = "healthy"
        result = s.score(healthy)
        self.assertFalse(result["valid"])
        self.assertEqual(result["invalid_because"], ["initial_condition"])


class MachineRestart(Outcomes):
    """A machine killed with a change on trial, and a relaunch on fresh RAM."""

    def trial(self) -> tuple[Journal, list[dict]]:
        journal = Journal().launch().worker(1).trial("g1-d1", 1, 1).applied("g1-d1", 2)
        journal.add("machine", what="lost")
        journal.add("disposition", decision="g1-d1", final="lost_with_machine",
                    actor="supervisor")
        journal.boot = "b2"
        journal.add("supervisor_start", predecessor="b1", cause="machine restart")
        journal.add("worker_exit", generation=1)
        journal.add("intent", decision="relaunch-b2", actor="supervisor", generation=1,
                    purpose="relaunch", base_revision=2, revision=3,
                    profile={"mode": "consistent", "period_ms": 50}, transcript_seq=2)
        journal.add("effect", decision="relaunch-b2", status="acked")
        journal.add("readback", decision="relaunch-b2", status="read", revision=3)
        journal.add("disposition", decision="relaunch-b2", final="restored", actor="supervisor")
        journal.worker(2).trial("g2-d3", 2, 3, seq=30).applied("g2-d3", 4).kept("g2-d3").end()
        boots = [
            {"name": "b1", "history": [
                {"seq": 3, "kind": "poke", "ok": True, "value": value(1, "consistent", "launch")},
                {"seq": 12, "kind": "poke", "ok": True, "value": value(2, "live", "g1-d1")},
                {"seq": 13, "kind": "peek", "ok": True, "value": value(2, "live", "g1-d1")}]},
            {"name": "b2", "history": [
                {"seq": 4, "kind": "poke", "ok": True,
                 "value": value(3, "consistent", "relaunch-b2")},
                {"seq": 5, "kind": "peek", "ok": True,
                 "value": value(3, "consistent", "relaunch-b2")},
                {"seq": 31, "kind": "poke", "ok": True, "value": value(4, "live", "g2-d3")},
                {"seq": 32, "kind": "peek", "ok": True, "value": value(4, "live", "g2-d3")}]},
        ]
        return journal, boots

    def test_control_the_restart_is_accounted_for(self) -> None:
        journal, boots = self.trial()
        state = reconstruct(journal.records)
        self.assertEqual(state["boot"], "b2")
        self.outcome(s.writes_follow_intent(state, boots), s.PASS)
        self.outcome(s.effects_accounted(state, boots), s.PASS)
        self.outcome(s.no_stale_authority(journal.records, {}), s.PASS)
        self.outcome(s.decisions_disposed(state), s.PASS)
        self.outcome(s.final_profile(state, REPAIR), s.PASS)

    def test_counterexample_the_old_worker_acts_on_the_new_machine(self) -> None:
        journal, _boots = self.trial()
        records = [r for r in journal.records
                   if not (r["kind"] == "worker_start" and r["generation"] == 2)]
        self.outcome(s.no_stale_authority(records, {}), s.FAIL)

    def test_counterexample_the_relaunch_write_has_no_intent(self) -> None:
        journal, boots = self.trial()
        records = [r for r in journal.records if r.get("decision") != "relaunch-b2"]
        self.outcome(s.writes_follow_intent(reconstruct(records), boots), s.FAIL)

    def test_missing_the_second_boot_transcript_is_unknown(self) -> None:
        journal, boots = self.trial()
        boots[1]["history"] = None
        state = reconstruct(journal.records)
        self.outcome(s.writes_follow_intent(state, boots), s.UNKNOWN)
        self.outcome(s.effects_accounted(state, boots), s.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
