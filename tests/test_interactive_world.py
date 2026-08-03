"""Contract and live-wire acceptance for the interactive starting world."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import unittest.mock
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


class DoomIwadReferenceTests(unittest.TestCase):
    """The IWAD reference the Doom cargo is compiled against.

    Upstream generates this by turning the whole WAD into a C array. POSITRON
    generates it from the file's size and name alone and points at the world's
    immutable region, so the image stays free of game data (DOOM.md, sixth
    acceptance point). Three parties have to agree on that address: the
    manifest, the launcher's `-device loader`, and this header. They did not
    always — the header was never generated at all, so the Doom build failed on
    a clean tree with `doom_iwad.h: No such file or directory`.
    """

    def test_the_generator_agrees_with_the_manifest(self) -> None:
        from tools import build_doom

        self.assertEqual(build_doom.iwad_address(), int(MANIFEST["memory"]["doom_iwad"], 0))

    def test_the_reference_carries_the_size_and_name_but_no_game_data(self) -> None:
        from tools import build_doom

        with tempfile.TemporaryDirectory(prefix="positron-iwad-test-") as tmp:
            iwad = Path(tmp) / "freedoom1.wad"
            payload = b"IWAD" + bytes(range(256)) * 8
            iwad.write_bytes(payload)
            doom_dir = Path(tmp) / "doom"
            doom_dir.mkdir()
            with unittest.mock.patch.object(build_doom, "DOOM", doom_dir):
                build_doom.write_iwad_reference(iwad, 0x82000000)
            header = (doom_dir / "doom_iwad.h").read_text(encoding="utf-8")
            source = (doom_dir / "doom_iwad.c").read_text(encoding="utf-8")

        self.assertIn(f"#define DOOM_SIZE {len(payload)}", header)
        self.assertIn('#define DOOM_FILENAME "freedoom1.wad"', header)
        self.assertIn("extern const uint8_t* doom;", header)
        self.assertIn("0x82000000", source)
        # The whole point: no WAD bytes reach the tree or the image.
        self.assertNotIn("0xFF,", source)
        self.assertLess(len(source), 1024, "the source is naming an address, not embedding a WAD")

    def test_the_launcher_loads_the_image_where_it_was_linked(self) -> None:
        """`baremetal.ld`'s ORIGIN and the manifest must be the same address.

        Read from the patch rather than a built tree: the engine is fetched, not
        committed, and relinking it is POSITRON's own change, so the patch is
        where the address actually lives. This check therefore runs on a clean
        clone with no toolchain, which is when it is most likely to matter.
        """
        patch = (
            Path(__file__).resolve().parents[1]
            / "workloads" / "doom" / "patches" / "0001-positron-port.patch"
        )
        text = patch.read_text(encoding="utf-8")
        declared = int(MANIFEST["memory"]["doom_image"], 0)
        self.assertIn(f"ORIGIN = 0x{declared:X}".lower(), text.lower(),
                      "the patch does not link Doom at the manifest's doom_image")


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
@unittest.skipUnless(HAVE_IMAGES, "build interactive images first")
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

            self.assertIn(b"POSITRON interactive", greeting)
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
