"""End-to-end controller, including operator failure and port-free keyboard."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from bench import x86_link, x86_peer
from harness import x86_boot, x86_operator as op, x86_relay as relay
from tools import build_x86, x86_kit

START = dict(session="00000000", next=1, last="boot", state="ready", value=43)


class Protocol(unittest.TestCase):
    def test_portable_operator_is_reproducible_and_runs_outside_the_repo(self):
        with tempfile.TemporaryDirectory() as path:
            a, b = Path(path)/"a", Path(path)/"b"
            x86_kit.kit(a)
            x86_kit.kit(b)
            self.assertEqual((a/"SHA256SUMS").read_text(), (b/"SHA256SUMS").read_text())
            self.assertEqual({p.name for p in a.iterdir()}, {"operator.pyz", "operator.html", "SHA256SUMS"})
            self.assertEqual(subprocess.check_output(
                [sys.executable, "-I", a/"operator.pyz", "code", "00000000", "1", "fault"],
                cwd=path, text=True), "4000 1919\n")
            win = Path(path)/"Windows operator"
            x86_kit.kit(win, windows=True, relay="192.0.2.3")
            self.assertEqual((win/"relay.txt").read_text(), "192.0.2.3\n")
            self.assertEqual((win/"operator.pyz").read_bytes(), (a/"operator.pyz").read_bytes())
            for name in ("Start.cmd", "Continue.cmd"):
                self.assertIn(b"\r\n", (win/name).read_bytes())
                self.assertIn(f"  {name}\n", (win/"SHA256SUMS").read_text())
            self.assertIn("gate/x86/windows/HANDOFF.md", (win/"Continue.cmd").read_text())
            self.assertTrue((build_x86.SOURCE/"windows/HANDOFF.md").is_file())
            companion = [sys.executable, "-I", win/"companion.py"]
            result = subprocess.check_output(companion, cwd=path, input="1\n12345678\n", text=True)
            self.assertIn("SESSION from the ThinkPad screen", result)
            self.assertIn(subprocess.check_output(
                [*companion, "--card", "12345678"], cwd=path, text=True), result)
            self.assertEqual(result.count("2008 8383"), 2)
            self.assertIn("2001 7143", result)
            self.assertIn("TIMER PREEMPTED", result)
            self.assertFalse((a/"relay.txt").exists())
            with self.assertRaises(ValueError):
                x86_kit.kit(Path(path)/"bad", include_runtime=True, windows=True)

    def test_all_codes_for_a_command_change_in_one_session(self):
        codes = {op.code("ab01CDEF", n, "add 999") for n in range(1, 10000)}
        self.assertEqual(len(codes), 9999)
        self.assertTrue(all(x.startswith("2999") and len(x) == 8 for x in codes))
        self.assertEqual(op.code("00000000",1,"fault"), "40001919")

    def test_boundaries(self):
        for text in ("", "set", "set 1000", "xor -1", "set ０", "spin 3", "add 0\n", "park 1", "boot", 3):
            with self.assertRaises(ValueError):
                op.action(text)
        for session, sequence in (("123",1), ("ab01cde_",1), ("00000000", 0), ("00000000", 10000),
                                  ("00000000", True), ("00000000", 1.0)):
            with self.assertRaises(ValueError):
                op.code(session, sequence, "set 42")

        default = "192.0.2.3"
        self.assertEqual(x86_peer.destination("", default), (default, op.PORT))
        self.assertEqual(x86_peer.destination(":17345", default), (default, 17345))
        self.assertEqual(x86_peer.destination("192.0.2.4:3000", default), ("192.0.2.4", 3000))
        for address in ("", "host", ":80", "192.0.2.3:0", "192.0.2.3:65536", "192.0.2.3:-1"):
            with self.assertRaises(ValueError):
                x86_peer.destination(address, "")

    def test_result_and_recovery_prediction(self):
        before = START
        for text, state, value in [("set 998", "returned", 998), ("add 2","returned",1000),
                                   ("spin","preempted",1000), ("fault","fault",1000),
                                   ("xor 1","returned",1001), ("park","parked",1001)]:
            after = op.expected(before,text)
            self.assertEqual((after["state"], after["value"], after["next"]), (state,value,before["next"]+1))
            before = after
        with self.assertRaises(ValueError):
            op.request(after, "spin")
        self.assertEqual(op.expected(dict(START,next=9999),"fault")["state"],"parked")

    def test_uart_records_are_strict(self):
        packet = b"@00000000000100000000000000002b\n"
        self.assertEqual(relay.parse(packet), START)
        for data in (packet[:-1], b"junk"+packet, packet.replace(b"1", b"0"),
                     packet.replace(b"1", b"1a"), packet.replace(b"1", b"Z")):
            with self.assertRaises(ValueError):
                relay.parse(data)

    def test_pairing_grouping_is_unambiguous(self):
        self.assertEqual(op.pairing_key("0123-4567-89AB-CDEF-"*2),op.pairing_key("0123456789abcdef"*2))
        with self.assertRaises(ValueError):
            op.pairing_key("test")


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(shutil.which("qemu-system-x86_64") and
                     all((x86_boot.OVMF / f"OVMF_{n}_4M.fd").is_file() for n in ("CODE","VARS")) and
                     (build_x86.OUTPUT / "link/manifest.json").is_file(), "Build x86-link and install OVMF")
class LinkBoot(unittest.TestCase):
    def test_reconnect_after_unacknowledged_update(self):
        result = x86_link.trial(build_x86.verified_image(True),"tcg")
        self.assertEqual([x["value"] for x in result["history"]][-2:], [900,900])
        self.assertTrue(result["stale_rejected"])

    def test_reject_stale_keyboard_code_and_accept_fresh_one(self):
        result = x86_link.keyboard(build_x86.verified_image(True),"tcg")
        self.assertEqual(result["screen"][-1][1:], (4,52))
        self.assertEqual(result["status"][2:4], [("add","rejected"), ("spin","preempted")])
