#!/usr/bin/env python3
"""Run the Linux half of the M2 HTTP comparison."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.linux.build import build, sha256  # noqa: E402
from bench.perf import process_cpu_ns  # noqa: E402
from bench.rawnet import RawHttpPeer  # noqa: E402
from harness.rig.machine import MachineConfig  # noqa: E402

OK_RESPONSE = (
    b"HTTP/1.1 200 OK\r\n"
    b"Content-Length: 19\r\n"
    b"Content-Type: text/plain\r\n"
    b"Connection: close\r\n"
    b"\r\n"
    b"hello from positron\n"
)
READY = "POSITRON_LINUX_READY"
FAILED = "POSITRON_LINUX_FAILED"


def _tail(path: Path, length: int = 8000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-length:]
    except FileNotFoundError:
        return ""


def _wait_ready(
    process: subprocess.Popen[bytes],
    console_path: Path,
    qemu_log_path: Path,
    timeout: float = 30.0,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                "Linux QEMU exited before the server was ready:\n"
                + _tail(qemu_log_path)
            )
        console = _tail(console_path)
        if READY in console:
            return
        if FAILED in console:
            raise RuntimeError(
                "Linux benchmark PID 1 reported a startup failure:\n"
                + console[-4000:]
            )
        time.sleep(0.02)
    raise TimeoutError(
        "Linux benchmark did not become ready:\n" + _tail(console_path)
    )


def run(
    workdir: Path,
    *,
    requests: int,
    warmups: int,
    download: bool = True,
) -> dict:
    if requests <= 0 or warmups < 0:
        raise ValueError("requests must be positive and warmups non-negative")
    workdir = workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    verdict_path = workdir / "verdict.json"
    if verdict_path.exists():
        raise FileExistsError(f"{verdict_path} already exists")

    artifacts = build(download=download)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]

    command_line = (
        "console=ttyS0 earlycon=sbi rdinit=/server "
        "panic=-1 loglevel=5"
    )
    config = MachineConfig(
        bios=str(artifacts["opensbi"]),
        kernel=str(artifacts["kernel"]),
        paused=False,
        extra_args=(
            "-initrd",
            str(artifacts["initramfs"]),
            "-append",
            command_line,
            "-netdev",
            f"socket,id=n0,connect=127.0.0.1:{port}",
            "-device",
            "virtio-net-device,netdev=n0,mac=52:54:00:12:34:56",
        ),
    )
    console_path = workdir / "serial.log"
    qemu_log_path = workdir / "qemu.log"
    console_path.unlink(missing_ok=True)
    qemu_log_path.unlink(missing_ok=True)
    qemu_log = qemu_log_path.open("wb")
    argv = (
        [config.qemu]
        + config.base_args()
        + ["-serial", f"file:{console_path}", "-monitor", "none"]
        + list(config.extra_args)
    )
    process: subprocess.Popen[bytes] | None = None
    peer: socket.socket | None = None
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=qemu_log,
            stderr=qemu_log,
            cwd=workdir,
        )
        listener.settimeout(30.0)
        peer, _address = listener.accept()
        peer.settimeout(3.0)
        _wait_ready(process, console_path, qemu_log_path)

        client = RawHttpPeer(peer)
        warmup_samples = [client.get() for _ in range(warmups)]
        if any(sample.response != OK_RESPONSE for sample in warmup_samples):
            raise RuntimeError("Linux warmup returned a different HTTP response")

        cpu_before = process_cpu_ns(process.pid)
        started = time.perf_counter_ns()
        samples = [client.get() for _ in range(requests)]
        elapsed = time.perf_counter_ns() - started
        cpu_after = process_cpu_ns(process.pid)

        result = {
            "guest": "linux",
            "requests": requests,
            "warmups": warmups,
            "latency_ns": [sample.latency_ns for sample in samples],
            "elapsed_ns": elapsed,
            "qemu_cpu_ns": cpu_after - cpu_before,
            "responses_exact": all(
                sample.response == OK_RESPONSE for sample in samples
            ),
            "response_sha256": (
                "sha256:" + hashlib.sha256(samples[0].response).hexdigest()
            ),
            "machine": {
                "qemu": config.qemu,
                "type": config.machine,
                "memory_mb": config.memory_mb,
                "harts": config.harts,
                "cpu": config.cpu,
                "nic": "virtio-net-device/socket",
                "mac": "52:54:00:12:34:56",
                "guest_ip": "10.0.2.15/24",
                "bios": os.path.relpath(artifacts["opensbi"], REPO),
                "command_line": command_line,
                "argv": argv,
            },
            "artifacts": {
                name: {
                    "path": os.path.relpath(path, REPO),
                    "sha256": "sha256:" + sha256(path),
                }
                for name, path in artifacts.items()
            },
        }
        result["ok"] = result["responses_exact"]
        with verdict_path.open("w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2, sort_keys=True)
            handle.write("\n")
        return result
    finally:
        if peer is not None:
            peer.close()
        listener.close()
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2.0)
        qemu_log.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--warmups", type=int, default=10)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args(argv)
    result = run(
        args.workdir,
        requests=args.requests,
        warmups=args.warmups,
        download=not args.offline,
    )
    print(
        f"{result['requests']} exact responses; "
        f"{result['qemu_cpu_ns'] / result['requests']:.0f} QEMU CPU ns/request"
    )
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
