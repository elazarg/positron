"""The hosted x86 world on the real operator image in QEMU.

These boot `build/x86/link`. They take about a minute together under TCG.
A trial whose fixture misses its window scores unknown. Such a trial is run
once more, and a second unknown fails the test with the scorer's reasons:
a slow host can make a test fail here, and cannot make it pass.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from bench import x86_world as bench, x86_world_score as score
from harness import x86_boot, x86_console as console, x86_host, x86_lan as lan, x86_operator as op
from harness import x86_relay as relay, x86_world as world
from tools import build_x86

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(shutil.which("qemu-system-x86_64") and
                     all((x86_boot.OVMF / f"OVMF_{n}_4M.fd").is_file() for n in ("CODE", "VARS")) and
                     (build_x86.OUTPUT / "link/manifest.json").is_file(), "Build x86-link and install OVMF")
class Hosted(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="x86-world-test-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.image = build_x86.verified_image(True)

    def machine(self, keyboard):
        work = self.dir / "vm"
        record = x86_host.start(self.image, work, "tcg", keyboard=keyboard, lifetime=180)
        self.addCleanup(x86_host.stop, work)
        self.assertTrue(record["alive"])
        return work

    def test_machine_outlives_two_uart_relays_and_a_third_settles_their_receipts(self):
        work = self.machine(keyboard=False)
        journal = self.dir / "relay.jsonl"

        def attach(name):
            port = x86_host.serial(work)
            self.addCleanup(port.close)
            lines, damaged = relay.Journal.load(journal)
            return port, relay.Gate.attach(port, lines, damaged=damaged, durable=relay.Journal(journal), name=name)

        port, first = attach("r1")
        session = first.state["session"]
        self.assertEqual(first.state, dict(session=session, next=1, last="boot", state="ready", value=43))
        self.assertEqual(first.submit("add 8")["reply"]["value"], 51)
        # The relay dies after writing its intent and half a code.
        first.ledger.dispatch(2, "add 7", op.expected(first.state, "add 7"))
        port.sendall(b"!" + op.code(session, 2, "add 7")[:5].encode())
        port.close()

        port, second = attach("r2")
        self.assertEqual([(r["sequence"], r["outcome"]) for r in second.resolved], [(2, "withdrawn")])
        self.assertEqual((second.state["next"], second.state["value"]), (2, 51))
        self.assertEqual(second.ledger.records[1]["reply"]["value"], 51)     # from the journal, not the gate
        self.assertEqual(second.submit("load x 2 mul")["outcome"], "committed")
        # This one dies after the gate ran a whole command and before reading the answer.
        second.ledger.dispatch(3, "run", op.expected(second.state, "run"))
        port.sendall(b"!" + op.code(session, 3, "run").encode() + b"\n")
        time.sleep(.5)
        port.close()

        port, third = attach("r3")
        self.assertEqual([(r["sequence"], r["outcome"]) for r in third.resolved], [(3, "committed")])
        self.assertEqual((third.state["next"], third.state["value"], third.state["program"]), (4, 102, "x 2 mul"))
        self.assertIn("read back by its successor", third.ledger.records[3]["missing"][0])
        self.assertEqual(third.ledger.open(), [])
        # This one hangs up in the same instant it sends. The emulator may or may not deliver
        # the bytes. Whichever happened, the successor's receipt must say what the gate did.
        third.ledger.dispatch(4, "add 1", op.expected(third.state, "add 1"))
        port.sendall(b"!" + op.code(session, 4, "add 1").encode() + b"\n")
        port.close()

        port, fourth = attach("r4")
        applied = fourth.state["next"] == 5
        self.assertEqual([(r["sequence"], r["outcome"]) for r in fourth.resolved],
                         [(4, "committed" if applied else "withdrawn")])
        self.assertEqual(fourth.state["value"], 103 if applied else 102)
        if not applied:
            self.assertEqual(fourth.submit("add 1")["reply"]["value"], 103)
        self.assertEqual(fourth.ledger.gaps_before(fourth.state["next"]), [])
        self.assertTrue(x86_host.status(work)["alive"])
        self.assertTrue(x86_host.stop(work))
        self.assertFalse(x86_host.status(work)["alive"])

    def test_uart_relay_process_is_killed_and_its_successor_answers_for_both(self):
        work = self.machine(keyboard=False)
        journal, key = self.dir / "relay.jsonl", self.dir / "key"
        lan.make_key(key)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]

        def serve():
            process = subprocess.Popen(
                [sys.executable, "-m", "harness.x86_relay", "--attach", str(work), "--journal", str(journal),
                 "--key", str(key), "--port", str(port)],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            deadline = time.monotonic() + 30
            while True:
                try:
                    channel = lan.connect("127.0.0.1", port, lan.load_key(key), 5)
                    self.addCleanup(channel.close)
                    return process, channel, op.check(channel.recv())
                except OSError:
                    if process.poll() is not None or time.monotonic() > deadline:
                        raise
                    time.sleep(.1)

        first, channel, state = serve()
        session = state["session"]
        self.assertEqual(op.transact(channel, state, "add 8")["value"], 51)
        first.kill()
        first.wait()
        channel.close()

        second, channel, state = serve()
        self.assertEqual((state["session"], state["next"], state["value"]), (session, 2, 51))
        receipt = op.inquire(channel, session, 1)["receipt"]       # made by a process that no longer exists
        self.assertEqual((receipt["command"], receipt["outcome"], receipt["reply"]["value"]),
                         ("add 8", "committed", 51))
        self.assertEqual(op.transact(channel, state, "add 1")["value"], 52)
        self.assertEqual(sorted({line["relay"] for line in relay.Journal.load(journal)[0]}),
                         sorted({f"relay-{first.pid}", f"relay-{second.pid}"}))
        second.kill()
        self.assertTrue(x86_host.status(work)["alive"])

    def test_keyboard_relay_successors_read_the_display_and_never_assume(self):
        work = self.machine(keyboard=True)
        journal = self.dir / "relay.jsonl"
        person = console.Console(work, "client")
        self.addCleanup(person.close)

        def attach(name):
            gate, _, record = console.attach(work, journal, name)
            self.addCleanup(gate.console.close)
            return gate, record

        first, record = attach("r1")
        session = first.state["session"]
        self.assertEqual((record["gap"], first.observation()["input"], first.resident), (None, None, "none"))
        person.press("2")
        first.wait(lambda s: s["entry"] == "2")
        self.assertEqual(first.submit("add 16", "input")["reply"]["value"], 59)
        # Dies with the held key and three digits of its code in the gate's entry field.
        person.press("3")
        first.wait(lambda s: s["entry"] == "3")
        first.refresh()
        digits = op.code(session, 2, "xor 3")
        first.ledger.dispatch(2, "xor 3", first._predict("xor 3"), origin="input", key="3")
        first.console.press(digits[1:4])
        first.console.close()

        second, record = attach("r2")
        self.assertEqual(record["found"]["entry"], digits[:4])
        self.assertEqual([(r["sequence"], r["outcome"]) for r in record["resolved"]], [(2, "withdrawn")])
        self.assertEqual((second.observation()["input"], second.state["next"]), ("3", 2))
        self.assertGreater(record["gap"]["to"], record["gap"]["from"])
        self.assertEqual(second.submit("xor 3", "input")["reply"]["value"], 56)
        # Dies after Enter, before it read the result of a load the display will never spell out.
        person.press("7")
        second.wait(lambda s: s["entry"] == "7")
        second.refresh()
        text = "load " + world.BOOST
        second.ledger.dispatch(3, text, second._predict(text), origin="input", key="7")
        second.console.press(op.code(session, 3, text)[1:] + "\n")
        second.console.close()

        third, record = attach("r3")
        self.assertEqual([(r["sequence"], r["outcome"]) for r in record["resolved"]], [(3, "committed")])
        self.assertEqual((third.resident, third.program, third.state["state"]), ("known", world.BOOST, "loaded"))
        person.press("8")
        third.wait(lambda s: s["entry"] == "8")
        self.assertEqual(third.submit("run", "input")["reply"]["value"], world.step(56, world.BOOST, "8")["value"])
        # The person's own reading of the display agrees with the relay's receipts.
        shown = person.read()
        self.assertEqual((shown["next"], shown["value"], shown["last"], shown["state"]), (5, 96, "run", "returned"))
        final = {seq: r["outcome"] for (_, seq), r in score.receipts(relay.Journal.load(journal)[0]).items()}
        self.assertEqual(final, {1: "committed", 2: "committed", 3: "committed", 4: "committed"})

    def test_command_a_successor_cannot_account_for_stays_unknown_and_blocks_the_next(self):
        work = self.machine(keyboard=True)
        journal = self.dir / "relay.jsonl"
        person = console.Console(work, "client")
        self.addCleanup(person.close)
        first, _, _ = console.attach(work, journal, "r1")
        session = first.state["session"]
        person.press("2")
        first.wait(lambda s: s["entry"] == "2")
        first.refresh()
        first.ledger.dispatch(1, "add 16", first._predict("add 16"), origin="input", key="2")
        first.console.press(op.code(session, 1, "add 16")[1:] + "\n")
        first.wait(lambda s: s["next"] == 2)
        first.console.close()
        # With no relay attached, someone at the keyboard enters a whole code of their own.
        person.press(op.code(session, 2, "set 7") + "\n")

        second, _, record = console.attach(work, journal, "r2")
        self.addCleanup(second.console.close)
        self.assertEqual((second.state["next"], second.state["value"]), (3, 7))
        self.assertEqual([(r["sequence"], r["outcome"]) for r in record["resolved"]], [(1, "unknown")])
        self.assertEqual(record["unsettled"], [1])
        answer = second.ledger.answer(dict(session=session, receipt=1), second.state)
        self.assertEqual(op.check_receipt(answer, session, 1)["receipt"]["outcome"], "unknown")
        self.assertIn("no receipt for it reached",
                      second.ledger.answer(dict(session=session, receipt=2), second.state)["reason"])
        person.press("2")
        second.wait(lambda s: s["entry"] == "2")
        with self.assertRaises(RuntimeError):       # it will not act on a world it cannot account for
            second.submit("add 16", "input")
        shown = person.read()
        self.assertEqual((shown["next"], shown["value"], shown["entry"]), (3, 7, "2"))

    def test_keys_with_no_meaning_are_rejected_on_the_display_and_later_keys_still_work(self):
        with tempfile.TemporaryDirectory(prefix="x86-world-") as scratch:
            session = bench.Session(self.image, "tcg", self.dir / "void", scratch)
            try:
                session.relay("r1")
                session.worker("w1")
                session.play("982378")      # 9 means nothing; 8 means nothing until 7 has loaded a program
            finally:
                session.close()
            records = session.evidence()
        result = score.healthy(records)
        self.assertEqual((result["verdict"], result["reasons"]), ("pass", []))
        # The second rejection changes nothing on a display that already says CODE REJECTED. The
        # client may see the key held, or may only record that it was gone half a second later.
        seen = score.analyse(records["client"])
        self.assertEqual([(p["key"], p["valid"], p["outcome"]) for p in seen["presses"]],
                         [("9", False, "rejected"), ("8", False, "rejected"), ("2", True, "applied"),
                          ("3", True, "applied"), ("7", True, "applied"), ("8", True, "applied")])
        self.assertEqual([r["keys"] for r in records["relay"] if r["type"] == "void"], ["9", "8"])
        final = score.receipts(records["relay"])
        self.assertEqual([(seq, r["command"], r["outcome"]) for (_, seq), r in sorted(final.items())],
                         [(1, "add 16", "committed"), (2, "xor 3", "committed"),
                          (3, "load " + world.BOOST, "committed"), (4, "run", "committed")])

    def scored(self, name):
        for attempt in range(2):
            report = bench.trial(self.image, "tcg", name, self.dir / f"{name}-{attempt}", attempt)
            if report["verdict"] != "unknown" or report["expected"] == "unknown":
                break
        self.assertEqual(report["verdict"], report["expected"], report["reasons"])
        self.assertIsNone(report["supervisor_problem"])
        return report

    def test_relay_killed_inside_a_command_and_the_world_continues(self):
        report = self.scored("relay")
        self.assertEqual((report["continuity"]["lost_inputs"], report["continuity"]["repeated_inputs"],
                          report["continuity"]["interventions"], report["continuity"]["sessions"]), (0, 0, 0, 1))
        self.assertEqual(report["measures"]["replaced"], 1)
        self.assertEqual(report["coverage"]["unobserved"], [])

    def test_stopped_worker_is_replaced_and_its_late_answer_changes_nothing(self):
        report = self.scored("worker-late")
        self.assertEqual((report["measures"]["replaced"], report["measures"]["late_replies"]), (1, 1))
        self.assertEqual((report["continuity"]["lost_inputs"], report["continuity"]["repeated_inputs"]), (0, 0))

    def test_faulty_successor_that_repeats_a_command_is_caught_by_the_client(self):
        report = self.scored("control-repeat")
        self.assertEqual(report["continuity"]["repeated_inputs"], 1)

    def test_disconnect_holds_one_key_drops_type_ahead_and_reports_both(self):
        report = self.scored("disconnect-relay")
        measures = report["measures"]
        self.assertEqual((measures["outages"], measures["reported"], measures["held"], measures["dropped_typeahead"]),
                         (1, 1, 1, 1))


if __name__ == "__main__":
    unittest.main()
