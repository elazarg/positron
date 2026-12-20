"""Check the published guest reads and exercise ownership on newly built guests."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bench import control_handoff, control_loop, federate
from harness.elf import ElfImage
from harness.transcript.record import BlobStore, decode_bytes, read_jsonl
from harness.transcript.replay import validate

RESULTS = control_loop.ROOT / "bench/results"


class PublishedControlTests(unittest.TestCase):
    def test_wait_distinguishes_observation_gaps_from_frequent_reads(self):
        with (
            patch.object(control_loop.time, "monotonic", side_effect=[0, 0, .005, .01, .01, 3.01]),
            patch.object(control_loop.time, "sleep"),
            patch.object(control_loop, "read", return_value=(9,)),
            self.assertRaisesRegex(RuntimeError, "last value 9, 2 reads .* gap 3.000s"),
        ):
            control_loop.wait_word(Mock(), 0x8000, 10)

    def test_timing_and_effects_match_guest_memory(self):
        root = RESULTS / "control-v0"
        verdict = json.loads((root / "verdict.json").read_text())
        self.assertCountEqual(
            [(run["watchdog_us"], run["injected_delay_at_sample"]) for run in verdict["timing"]],
            [(100_000, None), (20_000, None), (20_000, 32)])
        for run in verdict["timing"]:
            fault = run["injected_delay_at_sample"]
            name = "rtc-overrun" if fault is not None else f"rtc-{run['watchdog_us']}"
            with self.subTest(run=name):
                path = root / name / "transcript.jsonl"
                self.assertEqual(validate(str(path)), [])
                records = list(read_jsonl(str(path)))
                commands = [r for r in records if r.dir == "cmd"]
                launched = next(i for i, r in enumerate(commands) if r.name == "run")
                self.assertEqual(commands[launched + 1].name, "park")
                store = BlobStore(str(path) + ".blobs")
                reads = {r.args["addr"]: decode_bytes(r.result, store)
                         for r in commands if r.name == "peek"}
                samples = list(struct.iter_unpack("<4Q", reads[control_loop.CLOCK + 56]))
                self.assertEqual(samples, list(map(tuple, run["samples"])))
                effects = list(struct.iter_unpack("<3Q", reads[control_loop.JOURNAL + 32]))
                self.assertEqual(effects, list(map(tuple, run["accepted_entries"])))
                self.assertEqual(len(samples), 64)
                self.assertEqual(len(effects), 64 - int(fault is not None))
                missed = [i for i, (due, _, end, _) in enumerate(samples)
                          if end - due >= run["period_ns"]]
                self.assertEqual(missed, [] if fault is None else [fault])
                self.assertEqual(run["max_completion_lateness_ns"], max(s[2] - s[0] for s in samples))

    def test_handoff_receipt_links_both_transcripts(self):
        root = RESULTS / "federate-v0"
        result = json.loads((root / "verdict.json").read_text())
        frame = bytes.fromhex(result["lost_frame_hex"])
        self.assertEqual(struct.unpack("<6Q", frame[14:]), (result["mission"], 1, 2, 7, 8, 2))
        digest = hashlib.sha256(frame).hexdigest()
        for node, seq in (("source", result["source_drop_seq"]),
                          ("source", result["source_send_seq"]),
                          ("destination", result["destination_receive_seq"])):
            path = root / node / "transcript.jsonl"
            self.assertEqual(validate(str(path)), [])
            event = next(r for r in read_jsonl(str(path)) if r.seq == seq)
            self.assertEqual(event.args["sha256"], digest)
        self.assertEqual(event.args["source_seq"], result["source_send_seq"])
        self.assertEqual(result["source_entries"] + result["destination_entry"],
                         [1, 7, 11, 2, 7, 22, 3, 8, 33])

    def test_board_gate_and_payload_identify_the_same_elf(self):
        gate = control_loop.ROOT / "gate"
        sidecar = json.loads((gate / "gate-beaglev-fire.json").read_text())
        payload = json.loads((gate / "gate-beaglev-fire.hss.json").read_text())
        self.assertEqual(sidecar["elf_sha256"], payload["gate_elf"]["sha256"])


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(control_loop.CARGO.exists() and control_loop.GATE.exists(), "build guest images first")
class LiveAuthorityTests(unittest.TestCase):
    def test_fenced_journal_survives_rollback_and_handoff(self):
        cargo = ElfImage.from_file(str(control_loop.CARGO))
        with tempfile.TemporaryDirectory() as tmp:
            result = control_loop.ownership(Path(tmp) / "machine", cargo)
            self.assertTrue(result["ok"], result["checks"])

    @unittest.skipUnless(control_handoff.PLANNER.exists(), "build pulse planner first")
    def test_irq_route_restarts_after_both_transitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = control_handoff.run(Path(tmp) / "bursts")
            self.assertTrue(result["ok"], result["checks"])

    def test_two_gates_transfer_after_frame_loss(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = federate.run(Path(tmp) / "nodes")
            self.assertTrue(result["ok"], result["checks"])

    def test_waiting_endpoint_stays_live_across_a_full_silence_window(self):
        cargo = ElfImage.from_file(str(control_loop.CARGO))
        _, code = cargo.flat()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "destination"
            with federate.node(path, 2, 42, code, cargo.symbols["_federate_start"]) as dst:
                self.assertEqual(dst.effect(7, 1, 101), 5)
                # Shorten the guest's silence window for this control only.
                # Send no foreground frames while the peer would be busy.
                self.assertEqual(dst.rig.tick(20_000), 20_000)
                raw = dst.rig.inner
                before = raw.keepalive_count
                time.sleep(raw.lease_window + 0.25)
                self.assertGreater(raw.keepalive_count, before)
                self.assertEqual(dst.effect(8, 3, 103), 5)
            records = read_jsonl(str(path / "transcript.jsonl"))
            [lease] = [row for row in records if row.args.get("text") == "federation gate lease"]
            self.assertGreater(lease.args["answered"], before)
