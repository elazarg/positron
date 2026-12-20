"""The auditable M2 service deployment.

This is not a demo path. It is the scripted operator run used to produce the
M2 transcript, ledger, irreversible-channel sequence record, and inventory
that the performance comparison will cite.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import struct
import sys
import time
from contextlib import nullcontext
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.rawnet import GUEST_IP, GUEST_MAC, RawHttpPeer  # noqa: E402
from bench.perf import process_cpu_ns  # noqa: E402
from harness.devices.virtio_net import VirtioNet  # noqa: E402
from harness.dtb import Dtb  # noqa: E402
from harness.elf import ElfImage  # noqa: E402
from harness.notes import (  # noqa: E402
    Assurance,
    Component,
    Irreversibility,
    Job,
    Ledger,
    Reflex,
    check_against_transcript,
)
from harness.protocol.schema import Priv, vec_plic  # noqa: E402
from harness.rig.gateport import GatePortConfig, GatePortRig  # noqa: E402
from harness.rig.machine import MachineConfig  # noqa: E402
from harness.transcript.record import read_jsonl  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.api import RouteTarget  # noqa: E402
from harness.verbs.transcribe import TranscribingRig  # noqa: E402
from tools.inventory import inventory_from_transcript  # noqa: E402

GATE = REPO / "build" / "gate" / "gate.elf"
DRIVER = REPO / "build" / "recipes" / "virtio-net.elf"
HTTP = REPO / "build" / "workloads" / "http.elf"
DRIVER_SIDECAR = REPO / "recipes" / "virtio-net" / "virtio-net.json"
HTTP_SIDECAR = REPO / "workloads" / "http" / "http.json"

DRIVER_HART = 1
HTTP_HART = 2
RX_QUEUE = 0x8140_0000
TX_QUEUE = 0x8140_4000
RX_BUFFERS = 0x8141_0000
TX_BUFFERS = 0x8142_0000
RX_RING = 0x8160_0000
TX_RING = 0x8160_5000
DRIVER_STACK = 0x8170_0000
HTTP_STACK = 0x8171_0000
STACK_BYTES = 0x1_0000

RING_MAGIC = 0x3147_4E49_5257_5850
RING_CAPACITY = 8
RING_HEADER = 64
RING_STRIDE = 2048
RING_BYTES = RING_HEADER + RING_CAPACITY * RING_STRIDE
RING_PRODUCER = 24
RING_CONSUMER = 32

OK_RESPONSE = (
    b"HTTP/1.1 200 OK\r\n"
    b"Content-Length: 19\r\n"
    b"Content-Type: text/plain\r\n"
    b"Connection: close\r\n"
    b"\r\n"
    b"hello from positron\n"
)


def _load(rig, *images: ElfImage) -> None:
    for address, data in ElfImage.combined_load_plan(*images):
        rig.poke_chunked(address, data)


def _segments(image: ElfImage) -> list[dict]:
    return [segment.summary() for segment in image.segments]


def _region_evidence(image: ElfImage) -> list[dict]:
    return [
        {"addr": segment.paddr, "len": segment.memsz}
        for segment in image.segments
    ]


def _stats(rig, symbols: dict[str, int], count: int) -> tuple[int, ...]:
    return struct.unpack(
        f"<{count}Q", rig.peek(symbols["STATS"], count * 8)
    )


def _wait_ready(rig, driver_symbols: dict[str, int], http_symbols: dict[str, int]) -> None:
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        driver = _stats(rig, driver_symbols, 10)
        http = _stats(rig, http_symbols, 8)
        if driver[1]:
            raise RuntimeError(f"virtio-net failed with code {driver[1]}")
        if http[1]:
            raise RuntimeError(f"http failed with code {http[1]}")
        if driver[0] and http[0]:
            return
        time.sleep(0.01)
    raise RuntimeError("virtio-net/http pair did not become ready")


def _wait_ring_drained(rig, ring: int) -> tuple[int, int]:
    deadline = time.monotonic() + 3.0
    last = (0, 0)
    while time.monotonic() < deadline:
        last = struct.unpack(
            "<2Q", rig.peek(ring + RING_PRODUCER, 16)
        )
        if last[0] == last[1]:
            return last
        time.sleep(0.01)
    raise RuntimeError(
        f"ring 0x{ring:x} did not drain: producer {last[0]}, consumer {last[1]}"
    )


def _sidecar(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _declare_region(
    ledger: Ledger,
    name: str,
    owner: str,
    base: int,
    length: int,
    *,
    note: str = "",
) -> None:
    resource = ledger.declare("ram", name, base=base, length=length)
    resource.note = note
    ledger.claim(name, owner)


def _make_ledger(
    *,
    hello,
    summary: dict,
    transcript_seq: int,
    base: int,
    irq: int,
    driver_image: ElfImage,
    driver_symbols: dict[str, int],
    http_image: ElfImage,
    http_symbols: dict[str, int],
    tx_sequences: int,
    transcript_path: str,
    sustain: bool = False,
) -> Ledger:
    ledger = Ledger(
        machine="m2-service",
        backend=hello.backend,
        hello=hello.to_json(),
        memory=summary["memory"],
    )
    for hart in range(hello.nharts):
        ledger.declare("hart", f"hart{hart}")
    ledger.claim("hart0", "gate", seq=transcript_seq)
    ledger.claim(f"hart{DRIVER_HART}", "virtio-net-owner", seq=transcript_seq)
    ledger.claim(f"hart{HTTP_HART}", "http", seq=transcript_seq)

    device = ledger.declare("device", f"virtio-net@0x{base:x}", base=base)
    device.note = "sole MMIO/virtqueue owner is the installed NIC cargo"
    ledger.claim(device.name, "virtio-net-owner", seq=transcript_seq)
    vector = f"vector:{vec_plic(irq)}"
    ledger.declare("vector", vector, irq=irq)
    ledger.claim(vector, "virtio-net-reflex", seq=transcript_seq)

    for name, address, length in (
        ("ram:rx-virtqueue", RX_QUEUE, 0x4000),
        ("ram:tx-virtqueue", TX_QUEUE, 0x4000),
        ("ram:rx-buffers", RX_BUFFERS, 8 * 2048),
        ("ram:tx-buffers", TX_BUFFERS, 8 * 2048),
        ("ram:rx-ethernet-ring", RX_RING, RING_BYTES),
        ("ram:tx-ethernet-ring", TX_RING, RING_BYTES),
        ("ram:virtio-net-stack", DRIVER_STACK - STACK_BYTES, STACK_BYTES),
    ):
        _declare_region(
            ledger,
            name,
            "virtio-net-owner",
            address,
            length,
            note="flat physical RAM; no page table",
        )
    _declare_region(
        ledger,
        "ram:http-stack",
        "http",
        HTTP_STACK - STACK_BYTES,
        STACK_BYTES,
        note="flat physical RAM; no page table",
    )
    for index, segment in enumerate(driver_image.segments):
        _declare_region(
            ledger,
            f"ram:virtio-net-image:{index}",
            "virtio-net-owner",
            segment.paddr,
            segment.memsz,
        )
    for index, segment in enumerate(http_image.segments):
        _declare_region(
            ledger,
            f"ram:http-image:{index}",
            "http",
            segment.paddr,
            segment.memsz,
        )

    ledger.declare_channel(
        "network",
        Irreversibility.IRREVERSIBLE,
        commit_path="reflex:virtio-net/ethernet-ring-v1",
        note=(
            "TX ring producer sequence is the unique commit marker; once the "
            "driver submits a frame to virtio it cannot be rolled back"
        ),
    )
    for sequence in range(tx_sequences):
        committed = ledger.commit(
            "network",
            what=f"TX ring sequence {sequence} submitted to virtio-net",
        )
        if committed != sequence:
            raise RuntimeError("network commit sequence diverged from TX ring")

    ledger.components["uart"] = Component(
        name="uart",
        kind="transport",
        evidence="transcript session backend is gateport-uart",
        note="the gate's operator port, not a workload console",
    )
    ledger.components["ethernet-ring-v1"] = Component(
        name="ethernet-ring-v1",
        kind="protocol",
        evidence=(
            f"transcript pokes fully initialize 0x{RX_RING:x} and 0x{TX_RING:x}; "
            f"TX sequences 0..{max(0, tx_sequences - 1)} are committed"
        ),
    )

    driver_sidecar = _sidecar(DRIVER_SIDECAR)
    driver_exec = next(
        segment
        for segment in driver_image.segments
        if segment.paddr <= driver_symbols["_net_reflex"] < segment.end
    )
    ledger.reflexes["virtio-net-reflex"] = Reflex(
        name="virtio-net-reflex",
        recipe="recipes/virtio-net",
        addr=driver_exec.paddr,
        length=driver_exec.memsz,
        entry=driver_symbols["_net_reflex"],
        priv="S",
        vectors=[vec_plic(irq)],
        sha256=driver_sidecar["sha256"],
        assurance=Assurance.TESTED,
        note="sole NIC owner; IRQ path publishes bounded Ethernet frames",
    )
    ledger.jobs["virtio-net-owner"] = Job(
        name="virtio-net-owner",
        harts=[DRIVER_HART],
        regions=_segments(driver_image),
        entry=driver_symbols["_net_start"],
        priv="S",
        isolation="none",
        note="trusted cargo on a dedicated hart; owns NIC, queues, buffers, and rings",
    )
    ledger.jobs["http"] = Job(
        name="http",
        harts=[HTTP_HART],
        regions=_segments(http_image),
        entry=http_symbols["_http_start"],
        priv="S",
        isolation="none",
        channels=["network"],
        obligations=["steady-state-no-mind", "network-commit"],
        note="trusted static service in flat physical memory; no page tables",
    )
    ledger.undertake(
        "steady-state-no-mind",
        ("HTTP request handling needs no policy intervention while the host renews the lease"
         if sustain else "HTTP request handling requires no operator or gate command"),
        Assurance.TESTED,
        assumptions=["QEMU socket netdev accurately models virtio-net delivery"],
        residual_risk="busy polling and one connection are not yet performance-qualified",
        evidence=("verdict.json operator_commands_during_window == lease.sent"
                  if sustain else "verdict.json operator_commands_during_window == 0"),
        subject="http",
    )
    ledger.undertake(
        "network-commit",
        "each irreversible Ethernet transmission has one committed ring sequence",
        Assurance.GUARDED,
        assumptions=[
            "coherent RAM honors the ring's Acquire/Release ordering",
            "virtio-net accepts a descriptor at most once per avail sequence",
        ],
        residual_risk=(
            "the protocol is tested, not proved; hardware below the virtio model "
            "remains trusted"
        ),
        evidence=f"network channel committed sequences 0..{max(0, tx_sequences - 1)}",
        subject="virtio-net-reflex",
    )
    ledger.note(
        "M2 service deployment",
        transcript=transcript_path,
        no_page_tables=True,
    )
    return ledger


def run(
    workdir: Path,
    ledger_path: Path,
    *,
    requests: int = 1,
    warmups: int = 0,
    qemu: str | None = None,
    window=None,
    sustain: bool = False,
) -> dict:
    """Deploy the service, measure one steady-state window and audit it.

    `qemu` names the emulator command, so a caller can start the same binary
    under a CPU-pinning wrapper. `window(client, qemu_pid)` replaces the
    default back-to-back loop inside the measured window and returns the
    samples; it must make exactly `requests` requests, because every count
    checked below is compared with that number. Both default to the M2
    behaviour. `bench/specialization` uses them. Long sessions can request
    host lease renewals with `sustain=True`. Count those gate reads separately.
    """
    for path in (GATE, DRIVER, HTTP, DRIVER_SIDECAR, HTTP_SIDECAR):
        if not path.is_file():
            raise FileNotFoundError(f"missing {path}; run ./positron build first")
    if requests <= 0 or warmups < 0:
        raise ValueError("requests must be positive and warmups non-negative")
    workdir.mkdir(parents=True, exist_ok=True)
    transcript_path = workdir / "transcript.jsonl"
    verdict_path = workdir / "verdict.json"
    if transcript_path.exists() or verdict_path.exists():
        raise FileExistsError(
            f"{workdir} already contains an M2 run; choose a fresh directory"
        )

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]

    raw = GatePortRig(
        GatePortConfig(
            kernel=str(GATE),
            workdir=str(workdir),
            machine=MachineConfig(
                extra_args=(
                    "-netdev",
                    f"socket,id=n0,connect=127.0.0.1:{port}",
                    "-device",
                    "virtio-net-device,netdev=n0,mac=52:54:00:12:34:56",
                ),
                **({} if qemu is None else {"qemu": qemu}),
            ),
        )
    )
    transcript = Transcript(
        str(transcript_path),
        meta={"backend": raw.name, "capabilities": sorted(raw.capabilities)},
    )
    rig = TranscribingRig(raw, transcript)
    peer = None
    result: dict = {}
    try:
        hello = rig.hello()
        listener.settimeout(3.0)
        peer, _address = listener.accept()
        peer.settimeout(3.0)

        total = int.from_bytes(rig.peek(hello.dtb_addr, 8)[4:8], "big")
        summary = Dtb.parse(rig.peek_chunked(hello.dtb_addr, total)).summary()
        probes = VirtioNet.find(rig, summary)
        if len(probes) != 1:
            raise RuntimeError(f"expected one virtio-net device, found {probes}")
        base = probes[0].base
        node = next(
            device
            for device in summary["devices"]
            if any(base == addr for addr, _length in (device.get("reg") or []))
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

        driver_image = ElfImage.from_file(str(DRIVER))
        http_image = ElfImage.from_file(str(HTTP))
        driver_symbols = driver_image.symbols
        http_symbols = http_image.symbols
        _load(rig, driver_image, http_image)

        ring_header = struct.pack(
            "<8Q",
            RING_MAGIC,
            RING_CAPACITY,
            RING_STRIDE,
            0,
            0,
            0,
            0,
            0,
        )
        ring_image = ring_header + bytes(RING_BYTES - len(ring_header))
        rig.poke_chunked(RX_RING, ring_image)
        rig.poke_chunked(TX_RING, ring_image)

        claim = plic + 0x20_0000 + 0x1000 * (2 * DRIVER_HART + 1) + 4
        rig.poke(
            driver_symbols["CONFIG"],
            struct.pack(
                "<9Q",
                base,
                claim,
                RX_QUEUE,
                TX_QUEUE,
                RX_BUFFERS,
                TX_BUFFERS,
                RX_RING,
                TX_RING,
                0,
            ),
        )
        rig.poke(
            http_symbols["CONFIG"],
            struct.pack(
                "<9Q",
                RX_RING,
                TX_RING,
                int.from_bytes(GUEST_MAC, "little"),
                int.from_bytes(GUEST_IP, "little"),
                24,
                80,
                mtime,
                summary["timebase_hz"],
                0x4D_41_58_57_45_4C_4C,
            ),
        )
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
            HTTP_HART,
            http_symbols["_http_start"],
            {"sp": HTTP_STACK},
            Priv.S,
        )
        rig.run(
            DRIVER_HART,
            driver_symbols["_net_start"],
            {"sp": DRIVER_STACK},
            Priv.S,
        )
        _wait_ready(rig, driver_symbols, http_symbols)

        client = RawHttpPeer(peer)
        warmup_samples = [client.get() for _ in range(warmups)]
        if any(sample.response != OK_RESPONSE for sample in warmup_samples):
            raise RuntimeError("POSITRON warmup returned a different HTTP response")
        _wait_ring_drained(rig, TX_RING)
        _wait_ring_drained(rig, RX_RING)

        driver_before = _stats(rig, driver_symbols, 10)
        http_before = _stats(rig, http_symbols, 8)
        tx_before = struct.unpack(
            "<2Q", rig.peek(TX_RING + RING_PRODUCER, 16)
        )

        # The scored default stays completely silent. In a sustained run the
        # port may exchange keepalive reads below the transcript layer.
        lease_before = raw.lease_status()
        transcript_before = transcript.seq
        cpu_before = process_cpu_ns(raw.machine.pid)
        started = time.perf_counter_ns()
        with raw.keepalive_while_idle() if sustain else nullcontext():
            if window is None:
                samples = [client.get() for _ in range(requests)]
            else:
                samples = list(window(client, raw.machine.pid))
                if len(samples) != requests:
                    raise RuntimeError(
                        f"the measurement window made {len(samples)} requests, "
                        f"not the {requests} it declared"
                    )
        elapsed = time.perf_counter_ns() - started
        cpu_after = process_cpu_ns(raw.machine.pid)
        transcript_after = transcript.seq
        lease_after = raw.lease_status()
        lease = {k: lease_after[k] - lease_before[k] for k in ("sent", "answered", "unanswered")}
        lease.update(enabled=sustain, window_s=lease_after["window_s"],
                     interval_s=lease_after["interval_s"], outstanding=lease_after["outstanding"])
        if sustain:
            transcript.note("HTTP service host lease", **lease)

        tx_after = _wait_ring_drained(rig, TX_RING)
        rx_after = _wait_ring_drained(rig, RX_RING)
        driver_after = _stats(rig, driver_symbols, 10)
        http_after = _stats(rig, http_symbols, 8)
        satp_driver = rig.sysreg("satp", hart=DRIVER_HART)
        satp_http = rig.sysreg("satp", hart=HTTP_HART)
        surfaced = [
            event.name
            for event in rig.poll_events(0.1)
            if event.name in {"irq", "trap"}
        ]

        # The ledger covers warmup as well as measured egress: both are
        # irreversible effects of this deployment.
        tx_sequences = tx_after[0]
        ledger = _make_ledger(
            hello=hello,
            summary=summary,
            transcript_seq=transcript.seq,
            base=base,
            irq=irq,
            driver_image=driver_image,
            driver_symbols=driver_symbols,
            http_image=http_image,
            http_symbols=http_symbols,
            tx_sequences=tx_sequences,
            transcript_path=os.path.relpath(transcript_path, REPO),
            sustain=sustain,
        )

        transcript.note(
            "name the gate control transport",
            inventory={
                "item": "uart",
                "evidence": {"backend": "gateport-uart"},
            },
        )
        transcript.note(
            "name the installed NIC owner",
            inventory={
                "item": "virtio-net-reflex",
                "evidence": {
                    "regions": _region_evidence(driver_image),
                    "entries": [
                        driver_symbols["_net_start"],
                        driver_symbols["_net_reflex"],
                    ],
                    "routes": [
                        {"vec": route_vector, "pc": driver_symbols["_net_reflex"]}
                    ],
                },
            },
        )
        transcript.note(
            "name the negotiated shared-memory protocol",
            inventory={
                "item": "ethernet-ring-v1",
                "evidence": {
                    "regions": [
                        {"addr": RX_RING, "len": RING_BYTES},
                        {"addr": TX_RING, "len": RING_BYTES},
                    ],
                },
            },
        )
        transcript.note(
            "name HTTP's installed wiring",
            inventory={
                "item": "http-wiring",
                "evidence": {
                    "regions": _region_evidence(http_image),
                    "entries": [http_symbols["_http_start"]],
                },
            },
        )

        ledger.save(str(ledger_path))
        ledger_problems = ledger.audit()
        result = {
            "requests": requests,
            "warmups": warmups,
            "latency_ns": [sample.latency_ns for sample in samples],
            "elapsed_ns": elapsed,
            "qemu_cpu_ns": cpu_after - cpu_before,
            "response_sha256": (
                "sha256:" + hashlib.sha256(samples[0].response).hexdigest()
            ),
            "operator_commands_during_window": transcript_after - transcript_before + lease["sent"],
            "lease": lease,
            "mind_invocations_during_window": 0,
            "mind_tokens_during_window": 0,
            "driver_delta": [
                after - before
                for before, after in zip(driver_before, driver_after, strict=True)
            ],
            "http_delta": [
                after - before
                for before, after in zip(http_before, http_after, strict=True)
            ],
            "rx_ring": {"producer": rx_after[0], "consumer": rx_after[1]},
            "tx_ring": {"producer": tx_after[0], "consumer": tx_after[1]},
            "tx_ring_before": {
                "producer": tx_before[0],
                "consumer": tx_before[1],
            },
            "driver_tx_total": driver_after[3],
            "network_committed_sequences": ledger.channels["network"].committed,
            "satp": {"driver": satp_driver, "http": satp_http},
            "surfaced_events": surfaced,
            "ledger_audit": ledger_problems,
            "responses_exact": all(sample.response == OK_RESPONSE for sample in samples),
            "machine": {
                "qemu": raw.machine.cfg.qemu,
                "type": raw.machine.cfg.machine,
                "memory_mb": raw.machine.cfg.memory_mb,
                "harts": raw.machine.cfg.harts,
                "cpu": raw.machine.cfg.cpu,
                "nic": "virtio-net-device/socket",
                "mac": "52:54:00:12:34:56",
                "guest_ip": "10.0.2.15/24",
                "bios": "none (gate owns M-mode)",
            },
            "transcript": os.path.relpath(transcript_path, REPO),
            "ledger": os.path.relpath(ledger_path, REPO),
        }
    finally:
        try:
            rig.close()
        finally:
            transcript.close()
            if peer is not None:
                peer.close()
            listener.close()

    ledger = Ledger.load(str(ledger_path))
    transcript_problems = check_against_transcript(
        ledger, read_jsonl(str(transcript_path))
    )
    inventory = inventory_from_transcript(str(transcript_path))
    result["transcript_audit"] = transcript_problems
    result["inventory_measured"] = inventory["inventory"]
    result["inventory_declared"] = ledger.inventory()
    result["inventory_notes_rejected"] = inventory["inventory_notes_rejected"]
    result["inventory_gaps"] = (
        transcript_problems
        + [
            f"measured inventory {inventory['inventory']} != declared {ledger.inventory()}"
        ]
        if inventory["inventory"] != ledger.inventory()
        else transcript_problems
    )
    checks = {
        "exact HTTP responses": result["responses_exact"],
        "driver received every request path packet": result["driver_delta"][2] > 0,
        "driver transmitted response path packets": result["driver_delta"][3] > 0,
        "driver dropped no frames": result["driver_delta"][4] == 0,
        "HTTP completed every request": result["http_delta"][5] == requests,
        "HTTP committed every response": result["http_delta"][6] == requests,
        "HTTP accepted every connection": result["http_delta"][7] == requests,
        "RX ring drained": result["rx_ring"]["producer"] == result["rx_ring"]["consumer"],
        "TX ring drained": result["tx_ring"]["producer"] == result["tx_ring"]["consumer"],
        "network sequences recorded exactly once": result[
            "network_committed_sequences"
        ] == list(range(result["tx_ring"]["producer"])),
        "driver TX count matches committed sequences": (
            result["driver_tx_total"] == len(result["network_committed_sequences"])
        ),
        "no page tables on either cargo hart": not any(result["satp"].values()),
        "no surfaced IRQ or trap": not result["surfaced_events"],
        "ledger audits clean": not result["ledger_audit"],
        "ledger matches transcript": not result["transcript_audit"],
        "semantic inventory evidence accepted": not result[
            "inventory_notes_rejected"
        ],
        "measured and declared inventories agree": not result["inventory_gaps"],
    }
    if sustain:
        checks["only lease reads in steady state"] = (
            result["operator_commands_during_window"] == lease["sent"]
        )
        checks["all lease reads answered"] = (
            lease["sent"] == lease["answered"] and not lease["unanswered"]
            and not lease["outstanding"]
        )
    else:
        checks["zero operator commands in steady state"] = (
            result["operator_commands_during_window"] == 0
        )
    result["verdict"] = checks
    result["ok"] = all(checks.values())
    with verdict_path.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--requests", type=int, default=1)
    parser.add_argument("--warmups", type=int, default=0)
    parser.add_argument("--sustain", action="store_true",
                        help="allow counted lease renewals during long request windows")
    args = parser.parse_args(argv)
    result = run(
        args.workdir,
        args.ledger,
        requests=args.requests,
        warmups=args.warmups,
        sustain=args.sustain,
    )
    print(f"transcript: {result['transcript']}")
    print(f"ledger:     {result['ledger']}")
    print("inventory:  {" + ", ".join(result["inventory_measured"]) + "}")
    if args.sustain:
        print("lease reads:", result["lease"])
    for check, passed in result["verdict"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {check}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
