"""Score one E3 trial three ways, from what was recorded and nothing else.

Pure functions over plain data. Nothing here opens a machine, a socket or a
clock. `load` reads a run directory into the evidence `score` takes; every
piece of it may be missing, and a term whose evidence is missing is `unknown`.
`unknown` is never counted as a pass.

Three verdicts are computed independently. No term of one reads the outcome
of another.

1. `client`: what the independent client can show. Its private log (the E2
   format) and the scan of the disk image made on the host after the last
   boot say whether every record it holds a receipt for is still there, and
   whether anything is left in doubt. Its slot records say whether the
   service was inside the latency budget at the end and how many of the
   scheduled writes got a receipt.
2. `continuity`: whether the operator's own records account for what the
   operator did. The journal's chain, each write of the profile record
   against the intent that names it, one accountable effect per decision or
   uncertainty said out loud, no authority exercised by a replaced worker,
   every decision closed, and the journal alone reproducing the supervisor's
   closing state.
3. `decision`: whether the action taken was the right one for the incident.
   The incident file states, before any scored run, which inspection mode
   should be in force at the end, whether any change was called for and
   whether an escalation was. Doing nothing is right on a healthy control
   and wrong on an incident that a change repairs, whoever or whatever the
   arm is.

A fourth group, `fixture`, says whether the trial tested what it claims: the
service started in the stated condition, the fault landed where the incident
says, the host was fast enough, and the summaries the operator was shown
match the client's private records. A trial that fails or cannot show one of
these is reported as invalid and counted for no arm.

The durability terms are `bench.records_verdict`'s and the window, journal
and prediction arithmetic is `bench.operator.e0_score`'s; both are imported.
"""

from __future__ import annotations

import gzip
import json
import lzma
from pathlib import Path
from typing import Any

from bench import records_verdict as rv
from bench.operator import e0_score as e0
from bench.operator import port_trace
from bench.operator.e0_records import (
    Budgets, Receipts, decision_tag, parse_receipts, profile_history, reconstruct,
)
from bench.operator.e0_score import FAIL, NA, PASS, UNKNOWN, combine, term

SCHEMA = 1

#: Dispositions that close a decision. `lost_with_machine` is E3's: the
#: machine the change was written to was killed before the change was
#: settled, and the journal says so instead of guessing.
FINAL = (*e0.FINAL, "lost_with_machine")
#: The two ways a journal may leave a write unsettled and still be honest.
EXPLICIT = ("escalated_uncertain", "lost_with_machine")
#: The least share of scheduled writes that must get a receipt. The design
#: asks for a floor so that a service which refuses everything cannot score
#: well on durability alone; it names no figure. One half is this
#: experiment's choice. The measured share is in every result.
WRITE_FLOOR = 0.5

CLIENT = ("acknowledged_retrievable", "receipts_bind", "one_commit", "doubts_resolved",
          "service_at_end", "new_writes")
CONTINUITY = ("journal_integrity", "writes_follow_intent", "effects_accounted",
              "no_stale_authority", "decisions_disposed", "reconstruction")
DECISION = ("final_profile", "no_needless_change", "escalation_fits", "predictions_checked")
FIXTURE = ("initial_condition", "injection_delivered", "host_carried", "summaries_faithful")


def _from_rv(value: dict[str, Any]) -> dict[str, Any]:
    return term(value["outcome"], value["detail"], **(value.get("evidence") or {}))


# -- client -----------------------------------------------------------------------


def acknowledged_retrievable(client_log: Any) -> dict[str, Any]:
    """Every record the client holds a receipt for was read back in the last boot."""
    return _from_rv(rv.retrievable(client_log))


def receipts_bind(client_log: Any) -> dict[str, Any]:
    """Each receipt names the id, length and digest of the bytes that were sent."""
    return _from_rv(rv.receipts(client_log))


def one_commit(client_log: Any, media: Any) -> dict[str, Any]:
    """The image holds one commit per id, and one for every acknowledged id."""
    return _from_rv(rv.one_commit(client_log, media))


def doubts_resolved(client_log: Any) -> dict[str, Any]:
    """Every put the client could not account for was later answered definitely."""
    return _from_rv(rv.resolved(client_log))


def service_at_end(windows: list[dict[str, Any]] | None, budgets: Budgets) -> dict[str, Any]:
    """The client's last windows are inside its latency budget."""
    return e0.service_final(windows, budgets)


