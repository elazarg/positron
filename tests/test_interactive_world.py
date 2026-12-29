"""Contract and live-wire acceptance for the interactive starting world."""

from __future__ import annotations

import copy
import json
import os
import struct
import tempfile
import time
import types
import unittest
import unittest.mock
from pathlib import Path
from typing import Any

from harness.transcript.writer import Transcript
from harness.verbs.api import RigClosed
from harness.worlds import interactive
from harness.worlds import interactive_verdict as verdict
from harness.worlds.interactive import (
    APPLICATION,
    DRIVER,
    GATE,
    MANIFEST,
    MANIFEST_PATH,
    PROMPT,
    STREAM_BYTES,
    TERMINAL,
    InteractiveWorld,
)

NO_QEMU = bool(os.environ.get("POSITRON_NO_QEMU"))
HAVE_IMAGES = all(path.is_file() for path in (GATE, DRIVER, TERMINAL, APPLICATION))


class InteractiveWorldContractTests(unittest.TestCase):
    def test_manifest_assigns_one_role_to_each_hart(self) -> None:
        harts = [
            component["hart"]
            for component in MANIFEST["components"].values()
        ]
        self.assertEqual(sorted(harts), [0, 1, 2, 3])
        self.assertEqual(len(harts), len(set(harts)))
        self.assertEqual(MANIFEST["minimum_harts"], 4)

    def test_manifest_is_the_launcher_source_of_truth(self) -> None:
        on_disk = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(on_disk, MANIFEST)
        self.assertEqual(
            MANIFEST["contracts"]["terminal-stream->application"],
            "stream-ring-v1",
        )
        self.assertEqual(
            MANIFEST["contracts"]["application-config"],
            ["input_ring", "output_ring", "monotonic_counter", "counter_hz"],
        )

    def test_declared_mutable_regions_do_not_overlap(self) -> None:
        memory = {
            name: int(address, 0)
            for name, address in MANIFEST["memory"].items()
        }
        regions = [
            (memory["rx_queue"], 0x4000, "rx queue"),
            (memory["tx_queue"], 0x4000, "tx queue"),
            (memory["rx_buffers"], 0x4000, "rx buffers"),
            (memory["tx_buffers"], 0x4000, "tx buffers"),
            (memory["ethernet_rx_ring"], 64 + 8 * 2048, "Ethernet RX"),
            (memory["ethernet_tx_ring"], 64 + 8 * 2048, "Ethernet TX"),
            (memory["virtio_net_stack_top"] - 0x10000, 0x10000, "NIC stack"),
            (memory["terminal_stack_top"] - 0x10000, 0x10000, "terminal stack"),
            (
                memory["application_stack_top"] - 0x10000,
                0x10000,
                "application stack",
            ),
            (memory["application_input_ring"], STREAM_BYTES, "application input"),
            (memory["application_output_ring"], STREAM_BYTES, "application output"),
        ]
        ordered = sorted((start, start + length, name) for start, length, name in regions)
        for left, right in zip(ordered, ordered[1:], strict=False):
            self.assertLessEqual(
                left[1],
                right[0],
                f"{left[2]} overlaps {right[2]}",
            )


class DoomIwadReferenceTests(unittest.TestCase):
    """The IWAD reference the Doom cargo is compiled against.

    Upstream generates this by turning the whole WAD into a C array. POSITRON
    generates it from the file's size and name alone and points at the world's
    immutable region, so the image stays free of game data (DOOM.md, sixth
    acceptance point). Three parties have to agree on that address: the
    manifest, the launcher's `-device loader`, and this header. They did not
    always — the header was never generated at all, so the Doom build failed on
    a clean tree with `doom_iwad.h: No such file or directory`.
    """

    def test_the_generator_agrees_with_the_manifest(self) -> None:
        from tools import build_doom

        self.assertEqual(build_doom.iwad_address(), int(MANIFEST["memory"]["doom_iwad"], 0))

    def test_the_reference_carries_the_size_and_name_but_no_game_data(self) -> None:
        from tools import build_doom

        with tempfile.TemporaryDirectory(prefix="positron-iwad-test-") as tmp:
            iwad = Path(tmp) / "freedoom1.wad"
            payload = b"IWAD" + bytes(range(256)) * 8
            iwad.write_bytes(payload)
            doom_dir = Path(tmp) / "doom"
            doom_dir.mkdir()
            with unittest.mock.patch.object(build_doom, "DOOM", doom_dir):
                build_doom.write_iwad_reference(iwad, 0x82000000)
            header = (doom_dir / "doom_iwad.h").read_text(encoding="utf-8")
            source = (doom_dir / "doom_iwad.c").read_text(encoding="utf-8")

        self.assertIn(f"#define DOOM_SIZE {len(payload)}", header)
        self.assertIn('#define DOOM_FILENAME "freedoom1.wad"', header)
        self.assertIn("extern const uint8_t* doom;", header)
        self.assertIn("0x82000000", source)
        # The whole point: no WAD bytes reach the tree or the image.
        self.assertNotIn("0xFF,", source)
        self.assertLess(len(source), 1024, "the source is naming an address, not embedding a WAD")

    def test_the_launcher_loads_the_image_where_it_was_linked(self) -> None:
        """`baremetal.ld`'s ORIGIN and the manifest must be the same address.

        Read from the patch rather than a built tree: the engine is fetched, not
        committed, and relinking it is POSITRON's own change, so the patch is
        where the address actually lives. This check therefore runs on a clean
        clone with no toolchain, which is when it is most likely to matter.
        """
        patch = (
            Path(__file__).resolve().parents[1]
            / "workloads" / "doom" / "patches" / "0001-positron-port.patch"
        )
        text = patch.read_text(encoding="utf-8")
        declared = int(MANIFEST["memory"]["doom_image"], 0)
        self.assertIn(f"ORIGIN = 0x{declared:X}".lower(), text.lower(),
                      "the patch does not link Doom at the manifest's doom_image")


