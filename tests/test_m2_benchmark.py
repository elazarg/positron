"""The M2 comparison must be reproducible and statistically explicit."""

from __future__ import annotations

import gzip
import os
import socket
import unittest
from pathlib import Path

from bench.linux.build import (
    DEBIAN_INITRD,
    INITRAMFS,
    KERNEL,
    OPENSBI,
    _newc_files,
    build,
    initramfs_with_modules,
)
from bench.linux.run import run as run_linux
from bench.perf import nearest_rank
from bench.rawnet import RawHttpPeer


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
        and not os.environ.get("MAXWELL_NO_QEMU"),
        "pinned Linux inputs or QEMU are unavailable",
    )
    def test_linux_baseline_serves_the_exact_response(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="maxwell-linux-test-") as directory:
            result = run_linux(
                Path(directory),
                requests=2,
                warmups=1,
                download=False,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["latency_ns"]), 2)


if __name__ == "__main__":
    unittest.main()
