"""The record service in QEMU: one live trial per kind of failure.

These start the emulator, so they are skipped when `POSITRON_NO_QEMU` is set.
The whole matrix is `./positron bench records`; this module runs one trial of
each kind, and the defective build where it must be caught.

Timing. A trial boots the machine two to four times and takes a few seconds
on an idle host. The budgets inside it are explicit and generous: 30 s for a
boot to report ready, 20 s for a held request to arrive, 10 s for a reply,
and 5 s for the guest's own device timeout (1 s in the stalled cases, against
a 2.5 s delay). A host too slow for them makes a fixture step fail, and a
trial whose fixture failed is scored unknown, which fails the assertion
here: slowness cannot produce a pass.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from bench import records
from bench import records_verdict as v

LIVE = not os.environ.get("POSITRON_NO_QEMU") and shutil.which("qemu-system-riscv64")
BUILT = all((records.REPO / "build" / "workloads" / f"{name}.elf").is_file()
            for name in ("record-store", records.DEFECT))


@unittest.skipUnless(LIVE, "needs QEMU")
@unittest.skipUnless(BUILT, "run ./positron build first")
class LiveCase(unittest.TestCase):
    def trial(self, case: str, backend: str, build: str = "record-store", **options) -> dict:
        folder = tempfile.TemporaryDirectory(prefix="pxr-test-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "trial"
        trial = {"case": case, "backend": backend, "build": build, "expected": v.PASS, **options}
        return records.run_trial(trial, self.folder, seed=7)

    def assertVerdict(self, result: dict, expected: str) -> None:  # noqa: N802
        detail = result.get("fixture_error") or {
            name: result["terms"][name]["detail"] for name in result["failed"] + result["unknown"]}
        self.assertEqual(result["verdict"], expected, detail)

    def timeline(self) -> dict:
        import json

        return json.loads((self.folder / "timeline.json").read_text())


class ServiceTests(LiveCase):
    def test_records_survive_an_orderly_restart_and_framing_is_independent_of_segments(self) -> None:
        result = self.trial("healthy", "file")
        self.assertVerdict(result, v.PASS)
        for name in (v.RETRIEVABLE, v.RETRIES, v.CONFLICT, v.SEGMENTATION, v.OVERSIZED,
                     v.NO_OPERATOR):
            self.assertEqual(result["terms"][name]["outcome"], v.PASS, name)
        boot = self.timeline()["boots"][0]
        self.assertEqual(boot["backend"]["cache"], "writeback")
        self.assertTrue(boot["stat"]["flush_negotiated"])
        self.assertEqual(boot["transcript_records"], 0)

    def test_a_lost_reply_is_retried_to_the_original_receipt(self) -> None:
        self.assertVerdict(self.trial("lost-reply", "file"), v.PASS)

    def test_full_media_refuses_new_records_and_keeps_the_old(self) -> None:
        result = self.trial("full-media", "file")
        self.assertVerdict(result, v.PASS)
        self.assertEqual(result["terms"][v.FULL]["outcome"], v.PASS)

    def test_a_device_without_flush_gets_no_write(self) -> None:
        result = self.trial("no-flush", "file")
        self.assertVerdict(result, v.PASS)
        boots = self.timeline()["boots"]
        self.assertTrue(boots[0]["stat"]["flush_negotiated"])
        self.assertFalse(boots[1]["stat"]["flush_negotiated"])
        self.assertIn("no-flush", boots[1]["stat"]["state_names"])

    def test_damaged_history_is_quarantined_and_left_as_found(self) -> None:
        for kind in ("duplicate-id", "blank"):
            with self.subTest(kind=kind):
                result = self.trial(f"damage-{kind}", "file")
                self.assertVerdict(result, v.PASS)
                self.assertEqual(result["terms"][v.QUARANTINE]["outcome"], v.PASS)


class UnreadableTests(LiveCase):
    def test_a_boot_that_cannot_read_the_disk_says_so_and_the_next_boot_serves(self) -> None:
        result = self.trial("unreadable-at-boot", "nbd-volatile")
        self.assertVerdict(result, v.PASS)
        timeline = self.timeline()
        self.assertEqual(timeline["unreadable"]["delivered"]["offset"], 0)  # the superblock
        self.assertEqual(timeline["boots"][1]["stat"]["state_names"], ["device-lost"])
        self.assertEqual(timeline["boots"][2]["stat"]["state_names"], [])
        self.assertEqual(timeline["boots"][2]["stat"]["committed"], 3)


class LeaseTests(LiveCase):
    def test_the_port_is_kept_read_while_the_launcher_has_nothing_to_say(self) -> None:
        """Silence longer than the gate's lease parks every hart. None is parked."""
        import time

        from harness.devices import record_format
        from harness.worlds.records import RecordsWorld, file_drive

        folder = tempfile.TemporaryDirectory(prefix="pxr-test-")
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        record_format.mkfs(root / "disk.img", 4)
        client = records.ClientProcess(root / "client.jsonl", seed=7)
        self.addCleanup(client.close)
        world = RecordsWorld.launch(root / "boot", cable_port=client.port,
                                    drive_args=file_drive(root / "disk.img"), boot_id=1)
        self.addCleanup(world.close)
        world.begin_service()
        self.assertIsNotNone(client.ask("attach")["stat"])
        self.assertEqual(client.put("before", 64)["outcome"], "ok")
        time.sleep(world.raw.lease_window + 2.0)
        self.assertEqual(client.put("after", 64)["outcome"], "ok")
        self.assertEqual(client.get("before")["outcome"], "ok")
        ending = world.close()
        self.assertEqual(ending["transcript_records"], 0)
        self.assertEqual(ending["other_events"], [])
        self.assertGreaterEqual(ending["keepalive_reads"], 3)
        self.assertEqual(ending["keepalive_errors"], [])


