"""The interactive world's verdict, as pure functions over recorded data.

Nothing here touches a rig, a socket or a file. `compute` takes the evidence
the launcher gathered and returns the scored terms, so every term can be given
a passing control, a counterexample and a missing-evidence case without QEMU.

A term has one of four outcomes:

``pass``
    The recorded evidence shows the claim.
``fail``
    The recorded evidence contradicts it.
``unknown``
    The evidence needed to decide is missing. This is never a pass: a term
    that could not be measured has not been shown.
``no fault induced``
    Only the repair term. A run in which nothing was broken answers a
    different question from one in which a fault was repaired, and is
    reported as such instead of as zero repairs for zero faults.

`checks` keeps the older ``name -> bool`` shape and is true only for ``pass``.
"""

from __future__ import annotations

from typing import Any

PASS = "pass"
FAIL = "fail"
UNKNOWN = "unknown"
NO_FAULT = "no fault induced"

COMPONENTS = ("virtio-net", "terminal-stream", "application")

#: What `InteractiveWorld.induce_reflex_fault` writes to a reflex's error slot.
FAULT_MARKER = 0xDEAD
#: `a7` on the successor's acknowledge ecall, "PXACKNOW"; RISC-V mcause for an
#: environment call from S-mode. Kept equal to `ScriptedMind` by a test.
ACK_MAGIC = 0x5058_4143_4B4E_4F57
ECALL_FROM_S = 9

RECORD_SEQUENCES = ("rx_producer", "rx_consumer", "tx_producer", "tx_consumer")


def _term(outcome: str, detail: str, *, required: bool = True, **evidence: Any) -> dict[str, Any]:
    term: dict[str, Any] = {"outcome": outcome, "detail": detail}
    if not required:
        term["required"] = False
    if evidence:
        term["evidence"] = evidence
    return term


def _int(value: Any) -> int | None:
    """An integer, or None. `True` is not a count."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _slot(stats: Any, name: str, index: int) -> int | None:
    values = stats.get(name) if isinstance(stats, dict) else None
    if not isinstance(values, (list, tuple)) or len(values) <= index:
        return None
    return _int(values[index])


def _pair(rings: Any, name: str) -> tuple[int, int] | None:
    """One ring's (producer, consumer) from a `{name: [p, c]}` sample."""
    value = rings.get(name) if isinstance(rings, dict) else None
    if isinstance(value, dict):
        value = [value.get("producer"), value.get("consumer")]
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    producer, consumer = _int(value[0]), _int(value[1])
    if producer is None or consumer is None:
        return None
    return producer, consumer


def _findings(findings: Any, step: str) -> list[dict[str, Any]]:
    return [
        finding for finding in findings or []
        if isinstance(finding, dict) and finding.get("step") == step
    ]


# -- terms every run carries ------------------------------------------------


def components_ready(stats: Any) -> dict[str, Any]:
    ready = {name: _slot(stats, name, 0) for name in COMPONENTS}
    missing = [name for name, value in ready.items() if value is None]
    if missing:
        return _term(UNKNOWN, f"no final counters for {', '.join(missing)}")
    down = [name for name, value in ready.items() if value != 1]
    if down:
        return _term(FAIL, f"not ready at close: {', '.join(down)}", ready=ready)
    return _term(PASS, "every component reported ready at close", ready=ready)


def components_error_free(stats: Any) -> dict[str, Any]:
    errors = {name: _slot(stats, name, 1) for name in COMPONENTS}
    missing = [name for name, value in errors.items() if value is None]
    if missing:
        return _term(UNKNOWN, f"no final error slot for {', '.join(missing)}")
    failed = {name: value for name, value in errors.items() if value}
    if failed:
        return _term(FAIL, f"error slots at close: {failed}", errors=errors)
    return _term(PASS, "every error slot was zero at close", errors=errors)


def terminal_connected(stats: Any) -> dict[str, Any]:
    accepted = _slot(stats, "terminal-stream", 7)
    if accepted is None:
        return _term(UNKNOWN, "no connection counter was read from terminal-stream")
    if accepted < 1:
        return _term(FAIL, "terminal-stream accepted no connection", accepted=accepted)
    return _term(PASS, f"terminal-stream accepted {accepted} connection(s)",
                 accepted=accepted)