# -- the verdict, from recorded data alone ----------------------------------

HEALTHY_STATE = {
    "stats": {
        "virtio-net": [1, 0, 15, 10, 0, 0, 0, 15, 10, 0],
        "terminal-stream": [1, 0, 15, 10, 0, 46, 226, 1, 0],
        "application": [1, 0, 46, 226, 0, 0, 0],
    },
    "satp": {"1": 0, "2": 0, "3": 0},
    "surfaced_events": [],
}

RECORD = {"rx_producer": 7, "rx_consumer": 7, "tx_producer": 5, "tx_consumer": 5,
          "nic_rx": 7, "nic_tx": 5, "drops": 0}


def interaction(**changes: Any) -> dict[str, Any]:
    base = {"transcript_records": 0, "keepalive_reads": 5, "seconds": 13.0,
            "unreachable_window_seconds": 10.0}
    base.update(changes)
    return base


def shell_evidence(**changes: Any) -> dict[str, Any]:
    base = {"doom": False, "state": copy.deepcopy(HEALTHY_STATE), "close_errors": [],
            "transcript_problems": [], "interaction": interaction(), "mind": None}
    base.update(changes)
    return base


def handoff_finding(**changes: Any) -> dict[str, Any]:
    data = {"record": dict(RECORD), "successor_ready": True, "successor_error": 0,
            "rings_before": {"eth_rx": [7, 7], "eth_tx": [5, 5]},
            "rings_after": {"eth_rx": [7, 7], "eth_tx": [5, 5]}}
    data.update(changes)
    return {"step": "handoff", "ok": True, "detail": "", "data": data}


def acknowledged(**changes: Any) -> dict[str, Any]:
    data = {"evidence": "acknowledge-ecall", "pc": 0x802207DC,
            "mcause": verdict.ECALL_FROM_S, "a7": verdict.ACK_MAGIC,
            "a7_zeroed_at_start": True, "successor_error": 0}
    data.update(changes)
    return {"step": "record-validated", "ok": True, "detail": "", "data": data}


def crossed_probe(**changes: Any) -> dict[str, Any]:
    probe = {"sent_bytes": 1, "peer_frames": 1, "finished": True, "error": None,
             "before": {"eth_rx": [7, 7], "eth_tx": [5, 5]},
             "after": {"eth_rx": [8, 8], "eth_tx": [6, 6]}}
    probe.update(changes)
    return probe


def observed_fault(**changes: Any) -> dict[str, Any]:
    fault = {"component": "virtio-net", "hart": 1, "parked": True,
             "marker": verdict.FAULT_MARKER, "error_slot": verdict.FAULT_MARKER,
             "error": None}
    fault.update(changes)
    return fault


REPAIRED = {"step": "repair", "ok": True, "detail": ""}


def mind_evidence(**changes: Any) -> dict[str, Any]:
    """A whole mind run in which every term has its evidence."""
    state = copy.deepcopy(HEALTHY_STATE)
    state["surfaced_events"] = ["trap"]
    state["media"] = {"frame_published": 900}
    mind = {
        "commands": [{"command": "frames", "answer": f"published={n} consumed=0"}
                     for n in (10, 40, 90)],
        "findings": [acknowledged(), {"step": "rendezvous", "ok": True, "detail": ""},
                     handoff_finding(), {"step": "detect", "ok": True, "detail": ""},
                     dict(REPAIRED)],
        "fault_requested": True, "faults": [observed_fault()],
        "stream_probe": crossed_probe(), "application_hart_commands": 0,
    }
    mind.update(changes)
    return {"doom": True, "state": state, "close_errors": [], "transcript_problems": [],
            "interaction": interaction(transcript_records=369, keepalive_reads=0),
            "mind": mind}


INTERVENTION = "no operator intervention during interaction"
VALIDATED = "the successor validated the inherited record"
STREAM = "the successor continued the ethernet stream"
REPAIR = "every induced fault was repaired"


class Outcomes(unittest.TestCase):
    def assertOutcome(self, term: dict[str, Any], outcome: str) -> None:
        self.assertEqual(term["outcome"], outcome, term["detail"])


