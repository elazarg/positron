"""The mind's surface, and the properties that make it worth calling one.

The mission itself needs a live machine and is exercised by
`./positron world doom --mind`; what is tested here is the contract that makes
that mission mean anything. A mind that could reach past `submit` into the
world's Python, or that could stall the machine by thinking, would demonstrate
nothing about operating a real one.
"""

from __future__ import annotations

import threading
import time
import types
import unittest
from unittest import mock
from typing import Any

import harness.worlds.mind as mind_module
from harness.devices.virtio_net import F_MAC, VirtioNetContinuation
from harness.protocol import schema
from harness.protocol.schema import Nak
from harness.verbs.api import RigClosed, VerbError
from harness.worlds.mind import (
    MindPartial,
    MindPort,
    MindRefused,
    MindUncertain,
    MindUnsettled,
    ScriptedMind,
)


class FakeRepl:
    """Stands in for `harness.cli.Repl`: argv in, text out."""

    def __init__(self) -> None:
        self.seen: list[list[str]] = []

    def dispatch(self, argv):
        self.seen.append(list(argv))
        if argv[0] == "boom":
            raise RuntimeError("the machine said no")
        return f"ok:{' '.join(argv)}"


class FakeRig:
    def __init__(self) -> None:
        self.memory = bytearray(1 << 16)
        self.pokes: list[tuple[int, int]] = []
        self.runs: list[tuple[int, int]] = []

    def peek(self, address, length):
        return bytes(self.memory[address : address + length])

    def poke(self, address, data):
        self.memory[address : address + len(data)] = data
        self.pokes.append((address, len(data)))

    def poke_chunked(self, address, data):
        self.poke(address, data)

    def run(self, hart, pc, regs, priv):
        self.runs.append((hart, pc, dict(regs), priv))


class FakeWorld:
    def __init__(self) -> None:
        self.rig = FakeRig()
        self.raw = None
        self.component_plan = {
            "virtio-net": {
                "hart": 1, "image": "/nonexistent.elf", "entry": "_net_start",
                "sp": 0x100, "config_addr": 0x200, "config": "00" * 8,
                "stats_addr": 0x1000, "stats": 3,
            },
        }


def make_port() -> tuple[MindPort, FakeWorld, FakeRepl]:
    world, repl = FakeWorld(), FakeRepl()
    port = MindPort(world, repl, {"frame_ring": 0x2000, "rings": [("app_in", 0x3000, 0)]})
    return port, world, repl


class Servicer:
    """Stands in for the presentation loop: services the port until stopped."""

    def __init__(self, port: MindPort) -> None:
        self.port = port
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        while not self.stop.is_set():
            if self.port.service() == 0:
                time.sleep(0.002)

    def close(self) -> None:
        self.stop.set()
        self.thread.join(2)