def application_output(state: Any, doom: bool) -> dict[str, Any]:
    state = state if isinstance(state, dict) else {}
    if doom:
        media = state.get("media")
        produced = _int(media.get("frame_published")) if isinstance(media, dict) else None
        unit = "frame(s) published"
    else:
        produced = _slot(state.get("stats"), "application", 3)
        unit = "output byte(s)"
    if produced is None:
        return _term(UNKNOWN, "the application's output counter was not read")
    if produced <= 0:
        return _term(FAIL, f"0 {unit}", produced=produced)
    return _term(PASS, f"{produced} {unit}", produced=produced)


def keepalive_dependency(interaction: Any) -> dict[str, Any]:
    """Whether this run's data path needed the untranscribed keepalive reads.

    The gate parks every hart when the operator is silent for its
    unreachable-operator window. A session that sends no transcribed command
    for longer than that window is alive only because of the keepalive reads,
    and that includes the NIC and TCP reflexes the claim is about.
    """
    interaction = interaction if isinstance(interaction, dict) else {}
    records = _int(interaction.get("transcript_records"))
    seconds = interaction.get("seconds")
    window = interaction.get("unreachable_window_seconds")
    reads = _int(interaction.get("keepalive_reads"))
    if (records is None or isinstance(seconds, bool) or isinstance(window, bool)
            or not isinstance(seconds, (int, float))
            or not isinstance(window, (int, float))):
        return {
            "status": UNKNOWN,
            "statement": "the interaction's length or the gate's "
                         "unreachable-operator window was not recorded",
        }
    count = "an unknown number of" if reads is None else str(reads)
    if records > 0:
        return {
            "status": "not isolated",
            "statement": f"{records} transcript record(s) fell inside the "
                         f"interaction, so transcribed traffic also kept the "
                         f"port alive beside {count} keepalive read(s)",
        }
    if seconds > window:
        return {
            "status": "required",
            "statement": f"the port carried no transcribed traffic for "
                         f"{seconds:.1f}s, longer than the gate's {window:.1f}s "
                         f"unreachable-operator window: without the {count} "
                         f"keepalive read(s) the gate would have parked every "
                         f"hart, including the NIC and TCP reflexes",
        }
    return {
        "status": "not exercised",
        "statement": f"the interaction lasted {seconds:.1f}s, shorter than the "
                     f"gate's {window:.1f}s unreachable-operator window, so this "
                     f"run does not show the data path outliving a silent port. "
                     f"A silent session longer than the window depends on "
                     f"keepalive reads",
    }


def no_operator_intervention(interaction: Any) -> dict[str, Any]:
    """Zero interventions, with the maintenance traffic counted beside them.

    Two numbers, because the port was never silent. An *intervention* is a
    record in the transcript: a verb the operator issued, or an event the gate
    surfaced to it. A *keepalive read* is a `sysreg mhartid` the rig sends
    below the transcript so that the gate does not take the operator for gone.
    The old name, "no gate command during interaction", counted only the
    first and was read as covering both.
    """
    interaction = interaction if isinstance(interaction, dict) else {}
    records = _int(interaction.get("transcript_records"))
    reads = _int(interaction.get("keepalive_reads"))
    dependency = keepalive_dependency(interaction)
    evidence = {
        "operator_interventions": records,
        "keepalive_reads": "unknown" if reads is None else reads,
        "keepalive_dependency": dependency["status"],
    }
    if records is None:
        return _term(UNKNOWN, "the interaction window was never closed, so "
                              "interventions were not counted", **evidence)
    if records > 0:
        return _term(FAIL, f"{records} transcript record(s) during the "
                           f"interaction; {evidence['keepalive_reads']} "
                           f"keepalive read(s)", **evidence)
    if reads is None:
        return _term(UNKNOWN, "0 interventions, but the rig exposes no "
                              "keepalive counter: the maintenance traffic "
                              "under this claim was not counted", **evidence)
    return _term(PASS, f"0 interventions, {reads} keepalive read(s); "
                       f"{dependency['statement']}", **evidence)


