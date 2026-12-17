"""The constructor grant, on every surface an operator can reach `prepare` by.

The gate-side behaviour (who may `become`, and what a refusal looks like) is
tested on a booted gate in `tests/test_gate_boot.py::TestGateTransition`. This
file covers the host side: that naming a constructor reaches the wire with the
two numbers the operator gave, that leaving it out still sends the empty,
remote-only command, and that a recorded grant replays as a grant.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest

from harness.cli import Repl
from harness.mcp.server import PortServer
from harness.protocol import codec, schema
from harness.protocol.codec import ProtocolError
from harness.protocol.schema import Nak, Verb
from harness.transcript.replay import replay
from harness.transcript.writer import Transcript
from harness.verbs.api import (
    CAP_PREPARE,
    Hello,
    Rig,
    TransitionIdentity,
)
from harness.verbs.transcribe import TranscribingRig


class GrantRig(Rig):
    """Records how `prepare` was called and allocates like the gate does."""

    name = "grant-fake"
    capabilities = frozenset({CAP_PREPARE})

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.next = 1

    def hello(self) -> Hello:
        return Hello(proto_ver=1, gate_ver=3, nharts=4, boot_hart=0,
                     gate_start=0x8000_0000, gate_len=0x1000,
                     dtb_addr=0, dtb_len=0, tick_us=100_000, backend=self.name)

    def prepare(self, constructor=None, lifetime_us=schema.GRANT_DEFAULT_US):
        self.calls.append(("prepare", constructor,
                           None if constructor is None else lifetime_us))
        identity = TransitionIdentity(self.next, self.next)
        self.next += 1
        return identity

    def peek(self, addr, length):
        raise AssertionError("not part of this surface")

    poke = regs = run = park = peek

    def poll_events(self, timeout=0.0):
        return []

    def close(self) -> None:
        pass


class TestWire(unittest.TestCase):
    def test_remote_only_is_the_empty_command_it_always_was(self):
        self.assertEqual(codec.encode_cmd(Verb.PREPARE), b"")
        self.assertEqual(codec.encode_cmd(Verb.PREPARE, constructor=None, lifetime_us=5), b"")
        self.assertEqual(codec.decode_cmd(Verb.PREPARE, b""), {})

    def test_a_grant_is_two_little_endian_words(self):
        body = codec.encode_cmd(Verb.PREPARE, constructor=2, lifetime_us=5_000_000)
        self.assertEqual(body, bytes.fromhex("02000000" "404b4c00"))
        self.assertEqual(codec.decode_cmd(Verb.PREPARE, body),
                         {"constructor": 2, "lifetime_us": 5_000_000})

    def test_hart_zero_is_a_constructor_not_an_absent_argument(self):
        body = codec.encode_cmd(Verb.PREPARE, constructor=0, lifetime_us=1_000)
        self.assertEqual(codec.decode_cmd(Verb.PREPARE, body)["constructor"], 0)

    def test_half_a_grant_is_not_a_command(self):
        for body in (b"\x01", b"\x01\0\0\0", bytes(9)):
            with self.subTest(length=len(body)):
                with self.assertRaises(ProtocolError):
                    codec.decode_cmd(Verb.PREPARE, body)

    def test_the_refusal_reason_has_a_number_the_gate_and_harness_share(self):
        self.assertEqual(int(Nak.UNAUTHORIZED), 16)
        with open(os.path.join(os.path.dirname(__file__), "..", "gate", "src", "shared.rs"),
                  encoding="utf-8") as source:
            self.assertIn("pub const NAK_UNAUTHORIZED: u16 = 16;", source.read())


class TestSurfaces(unittest.TestCase):
    def call(self, server, args):
        reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "prepare", "arguments": args}})
        return reply["result"]["content"][0]["text"]

    def test_mcp_passes_the_grant_through_and_defaults_its_lifetime(self):
        rig = GrantRig()
        server = PortServer(rig, out=io.StringIO())
        self.assertIn('"generation": 1', self.call(server, {}))
        self.call(server, {"constructor": 0})
        self.call(server, {"constructor": 2, "lifetime_us": 250_000})
        self.assertEqual(rig.calls, [
            ("prepare", None, None),
            ("prepare", 0, schema.GRANT_DEFAULT_US),
            ("prepare", 2, 250_000),
        ])

    def test_shell_takes_the_hart_and_an_optional_lifetime(self):
        rig = GrantRig()

        class Sess:
            pass

        sess = Sess()
        sess.raw = sess.rig = rig
        sess.path = "/tmp/none"
        repl = Repl(sess)
        self.assertEqual(json.loads(repl.dispatch(["prepare"]))["capability"], 1)
        repl.dispatch(["prepare", "1"])
        repl.dispatch(["prepare", "3", "2000"])
        self.assertEqual(rig.calls, [
            ("prepare", None, None),
            ("prepare", 1, schema.GRANT_DEFAULT_US),
            ("prepare", 3, 2000),
        ])


class TestTranscript(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="positron-grant-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "session.jsonl")

    def record(self, drive) -> list[dict]:
        rig = GrantRig()
        t = Transcript(self.path, meta={"backend": rig.name,
                                        "capabilities": sorted(rig.capabilities)})
        wrapped = TranscribingRig(rig, t)
        try:
            drive(wrapped)
        finally:
            wrapped.close()
            t.close()
        with open(self.path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_the_record_says_who_was_named_and_for_how_long(self):
        records = self.record(lambda rig: (rig.prepare(), rig.prepare(2, 750_000)))
        commands = [r["args"] for r in records
                    if r.get("dir") == "cmd" and r.get("name") == "prepare"]
        self.assertEqual(commands, [{}, {"constructor": 2, "lifetime_us": 750_000}])

    def test_a_recorded_grant_replays_as_the_same_grant(self):
        self.record(lambda rig: (rig.prepare(), rig.prepare(2, 750_000), rig.prepare(0)))
        fresh = GrantRig()
        result = replay(self.path, fresh)
        self.assertTrue(result.ok, result.summary() if hasattr(result, "summary") else result)
        self.assertEqual(fresh.calls, [
            ("prepare", None, None),
            ("prepare", 2, 750_000),
            ("prepare", 0, schema.GRANT_DEFAULT_US),
        ])


if __name__ == "__main__":
    unittest.main()