class MindPortSurfaceTests(unittest.TestCase):
    def test_unknown_commands_fall_through_to_the_ordinary_verb_set(self) -> None:
        """The mind is not given a private language; it gets the verbs."""
        port, _world, repl = make_port()
        self.addCleanup(Servicer(port).close)
        self.assertEqual(port.submit("peek 0x1000 8"), "ok:peek 0x1000 8")
        self.assertEqual(repl.seen, [["peek", "0x1000", "8"]])

    def test_a_failing_command_is_refused_not_raised_into_the_world(self) -> None:
        port, _world, _repl = make_port()
        self.addCleanup(Servicer(port).close)
        with self.assertRaises(MindRefused):
            port.submit("boom")

    def test_an_unknown_component_is_refused_with_the_known_ones(self) -> None:
        port, _world, _repl = make_port()
        self.addCleanup(Servicer(port).close)
        with self.assertRaises(MindRefused) as caught:
            port.submit("stats nonesuch")
        self.assertIn("virtio-net", str(caught.exception))

    def test_observations_read_the_machine_not_a_python_object(self) -> None:
        port, world, _repl = make_port()
        world.rig.memory[0x2000 + 40 : 0x2000 + 48] = (77).to_bytes(8, "little")
        world.rig.memory[0x2000 + 48 : 0x2000 + 56] = (12).to_bytes(8, "little")
        self.addCleanup(Servicer(port).close)
        self.assertEqual(port.submit("frames"), "published=77 consumed=12")

    def test_configure_re_pokes_exactly_what_the_launch_used(self) -> None:
        """A replaced reflex must be the same reflex, not a similar one."""
        port, world, _repl = make_port()
        self.addCleanup(Servicer(port).close)
        port.submit("configure virtio-net")
        self.assertEqual(world.rig.pokes, [(0x200, 8)])
        self.assertEqual(bytes(world.rig.memory[0x200:0x208]), b"\0" * 8)

    def test_start_names_every_register_the_entry_reads(self) -> None:
        """`run` preserves what it is not given.

        A reflex restarted on a hart that has run something before inherits
        whatever that left in the argument registers, and this entry takes its
        generation in one. Leaving them unnamed made a restart depend on the
        corpse of the previous occupant.
        """
        port, world, _repl = make_port()
        self.addCleanup(Servicer(port).close)
        image = types.SimpleNamespace(symbols={"_net_start": 0x8000},
                                      load_plan=lambda: [])
        with mock.patch.object(mind_module.ElfImage, "from_file", return_value=image):
            answer = port.submit("start virtio-net")
        self.assertEqual(len(world.rig.runs), 1)
        hart, pc, registers, _priv = world.rig.runs[0]
        self.assertEqual((hart, pc), (1, 0x8000))
        self.assertEqual(registers.get("a0"), 0)
        self.assertEqual(registers.get("a1"), 0)
        self.assertEqual(registers.get("sp"), 0x100)
        self.assertIn("a0=0", answer)

    def test_every_command_is_logged_with_what_it_answered(self) -> None:
        port, _world, _repl = make_port()
        self.addCleanup(Servicer(port).close)
        port.submit("peek 0 4")
        self.assertEqual(len(port.log), 1)
        self.assertEqual(port.log[0]["command"], "peek 0 4")
        self.assertIn("seconds", port.log[0])


class MindPacingTests(unittest.TestCase):
    """The property that makes "even if slower" true."""

    def test_the_world_is_never_blocked_by_a_mind_that_says_nothing(self) -> None:
        port, _world, _repl = make_port()
        started = time.monotonic()
        for _ in range(50):
            self.assertEqual(port.service(), 0)
        self.assertLess(time.monotonic() - started, 1.0)

    def test_service_honours_its_budget(self) -> None:
        """One slow command must not let the mind monopolise the loop."""
        port, _world, _repl = make_port()
        replies = []
        threads = []
        for index in range(6):
            thread = threading.Thread(
                target=lambda i=index: replies.append(port.submit(f"peek {i} 4")),
                daemon=True,
            )
            threads.append(thread)
            thread.start()
        deadline = time.monotonic() + 2.0
        while port.requests.qsize() < 6 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(port.service(budget=2), 2)
        self.assertEqual(port.service(budget=2), 2)

        self.assertEqual(port.requests.qsize(), 2)
        self.assertEqual(port.service(budget=2), 2)
        for thread in threads:
            thread.join(2)
        self.assertEqual(len(replies), 6)

    def test_a_closed_world_refuses_rather_than_hanging_the_mind(self) -> None:
        port, _world, _repl = make_port()
        waiting: list[Any] = []

        def ask():
            try:
                port.submit("peek 0 4", timeout=5)
            except MindRefused as exc:
                waiting.append(exc)

        thread = threading.Thread(target=ask, daemon=True)
        thread.start()
        deadline = time.monotonic() + 2.0
        while port.requests.qsize() < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        port.drain()
        thread.join(3)
        self.assertFalse(thread.is_alive(), "the mind hung on a dead world")
        self.assertEqual(len(waiting), 1)