def page_tables_off(state: Any) -> dict[str, Any]:
    satp = state.get("satp") if isinstance(state, dict) else None
    if not isinstance(satp, dict) or not satp:
        return _term(UNKNOWN, "satp was not read")
    values = {hart: _int(value) for hart, value in satp.items()}
    if any(value is None for value in values.values()):
        return _term(UNKNOWN, f"satp was not read on every cargo hart: {values}")
    if any(values.values()):
        return _term(FAIL, f"satp was nonzero: {values}", satp=values)
    return _term(PASS, "satp was zero on every cargo hart", satp=values)


def _surfaced(state: Any) -> list[str] | None:
    surfaced = state.get("surfaced_events") if isinstance(state, dict) else None
    return list(surfaced) if isinstance(surfaced, list) else None


def nothing_surfaced(state: Any) -> dict[str, Any]:
    surfaced = _surfaced(state)
    if surfaced is None:
        return _term(UNKNOWN, "the event queue was not read at close")
    if surfaced:
        return _term(FAIL, f"surfaced at close: {surfaced}", surfaced=surfaced)
    return _term(PASS, "no IRQ or trap was waiting at close")


def clean_shutdown(close_errors: Any) -> dict[str, Any]:
    if close_errors is None:
        return _term(UNKNOWN, "shutdown was not recorded")
    if close_errors:
        return _term(FAIL, "; ".join(str(error) for error in close_errors))
    return _term(PASS, "observation, parking and close raised nothing")


def transcript_valid(problems: Any) -> dict[str, Any]:
    if problems is None:
        return _term(UNKNOWN, "the transcript was not validated")
    if problems:
        return _term(FAIL, f"{len(problems)} structural problem(s)")
    return _term(PASS, "the transcript validates structurally")


# -- terms a mind adds ------------------------------------------------------


def application_drew(commands: Any) -> dict[str, Any]:
    observed = []
    for entry in commands or []:
        answer = entry.get("answer", "") if isinstance(entry, dict) else ""
        if entry.get("command") == "frames" and answer.startswith("published="):
            try:
                observed.append(int(answer.split()[0].split("=")[1]))
            except (IndexError, ValueError):
                continue
    if len(observed) < 2:
        return _term(UNKNOWN, f"the mind sampled the frame sequence "
                              f"{len(observed)} time(s); two are needed to "
                              f"see it move")
    span = f"{observed[0]} -> {observed[-1]} over {len(observed)} samples"
    if any(b < a for a, b in zip(observed, observed[1:])):
        return _term(FAIL, f"the frame sequence went backwards: {span}")
    if observed[-1] <= observed[0]:
        return _term(FAIL, f"the frame sequence did not advance: {span}")
    return _term(PASS, f"the frame sequence the mind sampled rose: {span}")


def application_untouched(count: Any) -> dict[str, Any]:
    count = _int(count)
    if count is None:
        return _term(UNKNOWN, "the transcript was not searched for commands "
                              "naming the application hart")
    if count:
        return _term(FAIL, f"{count} command(s) named the application hart "
                           f"while the mind was live")
    return _term(PASS, "no command named the application hart while the mind was live")


def answered_traps(state: Any, findings: Any) -> dict[str, Any]:
    """A rendezvous *is* a trap, so in mind mode the claim is that every trap
    that surfaced was one the mind deliberately caused and resolved."""
    surfaced = _surfaced(state)
    answered = len([f for f in _findings(findings, "rendezvous") if f.get("ok")])
    if surfaced is None:
        return _term(UNKNOWN, "the event queue was not read at close")
    others = [event for event in surfaced if event != "trap"]
    if others or not 0 < len(surfaced) <= answered:
        return _term(FAIL, f"surfaced {surfaced}; the mind answered {answered}",
                     surfaced=surfaced, answered=answered)
    return _term(PASS, f"{len(surfaced)} trap(s) surfaced and the mind "
                       f"answered {answered}", surfaced=surfaced, answered=answered)


def _handoff_data(findings: Any) -> dict[str, Any] | None:
    for finding in reversed(_findings(findings, "handoff")):
        data = finding.get("data")
        if isinstance(data, dict):
            return data
    return None