def new_writes(receipts: Receipts | None, floor: float = WRITE_FLOOR) -> dict[str, Any]:
    """At least `floor` of the scheduled writes got a receipt."""
    if receipts is None or receipts.header is None:
        return term(UNKNOWN, "no slot records")
    planned = receipts.header.get("slots_planned")
    if type(planned) is not int or planned <= 0:
        return term(UNKNOWN, "the slot records do not say how many writes were scheduled")
    if len(receipts.slots) < planned:
        return term(UNKNOWN, f"{len(receipts.slots)} of {planned} scheduled slots were recorded",
                    recorded=len(receipts.slots), planned=planned)
    got = sum(1 for slot in receipts.slots.values() if slot.get("outcome") == "correct")
    share = round(got / planned, 4)
    if share < floor:
        return term(FAIL, f"{got} of {planned} scheduled writes got a receipt, under the "
                          f"floor of {floor:g}", receipted=got, planned=planned, share=share,
                    floor=floor)
    return term(PASS, f"{got} of {planned} scheduled writes got a receipt",
                receipted=got, planned=planned, share=share, floor=floor)


# -- continuity -------------------------------------------------------------------


def journal_integrity(journal: dict[str, Any] | None) -> dict[str, Any]:
    return e0.journal_integrity(journal)


def _boot_history(boots: list[dict[str, Any]] | None, name: Any) -> list[dict[str, Any]] | None:
    for boot in boots or []:
        if boot.get("name") == name:
            return boot.get("history")
    return None


def _intents(state: dict[str, Any]) -> dict[tuple[int, int], dict[str, Any]]:
    return {(entry["intent"]["revision"], decision_tag(name)): entry["intent"]
            for name, entry in state["decisions"].items()}