class FailedWriteTests(LiveCase):
    def test_a_failed_record_write_is_reported_failed_and_the_store_carries_on(self) -> None:
        result = self.trial("failed-record-write", "nbd-volatile")
        self.assertVerdict(result, v.PASS)
        fault = self.timeline()["faults"][0]
        self.assertEqual(fault["delivered"]["result"], "error injected, not applied")

    def test_a_failed_second_flush_is_reported_uncertain_never_acknowledged(self) -> None:
        self.assertVerdict(self.trial("failed-second-flush", "nbd-volatile"), v.PASS)

    def test_counterexample_the_early_ack_build_acknowledges_a_failed_flush(self) -> None:
        result = self.trial("failed-second-flush", "nbd-volatile", records.DEFECT)
        self.assertVerdict(result, v.FAIL)
        self.assertIn(v.FAILED_WRITE, result["failed"])

    def test_a_request_that_outlasts_the_timeout_resets_the_device_once(self) -> None:
        result = self.trial("stalled-second-flush", "nbd-volatile", io_timeout_ms=1000)
        self.assertVerdict(result, v.PASS)
        self.assertEqual(self.timeline()["faults"][0]["device_resets"], 1)


class PowerCutTests(LiveCase):
    def test_a_cut_before_the_second_flush_loses_nothing_that_was_acknowledged(self) -> None:
        result = self.trial("cut-before-second-flush", "nbd-volatile")
        self.assertVerdict(result, v.PASS)
        timeline = self.timeline()
        cut = timeline["cuts"][0]
        self.assertEqual(cut["held"]["event"], "flush")
        self.assertTrue(cut["killed"])
        self.assertFalse(cut["answered_during_grace"])
        self.assertEqual(timeline["boots"][0]["exit_status"], -9)
        self.assertEqual(timeline["boots"][0]["backend"]["unflushed_writes_at_power_loss"],
                         "discarded")
        self.assertNotEqual(timeline["boots"][0]["boot_id"], timeline["boots"][1]["boot_id"])

    def test_counterexample_the_early_ack_build_is_caught_by_that_cut(self) -> None:
        result = self.trial("cut-before-second-flush", "nbd-volatile", records.DEFECT)
        self.assertVerdict(result, v.FAIL)
        self.assertIn(v.RETRIEVABLE, result["failed"])
        self.assertTrue(self.timeline()["cuts"][0]["answered_during_grace"])

    def test_a_backend_that_keeps_unflushed_writes_cannot_catch_it(self) -> None:
        # Recorded so that nobody reads a pass on such a backend as evidence.
        result = self.trial("cut-before-second-flush", "nbd-writethrough", records.DEFECT)
        self.assertVerdict(result, v.PASS)

    def test_a_cut_after_the_flush_and_before_delivery_is_resolved_by_retry(self) -> None:
        result = self.trial("cut-after-second-flush-before-delivery", "nbd-volatile")
        self.assertVerdict(result, v.PASS)
        self.assertEqual(result["terms"][v.RESOLVED]["outcome"], v.PASS)

    def test_a_cut_after_acknowledgement_keeps_the_record(self) -> None:
        self.assertVerdict(self.trial("cut-after-acknowledgement", "file"), v.PASS)

    def test_kills_at_unplanned_instants_on_the_file_backend(self) -> None:
        result = self.trial("random-kill", "file")
        self.assertVerdict(result, v.PASS)
        self.assertEqual(len(self.timeline()["cuts"]), 12)


if __name__ == "__main__":
    unittest.main()