def _record_sequences(data: Any) -> dict[str, int] | None:
    record = data.get("record") if isinstance(data, dict) else None
    if not isinstance(record, dict):
        return None
    values = {name: _int(record.get(name)) for name in RECORD_SEQUENCES}
    if any(value is None for value in values.values()):
        return None
    return values  # type: ignore[return-value]


def _rewound(record: dict[str, int], rings: Any) -> list[str] | None:
    """Sequences in `rings` that are behind `record`; None if unreadable."""
    rx, tx = _pair(rings, "eth_rx"), _pair(rings, "eth_tx")
    if rx is None or tx is None:
        return None
    now = {"rx_producer": rx[0], "rx_consumer": rx[1],
           "tx_producer": tx[0], "tx_consumer": tx[1]}
    return [f"{name} {record[name]} -> {now[name]}"
            for name in RECORD_SEQUENCES if now[name] < record[name]]


def record_validated(findings: Any) -> dict[str, Any]:
    """Positive evidence that the successor ran its validation.

    A zero error slot is not that evidence: it is also what a successor that
    never ran looks like. Two observations are. `acknowledge_transition` is
    called only when `load_continuation` returned a record, so a hart found
    frozen on that ecall, with the magic in a register the operator zeroed at
    `start`, executed the validation and passed it. And `start_device` copies
    the predecessor's packet counters into the successor's own only from an
    inherited record, so nonzero counters at or above the record's show the
    record was taken.
    """
    handoff = _handoff_data(findings)
    error = _int(handoff.get("successor_error")) if handoff else None
    for finding in reversed(_findings(findings, "record-validated")):
        data = finding.get("data")
        if not isinstance(data, dict):
            continue
        slot = _int(data.get("successor_error"))
        if slot:
            error = slot
        kind = data.get("evidence")
        if kind == "acknowledge-ecall":
            if (data.get("mcause") == ECALL_FROM_S and data.get("a7") == ACK_MAGIC
                    and data.get("a7_zeroed_at_start") is True and not slot):
                return _term(
                    PASS,
                    f"the successor was found frozen on its acknowledge ecall "
                    f"at pc=0x{_int(data.get('pc')) or 0:x} with the magic in "
                    f"a7, which `start` had zeroed: it ran load_continuation "
                    f"and got a record back",
                    kind=kind,
                )
        if kind == "inherited-counters":
            record, stats = data.get("record"), data.get("stats")
            if isinstance(record, dict) and isinstance(stats, (list, tuple)):
                wanted = [_int(record.get(name)) for name in ("nic_rx", "nic_tx")]
                have = [_int(value) for value in stats[2:4]]
                if (len(have) == 2 and None not in wanted and None not in have
                        and wanted[0] + wanted[1] > 0  # type: ignore[operator]
                        and have[0] >= wanted[0] and have[1] >= wanted[1]  # type: ignore[operator]
                        and not slot):
                    return _term(
                        PASS,
                        f"the successor's first ready counters (rx={have[0]} "
                        f"tx={have[1]}) carry the record's (rx={wanted[0]} "
                        f"tx={wanted[1]}), which only an inherited record sets",
                        kind=kind,
                    )
    if error:
        return _term(FAIL, f"the successor rejected the record: error={error}",
                     successor_error=error)
    return _term(
        UNKNOWN,
        "no positive evidence that the successor ran its validation: no "
        "acknowledge ecall was observed and no inherited counter was read. A "
        "zero error slot is also what a successor that never ran reports",
    )


