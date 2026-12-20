"""Ordinary user-call errors on x86-link and their operator-visible results."""

import json
import os
import platform
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from bench import x86_recovery as bench
from harness import x86_boot, x86_relay
from harness import x86_operator as op
from tools import build_x86

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "bench/results/x86-link/user-errors-v1"
BEFORE = {
    "session": "1234abcd",
    "next": 3,
    "last": "load",
    "state": "loaded",
    "value": 18,
    "program": "1",
}


class FrameTests(unittest.TestCase):
    @unittest.skipUnless(
        platform.machine().lower() in ("amd64", "x86_64")
        and shutil.which(build_x86.compiler()),
        "requires x86-64 Clang",
    )
    def test_only_complete_user_arithmetic_frames_can_return_to_the_link(self):
        source = ROOT / "tests/native/x86_link_fault.c"
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "test"
            subprocess.run(
                [build_x86.compiler(), "-Wall", "-Werror", str(source), "-o", str(exe)],
                check=True,
            )
            subprocess.run([str(exe)], check=True)


class ReceiptTests(unittest.TestCase):
    def test_uart_names_the_error_and_preserves_the_program(self):
        for digit, name in ((7, "divide-error"), (8, "invalid-opcode")):
            data = f"@1234abcd00048{digit}0000000000000012:01\n".encode()
            reply = x86_relay.parse(data)
            self.assertEqual(reply, dict(BEFORE, next=4, last="run", state=name))
            channel = Mock()
            channel.recv.return_value = reply
            self.assertEqual(op.transact(channel, BEFORE, "run"), reply)
            self.assertEqual(op.expected(reply, "add 5")["value"], 23)

    def test_only_matching_user_faults_can_finish_an_interrupted_dispatch(self):
        session, n = BEFORE["session"], BEFORE["next"]
        predicted = op.expected(BEFORE, "run")
        reply = dict(BEFORE, next=n + 1, last="run", state="divide-error")
        for change, prior, outcome in (
            ({}, 18, "faulted"),
            ({"session": "1234abce"}, 18, "diverged"),
            ({"program": "2"}, 18, "diverged"),
            ({"last": "add"}, 18, "diverged"),
            ({"value": 1}, 18, "diverged"),
            ({}, None, "diverged"),
        ):
            with self.subTest(change=change, prior=prior):
                lines = []
                ledger = x86_relay.Ledger(session, durable=lines.append)
                ledger.dispatch(n, "run", predicted, previous_value=prior)
                again = x86_relay.Ledger.restore(session, lines)
                again.reconcile(reply | change)
                record = again.records[n]
                self.assertEqual(record["outcome"], outcome)
                if outcome == "faulted":
                    self.assertFalse(again.open())
                    again.confirm({"session": session, "confirm": n})
                    self.assertTrue(again.settled())
                    again.dispatch(n + 1, "add 5", op.expected(reply, "add 5"))
                    receipt = {"record": "found", "receipt": record}
                    self.assertEqual(op.check_receipt(receipt, session, n), receipt)
                    with self.assertRaises(ValueError):
                        op.check_receipt(
                            dict(receipt, receipt=dict(record, outcome="committed")),
                            session,
                            n,
                        )
                else:
                    self.assertEqual(again.open(), [record])

    def test_errors_require_an_exact_command_identity_and_unchanged_data(self):
        state = dict(BEFORE, next=4, last="run", state="invalid-opcode")
        for change in ({"value": 1}, {"next": 5}, {"last": "spin"}, {"program": "x"}):
            channel = Mock()
            channel.recv.return_value = state | change
            with self.subTest(change=change), self.assertRaises(ValueError):
                op.transact(channel, BEFORE, "run")

    def test_a_fault_on_the_last_call_keeps_the_reason_and_parks(self):
        before = dict(BEFORE, next=9999)
        reply = dict(BEFORE, next=10000, last="run", state="invalid-opcode")
        channel = Mock()
        channel.recv.return_value = reply
        self.assertEqual(op.transact(channel, before, "run"), reply)
        channel.send.assert_called_with({"session": BEFORE["session"], "confirm": 9999})
        with self.assertRaisesRegex(ValueError, "parked"):
            op.expected(reply, "add 1")


class EvidenceTests(unittest.TestCase):
    def test_two_inputs_two_images_both_accelerators(self):
        builds = {}
        for accel in ("kvm", "tcg"):
            data = json.loads((ARCHIVE / f"{accel}.json").read_text())
            self.assertEqual(data["format"], "x86-link-user-errors-v1")
            self.assertEqual(data["accelerator"], accel)
            for case in ("control", "fixture"):
                run = data[case]
                build = run["build"]
                self.assertEqual(builds.setdefault(case, build), build)
                self.assertLessEqual(build["lines"], 2000)
                for mode in ("uart", "keyboard"):
                    with self.subTest(accel=accel, case=case, mode=mode):
                        bench.check_trace(
                            run[mode], case == "fixture", mode == "keyboard"
                        )
                        self.assertEqual(
                            run[mode][-1]["screen"]["value"],
                            46 if case == "fixture" else 4,
                        )
        control, fixture = builds["control"], builds["fixture"]
        self.assertNotEqual(
            control["media"]["efi_sha256"], fixture["media"]["efi_sha256"]
        )
        self.assertEqual(control["sources"].keys(), fixture["sources"].keys())
        changed = {
            name
            for name, digest in control["sources"].items()
            if digest != fixture["sources"][name]
        }
        self.assertEqual(changed, {"program.c"})

    def test_an_unpublished_value_or_a_missing_successor_is_detected(self):
        rows = json.loads((ARCHIVE / "tcg.json").read_text())["fixture"]["uart"]
        with self.assertRaises(ValueError):
            bench.check_trace(rows[:7], True, False)
        rows[3]["reply"]["value"] = rows[3]["screen"]["value"] = 1
        with self.assertRaises(ValueError):
            bench.check_trace(rows, True, False)


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(
    shutil.which("qemu-system-x86_64")
    and shutil.which(build_x86.compiler())
    and all(
        (x86_boot.OVMF / f"OVMF_{part}_4M.fd").is_file() for part in ("CODE", "VARS")
    ),
    "requires x86 QEMU, Clang and OVMF",
)
class RecoveryBoot(unittest.TestCase):
    def test_arithmetic_and_instruction_errors_leave_the_link_usable(self):
        _, image = bench.images()["fixture"]
        rows = bench.trial(image, "tcg", fixture=True, keyboard=False)
        self.assertEqual(
            [row["screen"]["state"] for row in rows if row.get("outcome") == "faulted"],
            ["divide-error", "invalid-opcode"],
        )
        self.assertEqual(rows[-1]["screen"]["value"], 46)