class InterventionTermTests(Outcomes):
    """"No gate command during interaction" counted transcript records only."""

    def test_control_zero_interventions_reports_the_keepalive_reads_beside_them(self) -> None:
        term = verdict.no_operator_intervention(interaction())
        self.assertOutcome(term, verdict.PASS)
        self.assertIn("0 interventions, 5 keepalive read(s)", term["detail"])
        self.assertEqual(term["evidence"]["operator_interventions"], 0)
        self.assertEqual(term["evidence"]["keepalive_reads"], 5)

    def test_counterexample_one_transcript_record_fails_it(self) -> None:
        term = verdict.no_operator_intervention(interaction(transcript_records=1))
        self.assertOutcome(term, verdict.FAIL)

    def test_missing_keepalive_counter_is_unknown_not_zero(self) -> None:
        term = verdict.no_operator_intervention(interaction(keepalive_reads=None))
        self.assertOutcome(term, verdict.UNKNOWN)
        self.assertEqual(term["evidence"]["keepalive_reads"], "unknown")

    def test_missing_window_is_unknown(self) -> None:
        """The old expression was `None == 0`: a fail, for want of evidence."""
        term = verdict.no_operator_intervention(interaction(transcript_records=None))
        self.assertOutcome(term, verdict.UNKNOWN)
        self.assertOutcome(verdict.no_operator_intervention(None), verdict.UNKNOWN)

    def test_a_count_of_true_is_not_a_count(self) -> None:
        term = verdict.no_operator_intervention(interaction(keepalive_reads=True))
        self.assertOutcome(term, verdict.UNKNOWN)

    def test_the_dependency_on_keepalives_is_stated_when_the_run_shows_it(self) -> None:
        required = verdict.keepalive_dependency(interaction(seconds=13.0))
        self.assertEqual(required["status"], "required")
        self.assertIn("would have parked every hart", required["statement"])
        short = verdict.keepalive_dependency(interaction(seconds=3.0, keepalive_reads=1))
        self.assertEqual(short["status"], "not exercised")
        self.assertIn("depends on keepalive reads", short["statement"])
        busy = verdict.keepalive_dependency(interaction(transcript_records=4))
        self.assertEqual(busy["status"], "not isolated")
        missing = verdict.keepalive_dependency(interaction(unreachable_window_seconds=None))
        self.assertEqual(missing["status"], verdict.UNKNOWN)


class RecordValidatedTermTests(Outcomes):
    """A zero error slot is also what a successor that never ran reports."""

    def test_control_an_observed_acknowledge_ecall_passes(self) -> None:
        self.assertOutcome(verdict.record_validated([acknowledged(), handoff_finding()]),
                           verdict.PASS)

    def test_control_inherited_counters_pass(self) -> None:
        finding = {"step": "record-validated", "ok": True, "detail": "", "data": {
            "evidence": "inherited-counters", "record": dict(RECORD),
            "stats": [1, 0, 7, 5, 0, 0, 0, 7, 5, 0], "successor_error": 0}}
        self.assertOutcome(verdict.record_validated([finding]), verdict.PASS)

    def test_counterexample_a_rejected_record_fails(self) -> None:
        rejected = handoff_finding(successor_ready=False, successor_error=7)
        term = verdict.record_validated([rejected])
        self.assertOutcome(term, verdict.FAIL)
        self.assertIn("error=7", term["detail"])

    def test_missing_evidence_a_successor_that_never_ran_is_unknown(self) -> None:
        """ready=0, error=0: exactly what the old term passed on."""
        never_ran = {"step": "record-validated", "ok": False, "detail": "", "data": {
            "evidence": "none", "mcause": 0x8000000000000003, "a7": 0,
            "successor_error": 0}}
        stalled = handoff_finding(successor_ready=False, successor_error=0)
        self.assertOutcome(verdict.record_validated([never_ran, stalled]), verdict.UNKNOWN)

    def test_missing_evidence_a_bare_ok_is_not_taken_on_trust(self) -> None:
        """The baseline's own findings: `ok` with nothing measured beside it."""
        bare = [{"step": "record-validated", "ok": True, "detail": "accepted 96 bytes"},
                {"step": "handoff", "ok": True, "detail": "handed off"}]
        self.assertOutcome(verdict.record_validated(bare), verdict.UNKNOWN)
        self.assertOutcome(verdict.record_validated([]), verdict.UNKNOWN)

    def test_counterexamples_that_look_like_an_acknowledge_and_are_not(self) -> None:
        for change in ({"a7": 0}, {"mcause": 2}, {"a7_zeroed_at_start": False},
                       {"mcause": True}):
            with self.subTest(change=change):
                term = verdict.record_validated([acknowledged(**change)])
                self.assertOutcome(term, verdict.UNKNOWN)

    def test_zero_counters_are_not_inherited_counters(self) -> None:
        empty = dict(RECORD, nic_rx=0, nic_tx=0)
        finding = {"step": "record-validated", "ok": True, "detail": "", "data": {
            "evidence": "inherited-counters", "record": empty,
            "stats": [1, 0, 0, 0, 0, 0, 0, 0, 0, 0], "successor_error": 0}}
        self.assertOutcome(verdict.record_validated([finding]), verdict.UNKNOWN)
        behind = {"step": "record-validated", "ok": True, "detail": "", "data": {
            "evidence": "inherited-counters", "record": dict(RECORD),
            "stats": [1, 0, 6, 5, 0, 0, 0, 7, 5, 0], "successor_error": 0}}
        self.assertOutcome(verdict.record_validated([behind]), verdict.UNKNOWN)

    def test_the_magic_numbers_agree_with_the_mind(self) -> None:
        from harness.worlds.mind import ScriptedMind

        self.assertEqual(verdict.ACK_MAGIC, ScriptedMind.ACK_MAGIC)
        self.assertEqual(verdict.ECALL_FROM_S, ScriptedMind.ECALL_FROM_S)


