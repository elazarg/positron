"""Install and enter the `interactive` POSITRON world."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import select
import socket
import struct
import subprocess
import sys
import termios
import threading
import time
import tty
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.rawnet import GUEST_IP, GUEST_MAC, RawTcpPeer  # noqa: E402
from harness.devices.virtio_net import NET_CONTINUATION_BYTES, VirtioNet  # noqa: E402
from harness.dtb import Dtb  # noqa: E402
from harness.elf import ElfImage  # noqa: E402
from harness.physical_media import Palette, SharedRam, TerminalSink  # noqa: E402
from harness.protocol.schema import Priv, vec_plic  # noqa: E402
from harness.rig.gateport import GatePortConfig, GatePortRig  # noqa: E402
from harness.rig.machine import MachineConfig  # noqa: E402
from harness.transcript.replay import validate as validate_transcript  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.api import RigClosed, RouteTarget  # noqa: E402
from harness.verbs.transcribe import TranscribingRig  # noqa: E402

MANIFEST_PATH = REPO / "worlds" / "interactive" / "world.json"
with MANIFEST_PATH.open(encoding="utf-8") as _manifest_handle:
    MANIFEST = json.load(_manifest_handle)

DOOM_MODE = os.environ.get("POSITRON_DOOM") == "1"
DOOM_IWAD = Path(os.environ.get("POSITRON_IWAD", ""))
#: Map the machine's RAM so the display reflex reads frames at memory speed
#: instead of two seconds each through the gate's UART. Opt-in: it changes how
#: QEMU is started, and the acceptance run should not depend on it.
DOOM_PIXEL_CHANNEL = os.environ.get("POSITRON_DOOM_PIXEL_CHANNEL") == "1"
#: Run a mind against the live world while the application keeps running.
DOOM_MIND = os.environ.get("POSITRON_DOOM_MIND") or ""
#: Break a reflex under the mind once it has finished the handoff. The mind is
#: not told; finding it is the job.
MIND_FAULT = bool(os.environ.get("POSITRON_DOOM_MIND_FAULT"))
GATE = REPO / MANIFEST["components"]["gate"]["image"]
DRIVER = REPO / MANIFEST["components"]["virtio-net"]["image"]
TERMINAL = REPO / MANIFEST["components"]["terminal-stream"]["image"]
#: The engine is GPL and is never committed here: `tools/build_doom.py` fetches
#: the pinned upstream, applies `workloads/doom/`, and builds into `build/doom`.
DOOM_BUILD = REPO / "build" / "doom"
APPLICATION = (
    DOOM_BUILD / "doomgeneric"
    if DOOM_MODE
    else REPO / MANIFEST["components"]["application"]["image"]
)
DOOM_BIN = DOOM_BUILD / "doomgeneric.bin"

DRIVER_HART = MANIFEST["components"]["virtio-net"]["hart"]
TERMINAL_HART = MANIFEST["components"]["terminal-stream"]["hart"]
APPLICATION_HART = MANIFEST["components"]["application"]["hart"]


def _address(name: str) -> int:
    return int(MANIFEST["memory"][name], 0)


RX_QUEUE = _address("rx_queue")
TX_QUEUE = _address("tx_queue")
RX_BUFFERS = _address("rx_buffers")
TX_BUFFERS = _address("tx_buffers")
ETHERNET_RX = _address("ethernet_rx_ring")
ETHERNET_TX = _address("ethernet_tx_ring")
DRIVER_STACK = _address("virtio_net_stack_top")
TERMINAL_STACK = _address("terminal_stack_top")
APPLICATION_STACK = _address("application_stack_top")
APPLICATION_INPUT = _address("application_input_ring")
APPLICATION_OUTPUT = _address("application_output_ring")
HANDOFF_RECORD = _address("handoff_record")
FRAME_RING = 0x83C00000
AUDIO_RING = 0x83D00000
AUDIO_CAPACITY = 65536
DOOM_STACK = 0x857F0000

ETHERNET_MAGIC = 0x3147_4E49_5257_5850
ETHERNET_CAPACITY = 8
ETHERNET_STRIDE = 2048
ETHERNET_BYTES = 64 + ETHERNET_CAPACITY * ETHERNET_STRIDE
STREAM_MAGIC = 0x0031_4D52_5453_5850
STREAM_CAPACITY = 4096
STREAM_BYTES = 64 + STREAM_CAPACITY
PROMPT = b"positron> "


def _load(rig, image: ElfImage) -> None:
    for address, data in image.load_plan():
        rig.poke_chunked(address, data)


def _stats(rig, symbols: dict[str, int], count: int) -> tuple[int, ...]:
    return struct.unpack(f"<{count}Q", rig.peek(symbols["STATS"], count * 8))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def _source_identity() -> dict[str, Any]:
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=normal"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return {"git_commit": commit, "working_tree_clean": not bool(status.strip())}


def _write_json(path: Path, value: Any) -> None:
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


class InteractiveWorld:
    """A live, resolved instance of the `interactive` world."""

    def __init__(
        self,
        *,
        workdir: Path,
        raw: GatePortRig,
        rig: TranscribingRig,
        transcript: Transcript,
        peer_socket: socket.socket,
        hello,
        summary: dict,
        base: int,
        irq: int,
        driver_symbols: dict[str, int],
        terminal_symbols: dict[str, int],
        application_symbols: dict[str, int],
        component_plan: dict[str, dict[str, Any]] | None = None,
    ):
        self.workdir = workdir
        self.raw = raw
        self.rig = rig
        self.transcript = transcript
        self.peer_socket = peer_socket
        self.hello = hello
        self.summary = summary
        self.base = base
        self.irq = irq
        self.driver_symbols = driver_symbols
        self.terminal_symbols = terminal_symbols
        self.application_symbols = application_symbols
        self.component_plan = component_plan or {}
        self.faults: list[dict[str, Any]] = []
        self.pending_fault = ""
        #: Transcript sequence range the mind was live for.
        self.mind_window = (0, 0)
        self.mind_port = None
        self.mind = None
        self.external_commands: int | None = None
        self.verdict: dict[str, Any] | None = None
        self._closed = False

    @classmethod
    def launch(cls, workdir: Path) -> "InteractiveWorld":
        required = (GATE, DRIVER, TERMINAL, APPLICATION)
        if DOOM_MODE:
            required += (DOOM_BIN,)
        for path in required:
            if not path.is_file():
                # The Doom cargo is built separately, by a different tool, from
                # the operator's own IWAD. Sending someone to `./positron
                # build` for it would be a wrong answer confidently given.
                if DOOM_MODE and path in (APPLICATION, DOOM_BIN):
                    raise FileNotFoundError(
                        f"missing {path}; build the Doom cargo first:\n"
                        f"    python3 tools/build_doom.py {DOOM_IWAD or '<iwad>'}"
                    )
                raise FileNotFoundError(f"missing {path}; run ./positron build first")
        workdir.mkdir(parents=True, exist_ok=True)
        occupied = [
            workdir / "transcript.jsonl",
            workdir / "world.json",
            workdir / "verdict.json",
        ]
        if any(path.exists() for path in occupied):
            raise FileExistsError(
                f"{workdir} already contains an interactive world run"
            )

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        cable_port = listener.getsockname()[1]
        extra_args = [
            "-netdev",
            f"socket,id=n0,connect=127.0.0.1:{cable_port}",
            "-device",
            "virtio-net-device,netdev=n0,mac=52:54:00:12:34:56",
        ]
        if DOOM_MODE:
            if not DOOM_IWAD.is_file():
                raise FileNotFoundError(
                    "POSITRON_IWAD must point to an operator-supplied IWAD"
                )
            # The same two addresses the cargo was built against:
            # tools/build_doom.py reads them from this manifest as well.
            extra_args += [
                "-device",
                f"loader,file={DOOM_IWAD.resolve()},addr=0x{_address('doom_iwad'):x}",
                "-device",
                f"loader,file={DOOM_BIN.resolve()},addr=0x{_address('doom_image'):x}",
            ]
            if DOOM_PIXEL_CHANNEL:
                # Back RAM with a file the display reflex can map. Nothing on
                # the machine changes; see SharedRam for what this is and is
                # not. Off by default so the acceptance runs on the same plain
                # machine every other world gets.
                extra_args += list(
                    SharedRam.qemu_args(workdir / "ram.bin", MachineConfig.memory_mb)
                )
        raw = GatePortRig(
            GatePortConfig(
                kernel=str(GATE),
                workdir=str(workdir),
                machine=MachineConfig(
                    extra_args=tuple(extra_args)
                ),
            )
        )
        if DOOM_MODE:
            # A full 320x200 frame is larger than one gate reply and is read
            # as bounded chunks. QEMU's UART-backed gate can take several
            # seconds to answer those media peeks; do not mistake that
            # presentation bandwidth limit for a dead machine.
            raw.cfg.timeout = 30.0
        transcript = Transcript(
            str(workdir / "transcript.jsonl"),
            meta={"backend": raw.name, "capabilities": sorted(raw.capabilities)},
        )
        rig = TranscribingRig(raw, transcript)
        peer_socket: socket.socket | None = None
        try:
            hello = rig.hello()
            if hello.nharts < MANIFEST["minimum_harts"]:
                raise RuntimeError(
                    f"interactive needs {MANIFEST['minimum_harts']} harts; "
                    f"machine reports {hello.nharts}"
                )
            listener.settimeout(3.0)
            peer_socket, _address_pair = listener.accept()
            peer_socket.settimeout(3.0)
            listener.close()

            total = int.from_bytes(rig.peek(hello.dtb_addr, 8)[4:8], "big")
            summary = Dtb.parse(
                rig.peek_chunked(hello.dtb_addr, total)
            ).summary()
            probes = VirtioNet.find(rig, summary)
            if len(probes) != 1:
                raise RuntimeError(f"expected one virtio-net device, found {probes}")
            base = probes[0].base
            node = next(
                device
                for device in summary["devices"]
                if any(base == address for address, _length in (device.get("reg") or []))
            )
            irq = node["interrupts"][0]
            plic = next(
                device
                for device in summary["devices"]
                if "riscv,plic0" in (device.get("compatible") or [])
            )["reg"][0][0]
            clint = next(
                device
                for device in summary["devices"]
                if "riscv,clint0" in (device.get("compatible") or [])
            )["reg"][0][0]
            mtime = clint + 0xBFF8
            clock_hz = summary["timebase_hz"]

            driver_image = ElfImage.from_file(str(DRIVER))
            terminal_image = ElfImage.from_file(str(TERMINAL))
            application_image = ElfImage.from_file(str(APPLICATION))
            images = (driver_image, terminal_image)
            if not DOOM_MODE:
                images = (driver_image, terminal_image, application_image)
            for image in images:
                _load(rig, image)
            driver_symbols = driver_image.symbols
            terminal_symbols = terminal_image.symbols
            application_symbols = application_image.symbols

            ethernet_header = struct.pack(
                "<8Q",
                ETHERNET_MAGIC,
                ETHERNET_CAPACITY,
                ETHERNET_STRIDE,
                0,
                0,
                0,
                0,
                0,
            )
            ethernet_ring = ethernet_header + bytes(
                ETHERNET_BYTES - len(ethernet_header)
            )
            rig.poke_chunked(ETHERNET_RX, ethernet_ring)
            rig.poke_chunked(ETHERNET_TX, ethernet_ring)

            stream_header = struct.pack(
                "<8Q", STREAM_MAGIC, STREAM_CAPACITY, 0, 0, 0, 0, 0, 0
            )
            stream_ring = stream_header + bytes(STREAM_BYTES - len(stream_header))
            rig.poke_chunked(APPLICATION_INPUT, stream_ring)
            rig.poke_chunked(APPLICATION_OUTPUT, stream_ring)
            if DOOM_MODE:
                frame_header = struct.pack(
                    "<8Q", 0x0031_5246_5849_5050, 320, 200, 1, 2, 0, 0, 0
                )
                # QEMU RAM is already zeroed; only the contract header needs a
                # transcribed write. Slots remain operator-owned media memory.
                rig.poke(FRAME_RING, frame_header)
                audio_header = struct.pack(
                    "<8Q", 0x0031_4455_5849_5050, 44_100, 2, 1,
                    AUDIO_CAPACITY, 0, 0, 0
                )
                rig.poke(AUDIO_RING, audio_header)

            claim = plic + 0x20_0000 + 0x1000 * (2 * DRIVER_HART + 1) + 4
            driver_config = struct.pack(
                    "<9Q",
                    base,
                    claim,
                    RX_QUEUE,
                    TX_QUEUE,
                    RX_BUFFERS,
                    TX_BUFFERS,
                    ETHERNET_RX,
                    ETHERNET_TX,
                    0,
            )
            rig.poke(driver_symbols["CONFIG"], driver_config)
            terminal_config = struct.pack(
                    "<11Q",
                    ETHERNET_RX,
                    ETHERNET_TX,
                    APPLICATION_INPUT,
                    APPLICATION_OUTPUT,
                    int.from_bytes(GUEST_MAC, "little"),
                    int.from_bytes(GUEST_IP, "little"),
                    MANIFEST["network"]["prefix"],
                    MANIFEST["network"]["tcp_port"],
                    mtime,
                    clock_hz,
                    0x50_4F_53_49_54_52_4F_4E,
            )
            rig.poke(terminal_symbols["CONFIG"], terminal_config)
            application_config = struct.pack(
                    "<4Q",
                    APPLICATION_INPUT,
                    APPLICATION_OUTPUT,
                    mtime,
                    clock_hz,
            )
            rig.poke(application_symbols["CONFIG"], application_config)

            # Exactly what each component was built from, kept so it can be
            # rebuilt the same way. A mind that replaces a reflex re-pokes
            # these bytes rather than inventing its own configuration, which
            # is the difference between a restart and a different machine.
            component_plan = {
                "virtio-net": {
                    "hart": DRIVER_HART, "image": str(DRIVER),
                    "entry": "_net_start", "sp": DRIVER_STACK,
                    "config_addr": driver_symbols["CONFIG"],
                    "config": driver_config.hex(),
                    "stats_addr": driver_symbols["STATS"], "stats": 10,
                    # device-continuation-v1: this reflex can be handed off
                    # rather than merely restarted. CONTROL drives the quiesce
                    # handshake, CONTINUATION is where it publishes the record,
                    # and the successor reads it back through the last u64 of
                    # its own CONFIG.
                    "control_addr": driver_symbols["CONTROL"],
                    "continuation_addr": driver_symbols["CONTINUATION"],
                    "continuation_bytes": NET_CONTINUATION_BYTES,
                },
                "terminal-stream": {
                    "hart": TERMINAL_HART, "image": str(TERMINAL),
                    "entry": "_terminal_stream_start", "sp": TERMINAL_STACK,
                    "config_addr": terminal_symbols["CONFIG"],
                    "config": terminal_config.hex(),
                    "stats_addr": terminal_symbols["STATS"], "stats": 9,
                },
                "application": {
                    "hart": APPLICATION_HART, "image": str(APPLICATION),
                    "entry": "_stream_shell_start", "sp": DOOM_STACK if DOOM_MODE else APPLICATION_STACK,
                    "config_addr": application_symbols["CONFIG"],
                    "config": application_config.hex(),
                    "stats_addr": application_symbols["STATS"], "stats": 7,
                },
            }

            route_vector = vec_plic(irq)
            rig.route(
                route_vector,
                RouteTarget.direct(driver_symbols["_net_reflex"], Priv.S),
            )
            word_offset = 4 * (irq // 32)
            bit = 1 << (irq % 32)
            for hart in range(hello.nharts):
                context = 2 * hart + 1
                enable = plic + 0x2000 + 0x80 * context + word_offset
                current = struct.unpack("<I", rig.peek(enable, 4))[0]
                wanted = current | bit if hart == DRIVER_HART else current & ~bit
                rig.poke(enable, struct.pack("<I", wanted))

            rig.run(
                TERMINAL_HART,
                terminal_symbols["_terminal_stream_start"],
                {"sp": TERMINAL_STACK},
                Priv.S,
            )
            rig.run(
                APPLICATION_HART,
                application_symbols["_stream_shell_start"],
                {"sp": DOOM_STACK if DOOM_MODE else APPLICATION_STACK},
                Priv.S,
            )
            rig.run(
                DRIVER_HART,
                driver_symbols["_net_start"],
                {"sp": DRIVER_STACK},
                Priv.S,
            )
            cls._wait_ready(
                rig, driver_symbols, terminal_symbols, application_symbols
            )

            resolved = {
                **MANIFEST,
                "source": _source_identity(),
                "resolved": {
                    "backend": hello.backend,
                    "harts": hello.nharts,
                    "virtio_net_base": f"0x{base:x}",
                    "virtio_net_irq": irq,
                    "mtime": f"0x{mtime:x}",
                    "timebase_hz": clock_hz,
                    "images": {
                        str(path.relative_to(REPO)): _sha256(path)
                        for path in (GATE, DRIVER, TERMINAL, APPLICATION)
                    },
                },
            }
            _write_json(workdir / "world.json", resolved)
            transcript.note(
                "interactive installed",
                world={
                    "manifest": str(MANIFEST_PATH.relative_to(REPO)),
                    "harts": {
                        "gate": 0,
                        "virtio-net": DRIVER_HART,
                        "terminal-stream": TERMINAL_HART,
                        "application": APPLICATION_HART,
                    },
                    "interfaces": ["ethernet-ring-v1", "stream-ring-v1"],
                },
            )
            return cls(
                workdir=workdir,
                raw=raw,
                rig=rig,
                transcript=transcript,
                peer_socket=peer_socket,
                hello=hello,
                summary=summary,
                base=base,
                irq=irq,
                driver_symbols=driver_symbols,
                terminal_symbols=terminal_symbols,
                application_symbols=application_symbols,
                component_plan=component_plan,
            )
        except BaseException:
            if peer_socket is not None:
                peer_socket.close()
            listener.close()
            rig.close()
            transcript.close()
            raise

    @staticmethod
    def _wait_ready(
        rig,
        driver_symbols: dict[str, int],
        terminal_symbols: dict[str, int],
        application_symbols: dict[str, int],
    ) -> None:
        deadline = time.monotonic() + 3.0
        latest: tuple[tuple[int, ...], ...] | None = None
        while time.monotonic() < deadline:
            latest = (
                _stats(rig, driver_symbols, 10),
                _stats(rig, terminal_symbols, 9),
                _stats(rig, application_symbols, 7),
            )
            for name, stats in zip(
                ("virtio-net", "terminal-stream", "application"),
                latest,
                strict=True,
            ):
                if stats[1]:
                    raise RuntimeError(f"{name} failed with code {stats[1]}")
            if all(stats[0] for stats in latest):
                return
            time.sleep(0.01)
        raise RuntimeError(f"interactive did not become ready: {latest!r}")

    def tcp_client(self) -> RawTcpPeer:
        return RawTcpPeer(
            self.peer_socket,
            destination_port=MANIFEST["network"]["tcp_port"],
        )

    def begin_external_window(self) -> int:
        return self.transcript.seq

    def end_external_window(self, started: int) -> None:
        self.external_commands = self.transcript.seq - started

    def observe(self) -> dict[str, Any]:
        driver = _stats(self.rig, self.driver_symbols, 10)
        terminal = _stats(self.rig, self.terminal_symbols, 9)
        application = _stats(self.rig, self.application_symbols, 7)
        ethernet_rx = struct.unpack(
            "<2Q", self.rig.peek(ETHERNET_RX + 24, 16)
        )
        ethernet_tx = struct.unpack(
            "<2Q", self.rig.peek(ETHERNET_TX + 24, 16)
        )
        application_input = struct.unpack(
            "<2Q", self.rig.peek(APPLICATION_INPUT + 16, 16)
        )
        application_output = struct.unpack(
            "<2Q", self.rig.peek(APPLICATION_OUTPUT + 16, 16)
        )
        media = None
        if DOOM_MODE:
            media = {
                "frame_published": struct.unpack("<Q", self.rig.peek(FRAME_RING + 40, 8))[0],
                "frame_consumed": struct.unpack("<Q", self.rig.peek(FRAME_RING + 48, 8))[0],
                "audio_producer": struct.unpack("<Q", self.rig.peek(AUDIO_RING + 40, 8))[0],
                "audio_consumer": struct.unpack("<Q", self.rig.peek(AUDIO_RING + 48, 8))[0],
            }
        satp = {
            str(hart): self.rig.sysreg("satp", hart=hart)
            for hart in (DRIVER_HART, TERMINAL_HART, APPLICATION_HART)
        }
        surfaced = [
            event.name
            for event in self.rig.poll_events(0.1)
            if event.name in {"irq", "trap"}
        ]
        result = {
            "stats": {
                "virtio-net": list(driver),
                "terminal-stream": list(terminal),
                "application": list(application),
            },
            "rings": {
                "ethernet_rx": {
                    "producer": ethernet_rx[0],
                    "consumer": ethernet_rx[1],
                },
                "ethernet_tx": {
                    "producer": ethernet_tx[0],
                    "consumer": ethernet_tx[1],
                },
                "application_input": {
                    "producer": application_input[0],
                    "consumer": application_input[1],
                },
                "application_output": {
                    "producer": application_output[0],
                    "consumer": application_output[1],
                },
            },
            "satp": satp,
            "surfaced_events": surfaced,
        }
        if media is not None:
            result["media"] = media
        return result

    def _commands_on_hart(self, hart: int, window: tuple[int, int]) -> int:
        """Verbs in the transcript that named this hart, within `window`.

        The claim the whole demonstration rests on: whatever the mind did to
        the machine, it never reached into the running application. The window
        matters — the launcher necessarily `run`s the application on that hart
        to start it, and shutdown parks it. Neither is the mind.
        """
        from harness.transcript.record import read_jsonl

        count = 0
        for record in read_jsonl(str(self.workdir / "transcript.jsonl")):
            if record.dir != "cmd":
                continue
            if not window[0] <= record.seq <= window[1]:
                continue
            if (record.args or {}).get("hart") == hart:
                count += 1
        return count

    def induce_reflex_fault(self, name: str) -> None:
        """Break a running reflex, without telling the mind.

        Parking the hart is how a reflex stops being a reflex: it is no longer
        executing, its rings stop draining, and nothing announces it. The error
        slot is set because that is what a reflex that noticed its own fault
        would do, and it gives the mind something legible to find without
        having to infer liveness from ring arithmetic.
        """
        plan = self.component_plan.get(name)
        if plan is None or self._closed:
            return
        try:
            self.rig.park(plan["hart"])
            self.rig.poke(plan["stats_addr"] + 8, struct.pack("<Q", 0xDEAD))
            self.faults.append({"component": name, "hart": plan["hart"]})
        except Exception:  # noqa: BLE001 - a scenario prop must not kill the world
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        state: dict[str, Any] = {}
        close_errors: list[str] = []
        try:
            state = self.observe()
        except Exception as exc:  # noqa: BLE001
            close_errors.append(f"observation: {type(exc).__name__}: {exc}")
        for hart in (APPLICATION_HART, TERMINAL_HART, DRIVER_HART):
            try:
                self.rig.park(hart)
            except Exception as exc:  # noqa: BLE001
                close_errors.append(f"park hart {hart}: {type(exc).__name__}: {exc}")
        try:
            self.rig.close()
        except Exception as exc:  # noqa: BLE001
            close_errors.append(f"rig close: {type(exc).__name__}: {exc}")
        self.transcript.close()
        self.peer_socket.close()

        stats = state.get("stats", {})
        checks = {
            "all components became ready": all(
                values and values[0] == 1 for values in stats.values()
            ),
            "no component reported an error": all(
                len(values) > 1 and values[1] == 0 for values in stats.values()
            ),
            "terminal accepted a connection": (
                stats.get("terminal-stream", [0] * 8)[7] >= 1
            ),
            "application produced output": (
                state.get("media", {}).get("frame_published", 0) > 0
                if DOOM_MODE
                else stats.get("application", [0] * 4)[3] > 0
            ),
            "no gate command during interaction": self.external_commands == 0,
            "cargo ran without page tables": not any(
                state.get("satp", {"unknown": 1}).values()
            ),
            "no surfaced IRQ or trap": not state.get("surfaced_events", ["unknown"]),
            "clean shutdown": not close_errors,
        }
        if self.mind_port is not None:
            # Two of the checks above measure the *absence* of an operator, and
            # a mind is an operator. Replacing them keeps the verdict honest
            # rather than red for the thing it was asked to demonstrate:
            #   - "no gate command during interaction" is what the mind is;
            #   - "terminal accepted a connection" counts connections held by
            #     the reflex now running, and the mind replaced it, so the
            #     count restarts at zero. The session really is dropped.
            checks.pop("no gate command during interaction", None)
            checks.pop("terminal accepted a connection", None)
            findings = self.mind.findings if self.mind else []
            observed = [
                int(entry["answer"].split()[0].split("=")[1])
                for entry in self.mind_port.log
                if entry["command"] == "frames" and entry["answer"].startswith("published=")
            ]
            checks["the application drew through every mind action"] = (
                len(observed) >= 2
                and all(b >= a for a, b in zip(observed, observed[1:]))
                and observed[-1] > observed[0]
            )
            checks["no gate command touched the application hart"] = (
                self._commands_on_hart(APPLICATION_HART, self.mind_window) == 0
            )
            # Two claims, because one word would blur them: the successor
            # can validate everything its predecessor handed it and still
            # never acquire the device.
            # A rendezvous *is* a trap: the gate freezes a context on a
            # question it cannot answer and the operator answers it. So in mind
            # mode the claim is not that no trap surfaced, but that every one
            # that did was one the mind deliberately caused and resolved.
            answered = len([
                finding for finding in findings
                if finding["step"] == "rendezvous" and finding["ok"]
            ])
            surfaced = state.get("surfaced_events", [])
            if answered:
                checks.pop("no surfaced IRQ or trap", None)
                checks["every surfaced trap was one the mind answered"] = (
                    [event for event in surfaced if event != "trap"] == []
                    and 0 < len(surfaced) <= answered
                )
            checks["the successor validated the inherited record"] = any(
                finding["step"] in ("record-validated", "handoff") and finding["ok"]
                for finding in findings
            )
            checks["the successor continued the ethernet stream"] = any(
                finding["step"] == "handoff" and finding["ok"] for finding in findings
            )
            checks["the mind finished what it started"] = bool(findings) and all(
                finding["ok"] for finding in findings
            )
            checks["every induced fault was repaired"] = len(self.faults) == len([
                finding for finding in findings
                if finding["step"] == "repair" and finding["ok"]
            ])
        transcript_problems = validate_transcript(
            str(self.workdir / "transcript.jsonl")
        )
        checks["transcript validates structurally"] = not transcript_problems
        self.verdict = {
            "world": MANIFEST["name"],
            "source": _source_identity(),
            "operator_commands_during_interaction": self.external_commands,
            "state": state,
            "close_errors": close_errors,
            "transcript_problems": transcript_problems,
            "mind": {
                "commands": self.mind_port.log if self.mind_port else [],
                "findings": self.mind.findings if self.mind else [],
                "induced_faults": self.faults,
            } if self.mind_port is not None else None,
            "checks": checks,
            "ok": all(checks.values()),
        }
        _write_json(self.workdir / "verdict.json", self.verdict)

    def __enter__(self) -> "InteractiveWorld":
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self.close()


def _command_session(client: RawTcpPeer, commands: list[str]) -> None:
    output = client.recv_until(PROMPT)
    sys.stdout.buffer.write(output)
    sys.stdout.buffer.flush()
    for command in commands:
        wire = command.encode("utf-8")
        if b"\r" in wire or b"\n" in wire:
            raise ValueError("commands must not contain a newline")
        sys.stdout.buffer.write(wire + b"\r\n")
        sys.stdout.buffer.flush()
        client.send(wire + b"\r\n")
        output = client.recv_until(PROMPT)
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()


def _interactive_session(client: RawTcpPeer) -> None:
    input_fd = sys.stdin.fileno()
    output_fd = sys.stdout.fileno()
    old_attributes = termios.tcgetattr(input_fd) if sys.stdin.isatty() else None
    if old_attributes is not None:
        tty.setraw(input_fd)
    try:
        while not client.closed:
            readable, _writable, _exceptional = select.select(
                [input_fd, client.sock], [], []
            )
            if client.sock in readable:
                data = client.receive()
                if data:
                    os.write(output_fd, data)
            if input_fd in readable:
                data = os.read(input_fd, 1024)
                if not data:
                    return
                before, separator, _after = data.partition(b"\x1d")
                if before:
                    if old_attributes is not None:
                        os.write(output_fd, before.replace(b"\r", b"\r\n"))
                    client.send(before)
                if separator:
                    return
    finally:
        if old_attributes is not None:
            termios.tcsetattr(input_fd, termios.TCSADRAIN, old_attributes)
            os.write(output_fd, b"\r\n")


class _MindSession:
    """What `harness.cli.Repl` needs of a session: a rig and the raw backend.

    Deliberately not a `cli.Session`: that owns a machine and a transcript of
    its own, and the mind must act on *this* world, through the same
    transcribing rig as everything else, so its commands land in the same
    record.
    """

    def __init__(self, world: "InteractiveWorld") -> None:
        self.rig = world.rig
        self.raw = world.raw


def _doom_palette() -> Palette:
    """The operator's own IWAD says what the frame's indices mean."""
    from harness.wad import WadError, playpal

    try:
        return Palette(playpal(DOOM_IWAD))
    except (OSError, WadError) as exc:
        # Grey is legible and never lies about which pixel is which; a wrong
        # palette would look like a working display showing the wrong game.
        print(f"no palette from {DOOM_IWAD}: {exc}; presenting grey",
              file=sys.stderr)
        return Palette()


def _doom_session(world: InteractiveWorld, client: RawTcpPeer) -> None:
    """Present frames while forwarding keys, on whichever sinks were chosen.

    This is deliberately an operator-side presentation loop, and every sink in
    it is replaceable without Doom or the gate noticing. By default the frames
    arrive through gate peeks, which costs about two seconds each — the
    operator's slideshow. `--pixel-channel` maps the machine's RAM instead and
    the same loop runs at emulation speed.
    """
    input_fd = sys.stdin.fileno()
    output_fd = sys.stdout.fileno()
    old_attributes = termios.tcgetattr(input_fd) if sys.stdin.isatty() else None
    from harness.physical_media import (
        FramebufferSink, SpeakerSink, WindowSink,
    )

    display = speaker = ram = None
    palette = _doom_palette()
    chosen = os.environ.get("POSITRON_DOOM_DISPLAY") or "terminal"
    if chosen == "window":
        display = WindowSink(os.environ.get("POSITRON_DOOM_PLAYER") or None,
                             palette=palette)
        # The window looks like the game and answers to nothing. Say so
        # before the first keystroke goes into it, not after.
        print(
            "\r\n"
            "  The window shows pixels and reads nothing. Keys go HERE,\r\n"
            "  in this terminal. Doom: Q menu, O select, WASD move,\r\n"
            "  space fire, E use, Ctrl-] leave.\r\n"
            f"  (Keys typed at the window go to the player: {WindowSink.PLAYER_KEYS}.)\r\n"
            "  Drop --display window to play in this terminal instead, with\r\n"
            "  no second window to lose the keyboard to.\r\n",
            file=sys.stderr,
        )
    elif chosen == "terminal":
        # Give the mind room under the picture when there is a mind; its
        # narration is otherwise erased by the next repaint, a fifth of a
        # second later.
        display = TerminalSink(palette, output_fd=output_fd,
                               status_rows=6 if DOOM_MIND else 0)
    else:
        display = FramebufferSink(chosen, palette=palette)
    if os.environ.get("POSITRON_DOOM_SPEAKER"):
        speaker = SpeakerSink(os.environ["POSITRON_DOOM_SPEAKER"])
    if DOOM_PIXEL_CHANNEL:
        ram = SharedRam(world.workdir / "ram.bin")
    mind_port = mind_thread = mind = None
    if DOOM_MIND:
        from harness.worlds import mind as mind_module

        from harness.cli import Repl

        mind_port = mind_module.MindPort(
            world,
            Repl(_MindSession(world)),
            {
                "frame_ring": FRAME_RING,
                "rings": [
                    ("eth_rx", ETHERNET_RX, 24), ("eth_tx", ETHERNET_TX, 24),
                    ("app_in", APPLICATION_INPUT, 16),
                    ("app_out", APPLICATION_OUTPUT, 16),
                ],
                "handoff_record": HANDOFF_RECORD,
            },
        )
        world.mind_port = mind_port
        def report(line: str) -> None:
            if isinstance(display, TerminalSink):
                display.say(f"mind: {line}")
            else:
                print(f"mind: {line}\r", file=sys.stderr, flush=True)

        mind_thread, mind = mind_module.start(mind_port, report)
        world.mind = mind
        world.mind_window = (world.transcript.seq, world.transcript.seq)
        # The fault is armed against the mission's progress, not the clock. A
        # wall-clock timer raced the handoff: fire too early and the handoff's
        # own reload wipes the evidence, too late and the mind has stopped
        # looking. "After it has finished handing the reflex over" is the thing
        # actually meant, and it is observable.
        fault_after = "handoff" if MIND_FAULT else ""
    if old_attributes is not None:
        tty.setraw(input_fd)
    last = 0
    next_render = 0.0
    #: Minimum gap between drawn frames. A terminal repaint is a few tens of
    #: kilobytes of escape codes, so it gets a ceiling; the window and
    #: framebuffer sinks drop what they cannot take and need none.
    interval = 1 / 20 if isinstance(display, TerminalSink) else 0.0
    #: How long to block waiting for a keystroke before looking at the frame
    #: ring again. This is the loop's real frame-rate ceiling, so it has to be
    #: shorter than a frame when frames are cheap: at 0.20s no pixel channel
    #: can deliver more than five a second, however fast the machine draws.
    poll = 0.005 if ram is not None else 0.20
    pcm = bytearray()
    try:
        os.write(output_fd, b"\x1b[2J\x1b[H")
        while not client.closed:
            readable, _writable, _exceptional = select.select(
                [input_fd, client.sock], [], [], poll
            )
            if client.sock in readable:
                data = client.receive()
                if data:
                    os.write(output_fd, data)
            if input_fd in readable:
                data = os.read(input_fd, 1024)
                if not data:
                    return
                before, separator, _after = data.partition(b"\x1d")
                if before:
                    client.send(before)
                if separator:
                    return
            if mind_port is not None:
                # The mind's commands run here, on the thread that owns the
                # rig, between frames. That is what lets a mind be slow: it
                # can take as long as it likes to decide, and the machine
                # neither waits for it nor loses its port while it thinks.
                mind_port.service()
                if fault_after and not world.faults and mind is not None:
                    if any(finding["step"] == fault_after
                           for finding in list(mind.findings)):
                        world.induce_reflex_fault("virtio-net")
            if ram is not None:
                published = ram.u64(FRAME_RING + 40)
            else:
                published = struct.unpack("<Q", world.rig.peek(FRAME_RING + 40, 8))[0]
            now = time.monotonic()
            if published == 0 or published == last or now < next_render:
                continue
            slot = (published - 1) & 1
            if ram is not None:
                pixels = ram.read(FRAME_RING + 128 + slot * 64000, 64000)
                # The producer alternates slots by sequence parity without
                # waiting for us, so a slow read could straddle a publish. It
                # takes microseconds and the engine draws at 35 Hz, but "almost
                # never" is not a guarantee: re-read the sequence and drop the
                # frame rather than show a torn one.
                if ram.u64(FRAME_RING + 40) != published:
                    continue
            else:
                try:
                    pixels = world.rig.peek_chunked(
                        FRAME_RING + 128 + slot * 64000, 64000
                    )
                except RigClosed:
                    # The gate is still authoritative: if the slow presentation
                    # read loses the transport, leave the world cleanly rather
                    # than turning a replaceable display reflex into a traceback.
                    return
            if display is not None:
                display.write(pixels)
                if getattr(display, "closed", False):
                    # The player is gone, and the likeliest reason is a key
                    # meant for Doom: `q` and ESC quit ffplay. Naming that here
                    # is the difference between "the game quit on me" and
                    # knowing where the keystroke went.
                    from harness.physical_media import WindowSink

                    print(f"\r\nthe display player exited ({WindowSink.PLAYER_KEYS}); "
                          "leaving the world\r\n", file=sys.stderr)
                    return
            last = published
            next_render = now + interval
            if ram is not None:
                ram.write_u64(FRAME_RING + 48, published)
                audio_p = ram.u64(AUDIO_RING + 40)
                audio_c = ram.u64(AUDIO_RING + 48)
            else:
                world.rig.poke(FRAME_RING + 48, struct.pack("<Q", published))
                audio_p = struct.unpack("<Q", world.rig.peek(AUDIO_RING + 40, 8))[0]
                audio_c = struct.unpack("<Q", world.rig.peek(AUDIO_RING + 48, 8))[0]
            if audio_p > audio_c:
                # Bounded, but the bound has to exceed what the machine makes.
                # 44.1 kHz stereo is 176,400 bytes a second; this runs at the
                # redraw rate, so 4,096 a time was 46% of it. The ring backed
                # up, the producer dropped what would not fit, and the sound
                # cut in and out.
                #
                # Through the gate the old cap is still right -- a 64 KiB peek
                # costs seconds and a giant historical drain would monopolise
                # the port and make Ctrl-] sluggish. From mapped RAM it is a
                # memcpy, so take enough to keep up with several redraws.
                cap = 32768 if ram is not None else 4096
                available = min(audio_p - audio_c, cap)
                offset = audio_c % AUDIO_CAPACITY
                first = min(available, AUDIO_CAPACITY - offset)
                if ram is not None:
                    pcm.extend(ram.read(AUDIO_RING + 64 + offset, first))
                    if first < available:
                        pcm.extend(ram.read(AUDIO_RING + 64, available - first))
                else:
                    try:
                        pcm.extend(world.rig.peek_chunked(AUDIO_RING + 64 + offset, first))
                    except RigClosed:
                        return
                    if first < available:
                        try:
                            pcm.extend(
                                world.rig.peek_chunked(AUDIO_RING + 64, available - first)
                            )
                        except RigClosed:
                            return
                if speaker is not None:
                    speaker.write(bytes(pcm[-available:]))
                if ram is not None:
                    ram.write_u64(AUDIO_RING + 48, audio_c + available)
                else:
                    world.rig.poke(AUDIO_RING + 48, struct.pack("<Q", audio_c + available))
    finally:
        if old_attributes is not None:
            termios.tcsetattr(input_fd, termios.TCSADRAIN, old_attributes)
        (world.workdir / "doom-audio.pcm").write_bytes(pcm)
        if display is not None:
            dropped = getattr(display, "dropped", 0)
            display.close()
            if dropped:
                # Visible, because a silent drop count is how a display that is
                # quietly seconds behind passes for a display that works.
                print(f"display dropped {dropped} frames the player could not "
                      f"keep up with", file=sys.stderr)
        if speaker is not None:
            speaker.close()
        if ram is not None:
            ram.close()
        if mind_port is not None:
            # Let the mission finish its current thought, then refuse the rest
            # so its thread cannot block on an answer that will never come.
            deadline = time.monotonic() + 5.0
            while mind_thread is not None and mind_thread.is_alive() and time.monotonic() < deadline:
                mind_port.service()
                time.sleep(0.01)
            mind_port.drain()
            world.mind_window = (world.mind_window[0], world.transcript.seq)
        os.write(output_fd, b"\r\n")


def run(workdir: Path, commands: list[str]) -> dict[str, Any]:
    world = InteractiveWorld.launch(workdir)
    try:
        client = world.tcp_client()
        started = world.begin_external_window()
        smoke = os.environ.get("POSITRON_DOOM_SMOKE_SECONDS") if DOOM_MODE else None

        def session() -> None:
            client.connect()
            if commands:
                _command_session(client, commands)
            elif smoke:
                time.sleep(float(smoke))
            else:
                print(
                    "interactive is live; press Ctrl-] to leave",
                    file=sys.stderr,
                )
                _doom_session(world, client) if DOOM_MODE else _interactive_session(client)

        # Who keeps the port alive. GatePortRig serialises the port, so running a
        # keepalive beside another rig user is redundant rather than unsafe — two
        # writers interleaving frames into `peek got no answer in 30.0s` is
        # structurally impossible. The live requirement is the other direction: a
        # session that touches the rig needs no keepalive, and one that does not
        # must have it, or the port goes quiet and the machine loses its NIC
        # interrupts. The command runner, the smoke window and the shell talk
        # only to the TCP client; a display without a pixel channel reads frames
        # through the gate; a mind issues verbs.
        reads_frames_through_the_gate = (
            DOOM_MODE and not smoke and not DOOM_PIXEL_CHANNEL
        )
        touches_the_rig = reads_frames_through_the_gate or (
            DOOM_MODE and not smoke and bool(DOOM_MIND)
        )
        if touches_the_rig:
            session()
        else:
            with world.raw.keepalive_while_idle():
                session()
        world.end_external_window(started)
    finally:
        world.close()
    assert world.verdict is not None
    return world.verdict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--workdir",
        type=Path,
        default=None,
        help="fresh evidence directory (default: run/interactive-TIMESTAMP)",
    )
    parser.add_argument(
        "--command",
        action="append",
        default=[],
        help="run one command non-interactively; may be repeated",
    )
    args = parser.parse_args(argv)
    workdir = args.workdir or (
        REPO / "run" / time.strftime("interactive-%Y%m%d-%H%M%S")
    )
    result = run(workdir, args.command)
    print(f"world:      {workdir / 'world.json'}", file=sys.stderr)
    print(f"transcript: {workdir / 'transcript.jsonl'}", file=sys.stderr)
    print(f"verdict:    {workdir / 'verdict.json'}", file=sys.stderr)
    for name, passed in result["checks"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {name}", file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
