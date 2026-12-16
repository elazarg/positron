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
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from harness.contract import encode
from harness.worlds.unix import access, console
from harness.worlds.unix.files import Tree
from harness.worlds.unix.machine import GATE, RELAY, ROOT

SPEC = ROOT / "contracts/owner-access.json"
PUBLISHED = ROOT / "bench/results/owner-access"
UNIX = [sys.executable, "-m", "harness.worlds.unix"]
WORLD, REQUEST, OTHER = "a"*32, "b"*32, "c"*32
OWNER = 4321


def facts(directory):
    return [json.loads(line) for line in (directory/"history.jsonl").read_text().splitlines()]


def answer(request=REQUEST, boot=WORLD, uid=1000, gid=1000):
    return f"{request} {boot} {uid} {gid}\n".encode()


class Evidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.spec = json.loads(SPEC.read_text())
        self.access = access.Access(self.directory, Mock(), self.spec, WORLD, 1, OWNER)

    def confirm(self, reply=None, end=1010000, **witness):
        """Every witness agrees unless the caller changes or removes one."""
        reply = answer() if reply is None else reply
        seen = dict(dict(receipt=access.proof_digest(reply), peer_uid=OWNER, namespace=WORLD), **witness)
        return self.access.confirm(REQUEST, reply, 30000, end, **seen)

    def complete(self, end=1010000, held=True, **changed):
        a = self.access
        a.begin(REQUEST, 10000, 20000, OWNER)
        self.assertIs(self.confirm(end=end, **changed), held)
        a.disconnect(REQUEST, 0 if held else -1, end+1000 if held else end)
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

    def test_control_records_each_witness(self):
        events, result = self.complete()
        self.assertEqual(events[0], dict(kind="open", owner="launcher", world=WORLD, budget_ms=1,
                                         owner_uid=OWNER, uid=1000, gid=1000))
        self.assertEqual(events[1]["peer_uid"], OWNER)
        control = events[3]
        self.assertEqual({k: control[k] for k in access.MEASURED},
                         dict(peer_uid=OWNER, echo=REQUEST, boot=WORLD, namespace=WORLD, uid=1000, gid=1000,
                              receipt=access.proof_digest(answer())))
        self.assertEqual({k: control[k] for k in access.TERMS}, dict.fromkeys(access.TERMS, True))
        self.assertEqual(control["unknown"], "")
        self.assertEqual((result["status"], result["confirmed"]), ("met", 1))
        self.assertEqual(result["terms"], dict.fromkeys(access.TERMS, dict(held=1, failed=0, unknown=0)))

    def test_each_term_has_a_counterexample(self):
        receipt = access.proof_digest(answer(OTHER))
        for term, changed in [("authorized", dict(peer_uid=OWNER+1)),
                              ("fresh", dict(reply=answer(OTHER))),
                              ("fresh", dict(receipt=receipt)),
                              ("state_preserved", dict(reply=answer(boot=OTHER))),
                              ("state_preserved", dict(namespace=OTHER)),
                              ("rights_preserved", dict(reply=answer(uid=0))),
                              ("rights_preserved", dict(reply=answer(gid=1001)))]:
            with self.subTest(term=term, changed=changed):
                self.setUp()
                events, result = self.complete(held=False, **changed)
                control = events[3]
                self.assertEqual({k for k in access.TERMS if control[k] is False}, {term})
                self.assertEqual(control["unknown"], "")
                self.assertEqual((result["status"], result["confirmed"]), ("violated", 0))
                self.assertEqual(result["terms"][term], dict(held=0, failed=1, unknown=0))
                rules = [f.get("rule") for f in result["history"]["violations"]]
                self.assertEqual(rules, ["unauthorized access", "regain control"] if term == "authorized"
                                 else ["regain control"])
                # A recorded term cannot overrule its own measurement.
                forged = deepcopy(events)
                forged[3][term] = True
                forged[-1]["confirmed"] = 1
                with self.assertRaisesRegex(ValueError, "disagree"):
                    access.replay(self.spec, forged)

    def test_missing_measurement_is_unknown_and_never_passes(self):
        for missing, changed in [({"authorized"}, dict(peer_uid=None)),
                                 ({"fresh"}, dict(receipt=None)),
                                 ({"state_preserved"}, dict(namespace=None)),
                                 ({"fresh", "state_preserved", "rights_preserved"}, dict(reply=b"garbage\n")),
                                 ({"fresh", "state_preserved", "rights_preserved"},
                                  dict(reply=answer().replace(b" 1000 1000", b" 01000 1000")))]:
            with self.subTest(missing=missing):
                self.setUp()
                events, result = self.complete(held=False, **changed)
                control = events[3]
                self.assertEqual({k for k in access.TERMS if k not in control}, missing)
                self.assertEqual(control["unknown"], ",".join(sorted(missing)))
                self.assertFalse(any(control.get(k) is False for k in access.TERMS))
                self.assertEqual((result["status"], result["confirmed"]), ("violated", 0))
                self.assertEqual([f["reason"] for f in result["history"]["violations"]], ["unfulfilled"])
                for term in missing:
                    self.assertEqual(result["terms"][term], dict(held=0, failed=0, unknown=1))
                    forged = deepcopy(events)
                    forged[3][term] = True
                    with self.assertRaisesRegex(ValueError, "disagree"):
                        access.replay(self.spec, forged)
                hidden = deepcopy(events)
                hidden[3]["unknown"] = ""
                with self.assertRaisesRegex(ValueError, "disagree"):
                    access.replay(self.spec, hidden)

    def test_one_contrary_reading_outweighs_a_missing_one(self):
        events, result = self.complete(held=False, reply=answer(boot=OTHER), namespace=None)
        self.assertIs(events[3]["state_preserved"], False)
        self.assertEqual(events[3]["unknown"], "")
        self.assertEqual(result["terms"]["state_preserved"]["failed"], 1)

    def test_reply_fields_must_hash_to_the_recorded_answer(self):
        events, _ = self.complete()
        for field, value in (("uid", 0), ("boot", OTHER), ("echo", OTHER)):
            bad = deepcopy(events)
            bad[3][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                access.replay(self.spec, bad)
        partial = deepcopy(events)
        del partial[3]["gid"], partial[3]["rights_preserved"]
        partial[3]["unknown"] = "rights_preserved"
        with self.assertRaisesRegex(ValueError, "disagree"):
            access.replay(self.spec, partial)

    def test_unmeasured_or_foreign_peer_opens_no_duty(self):
        for peer in (None, OWNER+1):
            with self.subTest(peer=peer):
                self.setUp()
                a = self.access
                self.assertFalse(a.begin(REQUEST, 10000, 20000, peer))
                a.disconnect(REQUEST, -1, 5_000_000)
                result = a.finish()
                events = facts(self.directory)
                self.assertEqual(events[1].get("authenticated"), None if peer is None else False)
                self.assertEqual([e["kind"] for e in events], ["open", "owner_request", "refused",
                                                               "disconnect", "close"])
                # Nothing was promised to this peer, so nothing was shown either.
                self.assertEqual((result["status"], result["coverage"], result["requests"]),
                                 ("unknown", "unexercised", 1))
                self.assertEqual(result, access.replay(self.spec, events))
                forged = deepcopy(events)
                forged[1]["authenticated"] = True
                with self.assertRaises(ValueError):
                    access.replay(self.spec, forged)

    def test_published_recordings_are_marked_as_unmeasured(self):
        for name, status in (("parallel", "met"), ("late", "violated")):
            result = access.verify(PUBLISHED/name, self.spec)
            self.assertEqual(result["status"], status)
            self.assertNotIn("terms", result)
        events = facts(PUBLISHED/"parallel")
        self.assertNotIn("owner_uid", events[0])
        measured = deepcopy(events)
        measured[0].update(owner_uid=OWNER, uid=1000, gid=1000)
        with self.assertRaises(ValueError):
            access.replay(self.spec, measured)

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
            a = access.Access(Path(tmp), Mock(), self.spec, WORLD, 1, OWNER)
            self.assertFalse(a.begin(REQUEST, 10000, 20000, OWNER))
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
            self.access.begin(REQUEST, 10000, 20000, OWNER)


class Witnesses(unittest.TestCase):
    """Drive the console's acknowledgement with a real socket and a real tree."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.spec = json.loads(SPEC.read_text())
        self.tree = Tree(b"image")
        console.mark(self.tree, WORLD)
        self.provider = SimpleNamespace(tasks={}, reserve_hart=None, launch=self.launch)
        self.cwd = self.tree.home
        here, there = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(here.close)
        self.addCleanup(there.close)
        self.console = console.Console(here, Mock())
        self.access = access.Access(self.directory, Mock(), self.spec, WORLD, 5000, os.geteuid())

    def launch(self, argv, env, console):
        console.pid = 7
        self.provider.tasks[7] = SimpleNamespace(cwd=self.cwd)

    def attempt(self, reply=None, **ack):
        c = self.console
        hello = dict(action="open", world=WORLD, request=REQUEST, start=time.monotonic_ns(), command="true")
        self.assertTrue(c.start(encode(hello).encode(), self.access, self.provider, []))
        reply = answer() if reply is None else reply
        c.write(reply, False)
        self.assertEqual(c.pending, b"p"+reply)
        c.pending = b""
        ack = dict(dict(proof=access.proof_digest(reply), client_ns=time.monotonic_ns()), **ack)
        try:
            c.acknowledge(encode(ack).encode(), self.access, self.provider)
        finally:
            self.access.disconnect(REQUEST, 0 if c.confirmed else -1, time.monotonic_ns())
            self.result = self.access.finish()
            self.events = facts(self.directory)
            self.assertEqual(self.result, access.replay(self.spec, self.events))
        return self.events[3]

    def refused(self, **changes):
        with self.assertRaisesRegex(ValueError, "Control not confirmed"):
            self.attempt(**changes)
        self.assertFalse(self.console.confirmed)
        self.assertEqual(self.console.go, b"")
        self.assertEqual((self.result["status"], self.result["confirmed"]), ("violated", 0))
        return self.events[3]

    def test_control_releases_the_command(self):
        control = self.attempt()
        self.assertEqual((control["peer_uid"], control["namespace"], control["boot"], control["unknown"]),
                         (os.geteuid(), WORLD, WORLD, ""))
        self.assertEqual(self.events[1]["peer_uid"], os.geteuid())
        self.assertEqual(self.console.go, b"ok\n")
        self.assertEqual((self.result["status"], self.result["confirmed"]), ("met", 1))

    def test_process_in_another_namespace(self):
        rebuilt = Tree(b"image")
        console.mark(rebuilt, OTHER)
        self.cwd = rebuilt.home
        control = self.refused()
        self.assertEqual((control["namespace"], control["state_preserved"]), (OTHER, False))
        # The guest's own reading still named this boot. The two witnesses differ.
        self.assertEqual(control["boot"], WORLD)

    def test_namespace_without_a_marker_or_a_process(self):
        self.cwd = Tree(b"image").home
        control = self.refused()
        self.assertEqual(control["unknown"], "state_preserved")
        self.assertNotIn("namespace", control)
        self.assertIsNone(console.namespace(self.provider, 99))
        self.assertEqual(console.namespace(self.provider, 7), None)

    def test_guest_reports_another_boot_or_other_rights(self):
        for reply, term in ((answer(boot=OTHER), "state_preserved"), (answer(uid=0, gid=0), "rights_preserved")):
            with self.subTest(term=term):
                self.setUp()
                self.assertIs(self.refused(reply=reply)[term], False)

    def test_receiver_acknowledged_another_answer(self):
        self.assertIs(self.refused(proof="f"*64)["fresh"], False)
        self.setUp()
        control = self.refused(proof=5)
        self.assertEqual(control["unknown"], "fresh")

    def test_peer_credential_is_read_again_at_confirmation(self):
        real = console.peer_uid
        readings = iter([os.geteuid(), os.geteuid()+1])
        with patch.object(console, "peer_uid", lambda sock: next(readings)):
            control = self.refused()
        self.assertEqual(real(self.console.sock), os.geteuid())
        self.assertIs(control["authorized"], False)
        self.assertEqual(self.result["history"]["violations"][0]["rule"], "unauthorized access")

    def test_unreadable_peer_credential_is_unknown(self):
        readings = iter([os.geteuid(), None])
        with patch.object(console, "peer_uid", lambda sock: next(readings)):
            control = self.refused()
        self.assertEqual(control["unknown"], "authorized")
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as unconnected:
            unconnected.close()
            self.assertIsNone(console.peer_uid(unconnected))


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
        self.assertEqual(result["terms"], dict.fromkeys(access.TERMS, dict(held=2, failed=0, unknown=0)))
        controls = [e for e in facts(self.d) if e["kind"] == "control"]
        for control in controls:
            # Guest code, the supervisor and the host kernel each reported separately.
            readings = ("boot", "namespace", "uid", "gid", "peer_uid", "unknown")
            self.assertEqual({k: control[k] for k in readings},
                             dict(boot=self.world, namespace=self.world, uid=1000, gid=1000,
                                  peer_uid=os.geteuid(), unknown=""))
            self.assertEqual((control["echo"], control["receipt"]), (control["request"], control["proof"]))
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