class StreamContinuedTermTests(Outcomes):
    """Ring sequences are compared and traffic has to cross. Frames do not count."""

    def test_control_sequences_kept_and_traffic_crossed_passes(self) -> None:
        term = verdict.stream_continued([handoff_finding()], crossed_probe())
        self.assertOutcome(term, verdict.PASS)
        self.assertEqual(term["evidence"]["received"], 1)
        self.assertEqual(term["evidence"]["transmitted"], 1)

    def test_counterexample_rewound_sequences_fail(self) -> None:
        rewound = handoff_finding(rings_after={"eth_rx": [0, 0], "eth_tx": [0, 0]})
        term = verdict.stream_continued([rewound], crossed_probe(
            before={"eth_rx": [0, 0], "eth_tx": [0, 0]},
            after={"eth_rx": [1, 1], "eth_tx": [1, 1]}))
        self.assertOutcome(term, verdict.FAIL)
        self.assertIn("backwards", term["detail"])

    def test_counterexample_traffic_that_did_not_cross_fails(self) -> None:
        stuck = crossed_probe(after={"eth_rx": [7, 7], "eth_tx": [5, 5]}, peer_frames=0)
        term = verdict.stream_continued([handoff_finding()], stuck)
        self.assertOutcome(term, verdict.FAIL)
        self.assertIn("did not cross", term["detail"])

    def test_counterexample_each_direction_is_required(self) -> None:
        for change in ({"after": {"eth_rx": [8, 8], "eth_tx": [5, 5]}},
                       {"after": {"eth_rx": [7, 7], "eth_tx": [6, 6]}},
                       {"peer_frames": 0}):
            with self.subTest(change=change):
                term = verdict.stream_continued([handoff_finding()], crossed_probe(**change))
                self.assertOutcome(term, verdict.FAIL)

    def test_counterexample_a_handoff_that_did_not_come_up_fails(self) -> None:
        down = handoff_finding(successor_ready=False, successor_error=7)
        self.assertOutcome(verdict.stream_continued([down], crossed_probe()), verdict.FAIL)

    def test_missing_evidence_no_probe_is_unknown(self) -> None:
        """The baseline run: sequences unmoved, no traffic, and a pass."""
        term = verdict.stream_continued([handoff_finding()], None)
        self.assertOutcome(term, verdict.UNKNOWN)
        self.assertIn("no traffic was sent", term["detail"])

    def test_missing_evidence_a_rising_frame_counter_is_not_evidence(self) -> None:
        bare = {"step": "handoff", "ok": True, "detail": "frames 141 -> 143 -> 819"}
        self.assertOutcome(verdict.stream_continued([bare], crossed_probe()), verdict.UNKNOWN)
        self.assertOutcome(verdict.stream_continued([], crossed_probe()), verdict.UNKNOWN)

    def test_missing_evidence_incomplete_samples_are_unknown(self) -> None:
        cases = [
            ([handoff_finding(record=None)], crossed_probe()),
            ([handoff_finding(rings_after={})], crossed_probe()),
            ([handoff_finding()], crossed_probe(after=None)),
            ([handoff_finding()], crossed_probe(finished=False)),
            ([handoff_finding()], crossed_probe(error="RigClosed: gone")),
            ([handoff_finding()], crossed_probe(peer_frames=None)),
        ]
        for findings, probe in cases:
            with self.subTest(probe=probe, findings=findings):
                self.assertOutcome(verdict.stream_continued(findings, probe), verdict.UNKNOWN)


class RepairTermTests(Outcomes):
    """Zero repairs for zero faults is not a repair."""

    STATS = HEALTHY_STATE["stats"]

    def test_control_an_observed_fault_that_was_repaired_passes(self) -> None:
        term = verdict.faults_repaired(True, [observed_fault()], [dict(REPAIRED)], self.STATS)
        self.assertOutcome(term, verdict.PASS)

    def test_counterexample_an_observed_fault_left_unrepaired_fails(self) -> None:
        term = verdict.faults_repaired(True, [observed_fault()], [], self.STATS)
        self.assertOutcome(term, verdict.FAIL)
        failed = [{"step": "repair", "ok": False, "detail": ""}]
        self.assertOutcome(
            verdict.faults_repaired(True, [observed_fault()], failed, self.STATS), verdict.FAIL)

    def test_counterexample_a_repair_that_did_not_hold_fails(self) -> None:
        stats = copy.deepcopy(self.STATS)
        stats["virtio-net"][1] = verdict.FAULT_MARKER
        term = verdict.faults_repaired(True, [observed_fault()], [dict(REPAIRED)], stats)
        self.assertOutcome(term, verdict.FAIL)

    def test_counterexample_a_repair_claimed_for_no_fault_fails(self) -> None:
        term = verdict.faults_repaired(True, [], [dict(REPAIRED)], self.STATS)
        self.assertOutcome(term, verdict.FAIL)

    def test_missing_evidence_an_induction_that_raised_is_unknown(self) -> None:
        """`induce_reflex_fault` used to swallow this and leave 0 == 0."""
        raised = observed_fault(parked=False, error_slot=None,
                                error="park: RigClosed: the port dropped")
        for repairs in ([], [dict(REPAIRED)]):
            with self.subTest(repairs=len(repairs)):
                term = verdict.faults_repaired(True, [raised], repairs, self.STATS)
                self.assertOutcome(term, verdict.UNKNOWN)
                self.assertIn("RigClosed", term["detail"])

    def test_missing_evidence_a_fault_never_read_back_is_unknown(self) -> None:
        for fault in (observed_fault(error_slot=None), observed_fault(error_slot=0),
                      {"component": "virtio-net", "hart": 1}):
            with self.subTest(fault=fault):
                term = verdict.faults_repaired(True, [fault], [dict(REPAIRED)], self.STATS)
                self.assertOutcome(term, verdict.UNKNOWN)

    def test_missing_evidence_no_final_counters_is_unknown(self) -> None:
        term = verdict.faults_repaired(True, [observed_fault()], [dict(REPAIRED)], {})
        self.assertOutcome(term, verdict.UNKNOWN)

    def test_a_healthy_run_is_no_fault_induced_and_never_a_pass(self) -> None:
        requested = verdict.faults_repaired(True, [], [], self.STATS)
        self.assertOutcome(requested, verdict.NO_FAULT)
        self.assertNotIn("required", requested, "a requested fault that never came is required")
        unasked = verdict.faults_repaired(False, [], [], self.STATS)
        self.assertOutcome(unasked, verdict.NO_FAULT)
        self.assertIs(unasked["required"], False)