class ScriptedMindTests(unittest.TestCase):
    def test_the_mission_only_ever_sends_text(self) -> None:
        """The whole claim: a model behind this surface would do the same."""
        sent: list[str] = []

        class Recording:
            def submit(self, command, timeout=30.0):
                sent.append(command)
                if command == "frames":
                    return f"published={len(sent) * 10} consumed=0"
                if command == "components":
                    return ("virtio-net hart=1 entry=_net_start image=x\n"
                            "terminal-stream hart=2 entry=_t image=y")
                if command.startswith("stats"):
                    return "1 57005 0 0 0 0 0 0 0 0"
                return "ok"

        mind = ScriptedMind(Recording(), lambda _line: None)
        mind._monitor()
        self.assertTrue(sent)
        self.assertTrue(all(isinstance(command, str) for command in sent))
        self.assertIn("components", sent)
        self.assertIn("frames", sent)

    def test_a_reflex_that_never_faults_is_reported_not_invented(self) -> None:
        """A repair that never happened must not be claimed as one."""

        class Healthy:
            def submit(self, command, timeout=30.0):
                if command.startswith("stats"):
                    return "1 0 0 0 0 0 0 0 0 0"
                if command == "frames":
                    return "published=1 consumed=0"
                return "ok"

        mind = ScriptedMind(Healthy(), lambda _line: None)
        mind.DETECT_TIMEOUT = 0.3
        mind.SAMPLE_GAP = 0.05
        mind._repair()
        self.assertEqual(mind.findings[-1]["step"], "detect")
        self.assertFalse(mind.findings[-1]["ok"])
        self.assertNotIn("repair", [f["step"] for f in mind.findings])

    def test_a_fault_it_does_find_is_repaired_through_the_verb_set(self) -> None:
        sent: list[str] = []
        health = {"error": "57005"}

        class Faulted:
            def submit(self, command, timeout=30.0):
                sent.append(command)
                if command.startswith("stats"):
                    return f"1 {health['error']} 0 0 0 0 0 0 0 0"
                if command == "frames":
                    return f"published={len(sent) * 10} consumed=0"
                if command == "components":
                    return "virtio-net hart=1 entry=_net_start image=x"
                if command.startswith("start"):
                    health["error"] = "0"
                return "ok"

        mind = ScriptedMind(Faulted(), lambda _line: None)
        mind.DETECT_TIMEOUT = 0.3
        mind.SAMPLE_GAP = 0.05
        mind._repair()
        steps = {finding["step"]: finding["ok"] for finding in mind.findings}
        self.assertTrue(steps.get("detect"))
        self.assertTrue(steps.get("repair"))
        self.assertEqual(
            [c for c in sent if c.split()[0] in ("park", "load", "configure", "start")],
            ["park 1", "load virtio-net", "configure virtio-net", "start virtio-net"],
        )


class FaultyRig:
    """Memory with one scripted failure: the Nth poke or the Nth peek.

    `lands` decides whether a failing poke changed memory before the answer
    was lost, which is exactly what the caller cannot know.
    """

    def __init__(self) -> None:
        self.memory = bytearray(1 << 16)
        self.pokes: list[tuple[int, int]] = []
        self.peeks: list[tuple[int, int]] = []
        self.fail_poke = self.fail_peek = 0
        self.error: Exception = RigClosed("poke got no answer in 30.0s")
        self.lands = False
        self.read_only = False

    def peek(self, address, length):
        self.peeks.append((address, length))
        if len(self.peeks) == self.fail_peek:
            raise self.error
        return bytes(self.memory[address : address + length])

    def poke(self, address, data):
        self.pokes.append((address, len(data)))
        failing = len(self.pokes) == self.fail_poke
        if not self.read_only and (not failing or self.lands):
            self.memory[address : address + len(data)] = data
        if failing:
            raise self.error


#: Two segments, like the image the review's probe used, and a third so that
#: "the rest was never sent" is distinguishable from "the last one failed".
SEGMENTS = [(0x4000, b"A" * 64), (0x5000, b"B" * 96), (0x6000, b"C" * 32)]
TOTAL = sum(len(data) for _address, data in SEGMENTS)


class LoadFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.world = FakeWorld()
        self.world.rig = self.rig = FaultyRig()
        self.port = MindPort(self.world, FakeRepl(), {"frame_ring": 0, "rings": []})
        self.addCleanup(Servicer(self.port).close)
        image = types.SimpleNamespace(symbols={"_net_start": 0x4000},
                                      load_plan=lambda: list(SEGMENTS))
        patcher = mock.patch.object(mind_module.ElfImage, "from_file",
                                    return_value=image)
        patcher.start()
        self.addCleanup(patcher.stop)

    def effect(self) -> dict[str, Any]:
        return self.port.log[-1]["effect"]

    def holds(self, index: int) -> bool:
        address, data = SEGMENTS[index]
        return bytes(self.rig.memory[address : address + len(data)]) == data


