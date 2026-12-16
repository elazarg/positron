"""Drive the relay against a model of the gate's UART, without QEMU."""
from concurrent.futures import ThreadPoolExecutor
import os
import socket
import threading
import time
import unittest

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
        if text is None:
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


if __name__ == "__main__":
    unittest.main()