class VerdictTests(Outcomes):
    def test_control_a_shell_run_with_all_its_evidence_is_ok(self) -> None:
        scored = verdict.compute(shell_evidence())
        self.assertTrue(scored["ok"], scored["terms"])
        self.assertEqual(scored["unknown"], [])
        self.assertTrue(all(scored["checks"].values()))
        self.assertIn(INTERVENTION, scored["checks"])
        self.assertNotIn("no gate command during interaction", scored["checks"])

    def test_control_a_mind_run_with_all_its_evidence_is_ok(self) -> None:
        scored = verdict.compute(mind_evidence())
        self.assertTrue(scored["ok"], {n: t for n, t in scored["terms"].items()
                                       if t["outcome"] != verdict.PASS})
        self.assertNotIn(INTERVENTION, scored["terms"], "a mind is an operator")
        for name in (VALIDATED, STREAM, REPAIR):
            self.assertOutcome(scored["terms"][name], verdict.PASS)

    def test_an_unknown_term_is_not_ok_and_not_a_passed_check(self) -> None:
        scored = verdict.compute(mind_evidence(stream_probe=None))
        self.assertFalse(scored["ok"])
        self.assertEqual(scored["unknown"], [STREAM])
        self.assertIs(scored["checks"][STREAM], False)

    def test_a_requested_fault_that_was_never_induced_is_not_ok(self) -> None:
        findings = [acknowledged(), {"step": "rendezvous", "ok": True, "detail": ""},
                    handoff_finding()]
        scored = verdict.compute(mind_evidence(faults=[], findings=findings))
        self.assertOutcome(scored["terms"][REPAIR], verdict.NO_FAULT)
        self.assertFalse(scored["ok"])
        self.assertIs(scored["checks"][REPAIR], False)

    def test_an_unrequested_fault_leaves_the_repair_term_out_of_the_score(self) -> None:
        findings = [acknowledged(), {"step": "rendezvous", "ok": True, "detail": ""},
                    handoff_finding()]
        scored = verdict.compute(mind_evidence(
            faults=[], findings=findings, fault_requested=False))
        self.assertOutcome(scored["terms"][REPAIR], verdict.NO_FAULT)
        self.assertNotIn(REPAIR, scored["checks"])
        self.assertTrue(scored["ok"], scored["terms"])

    def test_a_failed_observation_is_unknown_where_it_used_to_pass(self) -> None:
        """`all()` over no components was true: ready and error-free by default."""
        scored = verdict.compute(shell_evidence(
            state={}, close_errors=["observation: RigClosed: gone"]))
        for name in ("all components became ready", "no component reported an error",
                     "terminal accepted a connection", "application produced output",
                     "cargo ran without page tables", "no surfaced IRQ or trap"):
            self.assertOutcome(scored["terms"][name], verdict.UNKNOWN)
        self.assertOutcome(scored["terms"]["clean shutdown"], verdict.FAIL)
        self.assertFalse(scored["ok"])

    def test_counterexamples_for_the_carried_over_terms(self) -> None:
        cases = {
            "all components became ready": ("stats", "virtio-net", 0, 0),
            "no component reported an error": ("stats", "application", 1, 3),
            "terminal accepted a connection": ("stats", "terminal-stream", 7, 0),
            "application produced output": ("stats", "application", 3, 0),
        }
        for name, (_key, component, index, value) in cases.items():
            with self.subTest(term=name):
                evidence = shell_evidence()
                evidence["state"]["stats"][component][index] = value
                scored = verdict.compute(evidence)
                self.assertOutcome(scored["terms"][name], verdict.FAIL)
        evidence = shell_evidence()
        evidence["state"]["satp"]["2"] = 0x8000000000081234
        self.assertOutcome(verdict.compute(evidence)["terms"]["cargo ran without page tables"],
                           verdict.FAIL)
        evidence = shell_evidence()
        evidence["state"]["surfaced_events"] = ["trap"]
        self.assertOutcome(verdict.compute(evidence)["terms"]["no surfaced IRQ or trap"],
                           verdict.FAIL)
        self.assertOutcome(verdict.compute(shell_evidence(transcript_problems=["bad"]))
                           ["terms"]["transcript validates structurally"], verdict.FAIL)

    def test_mind_terms_without_their_samples_are_unknown(self) -> None:
        scored = verdict.compute(mind_evidence(
            commands=[], findings=[], application_hart_commands=None))
        for name in ("the application drew through every mind action",
                     "no gate command touched the application hart",
                     "the mind finished what it started", VALIDATED, STREAM):
            self.assertOutcome(scored["terms"][name], verdict.UNKNOWN)

    def test_a_frame_sequence_that_stalls_or_reverses_fails(self) -> None:
        for sequence in ((10, 10, 10), (10, 40, 30)):
            commands = [{"command": "frames", "answer": f"published={n} consumed=0"}
                        for n in sequence]
            scored = verdict.compute(mind_evidence(commands=commands))
            self.assertOutcome(
                scored["terms"]["the application drew through every mind action"], verdict.FAIL)


