"""Owner intent, delegated authority, and the pinned Unix boundary."""
from copy import deepcopy
import errno
import json
import mmap
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest

from harness.contract import Mission
from harness.elf import ElfImage, PF_R, PF_W, PF_X
from harness.history import History, evaluate, matches, parse
from harness.physical_media import RAM_BASE
from harness.worlds.unix.identity import IMAGE_HASH, check_spec, replay, verify
from harness.worlds.unix.machine import (BANK, GATE, LEAF_BASE, PAGE, RELAY, ROOT,
                                         Memory, code_pages, expected_text)
from harness.worlds.unix.provider import Provider
from tests.test_elf import make_elf

CONTRACTS = ROOT / "contracts"
PIN = CONTRACTS / "busybox.json"
RECEIPTS = ROOT / "bench/results/history/busybox"
OPEN, CLOSE = dict(kind="open"), dict(kind="close")
LOSS = dict(kind="retire", intact=False, instance=7)
REPAIR = dict(kind="repair", actor="controller", instance=7)
PROOF = dict(kind="verified", intact=True, instance=7)


def start(spec):
    h = History(spec)
    h.record(OPEN)
    return h


def facts(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.pin = json.loads(PIN.read_text())
        self.inspect = json.loads((CONTRACTS / "inspection.json").read_text())

    def test_question_neither_advances_nor_authorizes_itself(self):
        h = start(self.pin)
        h.record(dict(kind="unexpected_result"))
        snapshot = h.summary()
        self.assertEqual(h.decide(REPAIR), "unspecified")
        self.assertEqual(h.decide(dict(REPAIR, kind="substitute")), "forbidden")
        self.assertEqual(h.decide(dict(kind="image", actor="loader", format="elf",
                                       sha256=IMAGE_HASH)), "permitted")
        self.assertEqual(snapshot, h.summary())
        h.record(REPAIR)
        self.assertEqual(h.summary()["violations"][0]["reason"], "no grant")

    def test_forbidden_takes_precedence_and_prior_failure_survives_loss(self):
        self.pin["allow"]["override"] = dict(kind="substitute", actor="controller")
        h = start(self.pin)
        action = dict(REPAIR, kind="substitute")
        self.assertEqual(h.decide(action), "forbidden")
        h.record(action)
        h.record(LOSS)
        self.assertEqual(h.decide(action), "outside")
        h.record(CLOSE)
        self.assertEqual(h.summary()["status"], "violated")
        self.assertEqual(h.summary()["assumptions_lost"][0]["at"], 3)

    def test_only_an_observation_can_end_an_assumption(self):
        h = start(self.pin)
        h.record(dict(LOSS, actor="controller"))
        self.assertEqual(h.summary()["status"], "violated")
        self.assertFalse(h.summary()["assumptions_lost"])

    def test_same_surprise_under_different_contracts(self):
        events = facts(CONTRACTS / "mismatch.jsonl")
        self.assertEqual(evaluate(self.pin, events)["status"], "outside")
        self.assertEqual(evaluate(self.inspect, events)["status"], "pending")
        self.assertEqual(evaluate(self.inspect, events + [CLOSE])["status"], "violated")
        self.assertEqual(evaluate(self.inspect, events + [PROOF, CLOSE])["status"], "met")

    def test_discretion_follows_exact_obligation_and_cannot_self_certify(self):
        h = start(self.inspect)
        self.assertEqual(h.decide(REPAIR), "unspecified")
        h.record(LOSS)
        self.assertEqual(h.decide(REPAIR), "permitted")
        self.assertEqual(h.decide(dict(REPAIR, instance=8)), "unspecified")
        h.record(REPAIR)
        h.record(dict(PROOF, instance=8))
        self.assertEqual(h.summary()["status"], "pending")
        h.record(PROOF)
        self.assertEqual(h.decide(REPAIR), "unspecified")
        h.record(CLOSE)
        self.assertEqual(h.summary()["status"], "met")

    def test_duplicate_requests_need_separate_responses_and_typed_keys(self):
        h = start(self.inspect)
        for instance in [7, 7, True]:
            h.record(dict(LOSS, instance=instance))
        h.record(PROOF)
        h.record(dict(PROOF, instance=1))
        h.record(CLOSE)
        self.assertEqual([v["opened"] for v in h.summary()["violations"]], [3, 4])
        self.assertFalse(matches(OPEN, dict(kind="open", extra={"not": 2})))

    def test_owner_access_requires_fresh_control_of_the_same_world(self):
        spec = json.loads((CONTRACTS / "owner-access.json").read_text())
        events = facts(CONTRACTS / "owner-access.jsonl")
        self.assertEqual(evaluate(spec, events)["status"], "met")
        h = History(spec)
        offer, evidence = events[-3:-1]
        for e in events[:-3]:
            h.record(e)
        self.assertEqual(h.decide(offer), "permitted")
        self.assertEqual(h.decide(dict(offer, kind="restore")), "forbidden")
        for changes in [dict(owner="bob"), dict(world="w2"), dict(request=2)]:
            self.assertEqual(h.decide(dict(offer, **changes)), "unspecified")
            h.record(dict(evidence, **changes))
        for field in ("fresh", "state_preserved", "rights_preserved"):
            h.record(dict(evidence, **{field: False}))
        self.assertEqual(h.summary()["status"], "pending")
        h.record(dict(kind="owner_timeout"))
        h.record(evidence)
        self.assertFalse(h.summary()["pending"])
        self.assertEqual(h.summary()["status"], "violated")
        self.assertEqual(h.decide(offer), "unspecified")

    def test_deadline_is_exclusive_and_late_success_does_not_erase_failure(self):
        self.inspect["require"]["verify"]["before"] = PROOF
        h = start(self.inspect)
        for event in [LOSS, PROOF, PROOF, CLOSE]:
            h.record(event)
        self.assertEqual(h.summary()["violations"][0]["reason"], "deadline")

    def test_correlated_facts_and_single_session(self):
        h = History(self.inspect)
        self.assertEqual(h.summary()["status"], "unstarted")
        with self.assertRaises(ValueError):
            h.record(CLOSE)
        h.record(OPEN)
        for event in [OPEN, dict(kind="retire", intact=False), dict(kind="x", data=[]),
                      dict(kind="close", actor="worker"), dict(kind="x", actor=" ")]:
            with self.assertRaises(ValueError):
                h.record(event)
        self.assertEqual(h.summary()["events"], 1)
        h.record(CLOSE)
        with self.assertRaises(ValueError):
            h.record(LOSS)
        with self.assertRaises(ValueError):
            h.decide(REPAIR)

    def test_invalid_rules_and_owner_copy(self):
        with self.assertRaises(ValueError):
            parse('{"name":1,"name":2}')
        with self.assertRaises(ValueError):
            check_spec(dict(self.pin, forbid={"typo": dict(kind="imgae")}))
        with self.assertRaises(ValueError):
            check_spec(dict(self.pin, forbid={"typo": dict(kind="image", sha25="oops")}))
        spec = self.inspect
        h = History(spec)
        spec["require"].clear()
        self.assertIn("verify", h.spec["require"])
        for bad in [spec, dict(self.pin, extra=True), dict(self.pin, allow={"foo": OPEN}),
                    dict(self.pin, assumptions={"x": REPAIR}),
                    dict(self.pin, require={"bad": dict(after=OPEN, expect={}, same="")})]:
            with self.assertRaises(ValueError):
                History(bad)

    def test_evidence_bridge_separates_outside_from_negative_grade(self):
        for events, status in [([CLOSE], "failed"), ([LOSS, CLOSE], "unknown"),
                               (facts(RECEIPTS / "history.jsonl")[1:], "met")]:
            h = start(self.pin)
            check = dict(scope="live", coverage="every", sources=[h.digest],
                         metric="accepted", op="==", target=True)
            with Mission(":memory:", dict(goal="One session", checks=dict(outcome=check))) as mission:
                ticket = mission.prepare(mission.takeover(), 0, "version", "Expect acceptance")
                mission.reconcile(ticket, "version", "Confirmed")
                with self.assertRaises(ValueError):
                    h.report(mission, 1, scope="live")
                for event in events:
                    h.record(event)
                h.report(mission, 1, scope="live")
                self.assertEqual(mission.view()["status"], status)


class ImageTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads(PIN.read_text())

    def test_real_receipts_and_replay_check_the_owner_contract(self):
        result = verify(RECEIPTS, self.spec)
        self.assertEqual(result["status"], "met")
        self.assertEqual(result["events"], 40)
        with self.assertRaises(ValueError):
            verify(RECEIPTS, dict(self.spec, goal="Changed"))

    def test_machine_receipts_cannot_be_replaced_by_a_shorter_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)/"session"
            shutil.copytree(RECEIPTS, directory)
            path = directory / "history.jsonl"
            events = facts(path)
            path.write_text("".join(json.dumps(e)+"\n" for e in events if e["kind"] != "refused"))
            self.assertEqual(evaluate(self.spec, facts(path))["status"], "met")
            with self.assertRaises(ValueError):
                verify(directory, self.spec)

    def test_unix_shape_lifetimes_and_integrity(self):
        session = json.loads((RECEIPTS / "session.json").read_text())
        events = facts(RECEIPTS / "history.jsonl")
        for index, changes in [(1, dict(actor="another")), (1, dict(sha256="wrong")),
                               (2, dict(pid=True)), (2, dict(instance=99)), (3, dict(intact=False))]:
            bad = deepcopy(events)
            bad[index].update(changes)
            with self.assertRaises(ValueError):
                replay(self.spec, bad, session)
        with self.assertRaises(ValueError):
            replay(self.spec, events[:-1], session)
        events[3].update(text_sha256="0"*64, intact=False)
        self.assertEqual(replay(self.spec, events, session)["status"], "outside")

    def test_page_permissions_copy_and_observed_bit_change(self):
        image = ElfImage.parse(make_elf([dict(paddr=PAGE, data=b"abc", flags=PF_R | PF_X)],
                                        entry=PAGE))
        pages = code_pages(image)
        with mmap.mmap(-1, 0x4000000 + 2*BANK) as ram:
            memory = SimpleNamespace(map=ram, write_u64=lambda a, v: struct.pack_into("<Q", ram, a-RAM_BASE, v))
            first = Memory(memory, 0, code=pages)
            second = Memory(memory, 1, code=pages)
            first.load(image, ["test"], [])
            second.copy_from(first)
            for i, task in enumerate((first, second)):
                entries = struct.unpack_from("<3Q", ram, LEAF_BASE-RAM_BASE+i*8*PAGE)
                self.assertEqual([e & 0xff for e in entries], [0, 0xdb, 0xd7])
                self.assertEqual(task.text_digest(), expected_text(image, pages))
                with self.assertRaises(OSError) as exc:
                    task.write(2*PAGE-1, b"ab")
                self.assertEqual(exc.exception.errno, errno.EFAULT)
                task.write(2*PAGE, b"d")
            ram[second.offset+PAGE] ^= 1
            self.assertNotEqual(first.text_digest(), second.text_digest())

    def test_writable_executable_overlap_and_new_exec_mappings_refused(self):
        image = ElfImage.parse(make_elf([dict(paddr=PAGE, data=b"x", flags=PF_X | PF_W)],
                                        entry=PAGE))
        with self.assertRaises(ValueError):
            code_pages(image)
        task = SimpleNamespace(mem=None, frame=[0]*68)
        task.frame[15] = 4
        for task.frame[20] in (222, 226):
            with self.assertRaises(OSError) as exc:
                Provider.syscall(SimpleNamespace(contract=True), task)
            self.assertEqual(exc.exception.errno, errno.EACCES)

    def test_evolution_is_incompatible_before_launch(self):
        result = subprocess.run([str(ROOT / "positron"), "world", "unix", "--contract", str(PIN),
                                 "--policy", "optimistic"], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn("excludes", result.stderr)


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(GATE.exists() and RELAY.exists() and shutil.which("qemu-system-riscv64")
                     and (ROOT / "build/cache/busybox-riscv64").exists(), "cache the Unix world first")
class PinnedBootTests(unittest.TestCase):
    def session(self, command, spec, expected):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name)/"session"
        spec_path = Path(tmp.name)/"owner.json"
        spec_path.write_text(json.dumps(spec))
        result = subprocess.run([str(ROOT / "positron"), "world", "unix", "--workdir", str(directory),
                                 "--contract", str(spec_path), "--command", command],
                                capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=35)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result, directory

    def test_pipeline_copy_refusal_and_script_as_data(self):
        spec = json.loads(PIN.read_text())
        result, directory = self.session((CONTRACTS/"busybox.commands").read_text(), spec, 0)
        self.assertEqual(result.stdout.splitlines(), ["500", "499", "498", "copy",
                         "changed-status=126", "status=126", "script", "done"])
        self.assertEqual(verify(directory, spec)["status"], "met")
        events = facts(directory/"history.jsonl")
        self.assertEqual([e["reason"] for e in events if e["kind"] == "refused"], ["identity", "size"])

    def test_rename_depends_on_directory_rights(self):
        spec = json.loads(PIN.read_text())
        result, directory = self.session(
            'cd /etc && mv passwd passwd1; echo status=$?; cd "$HOME"; '
            'echo record > passwd; mv passwd passwd1; cat passwd1', spec, 0)
        self.assertEqual(result.stdout, "status=1\nrecord\n")
        self.assertIn("Permission denied", result.stderr)
        self.assertEqual(verify(directory, spec)["status"], "met")

    def test_no_initial_grant_no_shell(self):
        spec = dict(json.loads(PIN.read_text()), allow={})
        result, directory = self.session("echo impossible", spec, 125)
        self.assertFalse(result.stdout)
        events = facts(directory/"history.jsonl")
        self.assertEqual(events[-1]["reason"], "unspecified")
        self.assertFalse(evaluate(spec, events)["closed"])

    def test_guest_status_is_independent_of_owner_verdict(self):
        spec = json.loads(PIN.read_text())
        result, directory = self.session("sleep 0.02 & wait; echo waited; exit 12", spec, 12)
        self.assertEqual(result.stdout, "waited\n")
        self.assertEqual(verify(directory, spec)["status"], "met")
        spec["forbid"]["nonzero"] = dict(kind="close", exit_status={"not": 0})
        _, directory = self.session("exit 12", spec, 125)
        self.assertEqual(verify(directory, spec)["status"], "violated")
