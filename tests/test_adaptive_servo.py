import json
import os
import shutil
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from bench.adaptive_servo import (COUNT, FAULT, GATE, assess, local_recovery_checks, native_code,
                                  stay_silent, trial, wait_for_last_release)
from harness.elf import ElfError
from harness.transcript.record import BlobStore, decode_bytes, read_jsonl
from harness.transcript.replay import validate
from harness.worlds.servo import FIELDS, IMAGE, PERIOD_NS, ROW, TRACE, Servo

ARCHIVE = Path(__file__).resolve().parents[1] / "bench/results/adaptive-servo-v0"


class TestAdaptiveServo(unittest.TestCase):
    def test_each_trial_replays(self):
        verdict = json.loads((ARCHIVE / "verdict.json").read_text())
        expected = {label + suffix for label in ("rising", "reversing", "negative-start")
                    for suffix in ("", "-fixed")}
        self.assertEqual(set(verdict["trials"]), expected | {"guest-repair"})
        for label, run in verdict["trials"].items():
            with self.subTest(label=label):
                rows = json.loads((ARCHIVE / label / "samples.json").read_text())
                self.assertEqual(len(rows), COUNT)
                path = ARCHIVE / label / "machine/transcript.jsonl"
                self.assertEqual(validate(str(path)), [])
                blobs = BlobStore(str(path) + ".blobs")
                raw = bytearray()
                for command in read_jsonl(str(path)):
                    if command.name == "peek" and command.args["addr"] == TRACE + len(raw):
                        raw.extend(decode_bytes(command.result, blobs))
                self.assertEqual([dict(zip(FIELDS, row)) for row in ROW.iter_unpack(raw)], rows)
                replay = assess(rows, run["gains_in_quarters"], run["biases"],
                                not label.endswith("-fixed"), local_recovery=label == "guest-repair")
                self.assertTrue(replay["checks"] and all(replay["checks"].values()), replay)
                self.assertEqual(replay["tracking_error_sum"], run["tracking_error_sum"])

    def test_local_restart_consumes_exactly_one_faulting_ticket(self):
        trial = json.loads((ARCHIVE / "verdict.json").read_text())["trials"]["guest-repair"]
        record = trial["recovery"]
        self.assertEqual((record["count"], record["cause"], record["consumed"]), (1, 3, FAULT))
        self.assertEqual(record["renewed_ticket"], FAULT + 4)
        self.assertEqual(record["quiet_window_seq"][0], record["quiet_window_seq"][1])
        expected = native_code(trial["gains_in_quarters"][1], trial["biases"][1])
        self.assertEqual(record["frozen_native_code"], expected)
        self.assertEqual(record["final_native_code"], expected)

    def archived_repair(self):
        """The published guest-repair journal and restart record.

        The archive predates three fields. Its operator did not read the port
        during the window and its transcript sequence did not advance, so the
        window is empty. That harness sent no keepalives. The journal was
        complete when the first later command parked the clock, so the
        post-window reading is the final ticket.
        """
        rows = json.loads((ARCHIVE / "guest-repair/samples.json").read_text())
        record = json.loads((ARCHIVE / "verdict.json").read_text())["trials"]["guest-repair"]["recovery"]
        self.assertEqual(record["quiet_window_seq"][0], record["quiet_window_seq"][1])
        return rows, {**record, "quiet_window_records": {}, "quiet_window_keepalives": 0,
                      "ticket_after_quiet_window": COUNT}

    @staticmethod
    def delay_fault(rows, ticket):
        """Rewrite the journal as if the learner first observed `ticket`.

        The first boot's last reply stays on offer for the releases it missed,
        and the second boot's first answer is to the release after `ticket`.
        """
        stale = rows[FAULT - 1]["learned"]
        return [{**r, "learned": stale} if FAULT < r["ticket"] <= ticket else r for r in rows]

    def test_recovery_checks_accept_the_published_run(self):
        rows, record = self.archived_repair()
        renewed, checks = local_recovery_checks(rows, record)
        self.assertEqual(renewed, FAULT + 4)
        self.assertTrue(all(checks.values()), checks)
        # A drained window records the gate's heartbeats and nothing else.
        heard = {**record, "quiet_window_seq": [51, 71], "quiet_window_records": {"evt tick": 20}}
        self.assertTrue(all(local_recovery_checks(rows, heard)[1].values()))

    def test_fault_taken_late_is_repaired_but_not_on_the_programmed_ticket(self):
        """The learner missed ticket 133 and faulted on 134, as under host load."""
        rows, record = self.archived_repair()
        _, checks = local_recovery_checks(self.delay_fault(rows, FAULT + 1), {**record, "consumed": FAULT + 1})
        self.assertTrue(checks["one local breakpoint consumed at the expected PC"])
        self.assertTrue(checks["no operator intervention during entire local fault and repair"])
        self.assertFalse(checks["programmed fault taken on its programmed ticket"])

    def test_consumed_ticket_must_agree_with_the_journal(self):
        rows, record = self.archived_repair()
        name = "one local breakpoint consumed at the expected PC"
        cases = {
            # A consumed ticket is never served again by the restarted learner.
            "restarted learner answered the consumed ticket": (rows, {**record, "consumed": FAULT + 1}),
            "consumed ticket precedes the programmed fault": (rows, {**record, "consumed": FAULT - 1}),
            "first boot answered the programmed ticket": (
                [{**r, "learned": r["learned"] + 1} if r["ticket"] == FAULT else r for r in rows], record),
            "second fault": (rows, {**record, "count": 2}),
            "another cause": (rows, {**record, "cause": 2}),
            "another fault site": (rows, {**record, "fault_pc": record["fault_pc"] + 4}),
            "no private address space": (rows, {**record, "satp": 0}),
        }
        for label, (journal, restart) in cases.items():
            with self.subTest(label=label):
                self.assertFalse(local_recovery_checks(journal, restart)[1][name])

    def test_anything_but_a_heartbeat_breaks_the_silent_window(self):
        rows, record = self.archived_repair()
        name = "no operator intervention during entire local fault and repair"
        cases = {
            "a port command": {"quiet_window_records": {"evt tick": 20, "cmd peek": 1}},
            # An undelegated trap freezes the hart in the gate: not a local repair.
            "a trap reported by the gate": {"quiet_window_records": {"evt tick": 20, "evt trap": 1}},
            "an operator note": {"quiet_window_records": {"note note": 1}},
            "a keepalive the transcript does not record": {"quiet_window_keepalives": 1},
        }
        for label, change in cases.items():
            with self.subTest(label=label):
                self.assertFalse(local_recovery_checks(rows, {**record, **change})[1][name])

    def test_missing_recovery_evidence_is_not_success(self):
        rows, record = self.archived_repair()
        quiet = "no operator intervention during entire local fault and repair"
        consumed = "one local breakpoint consumed at the expected PC"
        never_faulted = rows[:FAULT - 1] + [
            {**r, "learned": rows[FAULT - 2]["learned"], "owner": 1} for r in rows[FAULT - 1:]]
        cases = {
            # The exact-match trigger of the old firmware: ticket 133 was never
            # observed, the breakpoint never ran and the record stayed empty.
            "no fault taken": (never_faulted, {**record, "count": 0, "cause": 0, "fault_pc": 0,
                                               "consumed": 0, "satp": 0}, (quiet, consumed)),
            "empty restart record": (rows, {}, (quiet, consumed)),
            "no reply from a second boot": (rows[:FAULT], record, (quiet, consumed)),
            "repair unfinished when the operator next spoke": (
                rows, {**record, "ticket_after_quiet_window": FAULT + 4}, (quiet,)),
            "no reading after the silent window": (
                rows, {k: v for k, v in record.items() if k != "ticket_after_quiet_window"}, (quiet,)),
            "window never read back from the transcript": (
                rows, {k: v for k, v in record.items() if k != "quiet_window_records"}, (quiet,)),
            "keepalives not counted": (
                rows, {k: v for k, v in record.items() if k != "quiet_window_keepalives"}, (quiet,)),
        }
        for label, (journal, restart, failing) in cases.items():
            for name in failing:
                with self.subTest(label=label, check=name):
                    self.assertFalse(local_recovery_checks(journal, restart)[1][name])

    def test_silent_window_reads_the_port_and_sends_nothing(self):
        class ReadOnlyPort:
            polls = 0

            def poll_events(self, timeout):
                self.polls += 1
                time.sleep(timeout)
                return [self.polls]

        port = ReadOnlyPort()  # any other verb is an AttributeError
        begin = time.monotonic()
        heard = stay_silent(port, 0.12)
        self.assertGreaterEqual(time.monotonic() - begin, 0.12)
        self.assertEqual(heard, list(range(1, port.polls + 1)))
        # An unread port blocks a hart in the gate after about 0.7 s.
        self.assertGreaterEqual(port.polls, 2)

    def test_unfinished_journal_is_an_error(self):
        class Journal:
            def __init__(self, last):
                self.last = last

            def peek_chunked(self, addr, length):
                self.asked = addr
                return struct.pack("<Q", self.last)

        system = Mock()
        system.ticket.return_value = 80
        finished = Journal(COUNT)
        wait_for_last_release(finished, system, limit_s=0.05)
        self.assertEqual(finished.asked, TRACE + (COUNT - 1) * ROW.size)
        for stalled in (Journal(0), Journal(COUNT - 1)):
            with self.assertRaisesRegex(RuntimeError, "stopped at ticket 80 of 192"):
                wait_for_last_release(stalled, system, limit_s=0.05)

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
            rows = json.loads((Path(tmp) / "repair/samples.json").read_text())
        # Timing checks belong to the benchmark verdict: they hold only when
        # the host kept every hart running. A failure here reports the restart
        # record and the journal around the fault, which a rerun cannot recover.
        evidence = {
            "recovery": result["recovery"], "deadline_misses": result["deadline_misses"],
            "max_completion_lateness_us": result["max_completion_lateness_us"],
            "ticket, lateness us, owner, learner reply ticket and revision": [
                (r["ticket"], (r["completion"] - r["due"]) // 1000, r["owner"],
                 r["learned"] & 0xffffffff, r["learned"] >> 56) for r in rows[FAULT - 4:FAULT + 12]],
        }
        for check in ("no operator intervention during entire local fault and repair",
                      "one local breakpoint consumed at the expected PC",
                      "generated instructions match fitted law before and after repair",
                      "repaired controller earned a new lease"):
            self.assertTrue(result["checks"][check], (check, evidence))
