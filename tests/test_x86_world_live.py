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
import tempfile
import time
import unittest

from bench import x86_world as bench, x86_world_score as score
from harness import x86_boot, x86_console as console, x86_host, x86_operator as op
from harness import x86_relay as relay, x86_world as world
from tools import build_x86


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
