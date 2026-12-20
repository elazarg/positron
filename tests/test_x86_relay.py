"""Drive the relay against a model of the gate's UART, without QEMU."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import os
import socket
import threading
import time
import unittest
from unittest.mock import patch

from harness import x86_lan as lan, x86_operator as op, x86_program as program, x86_relay as relay

LOCAL = "127.0.0.1"
SESSION = "5eed1234"


def render(state):
    """The UART record gate/x86/link.c prints for a state."""
    text = "@%s%04x%x%x%016x" % (state["session"], state["next"], op.OPS.index(state["last"]),
                                 op.STATES.index(state["state"]), state["value"])
    if "program" in state:
        text += ":" + program.encode(state["program"])
    return text.encode() + b"\n"


class FakeGate(threading.Thread):
    """What the relay can see of the gate: `?` reads state, `!digits` submits one code.

    Accepted commands follow the same Python model the relay predicts with, so
    these tests are about the relay's bookkeeping and not about gate semantics.
    A parked gate has halted and answers nothing, as on the real machine.
    """

    def __init__(self):
        super().__init__(daemon=True)
        self.port, self._wire = socket.socketpair()
        self.state = dict(session=SESSION, next=1, last="boot", state="ready", value=43)
        self.accepted = []      # every command the gate executed, in order
        self.submitted = 0      # every code it received, accepted or not
        self.mute = set()       # commands whose reply is withheld after they take effect
        self.refuse = set()     # commands answered with CODE REJECTED although the code is right

    def run(self):
        self._wire.sendall(b"\n" + render(self.state))
        pending = None
        while True:
            try:
                data = self._wire.recv(4096)
            except OSError:
                return
            if not data:
                return
            for ch in data.decode("ascii"):
                if self.state["state"] == "parked":
                    continue
                if ch == "?":
                    pending = None
                    self._wire.sendall(render(self.state))
                elif ch == "!":
                    pending = ""
                elif pending is not None and ch == "\n":
                    self.submit(pending)
                    pending = None
                elif pending is not None:
                    pending += ch

    def submit(self, digits):
        self.submitted += 1
        text = None
        if len(digits) >= 8 and digits.isdecimal():
            kind, operand = divmod(int(digits[:4]), 1000)
            try:
                text = {1: f"set {operand}", 2: f"add {operand}", 3: f"xor {operand}", 4: "fault",
                        5: "spin", 6: "park", 8: "run"}.get(kind) or "load " + program.decode(digits[4:-4])
                if op.code(self.state["session"], self.state["next"], text) != digits:
                    text = None
                else:
                    after = op.expected(self.state, text)
            except ValueError:
                text = None
        if text is None or text in self.refuse:
            self.state = dict(self.state, state="rejected")
        else:
            self.state = after
            self.accepted.append(text)
            if text in self.mute:
                return
        self._wire.sendall(render(self.state))


class Rig:
    """One fake gate, one relay thread and a loopback listener."""

    def __init__(self, test, observe=None, **options):
        self.fake = FakeGate()
        self.fake.start()
        test.addCleanup(self.fake.port.close)
        test.addCleanup(self.fake._wire.close)
        self.gate = relay.Gate(self.fake.port)
        self.key = os.urandom(32)
        self.listener = lan.listen(LOCAL, 0)
        test.addCleanup(self.listener.close)
        self.endpoint = self.listener.getsockname()
        self.stop = threading.Event()
        pool = ThreadPoolExecutor(1)
        test.addCleanup(pool.shutdown)
        test.addCleanup(self.stop.set)
        self.worker = pool.submit(relay.serve, self.listener, self.key, self.gate, observe, self.stop, **options)
        self.test = test
        self.ledger = self.gate.ledger

    def settle(self, sequence, limit=3):
        """Wait until the relay has finished handling one command, and return its receipt."""
        end = time.monotonic() + limit
        while time.monotonic() < end:
            record = self.ledger.records.get(sequence)
            if record and (record["acknowledgement"] != "not sent" or record["missing"]):
                return record
            time.sleep(.01)
        self.test.fail(f"The relay never finished sequence {sequence}")

    def connect(self, timeout=5):
        channel = lan.connect(*self.endpoint, self.key, timeout)
        self.test.addCleanup(channel.close)
        return channel, op.check(channel.recv())


class FakeGateModel(unittest.TestCase):
    def test_model_speaks_the_wire_format_the_relay_parses(self):
        fake = FakeGate()
        fake.start()
        self.addCleanup(fake.port.close)
        self.addCleanup(fake._wire.close)
        gate = relay.Gate(fake.port)
        for text in ("set 5", "load x 2 mul", "run", "fault", "spin"):
            gate.submit(text)
            gate.confirm()
        self.assertEqual((gate.state["value"], gate.state["program"]), (10, "x 2 mul"))
        fake.port.sendall(b"!" + op.code(SESSION, 1, "add 1").encode() + b"\n")
        self.assertEqual(gate.read(), dict(gate.state, state="rejected"))
        self.assertEqual((fake.submitted, len(fake.accepted)), (6, 5))


class Admission(unittest.TestCase):
    def test_stalled_strangers_do_not_delay_the_controller(self):
        rig = Rig(self)
        strangers = []
        for _ in range(3):
            stranger = socket.create_connection(rig.endpoint, timeout=2)
            self.addCleanup(stranger.close)
            strangers.append(stranger)
        half = socket.create_connection(rig.endpoint, timeout=2)
        self.addCleanup(half.close)
        half.sendall(b"x" * 10)
        start = time.monotonic()
        channel, state = rig.connect()
        state = op.transact(channel, state, "add 8")
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertEqual(state["value"], 51)
        # The strangers are still connected and still get nothing but the greeting.
        for stranger in strangers:
            self.assertTrue(stranger.recv(64).startswith(lan._MAGIC))
        self.assertEqual(rig.fake.accepted, ["add 8"])

    def test_many_strangers_are_capped_and_the_controller_still_gets_in(self):
        rig = Rig(self)
        strangers = []
        for _ in range(lan.PENDING + 4):
            stranger = socket.create_connection(rig.endpoint, timeout=2)
            self.addCleanup(stranger.close)
            self.assertTrue(lan._read(stranger, len(lan._MAGIC) + 32, lan._deadline(2)).startswith(lan._MAGIC))
            strangers.append(stranger)
        # The four oldest were closed at once to make room. The rest are held.
        for stranger in strangers[:4]:
            self.assertEqual(stranger.recv(1), b"")
        strangers[-1].settimeout(.2)
        with self.assertRaises(TimeoutError):
            strangers[-1].recv(1)
        start = time.monotonic()
        channel, state = rig.connect()
        self.assertEqual(op.transact(channel, state, "spin")["state"], "preempted")
        self.assertLess(time.monotonic() - start, 1.5)

    def test_wrong_key_is_turned_away_and_the_next_controller_is_served(self):
        rig = Rig(self)
        with self.assertRaises(OSError):
            lan.connect(*rig.endpoint, os.urandom(32), 2)
        channel, state = rig.connect()
        self.assertEqual(op.transact(channel, state, "fault")["state"], "fault")


def lose(result_of):
    """Make the relay's transport fail exactly when it sends the result of one command."""
    real = lan.Channel.send
    lost = []

    def send(channel, obj):
        if obj.get("last") == result_of and "command" not in obj and not lost:
            lost.append(obj)
            channel.close()
            raise ConnectionResetError("Connection lost before the result was written")
        return real(channel, obj)

    return patch.object(lan.Channel, "send", send)