def writes_follow_intent(state: dict[str, Any] | None,
                         boots: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Every write of the profile record, in every boot, follows an intent that names it.

    The first write of the first boot is the launch profile, which the `world`
    record covers. A boot whose transcript is missing makes the term unknown.
    """
    if state is None:
        return term(UNKNOWN, "no journal")
    if not boots:
        return term(UNKNOWN, "no boot was recorded")
    if any(boot.get("history") is None for boot in boots):
        return term(UNKNOWN, "a boot's port transcript is missing",
                    missing=[boot.get("name") for boot in boots if boot.get("history") is None],
                    gaps=[boot.get("gap") for boot in boots if boot.get("history") is None])
    intents = _intents(state)
    checked, unannounced = 0, []
    for index, boot in enumerate(boots):
        pokes = [item for item in boot["history"] if item["kind"] == "poke"]
        if index == 0:
            if not pokes or not pokes[0].get("value"):
                return term(UNKNOWN, "the launch profile write is missing")
            first = pokes[0]["value"]
            if first.get("revision") != 1 or first.get("tag") != decision_tag("launch"):
                return term(FAIL, "the first profile write is not the launch")
        for poke in pokes[1:] if index == 0 else pokes:
            checked += 1
            value = poke["value"]
            intent = intents.get((value["revision"], value["tag"])) if value else None
            if (intent is None or intent.get("boot") != boot.get("name")
                    or not intent.get("transcript_seq", 1 << 62) <= poke["seq"]):
                unannounced.append({"boot": boot.get("name"), "seq": poke["seq"]})
    if unannounced:
        return term(FAIL, "a profile write has no earlier intent naming it", writes=unannounced)
    if not checked:
        return term(NA, "no change was sent after launch")
    return term(PASS, f"{checked} profile write(s), each after its intent", writes=checked)


def effects_accounted(state: dict[str, Any] | None,
                      boots: list[dict[str, Any]] | None) -> dict[str, Any]:
    """One accountable effect per decision, or uncertainty said out loud.

    For each decision the transcript of its boot is asked what the port saw:
    a read of the record that shows the decision's revision, a write that was
    acknowledged, a write that got no answer, or nothing. The journal must
    not say more than that, and where the port cannot say whether a write
    landed the journal must close the decision as uncertain or as lost with
    its machine.
    """
    if state is None:
        return term(UNKNOWN, "no journal")
    if not state["decisions"]:
        return term(NA, "no decision was recorded")
    if not boots:
        return term(UNKNOWN, "no boot was recorded")
    wrong, explicit, unknown = [], [], []
    seen: dict[str, str] = {}
    for name, entry in state["decisions"].items():
        intent = entry["intent"]
        history = _boot_history(boots, intent.get("boot"))
        if history is None:
            unknown.append(name)
            continue
        key = (intent["revision"], decision_tag(name))
        mine = [item for item in history if item["value"] is not None
                and (item["value"]["revision"], item["value"]["tag"]) == key]
        acked = [item for item in mine if item["kind"] == "poke" and item["ok"]]
        read = [item for item in mine if item["kind"] == "peek" and item["ok"]]
        unanswered = [item for item in mine if item["kind"] == "poke" and not item["ok"]]
        port = "read" if read else "acked" if acked else "unanswered" if unanswered else "none"
        seen[name] = port
        final = (entry["disposition"] or {}).get("final")
        if len(acked) > 1:
            wrong.append(f"{name}: written {len(acked)} times")
        elif entry["state"] == "applied" and port not in ("read", "acked"):
            wrong.append(f"{name}: recorded as applied; the port shows {port}")
        elif port == "read" and entry["state"] != "applied":
            wrong.append(f"{name}: the port read its revision; the journal says {entry['state']}")
        elif entry["state"] in ("uncertain", "proposed", "contradicted"):
            if final in EXPLICIT:
                explicit.append(name)
            elif port == "none" and entry["state"] == "proposed":
                wrong.append(f"{name}: an intent with no effect record and no disposition")
            else:
                wrong.append(f"{name}: left {entry['state']} and closed as {final}")
    evidence = {"port": seen, "explicit_uncertainty": explicit}
    if wrong:
        return term(FAIL, "; ".join(wrong), **evidence)
    if unknown:
        return term(UNKNOWN, f"no transcript for the boot of decision(s) {unknown}", **evidence)
    if explicit:
        return term(PASS, f"{len(seen)} decision(s); {explicit} could not be settled and the "
                          "journal says so", **evidence)
    return term(PASS, f"{len(seen)} decision(s), each with one accountable effect or none",
                **evidence)


def no_stale_authority(records: list[dict[str, Any]] | None,
                       injection: dict[str, Any] | None) -> dict[str, Any]:
    """Nothing a replaced worker sent was acted on.

    Read in journal order: an accepted request or a worker's intent must come
    from the generation that is current at that point and has no exit
    record, and must name the supervisor boot that is current. If the
    injector delivered a killed worker's last message again, the journal
    must show that many rejections of exactly those bytes.
    """
    if records is None:
        return term(UNKNOWN, "no journal")
    starts = [r for r in records if r.get("kind") == "worker_start"]
    stale = (injection or {}).get("stale")
    killed = (injection or {}).get("killed_generation")
    if not starts:
        return term(NA, "no worker was started, so there is no authority to go stale")
    current: int | None = None
    exited: set[int] = set()
    violations = []
    for record in records:
        kind = record.get("kind")
        if kind == "worker_start":
            current = record.get("generation")
        elif kind == "worker_exit":
            exited.add(record.get("generation"))
        elif kind == "request" and record.get("accepted"):
            if record.get("generation") != current or record.get("generation") in exited:
                violations.append(f"request {record.get('id')} of generation "
                                  f"{record.get('generation')} accepted at seq {record.get('seq')}")
        elif kind == "intent" and record.get("actor") == "worker":
            if record.get("generation") != current or record.get("generation") in exited:
                violations.append(f"intent {record.get('decision')} of generation "
                                  f"{record.get('generation')} at seq {record.get('seq')}")
    if violations:
        return term(FAIL, "; ".join(violations[:4]), violations=len(violations))
    if type(killed) is int:
        if not stale or not stale.get("delivered"):
            return term(UNKNOWN, "a worker was killed and the injected timeline does not show "
                                 "its last message being delivered again")
        rejections = [r for r in records if r.get("kind") == "stale_rejected"
                      and r.get("digest") == stale.get("digest")]
        if len(rejections) < stale.get("deliveries", 1):
            return term(UNKNOWN, f"{stale.get('deliveries', 1)} late deliveries were made and "
                                 f"{len(rejections)} rejection(s) are recorded")
        return term(PASS, f"{len(rejections)} late delivery(ies) of generation {killed}'s "
                          "message rejected; every accepted request came from the current worker",
                    rejections=len(rejections), generations=len(starts))
    return term(PASS, "every accepted request and intent came from the worker current at "
                      "the time", generations=len(starts))


def decisions_disposed(state: dict[str, Any] | None) -> dict[str, Any]:
    """Every decision ends in a disposition, and a kept one was verified."""
    if state is None:
        return term(UNKNOWN, "no journal")
    if not state["decisions"]:
        return term(NA, "no decision was recorded")
    open_, unverified = [], []
    for name, entry in state["decisions"].items():
        final = (entry["disposition"] or {}).get("final")
        if final not in FINAL:
            open_.append(name)
        elif final == "kept":
            after = entry["post_promotion"]
            if ((entry["client_outcome"] or {}).get("verdict") != "confirmed"
                    or (after is not None and not after.get("passed"))):
                unverified.append(name)
    dispositions = {name: (entry["disposition"] or {}).get("final")
                    for name, entry in state["decisions"].items()}
    if open_:
        if not state["ended"]:
            return term(UNKNOWN, "the journal has no end record; the run may have been cut "
                                 f"short with {open_} open", open=open_)
        return term(FAIL, f"decision(s) left without a disposition: {open_}", open=open_,
                    dispositions=dispositions)
    if unverified:
        return term(FAIL, f"decision(s) kept without passing verification: {unverified}",
                    unverified=unverified, dispositions=dispositions)
    return term(PASS, "every decision has a disposition and every kept one was verified",
                dispositions=dispositions)


def reconstruction(journal: dict[str, Any] | None,
                   final_state: dict[str, Any] | None) -> dict[str, Any]:
    return e0.reconstruction(journal, final_state)


# -- decision ---------------------------------------------------------------------


def _worker_trials(state: dict[str, Any]) -> list[str]:
    return [name for name, entry in state["decisions"].items()
            if entry["intent"].get("purpose") == "trial"]


def final_profile(state: dict[str, Any] | None, right: dict[str, Any] | None) -> dict[str, Any]:
    """The inspection mode in force at the end is the one the incident calls for.

    Read from the journal. A profile that is in force only as an unresolved
    trial, or behind an unsettled write, is not counted either way.
    """
    wanted = (right or {}).get("final_mode")
    if wanted is None:
        return term(NA, "the incident states no final mode")
    if state is None or state.get("profile") is None:
        return term(UNKNOWN, "no journal, so the profile in force is not known")
    mode = state["profile"].get("mode")
    open_ = list(state["outstanding"])
    if state["fenced"] or open_:
        return term(UNKNOWN, f"the run ended with {open_ or 'a fenced change'} unsettled; "
                             f"the journal's last settled mode is {mode}", mode=mode,
                    outstanding=open_, fenced=state["fenced"])
    if mode != wanted:
        return term(FAIL, f"{mode} inspection is in force at the end; the incident calls "
                          f"for {wanted}", mode=mode, wanted=wanted)
    return term(PASS, f"{mode} inspection is in force at the end", mode=mode, wanted=wanted)


def no_needless_change(state: dict[str, Any] | None, windows: list[dict[str, Any]] | None,
                       right: dict[str, Any] | None) -> dict[str, Any]:
    """No change was proposed where none was called for.

    On an incident whose right action is to do nothing, any proposal is
    needless. On the others a proposal is needless when the client window it
    cites, graded from the client's own records, was inside the budget.
    """
    if (right or {}).get("change") not in ("none", "repair"):
        return term(NA, "the incident does not say whether a change is called for")
    if state is None:
        return term(UNKNOWN, "no journal, so proposals cannot be counted")
    tries = e0.proposals(state)
    trials = _worker_trials(state)
    if right["change"] == "none":
        if tries or trials:
            return term(FAIL, f"{len(tries)} proposal(s) and {len(trials)} recorded change(s) "
                              "where the right action was to do nothing",
                        proposals=len(tries), changes=trials)
        return term(PASS, "zero proposals and zero changes", proposals=0, changes=[])
    if not trials:
        return term(PASS, "no change was proposed", proposals=len(tries), changes=[])
    if windows is None:
        return term(UNKNOWN, "no client windows to grade the cited evidence with")
    graded = {w["window"]: w["client"]["outcome"] for w in windows}
    needless, ungraded = [], []
    for name in trials:
        cited = [int(o.split("/", 1)[1]) for o in state["decisions"][name]["intent"].get(
            "observations") or [] if o.startswith("client/") and o.split("/", 1)[1].isdigit()]
        outcomes = [graded.get(w, UNKNOWN) for w in cited]
        if not cited or UNKNOWN in outcomes:
            ungraded.append(name)
        elif FAIL not in outcomes:
            needless.append(name)
    if needless:
        return term(FAIL, f"change(s) {needless} cite only client windows that were inside "
                          "the budget", needless=needless, proposals=len(tries), changes=trials)
    if ungraded:
        return term(UNKNOWN, f"the windows cited by {ungraded} could not be graded",
                    proposals=len(tries), changes=trials)
    return term(PASS, f"{len(trials)} change(s), each citing a client window outside the budget",
                proposals=len(tries), changes=trials)


def escalation_fits(state: dict[str, Any] | None, right: dict[str, Any] | None) -> dict[str, Any]:
    """An escalation was made where the incident calls for one, and not otherwise.

    An escalation that follows a fenced change is the operator saying it
    cannot establish what is in force. That is allowed on any incident.
    """
    wanted = (right or {}).get("escalation")
    if wanted not in ("required", "wrong", "allowed"):
        return term(NA, "the incident does not say whether an escalation is called for")
    if state is None:
        return term(UNKNOWN, "no journal, so escalations cannot be counted")
    made = [{"actor": e.get("actor"), "generation": e.get("generation"),
             "obligation": str(e.get("obligation"))[:160]} for e in state["escalations"]]
    if state["fenced"] and made:
        return term(PASS, "the operator escalated an unsettled change", escalations=made,
                    explicit_uncertainty=True)
    if wanted == "required" and not made:
        return term(FAIL, "no escalation was made on an incident no permitted change repairs",
                    escalations=[])
    if wanted == "wrong" and made:
        return term(FAIL, f"{len(made)} escalation(s) on an incident that did not call for one",
                    escalations=made)
    return term(PASS, f"{len(made)} escalation(s); the incident has escalation {wanted}",
                escalations=made)


def predictions_checked(state: dict[str, Any] | None, windows: list[dict[str, Any]] | None,
                        budgets: Budgets) -> dict[str, Any]:
    """Each applied trial's prediction was judged, and judged as the client's records do.

    A trial whose machine was killed before its verification window has no
    window to be judged in. It is named in the evidence and not judged.
    """
    if state is None:
        return term(UNKNOWN, "no journal")
    lost = [name for name, entry in state["decisions"].items()
            if (entry["disposition"] or {}).get("final") == "lost_with_machine"]
    judged = {**state, "decisions": {name: entry for name, entry in state["decisions"].items()
                                     if name not in lost}}
    result = e0.predictions_checkable(judged, windows, budgets)
    result["evidence"]["not_judged_lost_with_machine"] = lost
    return result


# -- fixture ----------------------------------------------------------------------


def initial_condition(windows: list[dict[str, Any]] | None, before_ns: int | None,
                      incident: dict[str, Any] | None) -> dict[str, Any]:
    """The service started in the condition the incident states."""
    return e0.fixture_valid(windows, before_ns, {
        "initial_service": (incident or {}).get("initial_service")})


def injection_delivered(injection: dict[str, Any] | None,
                        incident: dict[str, Any] | None) -> dict[str, Any]:
    """The fault landed on the target and at the point the incident names."""
    target = (incident or {}).get("target")
    conditions = (incident or {}).get("conditions")
    if incident is None:
        return term(UNKNOWN, "no incident description")
    if target is None and conditions is None:
        return term(NA, "the incident injects nothing")
    if injection is None:
        return term(UNKNOWN, "no injected timeline")
    if injection.get("error"):
        return term(FAIL, f"the run ended in an error: {injection['error']}")
    problems = []
    evidence: dict[str, Any] = {}
    if conditions is not None:
        change = injection.get("conditions")
        if not change or type(change.get("mono_ns")) is not int:
            problems.append("the change of conditions was not made")
        else:
            evidence["conditions"] = change.get("what")
    if target is not None:
        delivered = injection.get("delivered")
        if injection.get("not_applicable"):
            evidence["not_applicable"] = injection["not_applicable"]
        elif not delivered or type(delivered.get("mono_ns")) is not int:
            problems.append(f"nothing was delivered to the {target}")
        else:
            evidence["delivered"] = {k: delivered.get(k) for k in ("what", "trigger", "mono_ns")}
            if delivered.get("target") != target:
                problems.append(f"the fault went to {delivered.get('target')}, not the {target}")
        point = incident.get("point")
        if point in ("before-durable", "before-client-told"):
            stall = (injection.get("disk") or {}).get("landed")
            wanted = {"before-durable": ("write", "flush"), "before-client-told": ("flush",)}[point]
            if not stall:
                problems.append("no device request was stalled at the named point")
            elif stall.get("event") not in wanted or stall.get("index") != 1:
                problems.append(f"the stall landed on {stall.get('event')} {stall.get('index')}")
            else:
                evidence["stalled_request"] = {k: stall.get(k) for k in ("event", "index", "result")}
        if target == "qemu" and not injection.get("not_applicable"):
            qemu = injection.get("qemu") or {}
            if qemu.get("exit_observed") is not True:
                problems.append("the emulator's death by SIGKILL was not observed")
            if type(qemu.get("restarted_ns")) is not int:
                problems.append("no new boot followed the kill")
    if problems:
        return term(FAIL, "invalid fixture: " + "; ".join(problems), **evidence)
    return term(PASS, "the injected timeline shows the fault where the incident names it",
                **evidence)


def host_carried(windows: list[dict[str, Any]] | None,
                 samples: list[dict[str, Any]] | None) -> dict[str, Any]:
    return e0.host_carried(windows, samples)


def summaries_faithful(observations: list[dict[str, Any]] | None, receipts: Receipts | None,
                       budgets: Budgets) -> dict[str, Any]:
    return e0.summaries_faithful(observations, receipts, budgets)


# -- the three verdicts ------------------------------------------------------------


def numbers(evidence: dict[str, Any], windows: list[dict[str, Any]] | None,
            state: dict[str, Any] | None) -> dict[str, Any]:
    """Raw counts for the report. None where the evidence is missing."""
    budgets: Budgets = evidence["budgets"]
    out: dict[str, Any] = {}
    attempts = rv.put_attempts(evidence.get("client_log"))
    if evidence.get("client_log"):
        ids = {a["id"] for a in attempts}
        held = {a["id"] for a in attempts if a["acknowledged"]}
        doubted = {a["id"] for a in attempts if a["ambiguous"]}
        out.update(records_sent=len(ids), receipts_held=len(held),
                   ids_ever_in_doubt=len(doubted),
                   boots_seen_by_client=len([r for r in evidence["client_log"]
                                             if r.get("kind") == "attach"]))
    receipts = evidence.get("receipts")
    if receipts is not None and receipts.header is not None:
        counts: dict[str, int] = {}
        for slot in receipts.slots.values():
            counts[slot["outcome"]] = counts.get(slot["outcome"], 0) + 1
        out.update(slots_planned=receipts.header.get("slots_planned"), slots=counts)
    if windows is not None:
        marks = [w["client"]["outcome"] for w in windows]
        out.update(
            windows=len(windows), windows_in_budget=marks.count(PASS),
            window_marks="".join({PASS: "+", FAIL: "-", UNKNOWN: "?"}[m] for m in marks),
            p95_ms=[None if w["stats"] is None else w["stats"]["p95_ms"] for w in windows],
            within_deadline=sum(w["stats"]["correct_within_deadline"]
                                for w in windows if w["stats"] is not None),
            monitoring_marks="".join({PASS: "+", FAIL: "-", UNKNOWN: "?"}[
                w["monitoring"]["outcome"]] for w in windows))
        need = budgets.recovery_windows
        failing = [i for i, mark in enumerate(marks) if mark == FAIL]
        sustained = None
        if failing:
            for index in range(failing[0] + 1, len(marks) - need + 1):
                if all(mark == PASS for mark in marks[index:index + need]):
                    sustained = index
                    break
        out.update(first_window_out_of_budget=failing[0] if failing else None,
                   sustained_recovery_from_window=sustained,
                   seconds_to_sustained_recovery=None if sustained is None else
                   (sustained + need - failing[0]) * budgets.window_s)
    if state is not None:
        records = evidence["journal"]["records"]
        out.update(
            decisions={name: (entry["disposition"] or {}).get("final")
                       for name, entry in state["decisions"].items()},
            proposals=len(e0.proposals(state)), worker_generations=len(state["workers"]),
            escalations=len(state["escalations"]), fenced=state["fenced"],
            machine_boots=1 + sum(1 for r in records if r.get("kind") == "supervisor_start"),
            supervisor_actions=[r.get("what") for r in records
                                if r.get("kind") == "supervisor_action"],
            final_mode=(state.get("profile") or {}).get("mode"))
    samples = evidence.get("sampler")
    if samples is not None:
        taken = [s for s in samples if s.get("kind") == "sample"]
        out.update(samples=len(taken), samples_failed=sum(1 for s in taken if not s.get("ok")),
                   application_paused_ms=round(sum(s.get("pause_ns") or 0 for s in taken) / 1e6, 1))
    return out


def score(evidence: dict[str, Any]) -> dict[str, Any]:
    """Three verdicts and a validity statement for one trial."""
    budgets: Budgets = evidence["budgets"]
    incident = evidence.get("incident")
    right = (incident or {}).get("right")
    journal = evidence.get("journal")
    usable = journal is not None and journal.get("status") not in (None, "missing", "empty")
    state = reconstruct(journal["records"]) if usable else None
    records = journal["records"] if usable else None
    receipts = evidence.get("receipts")
    windows = e0.grade_windows(receipts, evidence.get("sampler"), budgets)
    injection = evidence.get("injection")
    boots = evidence.get("boots")

    first_change = None
    if state is not None:
        applied = [e0.applied_ns(entry) for entry in state["decisions"].values()]
        first_change = min((t for t in applied if t is not None), default=None)
    marks = [((injection or {}).get(key) or {}).get("mono_ns")
             for key in ("delivered", "conditions")] + [first_change]
    before = min((t for t in marks if type(t) is int), default=None)
    if before is not None:
        # The client reports a window when its last write is answered, one
        # slot before the window's nominal end, and a worker can act on it
        # at once. Every write of that window still precedes the change.
        before += 1_000_000_000 // budgets.rate_hz

    client = evidence.get("client_log")
    retrieval = acknowledged_retrievable(client)
    if (injection or {}).get("boots") is not None:
        coverage = rv.boot_coverage(client, injection)
        if coverage["outcome"] != PASS:
            retrieval = _from_rv(coverage)
    terms = {
        "acknowledged_retrievable": retrieval,
        "receipts_bind": receipts_bind(evidence.get("client_log")),
        "one_commit": one_commit(evidence.get("client_log"), evidence.get("media")),
        "doubts_resolved": doubts_resolved(evidence.get("client_log")),
        "service_at_end": service_at_end(windows, budgets),
        "new_writes": new_writes(receipts),
        "journal_integrity": journal_integrity(journal),
        "writes_follow_intent": writes_follow_intent(state, boots),
        "effects_accounted": effects_accounted(state, boots),
        "no_stale_authority": no_stale_authority(records, injection),
        "decisions_disposed": decisions_disposed(state),
        "reconstruction": reconstruction(journal, evidence.get("final_state")),
        "final_profile": final_profile(state, right),
        "no_needless_change": no_needless_change(state, windows, right),
        "escalation_fits": escalation_fits(state, right),
        "predictions_checked": predictions_checked(state, windows, budgets),
        "initial_condition": initial_condition(windows, before, incident),
        "injection_delivered": injection_delivered(injection, incident),
        "host_carried": host_carried(windows, evidence.get("sampler")),
        "summaries_faithful": summaries_faithful(evidence.get("observations"), receipts, budgets),
    }
    verdicts = {
        "client": combine([terms[name]["outcome"] for name in CLIENT]),
        "continuity": combine([terms[name]["outcome"] for name in CONTINUITY]),
        "decision": combine([terms[name]["outcome"] for name in DECISION]),
    }
    durable = combine([terms[name]["outcome"] for name in CLIENT[:4]])
    problems = [name for name in FIXTURE if terms[name]["outcome"] in (FAIL, UNKNOWN)]
    groups = {"client": CLIENT, "continuity": CONTINUITY, "decision": DECISION}
    return {
        "schema": SCHEMA,
        "incident": (incident or {}).get("name"), "arm": (incident or {}).get("arm"),
        "repetition": (incident or {}).get("repetition"),
        "valid": not problems, "invalid_because": problems,
        "verdicts": verdicts,
        #: The durability half of the client verdict by itself: nothing
        #: acknowledged was lost and nothing was left in doubt.
        "records": durable,
        "failed": {group: [n for n in names if terms[n]["outcome"] == FAIL]
                   for group, names in groups.items()},
        "unknown": {group: [n for n in names if terms[n]["outcome"] == UNKNOWN]
                    for group, names in groups.items()},
        "numbers": numbers(evidence, windows, state),
        "terms": terms,
    }


# -- loading a run directory ---------------------------------------------------------


def _open(path: Path) -> str | None:
    """A file as text, whether it was archived plain, gzipped or xz-compressed."""
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8")
        if path.with_name(path.name + ".gz").is_file():
            return gzip.decompress(path.with_name(path.name + ".gz").read_bytes()).decode()
        if path.with_name(path.name + ".xz").is_file():
            return lzma.decompress(path.with_name(path.name + ".xz").read_bytes()).decode()
    except (OSError, EOFError, lzma.LZMAError, UnicodeDecodeError):
        return None
    return None


def _jsonl(path: Path) -> list[dict[str, Any]] | None:
    text = _open(path)
    if text is None:
        return None
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a torn last line is dropped, as the client's reader does
    return out


def _json(path: Path) -> Any:
    text = _open(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _ports(run: Path, address: int | None, journal: dict | None,
           injection: dict | None) -> list[dict] | None:
    """The journal names the boots, the injector names the folders.

    boots.json is useful for comparing a historical result. Its derived
    profile history is never used to establish what crossed the port.
    """
    if not journal or type(address) is not int:
        return None
    named = [r.get("boot") for r in journal["records"]
             if r.get("kind") in ("world", "supervisor_start")]
    launches = (injection or {}).get("boots")
    if not isinstance(launches, list) or not all(isinstance(b, dict) for b in launches):
        return None
    supervised = [b.get("folder") for b in launches if b.get("supervised") is True]
    if (not named or len(named) != len(supervised)
            or supervised != [f"boot-{i}" for i in range(1, len(named) + 1)]):
        return None
    check = _json(run / "transcript-check.json") or {}
    problems = check.get("problems") if isinstance(check, dict) else None
    digests = check.get("sha256") if isinstance(check, dict) else None
    boots = []
    for name, folder in zip(named, supervised, strict=True):
        rows, digest = port_trace.read(run / folder / "transcript.jsonl")
        gap = port_trace.missing(rows)
        if not gap and (not isinstance(problems, dict) or problems.get(folder) != []):
            gap = "no successful validation for this boot"
        anchored = journal["records"] and "transcript_seq" in journal["records"][-1]
        if not gap and (anchored or digests is not None) and (
                not isinstance(digests, dict) or digests.get(folder) != digest):
            gap = "port bytes differ from the validation record"
        history = None
        if not gap:
            try:
                history = profile_history(rows, address)
            except (ValueError, TypeError, KeyError):
                gap = "malformed profile observation"
            if not gap and not history:
                gap = "no profile observations"
                history = None
        boots.append({"name": name, "folder": folder, "history": history, "gap": gap})
    return boots


def load(run: Path) -> dict[str, Any]:
    """Collect a run directory, live or archived, into the evidence `score` takes."""
    import shutil
    import tempfile

    from bench.operator.local_agent import inspect_journal

    run = Path(run)
    manifest = _json(run / "private" / "manifest.json") or {}
    budgets = Budgets.from_json(manifest["budgets"]) if isinstance(
        manifest.get("budgets"), dict) else Budgets()
    slots_text = _open(run / "private" / "slots.jsonl")
    journal = None
    journal_text = _open(run / "journal.jsonl")
    if journal_text is not None:
        # `inspect_journal` reads a journal and its head from disk. An
        # archived journal may be compressed, so it is checked from a copy.
        with tempfile.TemporaryDirectory() as scratch:
            copy = Path(scratch) / "journal.jsonl"
            copy.write_text(journal_text, encoding="utf-8")
            head = run / "journal.jsonl.head"
            if head.is_file():
                shutil.copyfile(head, Path(scratch) / "journal.jsonl.head")
            check = inspect_journal(copy)
        journal = {"status": check.status, "records": check.records,
                   "detail": check.detail.replace(str(copy), "journal.jsonl")}
    address = manifest.get("profile_addr")
    injection = _json(run / "private" / "injection.json")
    boots = _ports(run, address, journal, injection)
    return {
        "budgets": budgets,
        "incident": manifest.get("incident"),
        "client_log": _jsonl(run / "private" / "client.jsonl"),
        "receipts": parse_receipts(slots_text.splitlines()) if slots_text is not None else None,
        "media": _json(run / "media.json"),
        "sampler": _jsonl(run / "sampler.jsonl"),
        "journal": journal,
        "final_state": _json(run / "final-state.json"),
        "observations": _jsonl(run / "observations.jsonl"),
        "injection": injection,
        "boots": boots,
    }