# -- the launcher's evidence gathering, without a machine -------------------


class EvidenceRig:
    """The rig the launcher sees: memory, a park, and failures on request."""

    name = "fake"

    def __init__(self) -> None:
        self.memory: dict[int, bytes] = {}
        self.parked: list[int] = []
        self.fail: dict[str, Exception] = {}
        self.ignore_pokes = False
        self.on_peek = None

    def peek(self, address, length):
        if "peek" in self.fail:
            raise self.fail["peek"]
        if self.on_peek is not None:
            self.on_peek(address)
        return self.memory.get(address, bytes(length))[:length].ljust(length, b"\0")

    def poke(self, address, data):
        if "poke" in self.fail:
            raise self.fail["poke"]
        if not self.ignore_pokes:
            self.memory[address] = bytes(data)

    def park(self, hart):
        if "park" in self.fail:
            raise self.fail["park"]
        self.parked.append(hart)

    def sysreg(self, *_args, **_kwargs):
        return 0

    def poll_events(self, _timeout):
        return []

    def close(self):
        pass


class Peer:
    def __init__(self) -> None:
        self.sent: list[bytes] = []
        self.fail: Exception | None = None

    def send(self, data):
        if self.fail is not None:
            raise self.fail
        self.sent.append(data)


class LauncherFixture(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="positron-interactive-unit-")
        self.addCleanup(tmp.cleanup)
        self.rig = EvidenceRig()
        self.raw = types.SimpleNamespace()
        self.transcript = Transcript(str(Path(tmp.name) / "transcript.jsonl"), meta={})
        self.addCleanup(self.transcript.close)
        self.world = InteractiveWorld(
            workdir=Path(tmp.name), raw=self.raw, rig=self.rig,
            transcript=self.transcript,
            peer_socket=types.SimpleNamespace(close=lambda: None),
            hello=types.SimpleNamespace(tick_us=100_000), summary={}, base=0, irq=0,
            driver_symbols={"STATS": 0x1000}, terminal_symbols={"STATS": 0x2000},
            application_symbols={"STATS": 0x3000},
            component_plan={"virtio-net": {"hart": 1, "stats_addr": 0x1000}},
        )
        patcher = unittest.mock.patch.object(
            interactive, "_source_identity", return_value={"git_commit": "test"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def rings(self, rx: tuple[int, int], tx: tuple[int, int]) -> None:
        self.rig.memory[interactive.ETHERNET_RX + 24] = struct.pack("<2Q", *rx)
        self.rig.memory[interactive.ETHERNET_TX + 24] = struct.pack("<2Q", *tx)


class ShutdownTests(LauncherFixture):
    def test_scoring_after_an_explicit_stop_preserves_the_first_shutdown(self) -> None:
        with unittest.mock.patch.object(self.rig, "close", side_effect=RigClosed("lost")) as stop:
            self.world.stop_machine()
            self.assertIsNone(self.world.verdict)
            self.world.induce_reflex_fault("virtio-net")
            self.world.stop_machine()
            self.world.close()
            self.world.close()
        stop.assert_called_once_with()
        self.assertEqual(self.rig.parked, [3, 2, 1])
        self.assertFalse(self.world.faults)
        self.assertIn("rig close: RigClosed: lost", self.world.verdict["close_errors"])


class KeepaliveCountingTests(LauncherFixture):
    def window(self, during) -> None:
        started = self.world.begin_external_window()
        during()
        self.world.end_external_window(started)

    def test_the_rigs_counter_is_reported_as_a_difference_over_the_window(self) -> None:
        self.raw.keepalive_count = 30
        self.window(lambda: setattr(self.raw, "keepalive_count", 37))
        self.assertEqual(self.world.external_keepalives, 7)
        self.assertEqual(self.world.external_commands, 0)

    def test_a_counter_under_the_other_name_or_as_a_method_is_read(self) -> None:
        self.raw.keepalives_sent = 2
        self.window(lambda: setattr(self.raw, "keepalives_sent", 6))
        self.assertEqual(self.world.external_keepalives, 4)
        self.raw = self.world.raw = types.SimpleNamespace(keepalive_count=lambda: 9)
        self.assertEqual(self.world.keepalive_reads(), 9)

    def test_a_rig_with_no_counter_is_unknown_never_zero(self) -> None:
        self.window(lambda: None)
        self.assertIsNone(self.world.external_keepalives)
        self.raw.keepalive_count = "many"
        self.assertIsNone(self.world.keepalive_reads())
        self.raw.keepalive_count = True
        self.assertIsNone(self.world.keepalive_reads())

    def test_transcribed_traffic_is_counted_as_intervention(self) -> None:
        self.window(lambda: self.transcript.note("an operator did something"))
        self.assertEqual(self.world.external_commands, 1)

    def test_the_window_comes_from_the_gates_own_tick(self) -> None:
        self.assertEqual(self.world.unreachable_window_seconds(), 10.0)
        self.world.hello = None
        self.assertIsNone(self.world.unreachable_window_seconds())

    def test_the_verdict_carries_both_numbers_and_the_dependency(self) -> None:
        """End to end through close(): the reproduction of the finding."""
        for address, values in ((0x1000, [1, 0] + [0] * 8), (0x2000, [1, 0] + [0] * 5 + [1, 0]),
                                (0x3000, [1, 0, 0, 5, 0, 0, 0])):
            self.rig.memory[address] = struct.pack(f"<{len(values)}Q", *values)
        self.raw.keepalive_count = 0
        started = self.world.begin_external_window()
        self.raw.keepalive_count = 5
        # as if the session had been silent for thirteen seconds
        self.world._external_started = (0, time.monotonic() - 13.0)
        self.world.end_external_window(started)
        self.world.close()
        result = self.world.verdict
        self.assertTrue(result["ok"], result["terms"])
        self.assertEqual(result["operator_commands_during_interaction"], 0)
        self.assertEqual(result["keepalive_reads_during_interaction"], 5)
        self.assertEqual(result["interaction"]["keepalive_dependency"]["status"], "required")
        self.assertIn("0 interventions, 5 keepalive read(s)", result["terms"][INTERVENTION]["detail"])
        on_disk = json.loads((self.world.workdir / "verdict.json").read_text())
        self.assertEqual(on_disk["terms"][INTERVENTION]["outcome"], verdict.PASS)

    def test_a_window_that_was_never_closed_is_unknown_in_the_verdict(self) -> None:
        self.world.begin_external_window()
        self.world.close()
        self.assertEqual(self.world.verdict["terms"][INTERVENTION]["outcome"], verdict.UNKNOWN)
        self.assertEqual(self.world.verdict["keepalive_reads_during_interaction"], "unknown")
        self.assertFalse(self.world.verdict["ok"])


class FaultInductionEvidenceTests(LauncherFixture):
    def test_control_a_fault_that_took_is_recorded_with_its_read_back(self) -> None:
        self.world.induce_reflex_fault("virtio-net")
        self.assertEqual(self.rig.parked, [1])
        self.assertEqual(self.world.faults, [{
            "component": "virtio-net", "hart": 1, "parked": True,
            "marker": verdict.FAULT_MARKER, "error_slot": verdict.FAULT_MARKER,
            "error": None}])
        term = verdict.faults_repaired(True, self.world.faults, [dict(REPAIRED)],
                                       HEALTHY_STATE["stats"])
        self.assertEqual(term["outcome"], verdict.PASS)

    def test_an_induction_that_raises_is_recorded_not_swallowed(self) -> None:
        for stage in ("park", "poke", "peek"):
            with self.subTest(stage=stage):
                self.setUp()
                self.rig.fail[stage] = RigClosed("the port dropped")
                self.world.induce_reflex_fault("virtio-net")
                self.assertEqual(len(self.world.faults), 1)
                fault = self.world.faults[0]
                self.assertIn("RigClosed: the port dropped", fault["error"])
                self.assertEqual(fault["parked"], stage != "park")
                self.assertIsNone(fault["error_slot"])
                term = verdict.faults_repaired(True, self.world.faults, [],
                                               HEALTHY_STATE["stats"])
                self.assertEqual(term["outcome"], verdict.UNKNOWN,
                                 "0 faults == 0 repairs used to pass here")

    def test_a_marker_that_did_not_stick_is_not_evidence_of_a_fault(self) -> None:
        self.rig.ignore_pokes = True
        self.world.induce_reflex_fault("virtio-net")
        self.assertEqual(self.world.faults[0]["error_slot"], 0)
        term = verdict.faults_repaired(True, self.world.faults, [dict(REPAIRED)],
                                       HEALTHY_STATE["stats"])
        self.assertEqual(term["outcome"], verdict.UNKNOWN)

    def test_an_unknown_component_induces_nothing_and_says_so(self) -> None:
        self.world.induce_reflex_fault("nonesuch")
        self.assertEqual(self.world.faults, [])
        term = verdict.faults_repaired(True, self.world.faults, [], HEALTHY_STATE["stats"])
        self.assertEqual(term["outcome"], verdict.NO_FAULT)


class StreamProbeTests(LauncherFixture):
    def setUp(self) -> None:
        super().setUp()
        self.peer = Peer()
        self.world.STREAM_PROBE_GAP = 0.0
        self.rings((7, 7), (5, 5))

    def test_control_a_byte_that_crosses_finishes_the_probe(self) -> None:
        self.world.begin_stream_probe(self.peer)
        self.assertEqual(self.peer.sent, [b"\0"])
        self.assertTrue(self.world.stream_probe_pending())
        self.world.poll_stream_probe()
        self.assertTrue(self.world.stream_probe_pending(), "nothing has moved yet")
        self.rings((8, 8), (6, 6))
        self.world.note_peer_frame()
        self.world.poll_stream_probe()
        probe = self.world.stream_probe
        self.assertTrue(probe["finished"])
        self.assertEqual(probe["before"], {"eth_rx": [7, 7], "eth_tx": [5, 5]})
        self.assertEqual(probe["after"], {"eth_rx": [8, 8], "eth_tx": [6, 6]})
        term = verdict.stream_continued([handoff_finding()], probe)
        self.assertEqual(term["outcome"], verdict.PASS, term["detail"])

    def test_counterexample_a_byte_that_never_crosses_times_out_and_fails(self) -> None:
        self.world.STREAM_PROBE_SECONDS = 0.0
        self.world.begin_stream_probe(self.peer)
        self.world.poll_stream_probe()
        probe = self.world.stream_probe
        self.assertTrue(probe["finished"])
        self.assertEqual(probe["after"], probe["before"])
        term = verdict.stream_continued([handoff_finding()], probe)
        self.assertEqual(term["outcome"], verdict.FAIL, term["detail"])

    def test_rings_that_move_without_the_peer_hearing_are_not_a_crossing(self) -> None:
        self.world.begin_stream_probe(self.peer)
        self.rings((8, 8), (6, 6))
        self.world.poll_stream_probe()
        self.assertTrue(self.world.stream_probe_pending())

    def test_missing_evidence_a_probe_that_could_not_be_sent_is_unknown(self) -> None:
        self.peer.fail = ValueError("TCP peer is not connected")
        self.world.begin_stream_probe(self.peer)
        probe = self.world.stream_probe
        self.assertTrue(probe["finished"])
        self.assertIn("not connected", probe["error"])
        term = verdict.stream_continued([handoff_finding()], probe)
        self.assertEqual(term["outcome"], verdict.UNKNOWN)

    def test_missing_evidence_a_sample_that_could_not_be_read_is_unknown(self) -> None:
        self.world.begin_stream_probe(self.peer)
        self.rig.fail["peek"] = RigClosed("the port dropped")
        self.world.poll_stream_probe()
        term = verdict.stream_continued([handoff_finding()], self.world.stream_probe)
        self.assertEqual(term["outcome"], verdict.UNKNOWN)

    def test_a_frame_heard_with_no_probe_waiting_is_not_credited(self) -> None:
        self.world.note_peer_frame()
        self.assertIsNone(self.world.stream_probe)


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
@unittest.skipUnless(HAVE_IMAGES, "build interactive images first")
class InteractiveWorldLiveTests(unittest.TestCase):
    def test_person_usable_shell_runs_without_gate_calls(self) -> None:
        with tempfile.TemporaryDirectory(prefix="positron-interactive-test-") as tmp:
            world = InteractiveWorld.launch(Path(tmp))
            started = world.begin_external_window()
            try:
                client = world.tcp_client()
                with world.raw.keepalive_while_idle():
                    client.connect()
                    greeting = client.recv_until(PROMPT)
                    client.send(b"id\r\n")
                    identity = client.recv_until(PROMPT)
                    client.send(b"echo autonomous\r\n")
                    echoed = client.recv_until(PROMPT)
                    client.send(b"x" * 300 + b"\r\n")
                    overflow = client.recv_until(PROMPT)
                    client.send(b"uptime\r\n")
                    recovered = client.recv_until(PROMPT)
                world.end_external_window(started)
            finally:
                world.close()

            self.assertIn(b"POSITRON interactive", greeting)
            self.assertIn(b"terminal transport is a reflex", identity)
            self.assertIn(b"autonomous\r\n", echoed)
            self.assertIn(b"line too long\r\n", overflow)
            self.assertIn(b" seconds\r\n", recovered)
            self.assertEqual(world.external_commands, 0)
            self.assertIsNotNone(world.verdict)
            self.assertTrue(world.verdict["ok"], world.verdict)
            # Zero interventions is one number; the keepalive reads that ran
            # underneath are another, and the verdict carries both.
            reads = world.verdict["keepalive_reads_during_interaction"]
            self.assertIsInstance(reads, int)
            self.assertEqual(reads, world.external_keepalives)
            term = world.verdict["terms"][INTERVENTION]
            self.assertEqual(term["outcome"], verdict.PASS)
            self.assertIn(f"0 interventions, {reads} keepalive read(s)", term["detail"])
            self.assertEqual(world.verdict["unknown"], [])
            self.assertTrue((Path(tmp) / "world.json").is_file())
            self.assertTrue((Path(tmp) / "transcript.jsonl").is_file())
            self.assertTrue((Path(tmp) / "verdict.json").is_file())

    #: Longer than the gate's unreachable-operator window (100 ticks of 100 ms).
    SILENCE = 12.5

    def _silent_session(self, keepalive: bool) -> tuple[InteractiveWorld, bytes | None]:
        """Connect, say nothing on the port for SILENCE seconds, then ask."""
        with tempfile.TemporaryDirectory(prefix="positron-interactive-test-") as tmp:
            world = InteractiveWorld.launch(Path(tmp))
            started = world.begin_external_window()
            answer: bytes | None = None
            try:
                client = world.tcp_client()

                def session() -> bytes | None:
                    client.connect()
                    client.recv_until(PROMPT)
                    time.sleep(self.SILENCE)
                    client.send(b"id\r\n")
                    try:
                        return client.recv_until(PROMPT)
                    except TimeoutError:
                        return None

                if keepalive:
                    with world.raw.keepalive_while_idle():
                        answer = session()
                else:
                    answer = session()
                world.end_external_window(started)
            finally:
                world.close()
            return world, answer

    def test_control_a_long_silent_session_answers_because_of_keepalive_reads(self) -> None:
        world, answer = self._silent_session(keepalive=True)
        self.assertIsNotNone(answer, "the shell stopped answering under keepalive")
        self.assertIn(b"terminal transport is a reflex", answer)
        self.assertEqual(world.external_commands, 0)
        self.assertGreater(world.external_keepalives, 0)
        dependency = world.verdict["interaction"]["keepalive_dependency"]
        self.assertEqual(dependency["status"], "required", dependency)
        self.assertTrue(world.verdict["ok"], world.verdict["terms"])

    def test_counterexample_the_same_session_without_keepalive_reads_goes_dead(self) -> None:
        """Why the verdict says the data path depends on them.

        Zero transcript records and zero keepalive reads: the gate takes the
        operator for gone and parks the cargo, and the shell that answered a
        moment ago stops. "No gate command" was never the whole condition.
        """
        world, answer = self._silent_session(keepalive=False)
        self.assertEqual(world.external_keepalives, 0)
        self.assertIsNone(answer, "the data path survived a silent port; the "
                                  "verdict's dependency statement is then wrong")


if __name__ == "__main__":
    unittest.main()