class Receipts(unittest.TestCase):
    def test_control_complete_receipt_on_the_same_and_a_later_connection(self):
        seen = []
        rig = Rig(self, seen.append)
        channel, start = rig.connect()
        after = op.transact(channel, start, "add 8")
        expected = dict(record="found", receipt=dict(
            session=SESSION, sequence=1, command="add 8", outcome="committed", reply=after,
            acknowledgement="sent", missing=[]))
        self.assertEqual(op.inquire(channel, SESSION, 1), expected)
        channel.close()
        channel, state = rig.connect()
        self.assertEqual(state, after)
        self.assertEqual(op.inquire(channel, SESSION, 1), expected)
        self.assertEqual(seen, [after])
        self.assertEqual(rig.ledger.gaps(), [])
        self.assertEqual(relay.report(rig.ledger), [])

    def test_absence_is_stated_with_its_reason(self):
        rig = Rig(self)
        channel, state = rig.connect()
        state = op.transact(channel, state, "spin")
        unused = op.inquire(channel, SESSION, 2)
        self.assertEqual({k: unused[k] for k in ("record", "session", "sequence")},
                         dict(record="none", session=SESSION, sequence=2))
        self.assertIn("NEXT is 2", unused["reason"])
        other = op.inquire(channel, "0badc0de", 1)
        self.assertEqual(other["record"], "none")
        self.assertIn("different session", other["reason"])
        self.assertEqual(op.inquire(channel, SESSION, 9999)["record"], "none")
        # Asking changes nothing and the same connection still accepts work.
        self.assertEqual(op.transact(channel, state, "add 1")["value"], 44)
        self.assertEqual((rig.fake.submitted, rig.fake.accepted), (2, ["spin", "add 1"]))

    def test_malformed_queries_close_the_connection_and_touch_nothing(self):
        rig = Rig(self)
        for message in (dict(session=SESSION, receipt="1"), dict(session=SESSION, receipt=0),
                        dict(session=SESSION, receipt=10000), dict(session=SESSION, receipt=True),
                        dict(receipt=1), dict(session=SESSION, receipt=1, command="add 1", next=1),
                        dict(session=SESSION, confirm=1.0), dict(session=7, confirm=1)):
            with self.subTest(message=message):
                channel, state = rig.connect()
                channel.send(message)
                with self.assertRaises(ConnectionError):
                    channel.recv()
        self.assertEqual((rig.fake.submitted, rig.ledger.records), (0, {}))
        with self.assertRaises(ValueError):
            op.check_receipt(dict(record="found", receipt=dict(session=SESSION, sequence=1)), SESSION, 1)
        with self.assertRaises(ValueError):
            op.check_receipt(dict(record="none", session=SESSION, sequence=2, reason="x"), SESSION, 1)

    def test_observer_failure_after_an_update_is_not_a_disconnect(self):
        for failure in (OSError("No space left on device"), ValueError("bad record"), RuntimeError("observer bug")):
            with self.subTest(failure=type(failure).__name__):
                seen = []

                def observe(state):
                    if state["last"] == "add":
                        raise failure
                    seen.append(state)

                rig = Rig(self, observe)
                channel, state = rig.connect()
                # The controller still gets the result of the command the gate committed.
                after = op.transact(channel, state, "add 8")
                self.assertEqual(after["value"], 51)
                receipt = op.inquire(channel, SESSION, 1)["receipt"]
                self.assertEqual((receipt["outcome"], receipt["reply"], receipt["acknowledgement"]),
                                 ("committed", after, "sent"))
                self.assertEqual(receipt["missing"], [f"observer: {type(failure).__name__}: {failure}"])
                # Service continues on the same connection, and the gap stays on record.
                last = op.transact(channel, after, "fault")
                self.assertEqual(seen, [last])
                self.assertEqual(rig.settle(2)["missing"], [])
                self.assertEqual(rig.fake.accepted, ["add 8", "fault"])
                self.assertEqual([r["sequence"] for r in rig.ledger.gaps()], [1])
                self.assertIn("observer", relay.report(rig.ledger)[0])
                self.assertFalse(rig.worker.done())

    def test_observer_failure_on_the_final_park_still_delivers_and_reports(self):
        def observe(state):
            raise BrokenPipeError("terminal closed")

        rig = Rig(self, observe)
        channel, state = rig.connect()
        parked = op.transact(channel, state, "park")
        self.assertEqual(parked["state"], "parked")
        ledger = rig.worker.result(timeout=3)
        record = ledger.records[1]
        self.assertEqual((record["outcome"], record["acknowledgement"]), ("committed", "confirmed"))
        self.assertEqual(record["missing"], ["observer: BrokenPipeError: terminal closed"])
        self.assertEqual(ledger.gaps(), [record])

    def test_result_that_cannot_be_sent_keeps_a_receipt_and_is_never_retried(self):
        rig = Rig(self)
        channel, start = rig.connect()
        decision = op.request(start, "add 7")
        with lose("add"):
            channel.send(decision)
            with self.assertRaises(ConnectionError):
                channel.recv()
            record = rig.settle(1)
        self.assertEqual((record["outcome"], record["acknowledgement"]), ("committed", "not sent"))
        channel, state = rig.connect()
        self.assertEqual(state, op.expected(start, "add 7"))
        receipt = op.inquire(channel, SESSION, 1)["receipt"]
        self.assertEqual((receipt["command"], receipt["outcome"], receipt["reply"], receipt["acknowledgement"]),
                         ("add 7", "committed", state, "not sent"))
        self.assertEqual(receipt["missing"],
                         ["acknowledgement: ConnectionResetError: Connection lost before the result was written"])
        self.assertIn("result not sent to the controller", relay.report(rig.ledger)[0])
        # Reading the receipt is not delivery of the original acknowledgement.
        self.assertEqual(rig.ledger.records[1]["acknowledgement"], "not sent")
        # The old decision is stale now. Replaying it must not reach the gate.
        channel.send(decision)
        with self.assertRaises(ConnectionError):
            channel.recv()
        self.assertEqual((rig.fake.submitted, rig.fake.accepted), (1, ["add 7"]))

    def test_reply_lost_in_the_network_is_answered_after_reconnect(self):
        rig = Rig(self)
        channel, start = rig.connect()
        channel.send(op.request(start, "xor 3"))
        channel.close()  # the relay may or may not notice before it writes
        record = rig.settle(1)
        channel, state = rig.connect()
        receipt = op.inquire(channel, SESSION, 1)["receipt"]
        self.assertEqual((receipt["outcome"], receipt["reply"]), ("committed", state))
        self.assertEqual(state["value"], 43 ^ 3)
        self.assertIn(receipt["acknowledgement"], ("sent", "not sent"))
        self.assertEqual(receipt["acknowledgement"] == "not sent", bool(receipt["missing"]))
        self.assertEqual(record["command"], "xor 3")
        self.assertEqual(rig.fake.submitted, 1)

    def test_final_park_whose_result_was_lost_stays_answerable_until_confirmed(self):
        rig = Rig(self, linger=20)
        channel, start = rig.connect()
        with lose("park"):
            channel.send(op.request(start, "park"))
            with self.assertRaises(ConnectionError):
                channel.recv()
            rig.settle(1)
        time.sleep(.4)
        self.assertFalse(rig.worker.done(), "the relay left with the final result undelivered")
        # The gate has halted and answers nothing. The relay still does.
        channel, state = rig.connect()
        self.assertEqual(state, op.expected(start, "park"))
        receipt = op.inquire(channel, SESSION, 1)["receipt"]
        self.assertEqual((receipt["outcome"], receipt["reply"], receipt["acknowledgement"]),
                         ("committed", state, "not sent"))
        channel.send(op.request(start, "park"))
        with self.assertRaises(ConnectionError):
            channel.recv()
        self.assertFalse(rig.worker.done())
        channel, state = rig.connect()
        op.confirm(channel, SESSION, 1)
        ledger = rig.worker.result(timeout=3)
        self.assertEqual(ledger.records[1]["acknowledgement"], "confirmed")
        self.assertEqual(len(ledger.records[1]["missing"]), 1)
        self.assertEqual((rig.fake.submitted, rig.fake.accepted), (1, ["park"]))

    def test_unconfirmed_final_result_is_reported_when_the_wait_ends(self):
        rig = Rig(self, linger=.6)
        channel, start = rig.connect()
        channel.send(op.request(start, "park"))
        self.assertEqual(op.check(channel.recv())["state"], "parked")
        channel.close()  # an older controller: it has the result and says nothing
        started = time.monotonic()
        ledger = rig.worker.result(timeout=5)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(ledger.records[1]["acknowledgement"], "sent")
        self.assertFalse(ledger.settled())
        self.assertEqual(ledger.gaps(), [])
        self.assertEqual(relay.report(ledger), ["NEXT 1 park: final result sent, not confirmed by a controller"])

    def test_confirmed_park_ends_the_relay_at_once(self):
        rig = Rig(self, linger=60)
        channel, state = rig.connect()
        state = op.transact(channel, state, "set 9")
        op.transact(channel, state, "park")
        ledger = rig.worker.result(timeout=3)
        self.assertTrue(ledger.settled())
        self.assertEqual(relay.report(ledger), [])
        self.assertEqual([r["acknowledgement"] for r in ledger.records.values()], ["sent", "confirmed"])

    def test_confirmation_cannot_cover_an_unknown_or_absent_command(self):
        ledger = relay.Ledger(SESSION)
        ledger.confirm(dict(session=SESSION, confirm=3))
        self.assertEqual(ledger.records, {})
        record = ledger.dispatch(1, "add 1")
        ledger.confirm(dict(session=SESSION, confirm=1))
        ledger.confirm(dict(session="0badc0de", confirm=1))
        self.assertEqual((record["outcome"], record["acknowledgement"]), ("unknown", "not sent"))
        with self.assertRaisesRegex(RuntimeError, "unresolved"):
            ledger.dispatch(1, "add 1")
        with self.assertRaisesRegex(RuntimeError, "unresolved"):
            ledger.dispatch(2, "add 1")

    def test_missing_gate_reply_is_recorded_offered_and_never_retried(self):
        published = []
        rig = Rig(self)
        rig.ledger.journal = published.append
        rig.gate.timeout = .3
        rig.fake.mute.add("add 5")
        channel, state = rig.connect()
        with self.assertRaises(op.Unresolved) as caught:
            op.transact(channel, state, "add 5")
        receipt = caught.exception.receipt
        self.assertEqual((receipt["sequence"], receipt["command"], receipt["outcome"], receipt["reply"]),
                         (1, "add 5", "unknown", None))
        self.assertTrue(receipt["missing"][0].startswith("gate reply: TimeoutError"))
        with self.assertRaisesRegex(RuntimeError, "Stopping without retry"):
            rig.worker.result(timeout=3)
        # The gate did run it. The relay must not claim that and must not send it twice.
        self.assertEqual((rig.fake.submitted, rig.fake.accepted), (1, ["add 5"]))
        self.assertEqual(published, [receipt])
        self.assertEqual(rig.ledger.open(), [rig.ledger.records[1]])
        with self.assertRaisesRegex(RuntimeError, "unresolved"):
            rig.gate.submit("add 5")
        self.assertEqual(rig.fake.submitted, 1)
        self.assertIn("gate outcome unknown", relay.report(rig.ledger)[0])

    def test_unexpected_gate_reply_is_kept_as_the_gate_gave_it(self):
        rig = Rig(self)
        rig.fake.refuse.add("set 4")
        channel, state = rig.connect()
        with self.assertRaises(op.Unresolved) as caught:
            op.transact(channel, state, "set 4")
        receipt = caught.exception.receipt
        self.assertEqual((receipt["outcome"], receipt["reply"]), ("diverged", dict(state, state="rejected")))
        with self.assertRaisesRegex(RuntimeError, "diverged"):
            rig.worker.result(timeout=3)
        self.assertEqual(rig.fake.submitted, 1)

    def test_journal_failure_is_a_gap_and_not_a_disconnect(self):
        rig = Rig(self)

        def journal(record):
            raise OSError("journal closed")

        rig.ledger.journal = journal
        channel, state = rig.connect()
        state = op.transact(channel, state, "add 2")
        self.assertEqual(op.transact(channel, state, "add 2")["value"], 47)
        self.assertEqual(rig.ledger.records[1]["missing"], ["journal: OSError: journal closed"])

    def test_cli_asks_for_one_receipt(self):
        rig = Rig(self)
        channel, state = rig.connect()
        op.transact(channel, state, "add 8")
        channel.close()
        output = io.StringIO()
        with patch.object(op.lan, "load_key", return_value=rig.key), contextlib.redirect_stdout(output):
            op.main(["connect", LOCAL, "--port", str(rig.endpoint[1]), "--key", "unused", "--receipt", "1"])
            op.main(["connect", LOCAL, "--port", str(rig.endpoint[1]), "--key", "unused", "--receipt", "5"])
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 4)
        self.assertIn('"record":"found"', lines[1])
        self.assertIn('"command":"add 8"', lines[1])
        self.assertIn('"record":"none"', lines[3])
        self.assertEqual(rig.fake.submitted, 1)