def stream_continued(findings: Any, probe: Any) -> dict[str, Any]:
    """The Ethernet stream crossed the handoff: sequences kept, traffic moved.

    Two measurements. The ring sequences after the handoff are compared with
    the ones the predecessor published in its continuation record, and none
    may be behind. Then the launcher sends one byte down the existing TCP
    session and the sequences are compared again: the receive ring's producer
    and the transmit ring's consumer are the two the NIC reflex owns, so both
    must advance, and the peer must hear a frame back. Doom's frame counter is
    no part of this. Its pixels never touch the NIC.
    """
    data = _handoff_data(findings)
    if data is None:
        return _term(UNKNOWN, "no handoff was recorded with its ring sequences")
    record = _record_sequences(data)
    if record is None:
        return _term(UNKNOWN, "the continuation record's sequences were not recorded")
    if data.get("successor_ready") is not True:
        return _term(FAIL, "no successor was running on the inherited record "
                           "when the handoff ended",
                     successor_error=data.get("successor_error"))
    rewound = _rewound(record, data.get("rings_after"))
    if rewound is None:
        return _term(UNKNOWN, "the ring sequences were not sampled after the handoff")
    if rewound:
        return _term(FAIL, f"sequences went backwards across the handoff: "
                           f"{'; '.join(rewound)}", record=record)
    if not isinstance(probe, dict):
        return _term(UNKNOWN, "the sequences were not rewound, but no traffic "
                              "was sent across the successor", record=record)
    if probe.get("error"):
        return _term(UNKNOWN, f"the stream probe did not complete: {probe['error']}",
                     record=record)
    before, after = probe.get("before"), probe.get("after")
    rx_before, tx_before = _pair(before, "eth_rx"), _pair(before, "eth_tx")
    rx_after, tx_after = _pair(after, "eth_rx"), _pair(after, "eth_tx")
    peer_frames = _int(probe.get("peer_frames"))
    if (None in (rx_before, tx_before, rx_after, tx_after) or peer_frames is None
            or probe.get("finished") is not True):
        return _term(UNKNOWN, "the stream probe has no complete before/after "
                              "sample", record=record)
    behind = (_rewound(record, before) or []) + (_rewound(record, after) or [])
    if behind:
        return _term(FAIL, f"sequences fell behind the record during the "
                           f"probe: {'; '.join(behind)}", record=record)
    received = rx_after[0] - rx_before[0]  # type: ignore[index]
    sent = tx_after[1] - tx_before[1]  # type: ignore[index]
    evidence = {"record": record, "received": received, "transmitted": sent,
                "peer_frames": peer_frames}
    if received <= 0 or sent <= 0 or peer_frames <= 0:
        return _term(
            FAIL,
            f"traffic did not cross the successor: after "
            f"{probe.get('sent_bytes')} byte(s) were sent the receive ring "
            f"gained {received} frame(s), the transmit ring gave up {sent} and "
            f"the peer heard {peer_frames}",
            **evidence,
        )
    return _term(
        PASS,
        f"no sequence was behind the continuation record after the handoff, "
        f"and probe traffic crossed the successor in both directions: "
        f"{received} frame(s) in, {sent} out, {peer_frames} heard by the peer",
        **evidence,
    )


def mind_finished(findings: Any) -> dict[str, Any]:
    findings = [finding for finding in findings or [] if isinstance(finding, dict)]
    if not findings:
        return _term(UNKNOWN, "the mind recorded no findings")
    failed = [str(finding.get("step")) for finding in findings if not finding.get("ok")]
    if failed:
        return _term(FAIL, f"steps that did not succeed: {', '.join(failed)}")
    return _term(PASS, f"all {len(findings)} recorded steps succeeded")


