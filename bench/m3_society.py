#!/usr/bin/env python3
"""Run the M3 society and measure a scripted repair of a live NIC reflex."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import struct
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import bench.m2_service as m2  # noqa: E402
from bench.m3_checksum import DEFAULT_INPUT, DONE, fnv1a  # noqa: E402
from bench.rawnet import GUEST_IP, GUEST_MAC, RawHttpPeer  # noqa: E402
from harness.devices.virtio_net import VirtioNet  # noqa: E402
from harness.dtb import Dtb  # noqa: E402
from harness.elf import ElfImage  # noqa: E402
from harness.heal import heal_executable_corruption  # noqa: E402
from harness.notes import (  # noqa: E402
    Assurance,
    Component,
    Job,
    Ledger,
    check_against_transcript,
)
from harness.protocol.schema import MAX_PAYLOAD, Priv, vec_plic  # noqa: E402
from harness.rig.gateport import GatePortConfig, GatePortRig  # noqa: E402
from harness.rig.machine import MachineConfig  # noqa: E402
from harness.transcript.record import read_jsonl  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.api import Event, RouteTarget  # noqa: E402
from harness.verbs.transcribe import TranscribingRig  # noqa: E402
from tools.inventory import inventory_from_transcript  # noqa: E402

GATE = m2.GATE
DRIVER = m2.DRIVER
HTTP = m2.HTTP
BATCH = REPO / "build" / "workloads" / "batch.elf"
CHECKSUM = REPO / "build" / "workloads" / "checksum.elf"

BATCH_HART = 0
DRIVER_HART = m2.DRIVER_HART
HTTP_HART = m2.HTTP_HART
CHECKSUM_HART = 3

BATCH_PROGRESS = 0x8030_4000
BATCH_STACK = 0x8180_0000
BATCH_STACK_BYTES = 0x1_0000
BATCH_ITERATIONS = 100_000
BATCH_SEED = 0x4D41_5857_454C_4C33

CELL_BASE = 0x8040_0000
CELL_SIZE = 0x1_0000
CELL_SETTING = CELL_BASE | (CELL_SIZE.bit_length() - 1)
CHECKSUM_INPUT = CELL_BASE + 0x4000
CHECKSUM_RESULT = CELL_BASE + 0x6000
CHECKSUM_STACK = CELL_BASE + 0xF000
CHECKSUM_RESULT_BYTES = 24


def _batch_progress(rig) -> tuple[int, int]:
    return struct.unpack("<2Q", rig.peek(BATCH_PROGRESS, 16))


def _wait_batch_advance(rig, previous: int, timeout: float = 3.0) -> tuple[int, int]:
    deadline = time.monotonic() + timeout
    last = (previous, 0)
    while time.monotonic() < deadline:
        last = _batch_progress(rig)
        if last[0] > previous:
            return last
        time.sleep(0.005)
    raise RuntimeError(f"batch did not advance beyond epoch {previous}: {last!r}")


def _wait_checksum(rig, timeout: float = 3.0) -> tuple[int, int, int]:
    deadline = time.monotonic() + timeout
    last = (0, 0, 0)
    while time.monotonic() < deadline:
        last = struct.unpack(
            "<3Q", rig.peek(CHECKSUM_RESULT, CHECKSUM_RESULT_BYTES)
        )
        if last[2] == DONE:
            return last
        time.sleep(0.005)
    raise RuntimeError(f"checksum did not publish completion: {last!r}")


def _wait_trap(rig, hart: int, timeout: float = 3.0) -> Event:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for event in rig.poll_events(min(0.1, deadline - time.monotonic())):
            if event.name == "trap" and event.fields.get("hart") == hart:
                return event
            if event.name in {"trap", "irq"}:
                raise RuntimeError(f"unexpected surfaced event while healing: {event}")
    raise RuntimeError(f"hart{hart} did not surface the injected trap")


def _repair_commands_match(records, repair: dict, *, legacy=False) -> bool:
    """Compare the port's trap-to-resume commands with the controller report.

    The archived M3 controller predates frozen-context rereads. New runs
    must see the trap snapshot twice. A matching command sequence cannot
    identify who was sitting at the host.
    """
    traps = [
        index for index, rec in enumerate(records)
        if rec.dir == "evt" and rec.name == "trap"
        and all(rec.args.get(k) == repair[k] for k in ("hart", "epc", "cause"))
    ]
    if len(traps) != 1:
        return False
    snapshot = records[traps[0]].args.get("snapshot")
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("pc") != repair["epc"]
        or snapshot.get("priv") != repair["priv"]
    ):
        return False

    def chunks(verb, addr, size):
        return [
            (verb, addr + i, min(size - i, MAX_PAYLOAD))
            for i in range(0, size, MAX_PAYLOAD)
        ]

    segment = repair["segment"]
    reads = chunks("peek", segment["paddr"], segment["memsz"])
    writes = [
        command
        for patch in repair["patches"]
        for command in chunks("poke", patch["addr"], patch["len"])
    ]
    frozen = [] if legacy else [("regs", repair["hart"], snapshot)]
    expected = frozen + reads + writes + reads + frozen
    observed = []
    for rec in records[traps[0] + 1:]:
        if rec.dir != "cmd":
            continue
        if not rec.ok:
            return False
        if rec.name == "run":
            return (
                bool(reads and writes)
                and observed == expected
                and rec.args == {
                    "hart": repair["hart"], "pc": repair["epc"],
                    "priv": repair["priv"], "regs": {},
                }
            )
        if rec.name == "regs":
            observed.append(("regs", rec.args.get("hart"), rec.result))
            continue
        if rec.name == "peek":
            size = rec.args.get("length")
        elif rec.name == "poke":
            size = rec.args.get("data", {}).get("len")
        else:
            return False
        observed.append((rec.name, rec.args.get("addr"), size))
    return False


def _declare_region(
    ledger: Ledger,
    name: str,
    owner: str,
    base: int,
    length: int,
    note: str,
) -> None:
    resource = ledger.declare("ram", name, base=base, length=length)
    resource.note = note
    ledger.claim(name, owner)


def _extend_ledger(
    ledger: Ledger,
    *,
    batch_image: ElfImage,
    checksum_image: ElfImage,
    transcript_path: Path,
    recovery_ns: int,
) -> None:
    ledger.machine = "m3-society"
    ledger.transfer("hart0", "batch")
    ledger.claim(f"hart{CHECKSUM_HART}", "checksum")

    for index, segment in enumerate(batch_image.segments):
        _declare_region(
            ledger,
            f"ram:batch-image:{index}",
            "batch",
            segment.paddr,
            segment.memsz,
            "trusted flat physical image; no page table",
        )
    _declare_region(
        ledger,
        "ram:batch-progress",
        "batch",
        BATCH_PROGRESS,
        16,
        "epoch and deterministic reduction, published by the workload",
    )
    _declare_region(
        ledger,
        "ram:batch-stack",
        "batch",
        BATCH_STACK - BATCH_STACK_BYTES,
        BATCH_STACK_BYTES,
        "trusted flat physical stack; no page table",
    )
    cell = ledger.declare(
        "ram", "ram:checksum-cell", base=CELL_BASE, length=CELL_SIZE
    )
    cell.note = "one aligned physical range installed as hart3's PMP view"
    ledger.claim(cell.name, "checksum")

    ledger.components["batch-worker"] = Component(
        name="batch-worker",
        kind="workload",
        evidence="transcript pokes and enters the batch ELF on hart0",
    )
    ledger.components["checksum-worker"] = Component(
        name="checksum-worker",
        kind="workload",
        evidence="transcript pokes and enters the checksum ELF on hart3",
    )
    ledger.components["isolation:pmp-cell"] = Component(
        name="isolation:pmp-cell",
        kind="isolation",
        evidence=(
            f"transcript writes pmpcell=0x{CELL_SETTING:x} on hart3 "
            "before entering the checksum image"
        ),
    )
    ledger.jobs["batch"] = Job(
        name="batch",
        harts=[BATCH_HART],
        regions=[segment.summary() for segment in batch_image.segments]
        + [{"addr": BATCH_PROGRESS, "len": 16, "role": "progress"}],
        entry=batch_image.symbols["_batch_start"],
        priv="S",
        isolation="none",
        obligations=["batch-progress"],
        note="trusted CPU-bound cargo; no device, route, channel, or page table",
    )
    ledger.jobs["checksum"] = Job(
        name="checksum",
        harts=[CHECKSUM_HART],
        regions=[segment.summary() for segment in checksum_image.segments]
        + [
            {"addr": CHECKSUM_INPUT, "len": len(DEFAULT_INPUT), "role": "input"},
            {
                "addr": CHECKSUM_RESULT,
                "len": CHECKSUM_RESULT_BYTES,
                "role": "result",
            },
        ],
        entry=checksum_image.symbols["_checksum_start"],
        priv="S",
        isolation="pmp-cell",
        isolation_config={
            "hart": CHECKSUM_HART,
            "base": CELL_BASE,
            "length": CELL_SIZE,
            "setting": CELL_SETTING,
        },
        obligations=["checksum-correctness", "checksum-confinement"],
        note=(
            "untrusted device-free cargo; no device, queue, vector, channel, "
            "or DMA authority"
        ),
    )
    ledger.undertake(
        "batch-progress",
        "the independent batch job advances while the network society is live",
        Assurance.TESTED,
        assumptions=["the epoch store is a faithful completion boundary"],
        residual_risk="liveness was observed in this run, not proved for all cargo",
        evidence="verdict records increasing epochs before and after recovery",
        subject="batch",
    )
    ledger.undertake(
        "checksum-correctness",
        "the confined job publishes the host-computed FNV-1a result",
        Assurance.TESTED,
        assumptions=["host and workload use the named FNV-1a variant"],
        residual_risk="one deterministic corpus is tested, not all inputs",
        evidence="verdict independently recomputes the supplied input",
        subject="checksum",
    )
    ledger.undertake(
        "checksum-confinement",
        "lower-privilege CPU accesses cannot leave the checksum's 64 KiB cell",
        Assurance.ISOLATED,
        assumptions=[
            "PMP read-back matches the requested deny/allow/deny layout",
            "the workload executes below M-mode",
            "the workload owns no DMA-capable device",
        ],
        residual_risk=(
            "PMP does not constrain DMA and does not promise availability; "
            "this job was assigned neither DMA nor an availability obligation"
        ),
        evidence=(
            f"{os.path.relpath(transcript_path, REPO)} pmpcell write/read-back; "
            "tests.test_gate_boot.TestGatePmpCell boundary probes"
        ),
        subject="checksum",
    )
    ledger.undertake(
        "reflex-recovery",
        "a corrupted immutable NIC reflex is diagnosed, repaired, and resumed",
        Assurance.TESTED,
        assumptions=[
            "the committed recipe image is the intended immutable executable",
            "the gate snapshot preserves the interrupted supervisor context",
        ],
        residual_risk=(
            "the policy handles evidenced executable corruption, not arbitrary "
            "driver-state or hardware faults"
        ),
        evidence=(
            f"verdict records an illegal-instruction trap, byte diff, verified "
            f"repair, exact post-repair response, and {recovery_ns} ns recovery"
        ),
        subject="virtio-net-reflex",
    )
    ledger.jobs["virtio-net-owner"].obligations.append("reflex-recovery")
    ledger.note(
        "M3 society deployment",
        transcript=os.path.relpath(transcript_path, REPO),
        all_harts_occupied=True,
        human_interventions=None,
    )


def _inventory_notes(
    transcript: Transcript,
    *,
    route_vector: int,
    driver_image: ElfImage,
    driver_symbols: dict[str, int],
    http_image: ElfImage,
    http_symbols: dict[str, int],
    batch_image: ElfImage,
    checksum_image: ElfImage,
) -> None:
    transcript.note(
        "name the gate control transport",
        inventory={"item": "uart", "evidence": {"backend": "gateport-uart"}},
    )
    transcript.note(
        "name the installed NIC owner",
        inventory={
            "item": "virtio-net-reflex",
            "evidence": {
                "regions": m2._region_evidence(driver_image),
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
        "name the negotiated Ethernet protocol",
        inventory={
            "item": "ethernet-ring-v1",
            "evidence": {
                "regions": [
                    {"addr": m2.RX_RING, "len": m2.RING_BYTES},
                    {"addr": m2.TX_RING, "len": m2.RING_BYTES},
                ]
            },
        },
    )
    transcript.note(
        "name HTTP's installed wiring",
        inventory={
            "item": "http-wiring",
            "evidence": {
                "regions": m2._region_evidence(http_image),
                "entries": [http_symbols["_http_start"]],
            },
        },
    )
    transcript.note(
        "name the independent batch worker",
        inventory={
            "item": "batch-worker",
            "evidence": {
                "regions": m2._region_evidence(batch_image),
                "entries": [batch_image.symbols["_batch_start"]],
            },
        },
    )
    transcript.note(
        "name the confined checksum worker",
        inventory={
            "item": "checksum-worker",
            "evidence": {
                "regions": m2._region_evidence(checksum_image),
                "entries": [checksum_image.symbols["_checksum_start"]],
            },
        },
    )
    transcript.note(
        "name the installed hardware boundary",
        inventory={
            "item": "isolation:pmp-cell",
            "evidence": {
                "sysregs": [
                    {
                        "csr": "pmpcell",
                        "hart": CHECKSUM_HART,
                        "value": CELL_SETTING,
                    }
                ]
            },
        },
    )


def run(
    workdir: Path,
    ledger_path: Path,
    *,
    requests: int = 3,
    warmups: int = 1,
) -> dict:
    required = (
        GATE,
        DRIVER,
        HTTP,
        BATCH,
        CHECKSUM,
        m2.DRIVER_SIDECAR,
        m2.HTTP_SIDECAR,
    )
    for path in required:
        if not path.is_file():
            raise FileNotFoundError(f"missing {path}; run ./positron build first")
    if requests <= 0 or warmups < 0:
        raise ValueError("requests must be positive and warmups non-negative")
    workdir.mkdir(parents=True, exist_ok=True)
    transcript_path = workdir / "transcript.jsonl"
    verdict_path = workdir / "verdict.json"
    if transcript_path.exists() or verdict_path.exists():
        raise FileExistsError(f"{workdir} already contains an M3 society run")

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
                )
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
        if hello.nharts != 4:
            raise RuntimeError(f"M3 society requires exactly four harts, got {hello.nharts}")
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
        batch_image = ElfImage.from_file(str(BATCH))
        checksum_image = ElfImage.from_file(str(CHECKSUM))
        driver_symbols = driver_image.symbols
        http_symbols = http_image.symbols
        m2._load(rig, driver_image, http_image, batch_image, checksum_image)

        ring_header = struct.pack(
            "<8Q", m2.RING_MAGIC, m2.RING_CAPACITY, m2.RING_STRIDE, 0, 0, 0, 0, 0
        )
        ring_image = ring_header + bytes(m2.RING_BYTES - len(ring_header))
        rig.poke_chunked(m2.RX_RING, ring_image)
        rig.poke_chunked(m2.TX_RING, ring_image)
        rig.poke(BATCH_PROGRESS, bytes(16))
        rig.poke_chunked(CHECKSUM_INPUT, DEFAULT_INPUT)
        rig.poke(CHECKSUM_RESULT, bytes(CHECKSUM_RESULT_BYTES))

        claim = plic + 0x20_0000 + 0x1000 * (2 * DRIVER_HART + 1) + 4
        rig.poke(
            driver_symbols["CONFIG"],
            struct.pack(
                "<9Q",
                base,
                claim,
                m2.RX_QUEUE,
                m2.TX_QUEUE,
                m2.RX_BUFFERS,
                m2.TX_BUFFERS,
                m2.RX_RING,
                m2.TX_RING,
                0,
            ),
        )
        rig.poke(
            http_symbols["CONFIG"],
            struct.pack(
                "<9Q",
                m2.RX_RING,
                m2.TX_RING,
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
        reflex_pc = driver_symbols["_net_reflex"]
        rig.route(route_vector, RouteTarget.direct(reflex_pc, Priv.S))
        word_offset = 4 * (irq // 32)
        bit = 1 << (irq % 32)
        for hart in range(hello.nharts):
            context = 2 * hart + 1
            enable = plic + 0x2000 + 0x80 * context + word_offset
            current = struct.unpack("<I", rig.peek(enable, 4))[0]
            wanted = current | bit if hart == DRIVER_HART else current & ~bit
            rig.poke(enable, struct.pack("<I", wanted))

        installed_cell = rig.sysreg(
            "pmpcell", "w", CELL_SETTING, hart=CHECKSUM_HART
        )
        rig.run(
            HTTP_HART,
            http_symbols["_http_start"],
            {"sp": m2.HTTP_STACK},
            Priv.S,
        )
        rig.run(
            DRIVER_HART,
            driver_symbols["_net_start"],
            {"sp": m2.DRIVER_STACK},
            Priv.S,
        )
        rig.run(
            CHECKSUM_HART,
            checksum_image.symbols["_checksum_start"],
            {
                "a0": CHECKSUM_INPUT,
                "a1": len(DEFAULT_INPUT),
                "a2": CHECKSUM_RESULT,
                "sp": CHECKSUM_STACK,
            },
            Priv.S,
        )
        m2._wait_ready(rig, driver_symbols, http_symbols)
        rig.run(
            BATCH_HART,
            batch_image.symbols["_batch_start"],
            {
                "a0": BATCH_PROGRESS,
                "a1": BATCH_ITERATIONS,
                "a2": BATCH_SEED,
                "sp": BATCH_STACK,
            },
            Priv.S,
        )

        client = RawHttpPeer(peer)
        warmup_samples = [client.get() for _ in range(warmups)]
        if any(sample.response != m2.OK_RESPONSE for sample in warmup_samples):
            raise RuntimeError("society warmup returned a different HTTP response")
        checksum_observed = _wait_checksum(rig)
        batch_before = _wait_batch_advance(rig, 0)
        society_samples = [client.get() for _ in range(requests)]
        batch_during = _wait_batch_advance(rig, batch_before[0])

        # Quiesce the NIC reflex cargo at an exact context boundary and corrupt
        # the instruction it is about to execute. This makes the trigger
        # deterministic without inventing a faulting workload path: the bytes
        # belong to the installed NIC recipe, and the resumed live context is the
        # one the gate actually captured.
        m2._wait_ring_drained(rig, m2.TX_RING)
        m2._wait_ring_drained(rig, m2.RX_RING)
        driver_snapshot = rig.park(DRIVER_HART)
        injection_pc = driver_snapshot.pc
        if not any(
            segment.perm == "r-x"
            and segment.paddr <= injection_pc < segment.end
            for segment in driver_image.segments
        ):
            raise RuntimeError(
                f"captured NIC pc 0x{injection_pc:x} is not in its RX image"
            )
        original_reflex_word = rig.peek(injection_pc, 4)
        rig.poke(injection_pc, b"\0\0\0\0")
        corrupted_reflex_word = rig.peek(injection_pc, 4)
        rig.run(
            DRIVER_HART,
            injection_pc,
            {},
            Priv(driver_snapshot.priv),
        )

        trap = _wait_trap(rig, DRIVER_HART)
        trap_seen = time.perf_counter_ns()
        repair = heal_executable_corruption(
            rig, trap, driver_image,
            checkpoint=lambda state: transcript.note("Executable repair", state=state.to_json()),
        )
        healed_sample = client.get()
        service_restored = time.perf_counter_ns()
        post_heal_sample = client.get()
        batch_after = _wait_batch_advance(rig, batch_during[0])
        tx_after = m2._wait_ring_drained(rig, m2.TX_RING)
        rx_after = m2._wait_ring_drained(rig, m2.RX_RING)
        driver_after = m2._stats(rig, driver_symbols, 10)
        http_after = m2._stats(rig, http_symbols, 8)

        parked = {hart: rig.park(hart) for hart in range(hello.nharts)}
        pmp = {
            "setting": rig.sysreg("pmpcell", hart=CHECKSUM_HART),
            "addr0": rig.sysreg("pmpaddr0", hart=CHECKSUM_HART),
            "addr1": rig.sysreg("pmpaddr1", hart=CHECKSUM_HART),
            "cfg0": rig.sysreg("pmpcfg0", hart=CHECKSUM_HART) & 0xFF_FFFF,
        }
        satp = {f"hart{hart}": rig.sysreg("satp", hart=hart) for hart in parked}
        unexpected_events = [
            event.to_json()
            for event in rig.poll_events(0.1)
            if event.name in {"trap", "irq"}
        ]

        recovery_ns = service_restored - trap_seen
        ledger = m2._make_ledger(
            hello=hello,
            summary=summary,
            transcript_seq=transcript.seq,
            base=base,
            irq=irq,
            driver_image=driver_image,
            driver_symbols=driver_symbols,
            http_image=http_image,
            http_symbols=http_symbols,
            tx_sequences=tx_after[0],
            transcript_path=os.path.relpath(transcript_path, REPO),
        )
        _extend_ledger(
            ledger,
            batch_image=batch_image,
            checksum_image=checksum_image,
            transcript_path=transcript_path,
            recovery_ns=recovery_ns,
        )
        _inventory_notes(
            transcript,
            route_vector=route_vector,
            driver_image=driver_image,
            driver_symbols=driver_symbols,
            http_image=http_image,
            http_symbols=http_symbols,
            batch_image=batch_image,
            checksum_image=checksum_image,
        )
        ledger.save(str(ledger_path))
        ledger_audit = ledger.audit()
        all_samples = (
            warmup_samples + society_samples + [healed_sample, post_heal_sample]
        )
        result = {
            "workloads": {
                "batch": {"hart": BATCH_HART, "entry": batch_image.entry},
                "http": {"hart": HTTP_HART, "entry": http_image.entry},
                "checksum": {
                    "hart": CHECKSUM_HART,
                    "entry": checksum_image.entry,
                    "isolation": "pmp-cell",
                },
            },
            "nic_owner": {"hart": DRIVER_HART, "entry": driver_image.entry},
            "all_harts_occupied": sorted(parked) == list(range(hello.nharts)),
            "batch_progress": {
                "before_requests": batch_before[0],
                "after_requests": batch_during[0],
                "after_recovery": batch_after[0],
                "final_reduction": batch_after[1],
            },
            "checksum": {
                "input_bytes": len(DEFAULT_INPUT),
                "input_sha256": (
                    "sha256:" + hashlib.sha256(DEFAULT_INPUT).hexdigest()
                ),
                "expected_digest": fnv1a(DEFAULT_INPUT),
                "observed": {
                    "digest": checksum_observed[0],
                    "bytes": checksum_observed[1],
                    "done": checksum_observed[2],
                },
            },
            "http": {
                "warmups": warmups,
                "society_requests": requests,
                "latency_ns": [sample.latency_ns for sample in society_samples],
                "first_healed_request_latency_ns": healed_sample.latency_ns,
                "post_heal_latency_ns": post_heal_sample.latency_ns,
                "responses_exact": all(
                    sample.response == m2.OK_RESPONSE for sample in all_samples
                ),
                "stats": list(http_after),
            },
            "fault": {
                "kind": "corrupted live instruction in immutable NIC reflex cargo",
                "injected_addr": injection_pc,
                "routed_reflex_entry": reflex_pc,
                "expected_word_hex": original_reflex_word.hex(),
                "corrupted_word_hex": corrupted_reflex_word.hex(),
                "trap": {
                    "hart": trap.fields["hart"],
                    "cause": trap.fields["cause"],
                    "cause_name": trap.fields.get("cause_name", ""),
                    "tval": trap.fields["tval"],
                    "epc": trap.fields["epc"],
                },
            },
            "repair": repair.to_json(),
            "recovery_ns": recovery_ns,
            "recovery_seconds": recovery_ns / 1e9,
            "human_interventions": None,
            "intervention_observation": "no independent observer of the host",
            "repair_controller": "harness.heal.heal_executable_corruption",
            "pmp": pmp,
            "pmp_installed": installed_cell,
            "satp": satp,
            "rings": {
                "rx": {"producer": rx_after[0], "consumer": rx_after[1]},
                "tx": {"producer": tx_after[0], "consumer": tx_after[1]},
            },
            "driver_stats": list(driver_after),
            "unexpected_events_after_recovery": unexpected_events,
            "ledger_audit": ledger_audit,
            "transcript": os.path.relpath(transcript_path, REPO),
            "ledger": os.path.relpath(ledger_path, REPO),
            "machine": {
                "qemu": raw.machine.cfg.qemu,
                "type": raw.machine.cfg.machine,
                "memory_mb": raw.machine.cfg.memory_mb,
                "harts": raw.machine.cfg.harts,
                "cpu": raw.machine.cfg.cpu,
                "nic": "virtio-net-device/socket",
                "bios": "none (gate owns M-mode)",
            },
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
    records = list(read_jsonl(str(transcript_path)))
    transcript_audit = check_against_transcript(ledger, records)
    inventory = inventory_from_transcript(str(transcript_path))
    result["transcript_audit"] = transcript_audit
    result["inventory_measured"] = inventory["inventory"]
    result["inventory_declared"] = ledger.inventory()
    result["inventory_notes_rejected"] = inventory["inventory_notes_rejected"]
    checks = {
        "three workloads and one NIC owner occupy all four harts": (
            result["all_harts_occupied"] and len(result["workloads"]) == 3
        ),
        "batch advances during service and recovery": (
            result["batch_progress"]["before_requests"]
            < result["batch_progress"]["after_requests"]
            < result["batch_progress"]["after_recovery"]
        ),
        "confined checksum result exact": (
            result["checksum"]["observed"]
            == {
                "digest": result["checksum"]["expected_digest"],
                "bytes": len(DEFAULT_INPUT),
                "done": DONE,
            }
        ),
        "all HTTP responses exact, including first healed request": result["http"][
            "responses_exact"
        ],
        "fault is the injected NIC reflex instruction": (
            result["fault"]["corrupted_word_hex"] == "00000000"
            and result["fault"]["trap"]["hart"] == DRIVER_HART
            and result["fault"]["trap"]["cause"] == 2
            and result["fault"]["trap"]["epc"] == result["fault"]["injected_addr"]
        ),
        "repair changed and verified the corrupted executable": (
            result["repair"]["changed_bytes"] > 0
            and result["repair"]["epc"] == result["fault"]["injected_addr"]
        ),
        "trap to resume matches the reported repair commands": (
            _repair_commands_match(records, result["repair"])
        ),
        "scripted recovery is under five minutes": (
            0 <= result["recovery_ns"] < 300 * 1_000_000_000
        ),
        "PMP cell setting installed": result["pmp"]["setting"] == CELL_SETTING,
        "PMP lower boundary exact": result["pmp"]["addr0"] == CELL_BASE >> 2,
        "PMP upper boundary exact": (
            result["pmp"]["addr1"] == (CELL_BASE + CELL_SIZE) >> 2
        ),
        "PMP permissions deny/allow/deny": result["pmp"]["cfg0"] == 0x08_0F_08,
        "no page tables on any workload hart": not any(result["satp"].values()),
        "RX and TX rings drained": all(
            ring["producer"] == ring["consumer"]
            for ring in result["rings"].values()
        ),
        "NIC dropped no frames": result["driver_stats"][4] == 0,
        "no unexpected surfaced fault after recovery": not result[
            "unexpected_events_after_recovery"
        ],
        "assurance ledger audits clean": not result["ledger_audit"],
        "ledger matches transcript": not transcript_audit,
        "inventory evidence accepted": not result["inventory_notes_rejected"],
        "measured and declared inventories agree": (
            result["inventory_measured"] == result["inventory_declared"]
        ),
    }
    result["verdict"] = checks
    result["ok"] = all(checks.values())
    with verdict_path.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--requests", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=1)
    args = parser.parse_args(argv)
    result = run(
        args.workdir,
        args.ledger,
        requests=args.requests,
        warmups=args.warmups,
    )
    print(f"recovery:  {result['recovery_seconds']:.6f}s")
    print(f"transcript: {result['transcript']}")
    print(f"ledger:     {result['ledger']}")
    print("inventory:  {" + ", ".join(result["inventory_measured"]) + "}")
    for check, passed in result["verdict"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {check}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