class Terminal(unittest.TestCase):
    """The relay command itself: what the local operator is told at the end."""

    def run_main(self, stdout):
        fake = FakeGate()
        fake.start()
        self.addCleanup(fake.port.close)
        self.addCleanup(fake._wire.close)
        key = os.urandom(32)
        listener = lan.listen(LOCAL, 0)
        endpoint = listener.getsockname()

        @contextlib.contextmanager
        def machine(image, accel, *, bundle=None):
            yield relay.Gate(fake.port)

        stderr = io.StringIO()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for target, name, value in ((relay, "machine", machine), (relay.build_x86, "verified_image", lambda link: b""),
                                    (lan, "load_key", lambda path: key), (lan, "listen", lambda ip, port: listener),
                                    (relay.sys, "stdout", stdout), (relay.sys, "stderr", stderr)):
            stack.enter_context(patch.object(target, name, value))
        pool = ThreadPoolExecutor(1)
        self.addCleanup(pool.shutdown)
        worker = pool.submit(relay.main, ["--key", "unused", "--port", "0"])
        channel = lan.connect(*endpoint, key, 5)
        self.addCleanup(channel.close)
        return worker, channel, op.check(channel.recv()), stderr

    def test_clean_run_ends_quietly(self):
        stdout = io.StringIO()
        worker, channel, state, stderr = self.run_main(stdout)
        state = op.transact(channel, state, "add 8")
        op.transact(channel, state, "park")
        self.assertIsNone(worker.result(timeout=5))
        self.assertNotIn("Receipt.", stderr.getvalue())
        self.assertNotIn("receipt", stdout.getvalue())
        self.assertEqual(stdout.getvalue().count('"next"'), 3)

    def test_ctrl_c_does_not_report_success_with_an_open_receipt(self):
        class Gate:
            state = dict(session=SESSION, next=1, value=43, last="boot", state="ready")
            ledger = relay.Ledger(SESSION)

        def interrupted(*args):
            Gate.ledger.dispatch(1, "add 8")
            raise KeyboardInterrupt

        stderr = io.StringIO()
        with patch.object(relay.build_x86, "verified_image", return_value=b""), \
                patch.object(relay, "machine", return_value=contextlib.nullcontext(Gate())), \
                patch.object(relay, "serve", interrupted), \
                patch.object(lan, "load_key", return_value=os.urandom(32)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr), \
                self.assertRaises(SystemExit) as stopped:
            relay.main(["--key", "unused", "--port", "0"])
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("gate outcome unknown", stderr.getvalue())
        self.assertIn("incomplete receipts", stderr.getvalue())

    def test_terminal_that_stops_accepting_output_is_reported_and_fails_the_run(self):
        class Full(io.StringIO):
            def write(self, text):
                if text.startswith('{"session"') and '"last": "add"' in text:
                    raise OSError("No space left on device")  # the state line, not the later receipt
                return super().write(text)

        stdout = Full()
        worker, channel, state, stderr = self.run_main(stdout)
        state = op.transact(channel, state, "add 8")
        self.assertEqual(state["value"], 51)
        op.transact(channel, state, "park")
        with self.assertRaises(SystemExit) as stopped:
            worker.result(timeout=5)
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("Receipt. NEXT 1 add 8: observer: OSError: No space left on device", stderr.getvalue())
        self.assertIn("incomplete receipts", stderr.getvalue())
        # The receipt itself reached the journal once the terminal accepted output again.
        self.assertIn('"receipt"', stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
