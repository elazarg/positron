"""Install the `records` world: `interactive` with a record service on hart 3.

Hart 0 serves the gate, hart 1 runs the NIC, hart 2 terminates TCP, and
hart 3 runs `workloads/record-store` over a virtio block device it discovers
and drives itself. This file launches one boot of that world and reports what
the port saw. It does not speak the record protocol: the client is a separate
process that holds the Ethernet cable (`bench/record_client.py`).

A boot is one QEMU process, so a new boot has fresh RAM. The disk is whatever
`drive_args` name, and outlives the boot.

    ./positron world records --disk run/records/disk.img --workdir run/records/boot-1
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.rawnet import GUEST_IP, GUEST_MAC  # noqa: E402
from harness.devices.virtio_net import VirtioNet  # noqa: E402
from harness.dtb import Dtb  # noqa: E402
from harness.elf import ElfImage  # noqa: E402
from harness.protocol import schema  # noqa: E402
from harness.protocol.schema import Priv, vec_plic  # noqa: E402
from harness.rig.gateport import GatePortConfig, GatePortRig  # noqa: E402
from harness.rig.machine import MachineConfig  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.api import RouteTarget  # noqa: E402
from harness.verbs.transcribe import TranscribingRig  # noqa: E402

MANIFEST_PATH = REPO / "worlds" / "records" / "world.json"
with MANIFEST_PATH.open(encoding="utf-8") as _handle:
    MANIFEST = json.load(_handle)

BUILDS = {"record-store": "application", "record-store-earlyack": "application-earlyack"}
STAT_NAMES = ("ready", "error", "input_bytes", "output_bytes", "requests", "replies", "state",
              "committed", "tail", "anomalies", "device_base", "features", "capacity_sectors",
              "device_requests", "flushes", "device_resets", "skipped_bytes", "oversized_frames")
STARTUP_ERRORS = {1: "bad configuration", 2: "corrupt stream ring", 3: "no block device",
                  4: "block device is not legacy virtio-mmio", 5: "more than one block device",
                  6: "block device refused to start", 0xFFFF: "panic"}

ETHERNET_MAGIC = 0x3147_4E49_5257_5850
ETHERNET_BYTES = 64 + 8 * 2048
STREAM_MAGIC = 0x0031_4D52_5453_5850
STREAM_BYTES = 64 + 4096


def _address(name: str) -> int:
    return int(MANIFEST["memory"][name], 0)


def _component(name: str) -> dict[str, Any]:
    return MANIFEST["components"][name]


def file_drive(image: Path, *, cache: str = "writeback") -> list[str]:
    """QEMU's own raw file backend."""
    return ["-drive", f"file={Path(image).resolve()},format=raw,if=none,id=d0,cache={cache}"]


def file_settings(cache: str = "writeback") -> dict[str, Any]:
    return {
        "backend": "QEMU raw file",
        "cache": cache,
        "write_cache": "host page cache; QEMU keeps no copy of a completed write",
        "unflushed_writes_at_power_loss": "kept: a completed write is already in the host's "
                                          "page cache when QEMU is killed",
        "flush": "fdatasync of the image file",
    }


