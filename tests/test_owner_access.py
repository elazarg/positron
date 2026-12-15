"""Owner access evidence, transport failures and live recovery on one hart."""
from copy import deepcopy
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from harness.contract import encode
from harness.worlds.unix import access, console
from harness.worlds.unix.machine import GATE, RELAY, ROOT

SPEC = ROOT / "contracts/owner-access.json"
UNIX = [sys.executable, "-m", "harness.worlds.unix"]
WORLD, REQUEST = "a"*32, "b"*32


def facts(directory):
    return [json.loads(line) for line in (directory/"history.jsonl").read_text().splitlines()]


class Evidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.spec = json.loads(SPEC.read_text())
        self.access = access.Access(self.directory, Mock(), self.spec, WORLD, 1)

    def complete(self, end=1010000):
        a = self.access
        a.begin(REQUEST, 10000, 20000)
        a.confirm(REQUEST, access.expected(WORLD, REQUEST), 30000, end)
        a.disconnect(REQUEST, 0, end+1000)
        result = a.finish()
        events = facts(self.directory)
        self.assertEqual(result, access.replay(self.spec, events))
        return events, result

    def test_late_success_cannot_erase_the_timeout(self):
        events, result = self.complete(1010001)
        self.assertEqual(result["confirmed"], 1)
        self.assertEqual(result["history"]["status"], "violated")
        with self.assertRaisesRegex(ValueError, "Missing timeout"):
            access.replay(self.spec, [e for e in events if e["kind"] != "owner_timeout"])

    def test_exact_deadline_and_wrong_proofs(self):
        events, result = self.complete()
        self.assertEqual(result["history"]["status"], "met")
        for field, value in [("client_ns", 1010001), ("confirmed_ns", 1010001),
                             ("proof", "f"*64), ("world", "c"*32), ("rights_preserved", False),
                             ("owner", "wrong"), ("fresh", 1), ("request", "d"*32)]:
            bad = deepcopy(events)
            bad[3][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                access.replay(self.spec, bad)

    def test_request_reuse_loss_and_truncation(self):
        events, _ = self.complete()
        for bad in (events[:-1], events[:1]+events[2:], events[:2]+events[1:],
                    events[:3]+events[4:], events[:-2]+events[-1:]):
            with self.assertRaises(ValueError):
                access.replay(self.spec, bad)

    def test_no_probe_is_unexercised(self):
        result = self.access.finish()
        self.assertEqual(result["coverage"], "unexercised")
        self.assertEqual(result, access.replay(self.spec, facts(self.directory)))

    def test_explicit_refusal_is_observable(self):
        self.spec["allow"].clear()
        access.check_contract(self.spec)
        with tempfile.TemporaryDirectory() as tmp:
            a = access.Access(Path(tmp), Mock(), self.spec, WORLD, 1)
            self.assertFalse(a.begin(REQUEST, 10000, 20000))
            a.disconnect(REQUEST, -1, 40000)
            result = a.finish()
            self.assertEqual(result["history"]["status"], "violated")
            self.assertEqual(result, access.replay(self.spec, facts(Path(tmp))))

    def test_unknown_observation_rejected(self):
        for pattern in [dict(kind="contrll"), dict(kind="control", fresher=True)]:
            self.spec["forbid"]["typo"] = pattern
            with self.assertRaises(ValueError):
                access.check_contract(self.spec)

    def test_peer_identity_and_private_workdir(self):
        one, two = socket.socketpair()
        with one, two:
            self.assertTrue(console.peer_allowed(one))
            with patch("os.geteuid", return_value=os.geteuid()+1):
                self.assertFalse(console.peer_allowed(one))
        self.directory.chmod(0o755)
        with self.assertRaises(ValueError):
            console.endpoint(self.directory, self.fail)

    def test_broken_journal_is_not_a_guest_refusal(self):
        (self.directory/"history.jsonl").unlink()
        (self.directory/"history.jsonl").mkdir()
        with self.assertRaises(RuntimeError):
            self.access.begin(REQUEST, 10000, 20000)


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(GATE.exists() and RELAY.exists() and shutil.which("qemu-system-riscv64")
                     and (ROOT / "build/cache/busybox-riscv64").exists(), "cache the Unix world first")
class RunningWorld(unittest.TestCase):
    def start(self, budget=5000):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d = Path(temp.name)/"machine"
        self.server = subprocess.Popen(UNIX+["--contract", str(SPEC), "--workdir", str(self.d),
                                             "--access-ms", str(budget), "--harts", "1"],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.cleanup_process, self.server)
        self.wait_for(lambda: (self.d/"owner.json").exists())
        self.world = json.loads((self.d/"owner.json").read_text())["world"]
        self.attach = UNIX+["--attach", str(self.d), "--expect-world", self.world]

    def cleanup_process(self, process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=8)

    def wait_for(self, condition):
        deadline = time.monotonic()+12
        while not condition():
            if self.server.poll() is not None:
                self.fail(self.server.communicate()[1])
            if time.monotonic() > deadline:
                self.fail("Owner world did not make progress")
            time.sleep(.01)

    def run_cli(self, args, status=0):
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=12)
        self.assertEqual(result.returncode, status, result.stderr)
        return result

    def stop(self, status=0):
        self.run_cli(UNIX+["--stop", str(self.d)])
        _, error = self.server.communicate(timeout=10)
        self.assertEqual(self.server.returncode, status, error)
        self.assertFalse((self.d/"owner.sock").exists())
        return access.verify(self.d, json.loads(SPEC.read_text()))

    def test_same_world_user_files_and_guest_exit(self):
        self.start()
        marker = secrets.token_hex(16)
        self.run_cli(self.attach+["--command", f"echo {marker} > before; mv before after"])
        result = self.run_cli(self.attach+["--command",
            "test ! -e before && cat after; id -u; cat /proc/sys/kernel/random/boot_id; echo warning >&2; exit 7"], 7)
        self.assertEqual(result.stdout.splitlines(), [marker, "1000", self.world])
        self.assertEqual(result.stderr, "warning\n")
        result = self.stop()
        self.assertEqual(result["confirmed"], 2)
        self.assertEqual(result["history"]["status"], "met")
        path = next((self.d/"receipts").glob("*.json"))
        saved = path.read_text()
        path.unlink()
        with self.assertRaisesRegex(ValueError, "Missing receiver"):
            access.verify(self.d, json.loads(SPEC.read_text()))
        path.write_text(encode(dict(json.loads(saved), client_ns=1)))
        with self.assertRaisesRegex(ValueError, "Receiver evidence"):
            access.verify(self.d, json.loads(SPEC.read_text()))
        path.write_text(saved)
        (self.d/"owner.json").write_text(encode(dict(world=WORLD, budget_ms=5000)))
        with self.assertRaises(ValueError):
            access.verify(self.d, json.loads(SPEC.read_text()))

    def test_slow_reader_and_abrupt_client_death(self):
        self.start()
        slow = subprocess.Popen(self.attach+["--command", "echo alive > witness; yes waiting"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.cleanup_process, slow)
        import select
        self.assertTrue(select.select([slow.stdout], [], [], 10)[0])
        self.assertIn(b"waiting", slow.stdout.readline())
        self.run_cli(UNIX+["--stop", str(self.d)], 125)
        self.assertEqual(self.run_cli(self.attach+["--command","cat witness"]).stdout, "alive\n")
        self.assertIsNone(slow.poll())
        slow.kill()
        slow.communicate(timeout=5)
        self.assertEqual(self.run_cli(self.attach+["--command","cat witness"]).stdout, "alive\n")
        self.assertEqual(self.stop()["confirmed"], 3)

    def test_disconnect_before_confirmation_does_not_run_command(self):
        self.start()
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
            sock.settimeout(8)
            console.endpoint(self.d, sock.connect)
            console.send(sock, encode(dict(action="open", request=REQUEST, world=self.world,
                                           start=time.monotonic_ns(), command="echo ran > unexpected")).encode())
            self.assertEqual(console.receive(sock), b"p"+access.expected(self.world, REQUEST))
        self.wait_for(lambda: facts(self.d)[-1]["kind"] == "disconnect")
        self.run_cli(self.attach+["--command","test ! -e unexpected"])
        result = self.stop(125)
        self.assertEqual((result["requests"], result["confirmed"]), (2, 1))
        self.assertEqual(result["history"]["status"], "violated")

    def test_infeasible_deadline_preserves_access_and_failure(self):
        self.start(1)
        self.assertEqual(self.run_cli(self.attach+["--command","echo recovered"]).stdout, "recovered\n")
        result = self.stop(125)
        self.assertEqual(result["history"]["violations"][0]["rule"], "missed access budget")

    def test_stale_world_never_gets_a_console(self):
        self.start()
        self.run_cli(UNIX+["--attach",str(self.d),"--expect-world",WORLD,"--command","echo nope"], 125)
        self.assertEqual(self.stop(125)["coverage"], "unexercised")