def faults_repaired(fault_requested: Any, faults: Any, findings: Any,
                    stats: Any) -> dict[str, Any]:
    """Every induced fault was repaired, given that a fault really occurred.

    Repair credit needs the fault first. The launcher records what it did to
    break the reflex and reads the error slot back; an induction that raised,
    or that was never read back, leaves the fault's existence unknown, and a
    run in which nothing was induced is reported as exactly that.
    """
    faults = [fault for fault in faults or [] if isinstance(fault, dict)]
    repairs = [f for f in _findings(findings, "repair") if f.get("ok")]
    required = bool(fault_requested)
    if not faults:
        if repairs:
            return _term(FAIL, f"{len(repairs)} repair(s) were claimed and no "
                               f"fault was induced", required=required)
        detail = (
            "a fault was requested and none was induced, so the repair "
            "question was never asked" if required else
            "no fault was requested: this run shows a healthy world, not a repair"
        )
        return _term(NO_FAULT, detail, required=required)
    unproven = [
        fault for fault in faults
        if fault.get("error") or fault.get("parked") is not True
        or _int(fault.get("error_slot")) != FAULT_MARKER
    ]
    if unproven:
        reasons = "; ".join(
            str(fault.get("error") or f"error slot read back as "
                                      f"{fault.get('error_slot')!r}, parked="
                                      f"{fault.get('parked')!r}")
            for fault in unproven
        )
        return _term(UNKNOWN, f"{len(unproven)} of {len(faults)} induction(s) "
                              f"left no evidence the fault occurred: {reasons}",
                     required=required, faults=len(faults), repairs=len(repairs))
    if len(repairs) != len(faults):
        return _term(FAIL, f"{len(faults)} fault(s) were induced and observed; "
                           f"the mind reported {len(repairs)} repair(s)",
                     required=required, faults=len(faults), repairs=len(repairs))
    final = {}
    for fault in faults:
        name = str(fault.get("component"))
        final[name] = (_slot(stats, name, 0), _slot(stats, name, 1))
    if any(None in pair for pair in final.values()):
        return _term(UNKNOWN, "the repaired component's final counters were "
                              "not read, so the repair was not confirmed",
                     required=required, faults=len(faults), repairs=len(repairs))
    broken = {name: pair for name, pair in final.items() if pair != (1, 0)}
    if broken:
        return _term(FAIL, f"repair was reported but the component was not "
                           f"healthy at close (ready, error): {broken}",
                     required=required, faults=len(faults), repairs=len(repairs))
    return _term(PASS, f"{len(faults)} fault(s) induced and read back as "
                       f"0x{FAULT_MARKER:X}; {len(repairs)} repair(s); the "
                       f"component was ready with no error at close",
                 required=required, faults=len(faults), repairs=len(repairs))


# -- the verdict ------------------------------------------------------------


def compute(evidence: dict[str, Any]) -> dict[str, Any]:
    """Score every term from recorded evidence.

    `evidence` keys: ``doom`` (bool), ``state`` (the final observation, or
    ``{}``), ``close_errors``, ``transcript_problems``, ``interaction`` and
    ``mind`` (``None`` when no mind ran).
    """
    state = evidence.get("state") if isinstance(evidence.get("state"), dict) else {}
    stats = state.get("stats")
    mind = evidence.get("mind")
    interaction = evidence.get("interaction")

    terms: dict[str, dict[str, Any]] = {
        "all components became ready": components_ready(stats),
        "no component reported an error": components_error_free(stats),
        "terminal accepted a connection": terminal_connected(stats),
        "application produced output": application_output(state, bool(evidence.get("doom"))),
    }
    if mind is None:
        terms["no operator intervention during interaction"] = (
            no_operator_intervention(interaction)
        )
    terms["cargo ran without page tables"] = page_tables_off(state)
    if mind is None:
        terms["no surfaced IRQ or trap"] = nothing_surfaced(state)
    else:
        # A mind is an operator, so the absence of one is not claimed here.
        findings = mind.get("findings")
        terms["the application drew through every mind action"] = (
            application_drew(mind.get("commands"))
        )
        terms["no gate command touched the application hart"] = (
            application_untouched(mind.get("application_hart_commands"))
        )
        if any(f.get("ok") for f in _findings(findings, "rendezvous")):
            terms["every surfaced trap was one the mind answered"] = (
                answered_traps(state, findings)
            )
        else:
            terms["no surfaced IRQ or trap"] = nothing_surfaced(state)
        terms["the successor validated the inherited record"] = record_validated(findings)
        terms["the successor continued the ethernet stream"] = (
            stream_continued(findings, mind.get("stream_probe"))
        )
        terms["the mind finished what it started"] = mind_finished(findings)
        terms["every induced fault was repaired"] = faults_repaired(
            mind.get("fault_requested"), mind.get("faults"), findings, stats
        )
    terms["clean shutdown"] = clean_shutdown(evidence.get("close_errors"))
    terms["transcript validates structurally"] = (
        transcript_valid(evidence.get("transcript_problems"))
    )

    required = {name: term for name, term in terms.items()
                if term.get("required", True)}
    return {
        "terms": terms,
        "checks": {name: term["outcome"] == PASS for name, term in required.items()},
        "unknown": sorted(name for name, term in required.items()
                          if term["outcome"] == UNKNOWN),
        "ok": all(term["outcome"] == PASS for term in required.values()),
    }
