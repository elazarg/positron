import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from bench.adaptive_servo import FAULT, GATE, assess, native_code, trial
from harness.elf import ElfError
from harness.transcript.record import BlobStore, decode_bytes, read_jsonl
from harness.transcript.replay import validate
from harness.worlds.servo import FIELDS, IMAGE, PERIOD_NS, ROW, TRACE, Servo

ARCHIVE = Path(__file__).resolve().parents[1] / "bench/results/adaptive-servo-v0"


class TestAdaptiveServo(unittest.TestCase):
    def test_each_trial_replays(self):
        verdict = json.loads((ARCHIVE / "verdict.json").read_text())
        for label, trial in verdict["trials"].items():
            with self.subTest(label=label):
                rows = json.loads((ARCHIVE / label / "samples.json").read_text())
                path = ARCHIVE / label / "machine/transcript.jsonl"
                self.assertEqual(validate(str(path)), [])
                blobs = BlobStore(str(path) + ".blobs")
                raw = bytearray()
                for command in read_jsonl(str(path)):
                    if command.name == "peek" and command.args["addr"] == TRACE + len(raw):
                        raw.extend(decode_bytes(command.result, blobs))
                self.assertEqual([dict(zip(FIELDS, row)) for row in ROW.iter_unpack(raw)], rows)
                replay = assess(rows, trial["gains_in_quarters"], trial["biases"],
                                not label.endswith("-fixed"), local_recovery=label == "guest-repair")
                self.assertTrue(all(replay["checks"].values()), replay)
                self.assertEqual(replay["tracking_error_sum"], trial["tracking_error_sum"])

    def test_local_restart_consumes_exactly_one_faulting_ticket(self):
        trial = json.loads((ARCHIVE / "verdict.json").read_text())["trials"]["guest-repair"]
        record = trial["recovery"]
        self.assertEqual((record["count"], record["cause"], record["consumed"]), (1, 3, FAULT))
        self.assertEqual(record["renewed_ticket"], FAULT + 4)
        self.assertEqual(record["quiet_window_seq"][0], record["quiet_window_seq"][1])
        expected = native_code(trial["gains_in_quarters"][1], trial["biases"][1])
        self.assertEqual(record["frozen_native_code"], expected)
        self.assertEqual(record["final_native_code"], expected)

    def test_late_release_is_neutral_in_live_world(self):
        rows = json.loads((ARCHIVE / "live-upgrade/samples.json").read_text())
        late = [r for r in rows if r["completion"] >= r["due"] + PERIOD_NS]
        self.assertEqual([(r["ticket"], r["permitted"], r["action"]) for r in late], [(24, 0, 0)])

    def test_invalid_policy_cannot_interrupt_serving_worker(self):
        system = object.__new__(Servo)
        system.rig = Mock()
        with tempfile.TemporaryDirectory() as work:
            policy = Path(work) / "invalid.elf"
            policy.write_bytes(b"not an executable")
            with self.assertRaises(ElfError):
                system.install_external(policy)
        self.assertEqual(system.rig.mock_calls, [])

    @unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
    @unittest.skipUnless(IMAGE.exists() and GATE.exists() and shutil.which("qemu-system-riscv64"),
                         "build guest images and install QEMU first")
    def test_running_guest_recovers_without_port_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = trial(Path(tmp) / "repair", (14, -10), (-1, 2), local_recovery=True)
            samples = Path(tmp) / "repair/samples.json"
            rows = json.loads(samples.read_text()) if samples.exists() else []
        # The temporary VM is gone by assertion time. Preserve the actual
        # fault record, the release window and the trace tail in the CI log.
        diagnostic = dict(recovery=result.get("recovery"),
                          window=[r for r in rows if FAULT-2 <= r["ticket"] <= FAULT+5],
                          tail=rows[-1:])
        for check in ("no operator intervention during entire local fault and repair",
                      "one local breakpoint consumed at the expected PC",
                      "generated instructions match fitted law before and after repair",
                      "repaired controller earned a new lease"):
            self.assertTrue(result["checks"][check], f"{check} {diagnostic}")