class RecordsWorld:
    """One boot of the `records` world."""

    def __init__(self, *, workdir: Path, raw: GatePortRig, rig: TranscribingRig,
                 transcript: Transcript, symbols: dict[str, dict[str, int]], resolved: dict):
        self.workdir, self.raw, self.rig, self.transcript = workdir, raw, rig, transcript
        self.symbols, self.resolved = symbols, resolved
        self.exit_status: int | None = None
        self.keepalive_errors: list[str] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._window: tuple[int, int | None] | None = None
        self.service: dict[str, Any] = {"transcript_records": None, "keepalive_reads": None}
        self.machine_dir: str | None = None
        self._closed = False

    @classmethod
    def launch(cls, workdir: Path, *, cable_port: int, drive_args: list[str], boot_id: int,
               build: str = "record-store", device_options: str = "",
               io_timeout_ms: int = 0, ready_seconds: float = 30.0,
               before_start: Callable[[], None] | None = None) -> "RecordsWorld":
        if build not in BUILDS:
            raise ValueError(f"no such record-store build: {build}")
        application = _component(BUILDS[build])
        images = {
            "gate": REPO / _component("gate")["image"],
            "virtio-net": REPO / _component("virtio-net")["image"],
            "terminal-stream": REPO / _component("terminal-stream")["image"],
            "application": REPO / application["image"],
        }
        for path in images.values():
            if not path.is_file():
                raise FileNotFoundError(f"missing {path}; run ./positron build first")
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        if (workdir / "transcript.jsonl").exists():
            raise FileExistsError(f"{workdir} already contains a records boot")
        network = MANIFEST["network"]
        extra_args = [
            "-netdev", f"socket,id=n0,connect=127.0.0.1:{cable_port}",
            "-device", f"virtio-net-device,netdev=n0,mac={network['mac']}",
            *drive_args,
            "-device", "virtio-blk-device,drive=d0" + device_options,
        ]
        # QEMU's control sockets go in a short directory of their own: a Unix
        # socket path is limited to 107 bytes and an evidence folder is not.
        machine_dir = tempfile.mkdtemp(prefix="pxr-")
        raw = GatePortRig(GatePortConfig(
            kernel=str(images["gate"]), workdir=machine_dir,
            machine=MachineConfig(extra_args=tuple(extra_args))))
        transcript = Transcript(str(workdir / "transcript.jsonl"),
                                meta={"backend": raw.name, "capabilities": sorted(raw.capabilities)})
        rig = TranscribingRig(raw, transcript)
        try:
            hello = rig.hello()
            if hello.nharts < MANIFEST["minimum_harts"]:
                raise RuntimeError(f"records needs {MANIFEST['minimum_harts']} harts")
            total = int.from_bytes(rig.peek(hello.dtb_addr, 8)[4:8], "big")
            summary = Dtb.parse(rig.peek_chunked(hello.dtb_addr, total)).summary()
            devices = summary["devices"]
            nets = VirtioNet.find(rig, summary)
            if len(nets) != 1:
                raise RuntimeError(f"expected one virtio-net device, found {nets}")
            base = nets[0].base
            irq = next(d for d in devices
                       if any(base == address for address, _len in (d.get("reg") or [])))["interrupts"][0]
            plic = next(d for d in devices if "riscv,plic0" in (d.get("compatible") or []))["reg"][0][0]
            clint = next(d for d in devices if "riscv,clint0" in (d.get("compatible") or []))["reg"][0][0]
            mtime, clock_hz = clint + 0xBFF8, summary["timebase_hz"]
            # The slots the device tree declares. Which of them holds the disk
            # is for the application to find out.
            slots = sorted(address for d in devices if "virtio,mmio" in (d.get("compatible") or [])
                           for address, _len in (d.get("reg") or []))
            if len(slots) > 8:
                raise RuntimeError(f"{len(slots)} virtio-mmio slots; the application takes 8")

            loaded = {name: ElfImage.from_file(str(images[name]))
                      for name in ("virtio-net", "terminal-stream", "application")}
            for image in loaded.values():
                for address, data in image.load_plan():
                    rig.poke_chunked(address, data)
            symbols = {name: image.symbols for name, image in loaded.items()}

            ethernet = struct.pack("<8Q", ETHERNET_MAGIC, 8, 2048, 0, 0, 0, 0, 0)
            ethernet += bytes(ETHERNET_BYTES - len(ethernet))
            stream = struct.pack("<8Q", STREAM_MAGIC, 4096, 0, 0, 0, 0, 0, 0)
            stream += bytes(STREAM_BYTES - len(stream))
            for name, ring in (("ethernet_rx_ring", ethernet), ("ethernet_tx_ring", ethernet),
                               ("application_input_ring", stream),
                               ("application_output_ring", stream)):
                rig.poke_chunked(_address(name), ring)

            driver_hart = _component("virtio-net")["hart"]
            claim = plic + 0x20_0000 + 0x1000 * (2 * driver_hart + 1) + 4
            rig.poke(symbols["virtio-net"]["CONFIG"], struct.pack(
                "<9Q", base, claim, _address("rx_queue"), _address("tx_queue"),
                _address("rx_buffers"), _address("tx_buffers"),
                _address("ethernet_rx_ring"), _address("ethernet_tx_ring"), 0))
            rig.poke(symbols["terminal-stream"]["CONFIG"], struct.pack(
                "<11Q", _address("ethernet_rx_ring"), _address("ethernet_tx_ring"),
                _address("application_input_ring"), _address("application_output_ring"),
                int.from_bytes(GUEST_MAC, "little"), int.from_bytes(GUEST_IP, "little"),
                network["prefix"], network["tcp_port"], mtime, clock_hz,
                0x50_4F_53_49_54_52_4F_4E))
            config = struct.pack(
                "<18Q", _address("application_input_ring"), _address("application_output_ring"),
                mtime, clock_hz, _address("block_queue"), _address("block_buffers"),
                _address("record_index"), MANIFEST["storage"]["index_entries"], boot_id,
                io_timeout_ms, *(slots + [0] * (8 - len(slots))))
            rig.poke(symbols["application"]["CONFIG"], config)

            rig.route(vec_plic(irq), RouteTarget.direct(symbols["virtio-net"]["_net_reflex"], Priv.S))
            word, bit = 4 * (irq // 32), 1 << (irq % 32)
            for hart in range(hello.nharts):
                enable = plic + 0x2000 + 0x80 * (2 * hart + 1) + word
                current = struct.unpack("<I", rig.peek(enable, 4))[0]
                wanted = current | bit if hart == driver_hart else current & ~bit
                rig.poke(enable, struct.pack("<I", wanted))

            if before_start is not None:
                # QEMU has made its own reads of the disk by now. Whatever the
                # caller arms here counts the application's requests only.
                before_start()
            rig.run(_component("terminal-stream")["hart"],
                    symbols["terminal-stream"]["_terminal_stream_start"],
                    {"sp": _address("terminal_stack_top")}, Priv.S)
            rig.run(application["hart"], symbols["application"][application["entry"]],
                    {"sp": _address("application_stack_top")}, Priv.S)
            rig.run(driver_hart, symbols["virtio-net"]["_net_start"],
                    {"sp": _address("virtio_net_stack_top")}, Priv.S)

            resolved = {
                "world": MANIFEST["name"], "build": build, "boot_id": f"{boot_id:016x}",
                "harts": hello.nharts, "gate_version": hello.gate_ver,
                "virtio_mmio_slots": [f"0x{slot:x}" for slot in slots],
                "virtio_net_base": f"0x{base:x}", "io_timeout_ms": io_timeout_ms or 5000,
                "qemu_args": extra_args,
                "images": {str(path.relative_to(REPO)): _sha256(path) for path in images.values()},
            }
            world = cls(workdir=workdir, raw=raw, rig=rig, transcript=transcript,
                        symbols=symbols, resolved=resolved)
            world.machine_dir = machine_dir
            world._wait_ready(ready_seconds)
            resolved["block_device_base"] = f"0x{world.stats()['device_base']:x}"
            (workdir / "world.json").write_text(json.dumps(resolved, indent=2, sort_keys=True) + "\n")
            transcript.note("records installed", world={"build": build, "boot_id": boot_id})
            return world
        except BaseException:
            try:
                rig.close()
            finally:
                transcript.close()
                shutil.rmtree(machine_dir, ignore_errors=True)
            raise

    # -- observation -----------------------------------------------------------

    def _component_stats(self, name: str, count: int) -> tuple[int, ...]:
        return struct.unpack(f"<{count}Q", self.rig.peek(self.symbols[name]["STATS"], count * 8))

    def stats(self) -> dict[str, int]:
        return dict(zip(STAT_NAMES, self._component_stats("application", len(STAT_NAMES)),
                        strict=True))

    def _wait_ready(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        latest: dict[str, tuple[int, ...]] = {}
        while time.monotonic() < deadline:
            latest = {"virtio-net": self._component_stats("virtio-net", 10),
                      "terminal-stream": self._component_stats("terminal-stream", 9),
                      "application": self._component_stats("application", 2)}
            for name, stats in latest.items():
                if stats[1]:
                    reason = STARTUP_ERRORS.get(stats[1], "") if name == "application" else ""
                    raise RuntimeError(f"{name} failed with code {stats[1]} {reason}".rstrip())
            if all(stats[0] for stats in latest.values()):
                return
            time.sleep(0.02)
        raise RuntimeError(f"records did not become ready in {seconds}s: {latest!r}")

    # -- the port while the client is served ---------------------------------------

    def begin_service(self) -> None:
        """From here the launcher issues no verb; a thread keeps the port read."""
        self._window = (self.transcript.seq, self._keepalives())
        heartbeat = self.raw.lease_window / schema.UNREACHABLE_TICKS
        pause = max(0.005, min(0.25, self.raw.keepalive_interval / 2, 3 * heartbeat))

        def sustain() -> None:
            while not self._stop.is_set():
                try:
                    self.raw.poll_events(0.0)
                except BaseException as exc:  # noqa: BLE001 - a dead machine ends the lease
                    self.keepalive_errors.append(f"{type(exc).__name__}: {exc}")
                    return
                self._stop.wait(pause)

        self._thread = threading.Thread(target=sustain, name="positron-records-lease", daemon=True)
        self._thread.start()

    def _keepalives(self) -> int:
        """Keepalive reads the gate has answered. They are not in the transcript."""
        value = self.raw.keepalive_count
        value = value() if callable(value) else value
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError("the rig has no keepalive counter")
        return value

    def end_service(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5.0)
            self._thread = None
        if self._window is not None:
            started, reads = self._window
            self._window = None
            try:
                # A verb is written to the transcript as it is issued. What the
                # gate reported meanwhile is still queued, and is written when
                # the rig is next used or closed; it is counted here by name.
                names = [event.name for event in getattr(self.rig, "_observed")]
                self.service = {
                    "transcript_records": self.transcript.seq - started,
                    "keepalive_reads": self._keepalives() - reads,
                    "watchdog_ticks": names.count("tick"),
                    "other_events": sorted(name for name in names if name != "tick"),
                    "lease": {"window_s": self.raw.lease_window,
                              "keepalive_interval_s": self.raw.keepalive_interval},
                }
            except Exception:  # noqa: BLE001 - not counted is not zero
                pass
        return self.service

    # -- endings ---------------------------------------------------------------

    def kill(self) -> dict[str, Any]:
        """Abrupt termination: SIGKILL the emulator, with no chance to flush."""
        service = self.end_service()
        pid = self.raw.machine.pid
        process = self.raw.machine._proc
        killed_at = time.time()
        os.kill(pid, signal.SIGKILL)
        try:
            self.exit_status = process.wait(10.0)
        except subprocess.TimeoutExpired:
            self.exit_status = None
        self._finish()
        return {**service, "signal": "SIGKILL", "pid": pid, "killed_at": killed_at,
                "exit_status": self.exit_status,
                "exit_observed": self.exit_status == -signal.SIGKILL,
                "keepalive_errors": list(self.keepalive_errors)}

    def close(self) -> dict[str, Any]:
        """Orderly end: read the counters, park the harts, stop the emulator."""
        if self._closed:
            return {}
        service = self.end_service()
        final: dict[str, Any] = {}
        errors: list[str] = []
        try:
            final = self.stats()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"observation: {type(exc).__name__}: {exc}")
        for name in ("application", "terminal-stream", "virtio-net"):
            try:
                self.rig.park(_component(name)["hart"])
            except Exception as exc:  # noqa: BLE001
                errors.append(f"park {name}: {type(exc).__name__}: {exc}")
        self._finish()
        return {**service, "stats": final, "close_errors": errors, "exit_observed": True,
                "keepalive_errors": list(self.keepalive_errors)}

    def _finish(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.rig.close()
        except Exception:  # noqa: BLE001 - the machine may already be dead
            try:
                self.raw.machine.stop()
            except Exception:  # noqa: BLE001
                pass
        self.transcript.close()
        if self.machine_dir is not None:
            log = Path(self.machine_dir) / "qemu.log"
            if log.is_file() and log.stat().st_size:
                shutil.copyfile(log, self.workdir / "qemu.log")
            shutil.rmtree(self.machine_dir, ignore_errors=True)


def _sha256(path: Path) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--disk", type=Path, required=True,
                        help="store image; created blank with --slots if absent")
    parser.add_argument("--slots", type=int, default=64, help="slots for a new image")
    parser.add_argument("--workdir", type=Path, default=None,
                        help="fresh evidence directory (default: run/records-TIMESTAMP)")
    parser.add_argument("--put", action="append", default=[], metavar="KEY=SIZE",
                        help="store SIZE reproducible bytes under KEY; may be repeated")
    parser.add_argument("--get", action="append", default=[], metavar="KEY",
                        help="read KEY back; may be repeated")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)

    from harness.devices import record_format

    workdir = args.workdir or REPO / "run" / time.strftime("records-%Y%m%d-%H%M%S")
    workdir.mkdir(parents=True, exist_ok=True)
    if not args.disk.exists():
        record_format.mkfs(args.disk, args.slots)
        print(f"created a blank store with {args.slots} slots at {args.disk}", file=sys.stderr)
    client = subprocess.Popen(
        [sys.executable, "-m", "bench.record_client", "--log", str(workdir / "client.jsonl"),
         "--seed", str(args.seed)], cwd=REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        text=True)

    def ask(**command: Any) -> dict[str, Any]:
        client.stdin.write(json.dumps(command) + "\n")
        client.stdin.flush()
        return json.loads(client.stdout.readline())

    world = None
    try:
        port = json.loads(client.stdout.readline())["port"]
        world = RecordsWorld.launch(workdir / "boot", cable_port=port,
                                    drive_args=file_drive(args.disk),
                                    boot_id=int.from_bytes(os.urandom(8), "little"))
        world.begin_service()
        print(json.dumps(ask(cmd="attach"), indent=2))
        for item in args.put:
            key, _sep, size = item.partition("=")
            print(f"put {key}: {ask(cmd='put', key=key, size=int(size or 0))['outcome']}")
        for key in args.get:
            print(f"get {key}: {ask(cmd='get', key=key)['outcome']}")
        ask(cmd="quit")
    finally:
        try:
            client.wait(5)
        except subprocess.TimeoutExpired:
            client.kill()  # it was never told to quit
            client.wait(5)
        if world is not None:
            ending = world.close()
            print(f"operator verbs while serving: {ending.get('transcript_records')}; "
                  f"keepalive reads: {ending.get('keepalive_reads')}", file=sys.stderr)
    print(f"client log: {workdir / 'client.jsonl'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