class MindLoadProgressTests(LoadFixture):
    """A load is several writes. What it says must survive any of them failing."""

    def test_control_a_clean_load_accounts_for_every_byte_by_read_back(self) -> None:
        answer = self.port.submit("load virtio-net")
        self.assertTrue(answer.startswith(f"loaded virtio-net {TOTAL} bytes"), answer)
        effect = self.effect()
        self.assertEqual(effect["outcome"], "loaded")
        self.assertEqual(effect["bytes"]["written"], TOTAL)
        self.assertEqual(effect["writes_sent"], len(SEGMENTS))
        self.assertTrue(all(self.holds(index) for index in range(len(SEGMENTS))))
        # inspected before and read back after, once per write
        self.assertEqual(len(self.rig.peeks), 2 * len(SEGMENTS))

    def test_interrupting_each_segment_is_partial_with_exact_progress(self) -> None:
        """The review's probe, for every segment: never "refused"."""
        for failing in range(1, len(SEGMENTS) + 1):
            with self.subTest(failing_write=failing):
                self.setUp()
                self.rig.fail_poke = failing
                with self.assertRaises(MindPartial) as caught:
                    self.port.submit("load virtio-net")
                self.assertNotIsInstance(caught.exception, MindRefused)
                self.assertTrue(self.port.log[-1]["answer"].startswith("PARTIAL "))
                counts = self.effect()["bytes"]
                done = sum(len(data) for _a, data in SEGMENTS[: failing - 1])
                lost = len(SEGMENTS[failing - 1][1])
                self.assertEqual(self.effect()["outcome"], "partial")
                self.assertEqual(counts["written"], done, "known written and read back")
                self.assertEqual(counts["uncertain"], lost, "sent, answer lost")
                self.assertEqual(counts["unsent"], TOTAL - done - lost)
                self.assertEqual(self.effect()["writes_sent"], failing)
                # and the claim is true of the machine
                for index in range(failing - 1):
                    self.assertTrue(self.holds(index))
                # nothing was sent after the failure
                self.assertEqual(len(self.rig.pokes), failing)
                states = {row["address"]: row["state"] for row in self.effect()["ranges"]}
                self.assertEqual(states[SEGMENTS[failing - 1][0]], "uncertain")
                self.assertIn(f"0x{SEGMENTS[failing - 1][0]:x}", str(caught.exception))

    def test_rejected_before_anything_was_sent_is_a_refusal_and_sends_nothing(self) -> None:
        with self.assertRaises(MindRefused) as caught:
            self.port.submit("load nonesuch")
        self.assertNotIsInstance(caught.exception, MindUnsettled)
        with mock.patch.object(mind_module.ElfImage, "from_file",
                               side_effect=OSError("no such image")):
            with self.assertRaises(MindRefused) as caught:
                self.port.submit("load virtio-net")
        self.assertIn("nothing was sent", str(caught.exception))
        self.assertEqual(self.rig.pokes, [])
        self.assertEqual(self.rig.peeks, [])
        self.assertEqual(self.port.loads, {})

    def test_a_gate_refusal_that_changed_nothing_is_a_refusal(self) -> None:
        """Sent, refused, and read back unchanged: the machine is as it was."""
        self.rig.fail_poke = 1
        self.rig.error = VerbError(Nak.GATE_RANGE, "poke refused")
        with self.assertRaises(MindRefused):
            self.port.submit("load virtio-net")
        effect = self.effect()
        self.assertIn("gate refused (gate_range)", effect["error"])
        self.assertEqual(effect["outcome"], "refused")
        self.assertEqual(effect["bytes"]["rejected"], len(SEGMENTS[0][1]))
        self.assertEqual(effect["bytes"]["unsent"], TOTAL - len(SEGMENTS[0][1]))
        self.assertFalse(self.holds(0))

    def test_counterexample_the_same_refusal_after_a_write_landed_is_partial(self) -> None:
        self.rig.fail_poke = 2
        self.rig.error = VerbError(Nak.GATE_RANGE, "poke refused")
        with self.assertRaises(MindPartial):
            self.port.submit("load virtio-net")
        counts = self.effect()["bytes"]
        self.assertEqual(counts["written"], len(SEGMENTS[0][1]))
        self.assertEqual(counts["rejected"], len(SEGMENTS[1][1]))
        self.assertEqual(counts["uncertain"], 0, "the gate answered; it was asked")

    def test_missing_read_back_is_not_reported_as_loaded(self) -> None:
        """Acknowledged is not verified. The third peek is the first read-back."""
        self.rig.fail_peek = 2
        with self.assertRaises(MindPartial):
            self.port.submit("load virtio-net")
        counts = self.effect()["bytes"]
        self.assertEqual(counts["unverified"], len(SEGMENTS[0][1]))
        self.assertEqual(counts["written"], 0)
        self.assertEqual(counts["unsent"], TOTAL - len(SEGMENTS[0][1]))

    def test_memory_that_does_not_take_the_write_is_a_mismatch_not_a_load(self) -> None:
        self.rig.read_only = True
        with self.assertRaises(MindPartial):
            self.port.submit("load virtio-net")
        self.assertEqual(self.effect()["bytes"]["mismatch"], TOTAL)
        self.assertEqual(self.effect()["bytes"]["written"], 0)

    def test_a_failed_inspection_sends_no_write(self) -> None:
        self.rig.fail_peek = 1
        self.rig.error = RigClosed("peek got no answer in 30.0s")
        with self.assertRaises(MindRefused):
            self.port.submit("load virtio-net")
        self.assertEqual(self.rig.pokes, [])
        self.assertEqual(self.effect()["writes_sent"], 0)
        self.assertEqual(self.effect()["bytes"]["unsent"], TOTAL)

    def test_a_retry_finds_the_lost_write_landed_and_rewrites_nothing(self) -> None:
        self.rig.fail_poke = 2
        self.rig.lands = True
        with self.assertRaises(MindPartial):
            self.port.submit("load virtio-net")
        self.assertEqual(self.effect()["bytes"]["uncertain"], len(SEGMENTS[1][1]))
        pokes_before = len(self.rig.pokes)

        answer = self.port.submit("load virtio-net")
        effect = self.effect()
        self.assertEqual(effect["attempt"], 2)
        self.assertEqual(effect["outcome"], "loaded")
        self.assertEqual(effect["reconciled_previous_attempt"]["uncertain"],
                         {"landed": len(SEGMENTS[1][1]), "absent": 0})
        self.assertEqual(effect["reconciled_previous_attempt"]["unsent"],
                         {"landed": 0, "absent": len(SEGMENTS[2][1])})
        # only the segment that was never sent is written; the first two are
        # found, not assumed and not rewritten
        self.assertEqual(self.rig.pokes[pokes_before:], [(0x6000, 32)])
        self.assertEqual(effect["bytes"]["present"], 64 + 96)
        self.assertEqual(effect["bytes"]["written"], 32)
        self.assertIn("reconciled from the actual bytes", answer)

    def test_a_retry_finds_the_lost_write_did_not_land_and_writes_it(self) -> None:
        self.rig.fail_poke = 2
        self.rig.lands = False
        with self.assertRaises(MindPartial):
            self.port.submit("load virtio-net")
        pokes_before = len(self.rig.pokes)
        self.port.submit("load virtio-net")
        effect = self.effect()
        self.assertEqual(effect["reconciled_previous_attempt"]["uncertain"],
                         {"landed": 0, "absent": len(SEGMENTS[1][1])})
        self.assertEqual(self.rig.pokes[pokes_before:], [(0x5000, 96), (0x6000, 32)])
        self.assertTrue(all(self.holds(index) for index in range(len(SEGMENTS))))

    def test_a_retry_does_not_trust_what_the_last_attempt_verified(self) -> None:
        """Bytes read back a minute ago are a memory, not an observation."""
        self.rig.fail_poke = 2
        with self.assertRaises(MindPartial):
            self.port.submit("load virtio-net")
        self.assertTrue(self.holds(0))
        self.rig.memory[0x4000:0x4004] = b"\xff\xff\xff\xff"   # something else wrote here
        pokes_before = len(self.rig.pokes)
        self.port.submit("load virtio-net")
        self.assertIn((0x4000, 64), self.rig.pokes[pokes_before:])
        self.assertTrue(self.holds(0))

    def test_a_segment_larger_than_a_frame_is_accounted_chunk_by_chunk(self) -> None:
        big = bytes(range(256)) * ((schema.MAX_PAYLOAD * 2 + 512) // 256)
        image = types.SimpleNamespace(symbols={}, load_plan=lambda: [(0x8000, big)])
        self.rig.fail_poke = 2
        with mock.patch.object(mind_module.ElfImage, "from_file", return_value=image):
            with self.assertRaises(MindPartial):
                self.port.submit("load virtio-net")
        counts = self.effect()["bytes"]
        self.assertEqual(counts["written"], schema.MAX_PAYLOAD)
        self.assertEqual(counts["uncertain"], schema.MAX_PAYLOAD)
        self.assertEqual(counts["unsent"], len(big) - 2 * schema.MAX_PAYLOAD)
        self.assertEqual(
            [(row["address"], row["length"], row["state"]) for row in self.effect()["ranges"]],
            [(0x8000, schema.MAX_PAYLOAD, "written"),
             (0x8000 + schema.MAX_PAYLOAD, schema.MAX_PAYLOAD, "uncertain"),
             (0x8000 + 2 * schema.MAX_PAYLOAD, len(big) - 2 * schema.MAX_PAYLOAD, "unsent")],
        )

    def test_verify_reports_what_is_there_and_writes_nothing(self) -> None:
        """What a worker that did not make the attempt can ask of the machine."""
        self.rig.fail_poke = 2
        with self.assertRaises(MindPartial):
            self.port.submit("load virtio-net")
        fresh = MindPort(self.world, FakeRepl(), {"frame_ring": 0, "rings": []})
        self.addCleanup(Servicer(fresh).close)
        pokes_before = len(self.rig.pokes)
        answer = fresh.submit("verify virtio-net")
        self.assertEqual(len(self.rig.pokes), pokes_before)
        self.assertIn(f"image={TOTAL} matching=64 differing={TOTAL - 64}", answer)
        self.assertIn("0x4000+64=present", answer)
        self.assertIn("0x5000+96=mismatch", answer)

    def test_a_port_failure_under_a_plain_verb_is_unknown_not_refused(self) -> None:
        class Dropping(FakeRepl):
            def dispatch(self, argv):
                raise RigClosed("poke got no answer in 30.0s")

        self.port.repl = Dropping()
        with self.assertRaises(MindUncertain) as caught:
            self.port.submit("poke 0x4000 00")
        self.assertNotIsInstance(caught.exception, MindRefused)
        self.assertTrue(self.port.log[-1]["answer"].startswith("UNKNOWN "))

    def test_a_busy_answer_is_unknown_because_the_request_may_still_land(self) -> None:
        """Seen live: `run` answered busy after 2 s, and the hart then ran."""
        class Busy(FakeRepl):
            def dispatch(self, argv):
                raise VerbError(Nak.BUSY, "run: the hart did not answer within "
                                          "the bounded wait")

        self.port.repl = Busy()
        with self.assertRaises(MindUncertain) as caught:
            self.port.submit("run 1 0x8000")
        self.assertIn("may still take effect", str(caught.exception))
        with mock.patch.object(self.rig, "run", create=True,
                               side_effect=VerbError(Nak.BUSY, "run: busy")):
            with self.assertRaises(MindUncertain):
                self.port.submit("start virtio-net")

    def test_control_a_gate_refusal_of_a_plain_verb_is_still_a_refusal(self) -> None:
        class Refusing(FakeRepl):
            def dispatch(self, argv):
                raise VerbError(Nak.GATE_RANGE, "no")

        self.port.repl = Refusing()
        with self.assertRaises(MindRefused) as caught:
            self.port.submit("poke 0x4000 00")
        self.assertIn("(gate_range)", str(caught.exception))


class ScriptedPort:
    """A world reduced to text, for driving `ScriptedMind` through a handoff.

    `successor` chooses what the reloaded reflex does: "acknowledges" freezes
    on the PXACKNOW ecall until resumed, "never-runs" stays at ready=0 error=0
    for ever, "rejects" sets its error slot, and "ready" comes up unaided.
    """

    RECORD = VirtioNetContinuation(
        features=F_MAC, mac=bytes.fromhex("525400123456"),
        rx_producer=7, rx_consumer=7, tx_producer=5, tx_consumer=5,
        nic_rx=7, nic_tx=5, drops=0,
    ).encode().hex()

    def __init__(self, successor: str = "acknowledges", rings_after: str = "",
                 partial_loads: int = 0, unsettled_starts: int = 0,
                 late_start: bool = True) -> None:
        self.unsettled_starts = unsettled_starts
        self.late_start = late_start
        self.successor = successor
        self.sent: list[str] = []
        self.started = self.resumed = False
        self.frames = 0
        self.rings_after = rings_after or "eth_rx=7/7 eth_tx=5/5 app_in=0/0 app_out=0/0"
        self.partial_loads = partial_loads
        self.with_continuation = False
        self.loaded = False

    def submit(self, command, timeout=30.0):
        self.sent.append(command)
        verb = command.split()[0]
        if verb == "symbols":
            return ("config=0x200 stats=0x1000 control=0x300 continuation=0x400 "
                    "continuation_bytes=96 scratch=0x500")
        if verb == "frames":
            self.frames += 10
            return f"published={self.frames} consumed=0"
        if verb == "rings":
            return self.rings_after if self.started else "eth_rx=7/7 eth_tx=5/5 app_in=0/0 app_out=0/0"
        if command.startswith("read 0x300"):
            return (2).to_bytes(8, "little").hex()
        if verb == "read":
            return self.RECORD
        if verb == "components":
            return "virtio-net hart=1 entry=_net_start image=x"
        if verb == "load" and self.partial_loads:
            self.partial_loads -= 1
            raise MindPartial("PARTIAL load virtio-net: write at 0x5000: RigClosed")
        if verb == "load":
            self.loaded = True
            self.started = False
        if verb == "configure":
            self.with_continuation = "continuation=" in command
        if verb == "start":
            self.resumed = False
            if self.unsettled_starts:
                self.unsettled_starts -= 1
                self.started = self.late_start
                raise MindUncertain("UNKNOWN (busy): run: the hart did not answer")
            self.started = True
        if verb == "run":
            self.resumed = True
        if verb == "snapshot":
            if self.successor == "acknowledges" and self.started and not self.resumed:
                return (f"pc=0x8020 priv=1 a0=0x0 a1=0x0 "
                        f"a7=0x{ScriptedMind.ACK_MAGIC:x} mcause=0x9 mepc=0x8020")
            return "pc=0x8000 priv=1 a0=0x0 a1=0x0 a7=0x0 mcause=0x8000000000000003"
        if verb == "stats":
            if self.loaded and not self.started:
                return "0 0 0 0 0 0 0 0 0 0"       # reloaded and never run
            if not self.started:
                return "1 0 7 5 0 0 0 7 5 0"
            if not self.with_continuation:
                return "1 0 0 0 0 0 0 7 5 0"       # the fallback: a fresh start
            if self.successor == "rejects":
                return "0 7 0 0 0 0 0 0 0 0"
            if self.successor == "ready" or (self.successor == "acknowledges" and self.resumed):
                return "1 0 7 5 0 0 0 7 5 0"
            if self.successor == "ready-fresh":
                return "1 0 0 0 0 0 0 7 5 0"
            return "0 0 0 0 0 0 0 0 0 0"
        return "ok"


class HandoffEvidenceTests(unittest.TestCase):
    """What the mind claims about a handoff, and what it measured to claim it."""

    def swap(self, port: ScriptedPort) -> dict[str, dict[str, Any]]:
        mind = ScriptedMind(port, lambda _line: None)
        with mock.patch.object(mind_module.time, "sleep", lambda _s: None), \
                mock.patch.object(ScriptedMind, "_await_ready",
                                  lambda self, name, timeout=10.0:
                                  self.port.submit(f"stats {name}").split()):
            mind._swap()
        self.mind = mind
        return {finding["step"]: finding for finding in mind.findings}

    def test_control_a_successor_frozen_on_its_acknowledge_is_evidence(self) -> None:
        steps = self.swap(ScriptedPort("acknowledges"))
        validated = steps["record-validated"]
        self.assertTrue(validated["ok"])
        self.assertEqual(validated["data"]["evidence"], "acknowledge-ecall")
        self.assertEqual(validated["data"]["a7"], ScriptedMind.ACK_MAGIC)
        self.assertTrue(steps["rendezvous"]["ok"])
        handoff = steps["handoff"]
        self.assertTrue(handoff["ok"])
        self.assertEqual(handoff["data"]["record"]["rx_producer"], 7)
        self.assertEqual(handoff["data"]["rings_after"]["eth_tx"], [5, 5])
        self.assertTrue(handoff["data"]["successor_ready"])
        # it says what it did not measure, in the sentence a person reads
        self.assertIn("Not measured here", handoff["detail"])
        self.assertNotIn("continued the Ethernet stream", handoff["detail"])

    def test_counterexample_a_successor_that_never_ran_is_not_validated(self) -> None:
        """ready=0 error=0 for ever: the zero error slot the old claim rested on."""
        steps = self.swap(ScriptedPort("never-runs"))
        self.assertFalse(steps["record-validated"]["ok"])
        self.assertEqual(steps["record-validated"]["data"]["evidence"], "none")
        self.assertFalse(steps["handoff"]["ok"])
        self.assertNotIn("rendezvous", steps)
        self.assertNotIn("run", [command.split()[0] for command in self.mind.port.sent],
                         "it answered a question that was not asked")
        self.assertTrue(steps["fallback"]["ok"])

    def test_a_rejected_record_is_reported_with_the_successors_error(self) -> None:
        steps = self.swap(ScriptedPort("rejects"))
        self.assertNotIn("record-validated", steps)
        self.assertFalse(steps["handoff"]["ok"])
        self.assertEqual(steps["handoff"]["data"]["successor_error"], 7)

    def test_a_successor_ready_unaided_is_validated_only_by_inherited_counters(self) -> None:
        steps = self.swap(ScriptedPort("ready"))
        self.assertTrue(steps["record-validated"]["ok"])
        self.assertEqual(steps["record-validated"]["data"]["evidence"],
                         "inherited-counters")
        steps = self.swap(ScriptedPort("ready-fresh"))
        self.assertFalse(steps["record-validated"]["ok"],
                         "zero counters are what a fresh start has")
        self.assertEqual(steps["record-validated"]["data"]["evidence"], "none")

    def test_counterexample_rewound_sequences_fail_the_handoff(self) -> None:
        steps = self.swap(ScriptedPort(
            "acknowledges", rings_after="eth_rx=0/0 eth_tx=0/0 app_in=0/0 app_out=0/0"))
        self.assertFalse(steps["handoff"]["ok"])
        self.assertIn("REWOUND", steps["handoff"]["detail"])

    def test_missing_ring_samples_claim_nothing_about_the_stream(self) -> None:
        steps = self.swap(ScriptedPort("acknowledges", rings_after="ok"))
        self.assertFalse(steps["handoff"]["ok"])
        self.assertIn("could not be compared", steps["handoff"]["detail"])

    def test_a_partial_load_is_retried_and_the_retry_is_on_the_record(self) -> None:
        port = ScriptedPort("acknowledges", partial_loads=1)
        steps = self.swap(port)
        self.assertEqual(port.sent.count("load virtio-net"), 2)
        self.assertTrue(steps["load"]["ok"])
        self.assertIn("stopped part way", steps["load"]["detail"])
        self.assertTrue(steps["handoff"]["ok"])

    def test_counterexample_a_load_that_stays_partial_is_never_started(self) -> None:
        port = ScriptedPort("acknowledges", partial_loads=2)
        steps = self.swap(port)
        self.assertFalse(steps["load"]["ok"])
        self.assertNotIn("start virtio-net", port.sent, "half an image was started")
        self.assertNotIn("handoff", steps)

    def test_a_start_that_landed_late_is_observed_and_not_sent_twice(self) -> None:
        """The live case: busy, and then the hart ran anyway."""
        port = ScriptedPort("acknowledges", unsettled_starts=1, late_start=True)
        steps = self.swap(port)
        self.assertEqual(port.sent.count("start virtio-net"), 1)
        self.assertFalse(steps["start"]["ok"])
        self.assertIn("not observed", steps["start"]["detail"])
        self.assertTrue(steps["record-validated"]["ok"])
        self.assertTrue(steps["handoff"]["ok"])

    def test_a_start_that_never_landed_is_found_out_by_looking(self) -> None:
        port = ScriptedPort("acknowledges", unsettled_starts=1, late_start=False)
        steps = self.swap(port)
        self.assertFalse(steps["record-validated"]["ok"])
        self.assertFalse(steps["handoff"]["ok"])
        # the fallback starts it once more, deliberately, from a clean load
        self.assertEqual(port.sent.count("start virtio-net"), 2)
        self.assertTrue(steps["fallback"]["ok"])

    def test_an_unsettled_command_ends_the_mission_as_unsettled_not_refused(self) -> None:
        class Dropping:
            def submit(self, command, timeout=30.0):
                raise MindUncertain("UNKNOWN (RigClosed): help got no answer")

        mind = ScriptedMind(Dropping(), lambda _line: None)
        findings = mind.run()
        self.assertFalse(findings[-1]["ok"])
        self.assertIn("left unsettled", findings[-1]["detail"])
        self.assertNotIn("refused", findings[-1]["detail"])

    def test_start_zeroes_the_register_the_acknowledge_evidence_rests_on(self) -> None:
        port, world, _repl = make_port()
        self.addCleanup(Servicer(port).close)
        image = types.SimpleNamespace(symbols={"_net_start": 0x8000},
                                      load_plan=lambda: [])
        with mock.patch.object(mind_module.ElfImage, "from_file", return_value=image):
            port.submit("start virtio-net")
        self.assertEqual(world.rig.runs[0][2].get("a7"), 0)


if __name__ == "__main__":
    unittest.main()
