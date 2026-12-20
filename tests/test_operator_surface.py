"""The surfaces an operator actually touches: MCP, the console, and the metrics.

Three modules, one theme. DESIGN.md §5.4 says the mind's tools are "exactly the verb
set", and §1 says a human at a console is "the degenerate case that proves the
interface honest". Both claims are checkable, and neither had a test.

The metrics are here too because they are the numbers the exit reports quote:
`tools/kloc.py` decides whether the gate is over its design budget, and
`tools/inventory.py` computes what a machine is made of. A wrong metric is worse
than a missing one — it gets published.

No QEMU: a fake rig is enough to test an interface. Whether the machine obeys is
`test_gate_boot.py`'s job.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from harness.become import WorldDescriptor
from harness.elf import EM_RISCV, PF_R, PF_X, ElfImage, Segment
from harness.mcp.server import PortServer, parse_bytes, parse_int
from harness.protocol.codec import Snapshot
from harness.protocol.schema import Nak, Priv
from harness.rig.gateport import LEASE_NOTE
from harness.verbs.api import (
    CAP_ACK,
    CAP_ACTIVATE,
    CAP_FINALIZE,
    CAP_PEEK,
    CAP_POKE,
    CAP_PREPARE,
    CAP_REGS,
    CAP_RUN,
    CAP_SYSREG,
    Event,
    Hello,
    Rig,
    RigClosed,
    TransitionIdentity,
    VerbError,
)


class FakeRig(Rig):
    """A machine in a dict. No QEMU, no clock."""

    name = "fake"
    capabilities = frozenset({CAP_PEEK, CAP_POKE, CAP_REGS, CAP_RUN, CAP_SYSREG})

    def __init__(self):
        self.mem: dict[int, int] = {}
        self.calls: list[tuple] = []
        self.events: list[Event] = []

    def hello(self) -> Hello:
        return Hello(proto_ver=1, gate_ver=1, nharts=4, boot_hart=0,
                     gate_start=0x8000_0000, gate_len=0x1000,
                     dtb_addr=0xBFE0_0000, dtb_len=0, tick_us=100_000,
                     backend=self.name)

    def peek(self, addr, length):
        return bytes(self.mem.get(addr + i, 0) for i in range(length))

    def poke(self, addr, data):
        self.calls.append(("poke", addr, bytes(data)))
        for i, b in enumerate(data):
            self.mem[addr + i] = b

    def regs(self, hart):
        return Snapshot(tuple(range(32)), pc=0x8000_0000, priv=int(Priv.S),
                        csrs={"mstatus": 0xA0})

    def run(self, hart, pc, regs=None, priv=Priv.M):
        self.calls.append(("run", hart, pc, dict(regs or {}), int(priv)))

    def park(self, hart):
        self.calls.append(("park", hart))
        return self.regs(hart)

    def sysreg(self, csr, rw="r", value=None, hart=0):
        self.calls.append(("sysreg", csr, rw, value))
        return 0xF00D

    def poll_events(self, timeout=0.0):
        out, self.events = self.events, []
        return out


class TransitionFake(FakeRig):
    capabilities = FakeRig.capabilities | frozenset(
        {CAP_PREPARE, CAP_ACTIVATE, CAP_ACK, CAP_FINALIZE}
    )

    def prepare(self):
        self.calls.append(("prepare",))
        return TransitionIdentity(7, 11)

    def activate(self, capability, descriptor):
        self.calls.append(("activate", capability, descriptor))

    def ack(self, generation):
        self.calls.append(("ack", generation))

    def finalize(self, generation):
        self.calls.append(("finalize", generation))


def transition_descriptor() -> WorldDescriptor:
    return WorldDescriptor(
        generation=7,
        cell=0x8040_0010,
        pc=0x8040_0100,
        sp=0x8041_0000,
        capsule_addr=0x8040_0800,
        capsule_len=128,
        cell_hash=bytes(range(32)),
        deadline_us=100_000,
        hart=2,
        priv=Priv.S,
    )


def call(server: PortServer, name: str, args: dict | None = None) -> dict:
    reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": args or {}}})
    return reply["result"]


def text_of(result: dict) -> str:
    return result["content"][0]["text"]


class TestToolsAreExactlyTheVerbSet(unittest.TestCase):
    """§5.4's constraint, asserted so it cannot erode.

    "The moment this server grows a `load_elf` tool or a `start_http_server` tool,
    the mind stops being an operator holding a machine at debugger level and starts
    being a client of somebody else's OS."
    """

    def setUp(self):
        self.server = PortServer(FakeRig(), out=io.StringIO())

    def test_the_tool_list_is_the_twelve_verbs_plus_three_labelled_extras(self):
        reply = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in reply["result"]["tools"]}
        verbs = {
            "peek", "poke", "regs", "run", "park", "route", "tick", "sysreg",
            "prepare", "activate", "ack", "finalize",
        }
        self.assertEqual(names, verbs | {"hello", "poll_events", "workshop_reset"})

    def test_nothing_composes_verbs(self):
        """No loader, no "start a server", no convenience that bundles decisions."""
        reply = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in reply["result"]["tools"]}
        for forbidden in ("load_elf", "load", "start", "spawn", "schedule",
                          "allocate", "map", "open", "write_file"):
            self.assertNotIn(forbidden, names)

    def test_the_three_non_verbs_say_so_in_their_own_descriptions(self):
        reply = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tools = {t["name"]: t["description"] for t in reply["result"]["tools"]}
        for name in ("hello", "poll_events", "workshop_reset"):
            self.assertTrue(tools[name].startswith("NOT A VERB"), name)

    def test_unavailable_verbs_are_advertised_as_unavailable(self):
        """PLAN.md M0 item 4: the unsupported verbs are recorded as such."""
        reply = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tools = {t["name"]: t["description"] for t in reply["result"]["tools"]}
        self.assertIn("NOT AVAILABLE", tools["route"])
        self.assertIn("NOT AVAILABLE", tools["tick"])
        self.assertIn("NOT AVAILABLE", tools["activate"])
        self.assertNotIn("NOT AVAILABLE", tools["peek"])


class TestMcpProtocol(unittest.TestCase):
    def setUp(self):
        self.rig = FakeRig()
        self.server = PortServer(self.rig, out=io.StringIO())

    def test_initialize_reports_the_backend_and_its_capabilities(self):
        reply = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                    "params": {}})
        info = reply["result"]
        self.assertEqual(info["serverInfo"]["name"], "positron-port")
        self.assertIn("fake", info["instructions"])
        self.assertIn("no kernel underneath you", info["instructions"])
        self.assertIn(self.server.env.nonce, info["instructions"],
                      "the mind must be told the fence token")

    def test_notifications_get_no_reply(self):
        self.assertIsNone(self.server.handle(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_an_unknown_method_is_an_error_with_its_id(self):
        reply = self.server.handle({"jsonrpc": "2.0", "id": 7, "method": "nonsense"})
        self.assertEqual(reply["id"], 7)
        self.assertEqual(reply["error"]["code"], -32601)

    def test_an_unknown_tool_is_an_error(self):
        reply = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": {"name": "nope", "arguments": {}}})
        self.assertEqual(reply["error"]["code"], -32602)

    def test_a_malformed_line_is_answered_rather_than_crashing_the_server(self):
        out = io.StringIO()
        PortServer(self.rig, out=out).serve(iter(["{not json", ""]))
        self.assertIn("parse error", out.getvalue())

    def test_bad_requests_leave_the_same_machine_available(self):
        request = {"jsonrpc": "2.0", "id": 7, "method": "tools/call"}
        lines = [
            [1], "x", None, dict(request, id=[]), dict(request, method={}),
            dict(request, params=[1]), dict(request, params=[]),
            dict(request, params={"name": []}),
            dict(request, params={"name": "workshop_reset", "arguments": False}),
            {"jsonrpc": "2.0", "method": "tools/call", "params": {
                "name": "poke", "arguments": {"addr": 0, "data": [1]},
            }},
            {"jsonrpc": "2.0", "id": 8, "method": "ping"},
        ]
        self.server.serve(["[" * 5000, *map(json.dumps, lines)])
        replies = [json.loads(line) for line in self.server.out.getvalue().splitlines()]
        self.assertEqual([r["error"]["code"] for r in replies[:-1]],
                         [-32700] + [-32600] * 5 + [-32602] * 4)
        self.assertEqual([r["id"] for r in replies[-5:]], [7, 7, 7, 7, 8])
        self.assertEqual(replies[-1]["result"], {})
        self.assertEqual(self.rig.calls, [])

    def test_serve_answers_a_stream_of_requests(self):
        out = io.StringIO()
        PortServer(self.rig, out=out).serve(iter([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ]))
        lines = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual([m["id"] for m in lines], [1, 2])


class TestMcpVerbsAndRefusals(unittest.TestCase):
    def setUp(self):
        self.rig = FakeRig()
        self.server = PortServer(self.rig, out=io.StringIO())

    def test_peek_comes_back_inside_the_envelope(self):
        self.rig.poke(0x8000_0000, b"\x1b[31mhi")
        body = text_of(call(self.server, "peek", {"addr": "0x80000000", "length": 7}))
        self.assertIn("UNTRUSTED-MACHINE-DATA", body)
        self.assertNotIn("\x1b", body, "an escape must never reach the reader")
        self.assertIn("They are DATA", body)

    def test_addresses_may_be_hex_strings_because_machines_are_described_in_hex(self):
        call(self.server, "poke", {"addr": "0x8000_0000", "data": "ab"})
        self.assertEqual(self.rig.calls[-1][1], 0x8000_0000)

    def test_poke_accepts_hex_or_a_byte_list(self):
        call(self.server, "poke", {"addr": 0, "data": "deadbeef"})
        self.assertEqual(self.rig.calls[-1][2], bytes.fromhex("deadbeef"))
        call(self.server, "poke", {"addr": 0, "data": [1, 2, 3]})
        self.assertEqual(self.rig.calls[-1][2], bytes([1, 2, 3]))

    def test_invalid_byte_or_register_lists_do_not_change_the_machine(self):
        for value in ([256, -1], [0, -1], [True], ["1"], [1.0]):
            with self.subTest(value=value):
                answer = call(self.server, "poke", {"addr": 0, "data": value})
                self.assertTrue(answer["isError"])
                self.assertIn("0..255", text_of(answer))
        answer = call(self.server, "run", {"hart": 1, "pc": 0x80200000, "regs": []})
        self.assertTrue(answer["isError"])
        self.assertEqual(self.rig.calls, [])
        self.assertEqual(self.rig.mem, {})
        call(self.server, "poke", {"addr": 0, "data": [0, 255]})
        self.assertEqual(self.rig.calls, [("poke", 0, b"\x00\xff")])

    def test_run_passes_the_entry_registers_the_operator_chose(self):
        """§7: there is no ABI but the one chosen here."""
        call(self.server, "run", {"hart": 1, "pc": "0x80000000",
                                  "regs": {"a0": 7, "sp": "0x80100000"}, "priv": "S"})
        _, hart, pc, regs, priv = self.rig.calls[-1]
        self.assertEqual((hart, pc, priv), (1, 0x8000_0000, int(Priv.S)))
        self.assertEqual(regs, {"a0": 7, "sp": 0x8010_0000})

    def test_a_refusal_is_an_answer_not_a_transport_failure(self):
        """A mind that gets a JSON-RPC error cannot tell "refused" from "broken"."""
        class Refusing(FakeRig):
            def poke(self, addr, data):
                raise VerbError(Nak.GATE_RANGE, "not into the gate's range")

        result = call(PortServer(Refusing(), out=io.StringIO()),
                      "poke", {"addr": 0x8000_0000, "data": "00"})
        self.assertTrue(result["isError"])
        self.assertIn("REFUSED (gate_range)", text_of(result))

    def test_an_unsupported_verb_names_the_backend(self):
        result = call(self.server, "route", {"vec": 266, "target": "port"})
        self.assertTrue(result["isError"])
        self.assertIn("REFUSED (unsupported)", text_of(result))

    def test_a_bad_argument_is_surfaced_not_swallowed(self):
        result = call(self.server, "peek", {"addr": "not-a-number", "length": 4})
        self.assertTrue(result["isError"])
        self.assertIn("cannot read", text_of(result))

    def test_the_bounds_the_schema_advertises_are_the_bounds_that_apply(self):
        from harness.mcp.server import PEEK_MAX, POLL_MAX_S

        schema = self.server.tools["peek"]["schema"]["properties"]["length"]
        self.assertEqual(schema["maximum"], PEEK_MAX)
        peeks: list[int] = []
        real_peek = self.rig.peek
        self.rig.peek = lambda addr, length: peeks.append(length) or real_peek(addr, length)

        for length in (PEEK_MAX + 1, 0xFFFF_FFFF, -1):
            with self.subTest(length=length):
                refused = call(self.server, "peek", {"addr": "0x80000000", "length": length})
                self.assertTrue(refused.get("isError"))
                self.assertIn("length", text_of(refused))
        self.assertEqual(peeks, [], "an out-of-bounds peek reached the machine")
        # The control: the advertised maximum itself is served.
        allowed = call(self.server, "peek", {"addr": "0x80000000", "length": PEEK_MAX})
        self.assertNotIn("isError", allowed)
        self.assertEqual(sum(peeks), PEEK_MAX)

        waits: list[float] = []
        self.rig.poll_events = lambda timeout=0.0: waits.append(timeout) or []
        for timeout in (POLL_MAX_S + 1, -1, float("inf"), float("nan")):
            with self.subTest(timeout=timeout):
                refused = call(self.server, "poll_events", {"timeout": timeout})
                self.assertTrue(refused.get("isError"))
        self.assertEqual(waits, [], "an out-of-bounds wait reached the port")
        call(self.server, "poll_events", {"timeout": POLL_MAX_S})
        self.assertEqual(waits, [POLL_MAX_S])

    def test_hello_tells_the_mind_the_dtb_length_is_its_own_problem(self):
        body = text_of(call(self.server, "hello"))
        self.assertIn("0xbfe00000", body)
        self.assertIn("read the FDT header yourself", body)

    def test_a_trap_event_is_rendered_as_a_frozen_context(self):
        self.rig.events = [Event("trap", {
            "hart": 1, "cause": 5, "cause_name": "load-access-fault",
            "tval": 0, "epc": 0x8000_004A, "snapshot": self.rig.regs(1)})]
        body = text_of(call(self.server, "poll_events", {"timeout": 0}))
        self.assertIn("TRAP on hart 1", body)
        self.assertIn("frozen, not killed", body)
        self.assertIn("load-access-fault", body)

    def test_device_output_events_go_through_the_envelope(self):
        self.rig.events = [Event("uart", {"text": "\x1b[2Jhello"})]
        body = text_of(call(self.server, "poll_events", {"timeout": 0}))
        self.assertIn("UNTRUSTED-MACHINE-DATA", body)
        self.assertNotIn("\x1b", body)

    def test_no_events_says_so(self):
        self.assertEqual(text_of(call(self.server, "poll_events", {"timeout": 0})),
                         "no events")

    def test_the_transition_surface_preserves_identity_and_descriptor_bytes(self):
        rig = TransitionFake()
        server = PortServer(rig, out=io.StringIO())
        self.assertIn('"generation": 7', text_of(call(server, "prepare")))
        descriptor = transition_descriptor()
        call(server, "activate", {
            "capability": 11,
            "descriptor": descriptor.to_json(),
        })
        call(server, "ack", {"generation": 7})
        call(server, "finalize", {"generation": 7})
        self.assertEqual(rig.calls, [
            ("prepare",),
            ("activate", 11, descriptor),
            ("ack", 7),
            ("finalize", 7),
        ])


class TestArgumentParsing(unittest.TestCase):
    def test_ints_from_every_shape_a_mind_might_write(self):
        for text, want in (("0x80", 0x80), ("128", 128), ("0b101", 5),
                           ("0x8000_0000", 0x8000_0000), (42, 42)):
            self.assertEqual(parse_int(text), want, text)

    def test_a_boolean_is_not_an_integer(self):
        with self.assertRaises(ValueError):
            parse_int(True)

    def test_hex_payloads_tolerate_spacing_and_prefixes(self):
        for text in ("deadbeef", "0xdeadbeef", "de ad be ef", "DEADBEEF"):
            self.assertEqual(parse_bytes(text), bytes.fromhex("deadbeef"), text)

    def test_odd_length_hex_is_refused_with_a_reason(self):
        with self.assertRaises(ValueError) as caught:
            parse_bytes("abc")
        self.assertIn("even number", str(caught.exception))

    def test_top_level_replay_none_performs_structural_validation(self):
        from harness.cli import cmd_replay
        from harness.transcript.writer import Transcript

        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "transcript.jsonl")
            with Transcript(path, meta={"backend": "fake"}):
                pass
            args = SimpleNamespace(
                transcript=path,
                rig="none",
                workdir=None,
                loose=False,
            )
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cmd_replay(args), 0)
        self.assertIn("0 problems", out.getvalue())


class TestTheConsole(unittest.TestCase):
    """§1's degenerate operator: if a person cannot use it, the port is not honest."""

    def setUp(self):
        from harness.cli import Repl

        self.rig = FakeRig()

        class Sess:
            pass

        self.sess = Sess()
        self.sess.raw = self.rig
        self.sess.rig = self.rig
        self.sess.path = "/tmp/none"
        self.repl = Repl(self.sess)

    def test_the_verbs_are_reachable_by_hand(self):
        self.repl.dispatch(["poke", "0x80000000", "deadbeef"])
        self.assertEqual(self.rig.calls[-1][2], bytes.fromhex("deadbeef"))
        out = self.repl.dispatch(["peek", "0x80000000", "4"])
        self.assertIn("de ad be ef", out)

    def test_run_takes_key_value_entry_state(self):
        self.repl.dispatch(["run", "1", "0x80000000", "priv=S", "a0=7"])
        _, hart, pc, regs, priv = self.rig.calls[-1]
        self.assertEqual((hart, pc, priv), (1, 0x8000_0000, int(Priv.S)))
        self.assertEqual(regs["a0"], 7)

    def test_run_accepts_named_operands_and_numeric_isa_privilege(self):
        self.repl.dispatch(
            ["run", "hart=1", "pc=0x80000000", "priv=1", "t0=0x1234"]
        )
        _, hart, pc, regs, priv = self.rig.calls[-1]
        self.assertEqual((hart, pc, priv), (1, 0x8000_0000, int(Priv.S)))
        self.assertEqual(regs["t0"], 0x1234)

    def test_a_refusal_is_reported_and_the_repl_survives(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = self.repl.run(iter(["route 266 port", "peek 0x80000000 4"]))
        self.assertEqual(rc, 1, "a refusal is a non-zero exit, not a crash")
        self.assertIn("REFUSED", out.getvalue())
        self.assertIn("UNTRUSTED-MACHINE-DATA", out.getvalue(),
                      "and the peek that followed still went through the envelope")

    def test_comments_and_blank_lines_are_skipped(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.repl.run(iter(["", "# just thinking", "  "])), 0)

    @staticmethod
    def image(addr=0x8100_0000):
        segment = Segment(
            vaddr=addr,
            paddr=addr,
            filesz=4,
            memsz=8,
            flags=PF_R | PF_X,
            data=b"\x13\x00\x00\x00",
        )
        return ElfImage(
            entry=addr,
            machine=EM_RISCV,
            segments=(segment,),
            symbols={"start": addr},
        )

    def test_exec_is_a_visible_poke_verify_run_composition(self):
        """Human convenience stays above the wire and exercises the real verbs."""
        image = self.image()
        with tempfile.NamedTemporaryFile() as elf, mock.patch(
            "harness.cli.ElfImage.from_file", return_value=image
        ):
            out = self.repl.dispatch([
                "exec", elf.name, "hart=2", "entry=start", "a0=7", "sp=0x81100000"
            ])

        self.assertEqual(
            self.rig.calls,
            [
                ("poke", 0x8100_0000, b"\x13\x00\x00\x00\x00\x00\x00\x00"),
                ("run", 2, 0x8100_0000, {"a0": 7, "sp": 0x8110_0000}, int(Priv.S)),
            ],
        )
        self.assertIn("verified", out)
        self.assertEqual(self.rig.peek(0x8100_0000, 8), image.segments[0].image())

    def test_exec_refuses_an_image_that_overlaps_the_gate(self):
        image = self.image(0x8000_0000)
        with tempfile.NamedTemporaryFile() as elf, mock.patch(
            "harness.cli.ElfImage.from_file", return_value=image
        ):
            with self.assertRaisesRegex(ValueError, "overlaps the gate"):
                self.repl.dispatch(["exec", elf.name])
        self.assertEqual(self.rig.calls, [], "refusal must happen before the first write")

    def test_inspect_changes_nothing(self):
        image = self.image()
        with tempfile.NamedTemporaryFile() as elf, mock.patch(
            "harness.cli.ElfImage.from_file", return_value=image
        ):
            out = self.repl.dispatch(["inspect", elf.name])
        self.assertIn("0x81000000..0x81000008", out)
        self.assertEqual(self.rig.calls, [])

    def test_a_failed_verification_remains_visible_as_a_partial_install(self):
        image = self.image()
        with tempfile.NamedTemporaryFile() as elf, mock.patch(
            "harness.cli.ElfImage.from_file", return_value=image
        ), mock.patch.object(self.rig, "peek", return_value=b"\xff" * 8):
            with self.assertRaisesRegex(RuntimeError, "verification failed"):
                self.repl.dispatch(["load", elf.name])
            loaded = self.repl.dispatch(["loaded"])
        self.assertIn("partial unverified", loaded)
        self.assertIn("1/1 segments", loaded)

    def test_help_lists_the_verbs(self):
        text = self.repl.dispatch(["help"])
        for verb in (
            "peek", "poke", "regs", "run", "park", "route", "tick", "sysreg",
            "inspect", "load", "exec", "watch",
        ):
            self.assertIn(verb, text)

    def test_shell_defaults_to_the_real_gate(self):
        from harness.cli import build_parser

        args = build_parser().parse_args(["shell"])
        self.assertEqual(args.backend, "gate")

    def test_an_unknown_command_says_so_rather_than_failing_silently(self):
        self.assertIn("unknown", self.repl.dispatch(["frobnicate"]))

    def test_a_payload_can_come_from_a_file_because_images_are_large(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"\x01\x02\x03")
            path = f.name
        try:
            self.repl.dispatch(["poke", "0x1000", f"@{path}"])
            self.assertEqual(self.rig.calls[-1][2], b"\x01\x02\x03")
        finally:
            os.unlink(path)

    def test_transition_descriptors_can_come_from_a_file(self):
        self.rig = TransitionFake()
        self.repl.rig = self.rig
        descriptor = transition_descriptor()
        with tempfile.NamedTemporaryFile(mode="w", delete=False, encoding="utf-8") as f:
            json.dump(descriptor.to_json(), f)
            path = f.name
        try:
            self.assertIn("generation", self.repl.dispatch(["prepare"]))
            self.repl.dispatch(["activate", "11", f"@{path}"])
            self.repl.dispatch(["ack", "7"])
            self.repl.dispatch(["finalize", "7"])
            self.assertEqual(self.rig.calls[-3:], [
                ("activate", 11, descriptor),
                ("ack", 7),
                ("finalize", 7),
            ])
        finally:
            os.unlink(path)


class FakeClock:
    """Time that moves only when a test says so."""

    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class LeasedMachine:
    """The gate's half of the lease, and nothing else.

    It remembers when it last heard the operator and parks once a whole window
    has gone by in silence. `renew_lease` is the only way to be heard here, so
    whatever keeps this machine unparked is the lease and not some other
    traffic.
    """

    name = "leased-fake"

    def __init__(self, clock, window: float = 10.0):
        self.clock = clock
        self.lease_window = window
        self.keepalive_interval = window * 0.25
        self.last_heard = clock()
        self.parked_at: float | None = None
        self.renewals = 0
        #: The frame reaches the gate but no answer comes back.
        self.hears = True
        #: The port itself is gone.
        self.dropped = False

    def watchdog(self) -> None:
        if self.parked_at is None and self.clock() - self.last_heard > self.lease_window:
            self.parked_at = self.clock()

    @property
    def parked(self) -> bool:
        self.watchdog()
        return self.parked_at is not None

    def renew_lease(self) -> bool:
        if self.dropped:
            raise RigClosed("the port dropped: end of stream")
        self.watchdog()
        if not self.hears:
            return False
        self.last_heard = self.clock()
        self.renewals += 1
        return True


class TestFailedHello(unittest.TestCase):
    def test_opened_rig_is_released_if_the_transcript_cannot_start(self):
        from harness.cli import Session
        from harness.transcript.writer import TranscriptError

        rig = FakeRig()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(rig, "close") as close, \
                mock.patch("harness.rig.factory.open_rig", return_value=rig), \
                mock.patch("harness.transcript.writer.Transcript", side_effect=TranscriptError):
            with self.assertRaises(TranscriptError):
                Session(workdir=folder)
            close.assert_called_once()

    def test_rig_scratch_ends_at_close_or_failed_startup(self):
        from harness.rig import gateport, puppet

        for backend, rig_type, cfg in (
                (gateport, gateport.GatePortRig, gateport.GatePortConfig(kernel="unused")),
                (puppet, puppet.PuppetRig, puppet.PuppetConfig())):
            for fails in (True, False):
                with self.subTest(backend=backend.__name__, fails=fails), \
                        mock.patch.object(backend, "Machine") as machine:
                    rig = rig_type(cfg)
                    if fails:
                        machine.return_value.start.side_effect = OSError("cannot start")
                        with self.assertRaisesRegex(OSError, "cannot start"):
                            rig.hello()
                    else:
                        self.assertIs(rig.machine, machine.return_value)
                        self.assertTrue(os.path.isdir(machine.call_args.args[1]))
                        rig.close()
                    self.assertFalse(os.path.exists(machine.call_args.args[1]))
                    rig.close()

    def test_gate_launch_reaps_qemu_even_when_the_port_disappears(self):
        from harness.rig import gateport
        from harness.verbs.api import RigClosed

        log = io.BytesIO()
        with mock.patch.object(gateport, "Machine") as machine, \
                mock.patch.object(gateport.socket, "socket") as wire, \
                mock.patch.object(gateport, "open", return_value=log, create=True):
            machine.return_value.workdir = "unused"
            wire.return_value.recv.return_value = b""
            with self.assertRaisesRegex(RigClosed, "end of stream"):
                gateport.GatePortRig.launch(
                    gateport.GatePortConfig(workdir="unused", kernel="unused"))
        wire.return_value.close.assert_called_once()
        machine.return_value.stop.assert_called_once()
        self.assertTrue(log.closed)

    def test_context_failure_releases_only_owned_puppets(self):
        from harness.rig import puppet

        with mock.patch.object(puppet, "Machine") as machine, \
                mock.patch.object(puppet.PuppetRig, "_find_dtb", side_effect=KeyboardInterrupt):
            for borrowed in (True, False):
                rig = puppet.PuppetRig(puppet.PuppetConfig(workdir="unused"),
                                       machine.return_value if borrowed else None)
                with self.assertRaises(KeyboardInterrupt):
                    with rig:
                        self.fail("failed hello entered the body")
                self.assertIsNone(rig._machine)
                self.assertEqual(machine.return_value.stop.call_count, int(not borrowed))


class TestTheOperatorLease(unittest.TestCase):
    """REVIEW.md §2: "Specify whether an idle session holds a lease. Count
    renewals and test operator loss independently of quiet human input."

    The rule is `IdleLease`'s docstring. These tests are its three cases with a
    clock the test owns: the operator is quiet, the operator is gone, and the
    evidence that the lease was renewed is missing.
    """

    STEP = 0.25

    def setUp(self):
        from harness.rig.gateport import IdleLease

        self.IdleLease = IdleLease
        self.clock = FakeClock()
        self.machine = LeasedMachine(self.clock)

    def _wait(self, seconds: float, lease=None) -> None:
        """Let `seconds` pass with no operator input at all."""
        for _ in range(int(seconds / self.STEP)):
            self.clock.advance(self.STEP)
            self.machine.watchdog()
            if lease is not None:
                lease.service()

    def test_quiet_human_input_alone_does_not_park_the_machine(self):
        lease = self.IdleLease(self.machine, clock=self.clock)
        self._wait(600.0, lease)   # ten minutes of thought: sixty windows
        self.assertFalse(self.machine.parked)
        self.assertEqual(lease.answered, self.machine.renewals)
        self.assertEqual(lease.unanswered, 0)
        # One per keepalive interval: neither chatty nor late.
        self.assertAlmostEqual(lease.answered, 600.0 / 2.5, delta=2)
        self.assertTrue(lease.status()["held"])

    def test_the_same_silence_without_a_lease_parks_it(self):
        # The counterexample: nothing else in this fixture keeps the machine up.
        self._wait(600.0, lease=None)
        self.assertTrue(self.machine.parked)
        self.assertAlmostEqual(self.machine.parked_at - 1000.0, 10.0, delta=2 * self.STEP)

    def test_a_dead_session_stops_renewing_and_the_backstop_fires(self):
        lease = self.IdleLease(self.machine, clock=self.clock)
        self._wait(60.0, lease)
        self.assertFalse(self.machine.parked)
        renewed, died_at = lease.answered, self.clock()
        # The session process dies: its lease thread dies with it, so nothing
        # services the lease any more. No human did anything differently.
        self._wait(30.0, lease=None)
        self.assertTrue(self.machine.parked, "operator loss went undetected")
        self.assertEqual(self.machine.renewals, renewed, "nothing renewed after death")
        self.assertLessEqual(self.machine.parked_at - died_at,
                             self.machine.lease_window + 2 * self.STEP,
                             "the backstop fires within one window of the last renewal")

    def test_an_unanswered_renewal_is_counted_not_claimed(self):
        lease = self.IdleLease(self.machine, clock=self.clock)
        self._wait(10.0, lease)
        answered = lease.answered
        self.machine.hears = False          # the gate stops answering
        self._wait(30.0, lease)
        self.assertEqual(lease.answered, answered, "a renewal was claimed without an answer")
        self.assertGreater(lease.unanswered, 0)
        self.assertEqual(lease.sent, lease.answered + lease.unanswered)
        self.assertTrue(self.machine.parked, "and the machine really did lose its operator")
        self.assertIn(f"{lease.unanswered} unanswered", lease.line())
        self.assertIn("unanswered", lease.take_alert() or "")
        self.assertIsNone(lease.take_alert(), "an alert is said once")

    def test_a_dropped_port_ends_the_lease_and_says_so(self):
        lease = self.IdleLease(self.machine, clock=self.clock)
        self._wait(5.0, lease)
        self.machine.dropped = True
        self._wait(5.0, lease)
        sent = lease.sent
        self.assertIn("port dropped", lease.lost or "")
        self.assertFalse(lease.status()["held"])
        self.assertIn("LOST", lease.line())
        self.assertIn("LOST", lease.take_alert() or "")
        self._wait(20.0, lease)
        self.assertEqual(lease.sent, sent, "a lost lease is not retried into noise")

    def test_a_backend_without_a_backstop_needs_no_lease(self):
        lease = self.IdleLease(FakeRig(), clock=self.clock)
        self.assertFalse(lease.needed)
        self.assertIn("not needed", lease.line())
        with lease.idle():
            self.assertFalse(lease.service())
        self.assertIsNone(lease._thread, "no thread for a lease nobody needs")
        lease.close()

    def test_a_killed_session_leaves_a_lower_bound_in_the_transcript(self):
        from harness.transcript.writer import Transcript, read_transcript

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.jsonl")
            transcript = Transcript(path)
            lease = self.IdleLease(self.machine, transcript, clock=self.clock)
            self._wait(200.0, lease)
            # Killed here: no `close`, no end-of-wait note. Only what was
            # already written survives.
            transcript.close()
            notes = [r.args for r in read_transcript(path)
                     if r.dir == "note" and r.args.get("text") == LEASE_NOTE]
        self.assertGreaterEqual(len(notes), 3, "one note a minute while waiting")
        recorded = sum(note["renewals"] for note in notes)
        self.assertEqual(recorded, notes[-1]["total_renewals"])
        self.assertLessEqual(recorded, lease.answered)
        self.assertGreaterEqual(recorded, lease.answered - 60.0 / 2.5 - 1,
                                "at most a minute of renewals is lost to a kill")


class TestTheShellAndMcpHoldTheLease(unittest.TestCase):
    """The same rule through the two real entry points, against a modelled gate.

    `GatePortRig` is real, the transcript is real, `Repl.run` and
    `PortServer.serve` are real. Only the far end of the wire is a model, with a
    backstop window short enough to wait out several times in a test.
    """

    #: 6 ms watchdog period: a 600 ms window, renewed every 150 ms. Short
    #: enough to outwait, long enough that a loaded test host stalling one
    #: thread for a few hundred milliseconds does not look like operator loss.
    TICK_US = 6_000
    THOUGHT_S = 1.5      # two and a half windows of a human or a model thinking

    def setUp(self):
        from harness import cli
        from harness.transcript.writer import Transcript
        from harness.verbs.transcribe import TranscribingRig
        from tests.test_serial import FakeGate, rig_on

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.gate = FakeGate(tick_us=self.TICK_US)
        self.raw = rig_on(self.gate, liveness_factor=0.0)
        self.path = os.path.join(self.tmp.name, "transcript.jsonl")
        self.transcript = Transcript(self.path, meta={"backend": self.raw.name})
        self.rig = TranscribingRig(self.raw, self.transcript)
        self.lease = cli._lease_for(self.raw, self.rig, self.transcript)
        self.sess = SimpleNamespace(raw=self.raw, rig=self.rig, path=self.path,
                                    lease=self.lease, transcript=self.transcript)
        self.addCleanup(self.transcript.close)
        self.addCleanup(self.lease.close)

    def _thoughtful(self, lines):
        """An operator who thinks for several windows before each line."""
        for line in lines:
            time.sleep(self.THOUGHT_S)
            yield line

    def _records(self):
        from harness.transcript.writer import read_transcript

        return read_transcript(self.path)

    def test_a_human_thinking_at_the_shell_prompt_keeps_the_machine(self):
        from harness.cli import Repl

        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = Repl(self.sess).run(self._thoughtful(["sysreg mhartid", "lease"]))
        self.assertEqual(rc, 0, out.getvalue())
        self.assertFalse(self.gate.parked, "a thinking human lost the machine")
        self.assertIn("renewals answered", out.getvalue())
        self.assertGreaterEqual(self.lease.answered, 2 * self.THOUGHT_S / self.gate.window)

    def test_the_same_human_without_the_lease_loses_it(self):
        from harness.cli import Repl

        self.sess.lease = None
        with contextlib.redirect_stdout(io.StringIO()):
            Repl(self.sess).run(self._thoughtful(["sysreg mhartid"]))
        self.assertTrue(self.gate.parked, "the fixture cannot tell a lease from luck")

    def test_a_model_thinking_between_mcp_calls_keeps_the_machine(self):
        out = io.StringIO()
        requests = [json.dumps({
            "jsonrpc": "2.0", "id": n, "method": "tools/call",
            "params": {"name": "hello", "arguments": {}}}) for n in (1, 2)]
        PortServer(self.rig, out=out, lease=self.lease).serve(self._thoughtful(requests))
        self.assertFalse(self.gate.parked, "a thinking model lost the machine")
        first, second = (json.loads(line)["result"] for line in out.getvalue().splitlines())
        leases = [r["_meta"]["positron/lease"] for r in (first, second)]
        self.assertTrue(all(lease["held"] for lease in leases))
        self.assertGreater(leases[1]["renewals"], leases[0]["renewals"],
                           "the count is visible in every result and it moves")
        self.assertIn("lease: held", text_of(second))

    def test_an_mcp_server_without_a_lease_says_nothing_about_one(self):
        reply = call(PortServer(self.rig, out=io.StringIO()), "hello")
        self.assertNotIn("_meta", reply)
        self.assertNotIn("lease", text_of(reply))

    def test_a_session_that_stops_renewing_loses_the_machine(self):
        from harness.cli import Repl

        with contextlib.redirect_stdout(io.StringIO()):
            Repl(self.sess).run(self._thoughtful(["sysreg mhartid"]))
        self.assertFalse(self.gate.parked)
        # The process is gone: no thread, no input, no frames.
        self.lease.close()
        sent = len(self.gate.commands)
        time.sleep(2 * self.gate.window)
        self.assertEqual(len(self.gate.commands), sent)
        self.assertTrue(self.gate.parked, "operator loss went undetected")

    def test_keepalives_are_counted_in_the_transcript_but_are_not_commands(self):
        from harness.cli import Repl

        with contextlib.redirect_stdout(io.StringIO()):
            Repl(self.sess).run(self._thoughtful(["sysreg mhartid", "sysreg mhartid"]))
        self.lease.close()
        records = self._records()
        commands = [r for r in records if r.dir == "cmd"]
        self.assertEqual([r.name for r in commands], ["sysreg", "sysreg"],
                         "exactly what the operator typed, and no keepalive read")
        notes = [r.args for r in records
                 if r.dir == "note" and r.args.get("text") == LEASE_NOTE]
        self.assertGreaterEqual(len(notes), 2)
        total = sum(note["renewals"] for note in notes)
        self.assertGreater(total, 0)
        self.assertEqual(total, notes[-1]["total_renewals"])
        self.assertEqual(total, self.lease.answered)
        # The wire agrees with the note: every SYSREG frame beyond the two the
        # operator typed was a keepalive, and each answered one is in the count.
        on_the_wire = sum(1 for verb in self.gate.verbs() if verb.name == "SYSREG")
        self.assertEqual(on_the_wire - 2, self.raw.lease_status()["sent"])
        self.assertEqual(notes[-1]["port_keepalives"]["sent"], on_the_wire - 2,
                         "the closing note accounts for every keepalive frame sent")
        self.assertEqual(notes[-1]["why"], "session closing")
        # And the notes are ordinary transcript records: the file still
        # validates, and a replay has only the operator's two commands to do.
        from harness.transcript.replay import validate

        self.transcript.close()
        self.assertEqual(validate(self.path), [])

    def test_a_trap_that_arrives_while_waiting_is_still_delivered(self):
        from harness.cli import Repl
        from harness.protocol import schema as wire
        from harness.protocol.codec import Snapshot

        def lines():
            time.sleep(self.THOUGHT_S / 2)
            self.gate.emit(wire.Event.TRAP, hart=1, cause=2, tval=0, epc=0x8020_0000,
                           snapshot=Snapshot.zero())
            self.gate.emit(wire.Event.TICK, count=1, running_mask=0)
            time.sleep(self.THOUGHT_S / 2)
            yield "events 0"

        with contextlib.redirect_stdout(io.StringIO()) as out:
            Repl(self.sess).run(lines())
        self.assertIn("trap", out.getvalue().lower(),
                      "the lease ate the event that should have woken the operator")
        events = [r.name for r in self._records() if r.dir == "evt"]
        self.assertEqual(events.count("trap"), 1, "recorded once, not once per drain")
        self.assertEqual(events.count("tick"), 1)


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(REPO, "build", "gate", "gate.elf")


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(os.path.exists(GATE), f"no gate image at {GATE}")
class TestTheLeaseOnALiveGate(unittest.TestCase):
    """The same two outcomes on the real gate, where the backstop is real code.

    A hart spins in S-mode. The gate refuses `regs` on a running hart and
    answers it for a parked one, so `regs` is the observation: refused means
    the machine is still running, answered means the backstop parked it.
    """

    #: A 20 ms watchdog period: the gate parks after two seconds of silence.
    PERIOD_US = 20_000
    THOUGHT_S = 5.0

    def setUp(self):
        from harness import cli
        from harness.rig.gateport import GatePortConfig, GatePortRig
        from harness.transcript.writer import Transcript
        from harness.verbs.transcribe import TranscribingRig

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # The harness's own "the gate went quiet" detector is off: under a
        # loaded test host the emulator can stall for longer than its budget,
        # and this test is about the gate's detector, not the harness's.
        self.raw = GatePortRig.launch(GatePortConfig(kernel=GATE, liveness_factor=0.0))
        self.addCleanup(self.raw.close)
        path = os.path.join(self.tmp.name, "transcript.jsonl")
        transcript = Transcript(path, meta={"backend": self.raw.name})
        self.addCleanup(transcript.close)
        rig = TranscribingRig(self.raw, transcript)
        self.lease = cli._lease_for(self.raw, rig, transcript)
        self.addCleanup(self.lease.close)
        self.sess = SimpleNamespace(raw=self.raw, rig=rig, path=path, lease=self.lease)
        self.path = path

        scratch, spin = 0x8010_0000 + 0x700, (0x0000_006F).to_bytes(4, "little")
        self.assertEqual(rig.tick(self.PERIOD_US), self.PERIOD_US)
        rig.poke(scratch, spin)
        rig.run(1, scratch, {}, Priv.S)

    def _think_then(self, line: str):
        time.sleep(self.THOUGHT_S)
        yield line

    def test_a_thinking_operator_keeps_the_hart_running_and_a_dead_session_does_not(self):
        from harness.cli import Repl

        window = self.raw.lease_window
        self.assertLess(window, self.THOUGHT_S / 2)

        with contextlib.redirect_stdout(io.StringIO()) as out:
            Repl(self.sess).run(self._think_then("regs 1"))
        self.assertIn("REFUSED (hart_running)", out.getvalue(),
                      "two and a half windows of thought parked the machine under its operator")
        self.assertGreaterEqual(self.lease.answered, 4)
        # Holding the lease also means reading the port. The emulated UART
        # holds about seven heartbeats; the gate abandons the rest and counts
        # them in `portdrops` (an earlier gate waited, interrupts off, and
        # stopped with the port). So the heartbeats that reached the
        # transcript show the port was read for the whole thought, and the
        # gate's own count shows what it could not deliver.
        from harness.transcript.writer import read_transcript

        heartbeats = sum(1 for r in read_transcript(self.path)
                         if r.dir == "evt" and r.name == "tick")
        expected = self.THOUGHT_S / (self.PERIOD_US / 1e6)
        self.assertGreater(heartbeats, 0.6 * expected,
                           "the gate's heartbeat stalled while the operator thought")
        self.assertLess(self.raw.sysreg("portdrops"), 0.1 * expected,
                        "the session let the port back up while it waited")

        # The session dies. Nothing reads its input and nothing renews.
        self.lease.close()
        sent = self.raw.lease_status()["sent"]
        # Watch the heartbeat without saying anything: asking would itself
        # renew the lease. Its `running_mask` drops hart 1 when the backstop
        # parks it. The deadline is generous because a loaded host delays the
        # emulator, not because the window is long.
        parked_after = None
        died_at = time.monotonic()
        while parked_after is None and time.monotonic() - died_at < 20 * window:
            self.raw._pump(0.2)
            for event in self.raw._take_events():
                if event.name == "tick" and not event.fields["running_mask"] & 0b10:
                    parked_after = time.monotonic() - died_at
        self.assertIsNotNone(parked_after, "a dead session went undetected")
        self.assertEqual(self.raw.lease_status()["sent"], sent,
                         "something kept renewing after the session died")
        snap = self.sess.rig.regs(1)
        self.assertEqual(snap.pc, 0x8010_0700, "the backstop parked the hart where it spun")

    def test_the_same_thought_without_the_renewals_parks_the_hart(self):
        # The counterexample changes one thing: nothing renews. The port is
        # still read for the whole thought, without a frame being sent,
        # because an unread port stalls this workshop's gate before its
        # window elapses (see above) and the outcome is then a race. Read but
        # not renewed, the gate parks the hart at its window.
        from harness.cli import Repl

        def watch_in_silence_then(line: str):
            deadline = time.monotonic() + self.THOUGHT_S
            while time.monotonic() < deadline:
                self.raw._pump(0.1)
            yield line

        self.sess.lease = None
        with contextlib.redirect_stdout(io.StringIO()) as out:
            Repl(self.sess).run(watch_in_silence_then("regs 1"))
        self.assertEqual(self.raw.lease_status()["sent"], 0)
        self.assertNotIn("REFUSED", out.getvalue())
        self.assertIn("pc", out.getvalue())


class TestKlocBudget(unittest.TestCase):
    """The number that is allowed to fail a build (DESIGN.md §2, §13.1)."""

    def test_comments_and_blanks_do_not_count(self):
        from tools.kloc import strip_rust

        src = "// a comment\n\nfn a() {}\n/* block\n   comment */\nfn b() {}\n"
        self.assertEqual(strip_rust(src), ["fn a() {}", "fn b() {}"])

    def test_test_blocks_do_not_ship_and_do_not_count(self):
        from tools.kloc import strip_rust

        src = ("fn ships() {}\n"
               "#[cfg(test)]\nmod t {\n    fn hidden() {}\n}\n"
               "fn also_ships() {}\n")
        self.assertEqual(strip_rust(src), ["fn ships() {}", "fn also_ships() {}"])

    def test_the_line_after_a_test_block_is_not_swallowed(self):
        """The precedence bug: `a <= 0 and "{" in s or a < 0` bound as `(a and b) or c`."""
        from tools.kloc import strip_rust

        src = "#[cfg(test)]\nmod t {\n}\nfn survives() {}\n"
        self.assertIn("fn survives() {}", strip_rust(src))

    def test_assembly_comments_of_every_flavour(self):
        from tools.kloc import strip_asm

        src = "csrr t0, mhartid  # a comment\n; whole line\n// also\nwfi\n"
        self.assertEqual(strip_asm(src), ["csrr t0, mhartid", "wfi"])

    def test_the_real_gate_is_inside_its_budget(self):
        from tools import kloc

        counts = kloc.count_tree(os.path.join(kloc.REPO, "gate"))
        total = sum(counts.values())
        if not counts:
            self.skipTest("no gate/ in this tree")
        stage = (
            "stage2"
            if os.path.exists(os.path.join(kloc.REPO, "gate", "src", "transition.rs"))
            else "stage1"
        )
        label = "Stage-II" if stage == "stage2" else "Stage-I"
        self.assertLessEqual(total, kloc.BUDGETS[stage],
                             f"the gate is over its {label} budget at {total} lines")
        self.assertGreater(total, 500, "a suspiciously small gate suggests miscounting")


class TestDoctor(unittest.TestCase):
    """The prerequisite check. It has to be right about a *broken* machine.

    On a healthy machine every check trivially passes, which proves nothing.
    The interesting cases are the two that cost this project real time: a
    `rustup` whose shims resolve to no toolchain (so `which cargo` succeeds and
    running it does not), and a missing `rust-objcopy` (which downgrades the
    build's cross-check without failing it).
    """

    def test_a_cargo_shim_with_no_toolchain_is_not_ok(self):
        from tools import doctor

        with mock.patch.object(doctor.shutil, "which", return_value="/usr/bin/cargo"), \
                mock.patch.object(doctor, "_run", return_value=(1, "error: rustup could "
                                                                "not choose a version")):
            c = doctor.check_cargo()
        self.assertFalse(c.ok)
        self.assertEqual(c.kind, doctor.REQUIRED)
        self.assertIn("rustup default stable", c.fix)

    def test_a_working_cargo_is_ok(self):
        from tools import doctor

        with mock.patch.object(doctor.shutil, "which", return_value="/usr/bin/cargo"), \
                mock.patch.object(doctor, "_run", return_value=(0, "cargo 1.97.1")):
            c = doctor.check_cargo()
        self.assertTrue(c.ok)
        self.assertEqual(c.detail, "cargo 1.97.1")

    def test_a_missing_riscv_target_names_the_command_that_adds_it(self):
        from tools import doctor

        with mock.patch.object(doctor, "_run",
                               return_value=(0, "x86_64-unknown-linux-gnu")):
            c = doctor.check_riscv_target()
        self.assertFalse(c.ok)
        self.assertIn(f"rustup target add {doctor.RISCV_TARGET}", c.fix)

    def test_a_missing_objcopy_is_a_warning_not_a_failure(self):
        from tools import doctor

        with mock.patch.object(doctor.shutil, "which", return_value=None):
            c = doctor.check_objcopy()
        self.assertFalse(c.ok)
        self.assertEqual(c.kind, doctor.OPTIONAL, "objcopy must not block a build")
        self.assertIn("cross-check", c.cost)

    def test_the_objcopy_candidates_match_the_builds(self):
        """Two lists in two files; a drift here makes the doctor lie."""
        from tools import build, doctor

        self.assertEqual(doctor.OBJCOPY_CANDIDATES, build.OBJCOPY_CANDIDATES)

    def test_only_required_failures_set_the_exit_code(self):
        from tools import doctor

        healthy = doctor.Check("x", doctor.REQUIRED, True, "fine")
        warned = doctor.Check("y", doctor.OPTIONAL, False, "absent", cost="less checking")
        broken = doctor.Check("z", doctor.REQUIRED, False, "absent", cost="nothing builds")

        for checks, expected in (([healthy, warned], 0), ([healthy, broken], 1)):
            with mock.patch.object(doctor, "run_checks", return_value=checks):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = doctor.main([])
            self.assertEqual(code, expected, out.getvalue())

    def test_lake_is_asked_where_the_toolchain_is_pinned(self):
        """From anywhere else elan resolves its default and may download it."""
        from tools import doctor

        pinned = pathlib.Path(doctor.REPO, "formal", "lean-toolchain").read_text().strip()
        calls = []

        def run(argv, timeout=60.0, cwd=None):
            calls.append((argv, cwd))
            return (0, pinned + " (default)") if argv[0] == "elan" else (0, "Lake version 5")

        with mock.patch.object(doctor.shutil, "which", side_effect=lambda name: "/bin/" + name), \
                mock.patch.object(doctor, "_run", side_effect=run):
            c = doctor.check_lean()
        self.assertTrue(c.ok)
        self.assertIn("Lake version 5", c.detail)
        self.assertEqual([cwd for argv, cwd in calls if argv[0] == "lake"],
                         [os.path.join(doctor.REPO, "formal")])

    def test_a_missing_pinned_toolchain_is_reported_and_not_fetched(self):
        from tools import doctor

        calls = []

        def run(argv, timeout=60.0, cwd=None):
            calls.append(argv[0])
            return 0, "leanprover/lean4:v0.0.1\nsome-other-toolchain (default)"

        with mock.patch.object(doctor.shutil, "which", side_effect=lambda name: "/bin/" + name), \
                mock.patch.object(doctor, "_run", side_effect=run):
            c = doctor.check_lean()
        self.assertNotIn("lake", calls)
        self.assertIn("fetches", c.detail)

    def test_the_whole_check_answers_promptly(self):
        """It ran a minute and a network download when lake was asked from the root."""
        from tools import doctor

        began = time.monotonic()
        doctor.run_checks()
        self.assertLess(time.monotonic() - began, 30)

    def test_json_is_machine_readable(self):
        from tools import doctor

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            doctor.main(["--json"])
        report = json.loads(out.getvalue())
        self.assertIn("ok", report)
        self.assertEqual({c["name"] for c in report["checks"]},
                         {c.name for c in doctor.run_checks()})

    def test_this_very_interpreter_satisfies_the_python_check(self):
        from tools import doctor

        self.assertTrue(doctor.check_python().ok,
                        "the suite is running, so its Python must be new enough")

    def test_the_doom_toolchain_names_both_halves_of_what_is_missing(self):
        from tools import doctor

        with mock.patch.object(doctor.build_doom, "find_tool", return_value=None), \
                mock.patch.object(doctor.build_doom, "find_picolibc", return_value=None):
            c = doctor.check_doom_toolchain()
        self.assertFalse(c.ok)
        self.assertEqual(c.kind, doctor.OPTIONAL, "Doom is operator cargo, not a dependency")
        for tool in doctor.DOOM_TOOLS:
            self.assertIn(tool, c.detail)
        self.assertIn("picolibc", c.detail)
        self.assertTrue(any("install-doom-toolchain" in line for line in c.fix))

    def test_the_doom_checks_search_where_the_build_searches(self):
        """The rootless prefix counts, not just PATH."""
        from pathlib import Path
        from tools import build_doom, doctor

        with mock.patch.object(build_doom, "find_tool", side_effect=lambda n: "/x/" + n), \
                mock.patch.object(build_doom, "find_picolibc",
                                  return_value=Path("/x/picolibc/riscv64-unknown-elf")), \
                mock.patch.object(doctor, "_run", return_value=(0, "14.2.0")):
            c = doctor.check_doom_toolchain()
        self.assertTrue(c.ok)
        self.assertIn("14.2.0", c.detail)

    def test_a_missing_iwad_does_not_ask_the_repository_to_ship_one(self):
        from tools import doctor

        with mock.patch.object(doctor.os.path, "isfile", return_value=False):
            c = doctor.check_iwad()
        self.assertFalse(c.ok)
        self.assertEqual(c.kind, doctor.OPTIONAL)
        self.assertTrue(any("freedoom" in line for line in c.fix))

    def test_the_doom_tool_names_come_from_the_build(self):
        """The doctor must report on what build_doom actually looks for."""
        from tools import build_doom, doctor

        self.assertEqual(
            doctor.DOOM_TOOLS,
            (build_doom.DEFAULT_GCC, build_doom.DEFAULT_OBJCOPY),
        )
        self.assertEqual(
            doctor.DEFAULT_PICOLIBC_PREFIX, build_doom.DEFAULT_PICOLIBC_PREFIX
        )


class TestInventory(unittest.TestCase):
    """§14's metric: what a deployment is made of, computed from its history."""

    def _transcript(self, records: list[dict]) -> str:
        d = self.enterContext(tempfile.TemporaryDirectory())
        path = os.path.join(d, "t.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"seq": 0, "t_wall": 0, "dir": "note", "name": "session",
                                "args": {"backend": "gateport-uart",
                                         "capabilities": ["peek", "poke"]}}) + "\n")
            for i, rec in enumerate(records, start=1):
                f.write(json.dumps({"seq": i, "t_wall": 0, **rec}) + "\n")
        return path

    def test_a_machine_that_installed_nothing_has_an_empty_inventory(self):
        """§9.7: a machine with zero recipes installed is valid."""
        from tools.inventory import inventory_from_transcript

        inv = inventory_from_transcript(self._transcript([]))
        self.assertEqual(inv["inventory"], [])
        self.assertEqual(inv["backend"], "gateport-uart")

    def test_poked_code_only_counts_once_something_entered_it(self):
        """Bytes nobody ever executed are data, not an abstraction."""
        from tools.inventory import inventory_from_transcript

        unentered = self._transcript([
            {"dir": "cmd", "name": "poke", "args": {"addr": 0x8000_0000,
                                                    "data": {"len": 64}}}])
        self.assertEqual(inventory_from_transcript(unentered)["inventory"], [])

        entered = self._transcript([
            {"dir": "cmd", "name": "poke", "args": {"addr": 0x8000_0000,
                                                    "data": {"len": 64}}},
            {"dir": "cmd", "name": "run", "args": {"hart": 1, "pc": 0x8000_0000,
                                                   "priv": 1}}])
        inv = inventory_from_transcript(entered)
        self.assertEqual(inv["inventory"], ["code@0x80000000"])
        self.assertEqual(inv["harts_used"], [1])
        self.assertEqual(inv["privileges_used"], ["S"])

    def test_a_direct_route_is_a_reflex_and_is_named_by_its_vector(self):
        from tools.inventory import inventory_from_transcript

        path = self._transcript([
            {"dir": "cmd", "name": "poke", "args": {"addr": 0x8020_0000,
                                                    "data": {"len": 8}}},
            {"dir": "cmd", "name": "route", "args": {"vec": 25,
                                                     "target": {"kind": "direct",
                                                                "pc": 0x8020_0000,
                                                                "priv": 1}}}])
        inv = inventory_from_transcript(path)
        self.assertEqual(inv["reflexes"][0]["name"], "exception:ecall-s")
        self.assertIn("reflex:exception:ecall-s", inv["inventory"])

    def test_a_port_route_is_not_a_reflex(self):
        from tools.inventory import inventory_from_transcript

        path = self._transcript([
            {"dir": "cmd", "name": "route", "args": {"vec": 266,
                                                     "target": {"kind": "port"}}}])
        inv = inventory_from_transcript(path)
        self.assertEqual(inv["reflexes"], [])
        self.assertEqual(inv["vectors_routed_to_port"][0]["name"], "plic:10")

    def test_refusals_are_counted_and_do_not_install_anything(self):
        from tools.inventory import inventory_from_transcript

        path = self._transcript([
            {"dir": "cmd", "name": "route", "ok": False, "error": "unsupported",
             "args": {"vec": 266, "target": {"kind": "port"}}}])
        inv = inventory_from_transcript(path)
        self.assertEqual(inv["refused"], {"route": 1})
        self.assertEqual(inv["reflexes"], [])

    def test_adjacent_pokes_coalesce_into_one_region(self):
        from tools.inventory import inventory_from_transcript

        path = self._transcript([
            {"dir": "cmd", "name": "poke", "args": {"addr": 0x8000_0000,
                                                    "data": {"len": 16}}},
            {"dir": "cmd", "name": "poke", "args": {"addr": 0x8000_0010,
                                                    "data": {"len": 16}}},
            {"dir": "cmd", "name": "run", "args": {"hart": 0, "pc": 0x8000_0000,
                                                   "priv": 3}}])
        inv = inventory_from_transcript(path)
        self.assertEqual(len(inv["installed_code"]), 1)
        self.assertEqual(inv["installed_code"][0]["len"], 32)

    def test_adjacent_named_segments_cover_one_coalesced_image(self):
        from tools.inventory import inventory_from_transcript

        path = self._transcript([
            {"dir": "cmd", "name": "poke", "args": {"addr": 0x8022_0000,
                                                    "data": {"len": 16}}},
            {"dir": "cmd", "name": "poke", "args": {"addr": 0x8022_0010,
                                                    "data": {"len": 16}}},
            {"dir": "cmd", "name": "run", "args": {"hart": 1, "pc": 0x8022_0000,
                                                   "priv": 1}},
            {"dir": "cmd", "name": "run", "args": {"hart": 1, "pc": 0x8022_0008,
                                                   "priv": 1}},
            {"dir": "note", "name": "note", "args": {
                "text": "name adjacent image segments",
                "inventory": {
                    "item": "resident-cargo",
                    "evidence": {
                        "regions": [
                            {"addr": 0x8022_0000, "len": 16},
                            {"addr": 0x8022_0010, "len": 16},
                        ],
                        "entries": [0x8022_0000],
                    },
                },
            }},
        ])
        inv = inventory_from_transcript(path)
        self.assertEqual(inv["inventory"], ["resident-cargo"])
        self.assertEqual(inv["inventory_notes_rejected"], [])

    def test_semantic_inventory_names_require_machine_evidence(self):
        from tools.inventory import inventory_from_transcript

        path = self._transcript([
            {"dir": "cmd", "name": "poke", "args": {"addr": 0x8022_0000,
                                                    "data": {"len": 64}}},
            {"dir": "cmd", "name": "run", "args": {"hart": 1, "pc": 0x8022_0000,
                                                   "priv": 1}},
            {"dir": "note", "name": "note", "args": {
                "text": "name installed cargo",
                "inventory": {
                    "item": "virtio-net-reflex",
                    "evidence": {
                        "regions": [{"addr": 0x8022_0000, "len": 64}],
                        "entries": [0x8022_0000],
                    },
                },
            }},
        ])
        inv = inventory_from_transcript(path)
        self.assertEqual(inv["inventory"], ["virtio-net-reflex"])
        self.assertEqual(inv["inventory_notes_rejected"], [])

    def test_a_semantic_name_without_its_claimed_poke_is_rejected(self):
        from tools.inventory import inventory_from_transcript

        path = self._transcript([
            {"dir": "note", "name": "note", "args": {
                "text": "wishful naming",
                "inventory": {
                    "item": "ghost-ring",
                    "evidence": {
                        "regions": [{"addr": 0x8160_0000, "len": 16448}],
                    },
                },
            }},
        ])
        inv = inventory_from_transcript(path)
        self.assertEqual(inv["inventory"], [])
        self.assertIn("no successful poke", inv["inventory_notes_rejected"][0]["reason"])

    def test_a_pmp_inventory_name_requires_the_exact_sysreg_write(self):
        from tools.inventory import inventory_from_transcript

        path = self._transcript([
            {"dir": "cmd", "name": "sysreg",
             "args": {"csr": "pmpcell", "rw": "w", "value": 0x8040_0010, "hart": 1}},
            {"dir": "note", "name": "note", "args": {
                "text": "name the installed boundary",
                "inventory": {
                    "item": "isolation:pmp-cell",
                    "evidence": {
                        "sysregs": [
                            {"csr": "pmpcell", "hart": 1, "value": 0x8040_0010},
                        ],
                    },
                },
            }},
        ])
        self.assertEqual(
            inventory_from_transcript(path)["inventory"],
            ["isolation:pmp-cell"],
        )

    def test_the_committed_demo_transcripts_still_compute(self):
        from tools.inventory import inventory_from_transcript

        for name in ("m0-exit", "m1-exit"):
            path = os.path.join(REPO, "bench", "results", name, "transcript.jsonl")
            with self.subTest(name=name):
                self.assertTrue(os.path.isfile(path), path)
                inv = inventory_from_transcript(path)
                self.assertIsInstance(inv["inventory"], list)
                self.assertTrue(inv["backend"])


if __name__ == "__main__":
    unittest.main()
