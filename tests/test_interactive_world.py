"""Contract and live-wire acceptance for the interactive-v0 starting world."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from harness.worlds.interactive import (
    APPLICATION,
    DRIVER,
    GATE,
    MANIFEST,
    MANIFEST_PATH,
    PROMPT,
    STREAM_BYTES,
    TERMINAL,
    InteractiveWorld,
)

NO_QEMU = bool(os.environ.get("POSITRON_NO_QEMU"))
HAVE_IMAGES = all(path.is_file() for path in (GATE, DRIVER, TERMINAL, APPLICATION))


class InteractiveWorldContractTests(unittest.TestCase):
    def test_manifest_assigns_one_role_to_each_hart(self) -> None:
        harts = [
            component["hart"]
            for component in MANIFEST["components"].values()
        ]
        self.assertEqual(sorted(harts), [0, 1, 2, 3])
        self.assertEqual(len(harts), len(set(harts)))
        self.assertEqual(MANIFEST["minimum_harts"], 4)

    def test_manifest_is_the_launcher_source_of_truth(self) -> None:
        on_disk = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(on_disk, MANIFEST)
        self.assertEqual(
            MANIFEST["contracts"]["terminal-stream->application"],
            "stream-ring-v1",
        )
        self.assertEqual(
            MANIFEST["contracts"]["application-config"],
            ["input_ring", "output_ring", "monotonic_counter", "counter_hz"],
        )

    def test_declared_mutable_regions_do_not_overlap(self) -> None:
        memory = {
            name: int(address, 0)
            for name, address in MANIFEST["memory"].items()
        }
        regions = [
            (memory["rx_queue"], 0x4000, "rx queue"),
            (memory["tx_queue"], 0x4000, "tx queue"),
            (memory["rx_buffers"], 0x4000, "rx buffers"),
            (memory["tx_buffers"], 0x4000, "tx buffers"),
            (memory["ethernet_rx_ring"], 64 + 8 * 2048, "Ethernet RX"),
            (memory["ethernet_tx_ring"], 64 + 8 * 2048, "Ethernet TX"),
            (memory["virtio_net_stack_top"] - 0x10000, 0x10000, "NIC stack"),
            (memory["terminal_stack_top"] - 0x10000, 0x10000, "terminal stack"),
            (
                memory["application_stack_top"] - 0x10000,
                0x10000,
                "application stack",
            ),
            (memory["application_input_ring"], STREAM_BYTES, "application input"),
            (memory["application_output_ring"], STREAM_BYTES, "application output"),
        ]
        ordered = sorted((start, start + length, name) for start, length, name in regions)
        for left, right in zip(ordered, ordered[1:], strict=False):
            self.assertLessEqual(
                left[1],
                right[0],
                f"{left[2]} overlaps {right[2]}",
            )


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
@unittest.skipUnless(HAVE_IMAGES, "build interactive-v0 images first")
class InteractiveWorldLiveTests(unittest.TestCase):
    def test_person_usable_shell_runs_without_gate_calls(self) -> None:
        with tempfile.TemporaryDirectory(prefix="positron-interactive-test-") as tmp:
            world = InteractiveWorld.launch(Path(tmp))
            started = world.begin_external_window()
            try:
                client = world.tcp_client()
                with world.raw.keepalive_while_idle():
                    client.connect()
                    greeting = client.recv_until(PROMPT)
                    client.send(b"id\r\n")
                    identity = client.recv_until(PROMPT)
                    client.send(b"echo autonomous\r\n")
                    echoed = client.recv_until(PROMPT)
                    client.send(b"x" * 300 + b"\r\n")
                    overflow = client.recv_until(PROMPT)
                    client.send(b"uptime\r\n")
                    recovered = client.recv_until(PROMPT)
                world.end_external_window(started)
            finally:
                world.close()

            self.assertIn(b"POSITRON interactive-v0", greeting)
            self.assertIn(b"terminal transport is a reflex", identity)
            self.assertIn(b"autonomous\r\n", echoed)
            self.assertIn(b"line too long\r\n", overflow)
            self.assertIn(b" seconds\r\n", recovered)
            self.assertEqual(world.external_commands, 0)
            self.assertIsNotNone(world.verdict)
            self.assertTrue(world.verdict["ok"], world.verdict)
            self.assertTrue((Path(tmp) / "world.json").is_file())
            self.assertTrue((Path(tmp) / "transcript.jsonl").is_file())
            self.assertTrue((Path(tmp) / "verdict.json").is_file())


if __name__ == "__main__":
    unittest.main()
