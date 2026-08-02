"""The M2 comparison must be reproducible and statistically explicit."""

from __future__ import annotations

import gzip
import json
import os
import socket
import unittest
from pathlib import Path

from bench.linux.build import (
    DEBIAN_INITRD,
    DEBIAN_INITRD_SHA256,
    INITRAMFS,
    KERNEL,
    KERNEL_SHA256,
    OPENSBI,
    OPENSBI_SHA256,
    _newc_files,
    build,
    initramfs_with_modules,
)
from bench.linux.run import run as run_linux
from bench.perf import nearest_rank
from bench.rawnet import RawHttpPeer
from harness.notes import Ledger, check_against_transcript
from harness.transcript.record import read_jsonl
from harness.transcript.replay import validate
from tools.inventory import inventory_from_transcript


class TestNearestRank(unittest.TestCase):
    def test_returns_observed_samples(self) -> None:
        samples = list(range(1, 101))
        self.assertEqual(nearest_rank(samples, 50), 50)
        self.assertEqual(nearest_rank(samples, 99), 99)
        self.assertEqual(nearest_rank(samples, 100), 100)

    def test_refuses_undefined_percentiles(self) -> None:
        for samples, percentile in (([], 50), ([1], 0), ([1], 101)):
            with self.subTest(samples=samples, percentile=percentile):
                with self.assertRaises(ValueError):
                    nearest_rank(samples, percentile)


class TestRawNetdevTunnel(unittest.TestCase):
    def test_outer_tcp_disables_nagle(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        client = socket.create_connection(listener.getsockname())
        server, _address = listener.accept()
        try:
            RawHttpPeer(server)
            self.assertEqual(
                server.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY),
                1,
            )
        finally:
            server.close()
            client.close()
            listener.close()


class TestMinimalLinuxImage(unittest.TestCase):
    def test_newc_image_is_deterministic_and_contains_only_declared_cargo(self) -> None:
        modules = {"virtio_net.ko": b"module"}
        first = initramfs_with_modules(b"server", modules)
        second = initramfs_with_modules(b"server", modules)
        self.assertEqual(first, second)
        files = _newc_files(first)
        self.assertEqual(files["server"], b"server")
        self.assertEqual(files["modules/virtio_net.ko"], b"module")
        self.assertEqual(
            set(files),
            {".", "dev", "dev/console", "modules", "modules/virtio_net.ko", "server"},
        )

    @unittest.skipUnless(
        all(path.exists() for path in (KERNEL, OPENSBI, DEBIAN_INITRD)),
        "pinned Linux inputs are not cached",
    )
    def test_cached_image_rebuilds_without_network(self) -> None:
        artifacts = build(download=False)
        self.assertTrue(artifacts["initramfs"].is_file())
        files = _newc_files(gzip.decompress(INITRAMFS.read_bytes()))
        self.assertEqual(
            {
                name
                for name in files
                if name.startswith("modules/") and name.endswith(".ko")
            },
            {
                "modules/failover.ko",
                "modules/net_failover.ko",
                "modules/virtio_mmio.ko",
                "modules/virtio_net.ko",
            },
        )

    @unittest.skipUnless(
        all(path.exists() for path in (KERNEL, OPENSBI, DEBIAN_INITRD))
        and not os.environ.get("POSITRON_NO_QEMU"),
        "pinned Linux inputs or QEMU are unavailable",
    )
    def test_linux_baseline_serves_the_exact_response(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="positron-linux-test-") as directory:
            result = run_linux(
                Path(directory),
                requests=2,
                warmups=1,
                download=False,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["latency_ns"]), 2)


class TestCommittedM2Exit(unittest.TestCase):
    def test_published_comparison_recomputes_and_audits(self) -> None:
        root = Path("bench/results/m2-exit")
        comparison = json.loads((root / "verdict.json").read_text())
        positron = json.loads((root / "positron/verdict.json").read_text())
        linux = json.loads((root / "linux/verdict.json").read_text())
        transcript_path = root / "positron/transcript.jsonl"
        records = list(read_jsonl(transcript_path))
        ledger = Ledger.load("notes/m2-exit/ledger.json")
        inventory = inventory_from_transcript(str(transcript_path))

        self.assertTrue(comparison["ok"], comparison["verdict"])
        self.assertTrue(positron["ok"], positron["verdict"])
        self.assertTrue(linux["ok"])
        self.assertEqual(comparison["requests"], 200)
        self.assertEqual(comparison["warmups"], 20)
        for name, detailed in (("positron", positron), ("linux", linux)):
            summary = comparison[name]
            self.assertEqual(summary["p50_ns"], nearest_rank(detailed["latency_ns"], 50))
            self.assertEqual(summary["p99_ns"], nearest_rank(detailed["latency_ns"], 99))
        self.assertAlmostEqual(
            comparison["ratios"]["p50"],
            comparison["positron"]["p50_ns"] / comparison["linux"]["p50_ns"],
        )
        self.assertAlmostEqual(
            comparison["ratios"]["p99"],
            comparison["positron"]["p99_ns"] / comparison["linux"]["p99_ns"],
        )

        self.assertEqual(validate(str(transcript_path)), [])
        self.assertEqual(records[0].args["git"][:7], "bec1e2e")
        self.assertEqual(ledger.audit(), [])
        self.assertEqual(check_against_transcript(ledger, records), [])
        self.assertEqual(inventory["inventory_notes_rejected"], [])
        self.assertEqual(inventory["inventory"], ledger.inventory())
        self.assertEqual(inventory["inventory"], positron["inventory_measured"])
        self.assertEqual(positron["operator_commands_during_window"], 0)
        self.assertEqual(positron["mind_invocations_during_window"], 0)
        self.assertEqual(positron["mind_tokens_during_window"], 0)

        expected_inputs = {
            "kernel": KERNEL_SHA256,
            "opensbi": OPENSBI_SHA256,
            "debian_initrd": DEBIAN_INITRD_SHA256,
        }
        for name, digest in expected_inputs.items():
            self.assertEqual(
                linux["artifacts"][name]["sha256"],
                "sha256:" + digest,
            )

        report = (root.parent / "M2-exit.md").read_text()
        self.assertIn("| POSITRON | 0.802 ms | 1.193 ms | 2.235 ms |", report)
        self.assertIn("| Linux | 0.712 ms | 1.963 ms | 1.760 ms |", report)
        self.assertIn("**1.128×**", report)
        self.assertIn("**0.608×**", report)
        console = (root / "linux/serial.log").read_text()
        self.assertIn("Linux version 6.12.86+deb13-riscv64", console)
        self.assertIn("POSITRON_LINUX_READY", console)


if __name__ == "__main__":
    unittest.main()
