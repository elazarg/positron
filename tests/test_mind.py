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
from harness.worlds.mind import MindPort, MindRefused, ScriptedMind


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


if __name__ == "__main__":
    unittest.main()
